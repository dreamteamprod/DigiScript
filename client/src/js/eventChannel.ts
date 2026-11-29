/**
 * Client side of the numbered-event framework.
 *
 * A channel is a server-side event log with an epoch (changes on server restart) and a
 * per-channel version counter. A snapshot (HTTP GET) carries the log position it reflects, and
 * live WS events carry their own position. The channel tracks which events this client has
 * *received*, so a consumer can tell whether a snapshot reflects changes whose events have not
 * arrived yet (`state === 'waiting'`) and avoid acting on a half-informed view.
 *
 * Plain TypeScript: no Pinia, no resource knowledge. Channels are created lazily by name.
 */
import { ref, type Ref } from 'vue';
import log from 'loglevel';
import type { ChannelEvent, EventSender, EventsReplayReply } from '@/types/api/events';

/** How long to wait for the live WS events a snapshot is ahead of before asking for a replay. */
export const GAP_WAIT_MS = 1500;
/** How long to wait for a replay reply before giving up and rebasing onto the snapshot. */
export const REPLAY_TIMEOUT_MS = 5000;
/** Upper bound on events held for an epoch that has not been adopted yet. */
const MAX_STASHED_EVENTS = 500;
/** Upper bound on distinct not-yet-adopted epochs held at once. */
const MAX_STASHED_EPOCHS = 3;

/**
 * - `settled`: every event the last snapshot reflects has been received.
 * - `waiting`: the snapshot is ahead of what was received; gap resolution is in flight.
 * - `unknown`: the gap could not be resolved, so the cursor was rebased onto the snapshot and
 *   what the missing events carried is lost.
 */
export type EventChannelState = 'settled' | 'waiting' | 'unknown';

export interface SnapshotPosition {
  epoch: string;
  version: number;
}

export interface TimerApi {
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (handle: unknown) => void;
}

export interface EventChannelDeps {
  send: EventSender;
  timers?: TimerApi;
}

const defaultTimers: TimerApi = {
  // Resolved at call time so fake timers installed after import still apply.
  setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
  clearTimeout: (handle) => globalThis.clearTimeout(handle as ReturnType<typeof setTimeout>),
};

let requestCounter = 0;

export class EventChannel {
  readonly name: string;
  readonly state: Ref<EventChannelState> = ref('settled');

  private readonly deps: EventChannelDeps;
  private readonly timers: TimerApi;
  private epoch: string | null = null;
  private scopeValue: string | null = null;
  /** Highest version such that it and everything before it has been received. */
  private contiguous = 0;
  private pending = new Map<number, ChannelEvent>();
  /** Events for epochs that are not (yet) the adopted one, by epoch. */
  private stash = new Map<string, Map<number, ChannelEvent>>();
  private listeners = new Set<(event: ChannelEvent) => void>();
  private waiters: (() => void)[] = [];
  /** Highest snapshot version seen while waiting: the version that must be reached. */
  private target = 0;
  private gapTimer: unknown = null;
  private replayTimer: unknown = null;
  private requestId: string | null = null;

  constructor(name: string, deps: EventChannelDeps) {
    this.name = name;
    this.deps = deps;
    this.timers = deps.timers ?? defaultTimers;
  }

  /** The scope of the snapshot last adopted (null before the first, or if it had none). */
  get scope(): string | null {
    return this.scopeValue;
  }

  /** Called with an event once it and everything before it has been received. */
  onEvent(cb: (event: ChannelEvent) => void): () => void {
    this.listeners.add(cb);
    return () => {
      this.listeners.delete(cb);
    };
  }

  /** Resolves when the channel is not `waiting` (immediately if it already is not). */
  settled(): Promise<void> {
    if (this.state.value !== 'waiting') return Promise.resolve();
    return new Promise((resolve) => {
      this.waiters.push(resolve);
    });
  }

  /** Record an event received live, from an HTTP response or from a replay. */
  ingest(event: ChannelEvent): void {
    if (this.epoch === null || event.epoch !== this.epoch) {
      this.stashEvent(event);
      return;
    }
    if (event.version <= this.contiguous) return;
    this.pending.set(event.version, event);
    this.advance();
  }

  /**
   * Record the log position a freshly loaded snapshot reflects. Call after a successful load.
   * `scope` is an opaque string (e.g. a revision id); a change of it is treated like a new epoch.
   */
  adoptSnapshot(position: SnapshotPosition, scope?: string | null): void {
    const nextScope = scope ?? null;
    if (this.epoch !== position.epoch || this.scopeValue !== nextScope) {
      this.reset(position, nextScope);
      return;
    }
    if (position.version <= this.contiguous) {
      // Nothing is missing. If a gap was already being resolved, its target is unchanged.
      if (this.state.value === 'unknown') this.setState('settled');
      return;
    }
    // One gap resolution at a time, aimed at the highest snapshot seen.
    this.target = Math.max(this.target, position.version);
    if (this.state.value !== 'waiting') this.setState('waiting');
    this.advance();
    if (this.state.value === 'waiting' && this.gapTimer === null && this.requestId === null) {
      this.gapTimer = this.timers.setTimeout(() => this.startReplay(), GAP_WAIT_MS);
    }
  }

  /** Handle the reply to a replay request this channel sent. */
  handleReplay(reply: EventsReplayReply): void {
    if (this.requestId === null || reply.request_id !== this.requestId) {
      log.debug(`Ignoring replay reply for ${this.name}: not the request in flight`);
      return;
    }
    this.requestId = null;
    this.clearReplayTimer();
    if (reply.reset || reply.epoch !== this.epoch) {
      this.rebase();
      return;
    }
    for (const event of reply.events ?? []) {
      this.ingest({
        epoch: reply.epoch,
        version: event.version,
        action: event.action,
        data: event.data,
        scope: event.scope,
      });
    }
    // A reply that still leaves a gap will not be followed by another: give up on it.
    if (this.state.value === 'waiting') this.rebase();
  }

  private reset(position: SnapshotPosition, scope: string | null): void {
    this.cancelResolution();
    this.epoch = position.epoch;
    this.scopeValue = scope;
    this.contiguous = position.version;
    this.target = position.version;
    this.pending = new Map();
    const stashed = this.stash.get(position.epoch);
    this.stash.delete(position.epoch);
    if (stashed) {
      for (const [version, event] of stashed) {
        if (version > position.version) this.pending.set(version, event);
      }
    }
    this.setState('settled');
    this.advance();
  }

  /** Move the cursor over every event that is now contiguous, notifying listeners. */
  private advance(): void {
    let moved = false;
    for (;;) {
      const next = this.pending.get(this.contiguous + 1);
      if (!next) break;
      this.pending.delete(next.version);
      this.contiguous = next.version;
      moved = true;
      for (const listener of [...this.listeners]) {
        try {
          listener(next);
        } catch (error) {
          log.error(`Event listener for ${this.name} failed`, error);
        }
      }
    }
    if (this.state.value === 'waiting' && this.contiguous >= this.target) {
      this.cancelResolution();
      this.setState('settled');
    } else if (moved && this.state.value === 'unknown') {
      this.setState('settled');
    }
  }

  private startReplay(): void {
    this.gapTimer = null;
    if (this.state.value !== 'waiting' || this.epoch === null) return;
    const requestId = `${this.name}:${++requestCounter}`;
    this.requestId = requestId;
    const sent = this.deps.send({
      OP: 'EVENTS_REPLAY',
      DATA: {
        channel: this.name,
        epoch: this.epoch,
        since: this.contiguous,
        request_id: requestId,
      },
    });
    if (!sent) {
      this.rebase();
      return;
    }
    this.replayTimer = this.timers.setTimeout(() => {
      this.replayTimer = null;
      log.warn(`Replay for ${this.name} timed out`);
      this.rebase();
    }, REPLAY_TIMEOUT_MS);
  }

  /**
   * Give up on the missing events: take the snapshot's version as the cursor so later events
   * are heard again, and flag the channel `unknown` until it next hears something.
   */
  private rebase(): void {
    this.cancelResolution();
    this.contiguous = Math.max(this.contiguous, this.target);
    for (const version of [...this.pending.keys()]) {
      if (version <= this.contiguous) this.pending.delete(version);
    }
    this.setState('unknown');
    // Events beyond the snapshot that were already waiting are real and now contiguous.
    this.advance();
  }

  private cancelResolution(): void {
    if (this.gapTimer !== null) this.timers.clearTimeout(this.gapTimer);
    this.gapTimer = null;
    this.clearReplayTimer();
    this.requestId = null;
  }

  private clearReplayTimer(): void {
    if (this.replayTimer !== null) this.timers.clearTimeout(this.replayTimer);
    this.replayTimer = null;
  }

  private setState(next: EventChannelState): void {
    this.state.value = next;
    if (next === 'waiting') return;
    const waiters = this.waiters;
    this.waiters = [];
    for (const resolve of waiters) resolve();
  }

  private stashEvent(event: ChannelEvent): void {
    let events = this.stash.get(event.epoch);
    if (!events) {
      if (this.stash.size >= MAX_STASHED_EPOCHS) {
        const oldest = this.stash.keys().next().value;
        if (oldest !== undefined) this.stash.delete(oldest);
      }
      events = new Map();
      this.stash.set(event.epoch, events);
    }
    events.set(event.version, event);
    if (events.size > MAX_STASHED_EVENTS) {
      const oldest = events.keys().next().value;
      if (oldest !== undefined) events.delete(oldest);
    }
  }
}

const channels = new Map<string, EventChannel>();
let sender: EventSender = () => false;

/** Wire the function used to send replay requests (the WS layer does this at startup). */
export function setEventChannelSender(send: EventSender): void {
  sender = send;
}

/** The channel called `name`, created on first use. */
export function getEventChannel(name: string): EventChannel {
  let channel = channels.get(name);
  if (!channel) {
    channel = new EventChannel(name, { send: (message) => sender(message) });
    channels.set(name, channel);
  }
  return channel;
}

/** Drop every channel (tests). */
export function resetEventChannels(): void {
  channels.clear();
}
