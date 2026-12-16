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
import { readonly, ref, type Ref } from 'vue';
import log from 'loglevel';
import type {
  ChannelEvent,
  EventSender,
  EventsReplayReply,
  SnapshotPosition,
} from '@/types/api/events';

export type { SnapshotPosition };

/** How long to wait for the live WS events a snapshot is ahead of before asking for a replay. */
export const GAP_WAIT_MS = 1500;
/** How long to wait for a replay reply before giving up and rebasing onto the snapshot. */
export const REPLAY_TIMEOUT_MS = 5000;
/** How often a gap may be re-asked for when a reply predates the newest snapshot. */
export const MAX_REPLAY_RETRIES = 3;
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

export interface EventChannelDeps {
  send: EventSender;
}

type Timer = ReturnType<typeof setTimeout>;

let requestCounter = 0;

export class EventChannel {
  readonly name: string;
  private readonly stateRef: Ref<EventChannelState> = ref('settled');
  readonly state: Readonly<Ref<EventChannelState>> = readonly(this.stateRef);

  private readonly deps: EventChannelDeps;
  private epoch: string | null = null;
  private scopeValue: string | null = null;
  /** Everything up to here was received, or skipped by adopting or rebasing onto a snapshot. */
  private contiguous = 0;
  private pending = new Map<number, ChannelEvent>();
  /** Events for epochs that are not (yet) the adopted one, by epoch. */
  private readonly stash = new Map<string, Map<number, ChannelEvent>>();
  private readonly listeners = new Set<(event: ChannelEvent) => void>();
  private readonly staleListeners = new Set<() => void>();
  private waiters: (() => void)[] = [];
  /** Highest snapshot version seen while waiting: the version that must be reached. */
  private target = 0;
  private gapTimer: Timer | null = null;
  private replayTimer: Timer | null = null;
  private requestId: string | null = null;
  private retries = 0;
  /** True while the socket is down: no replay can be sent, so none is attempted. */
  private offline: boolean;

  constructor(name: string, deps: EventChannelDeps, offline = false) {
    this.name = name;
    this.deps = deps;
    this.offline = offline;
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

  /**
   * Called when the last snapshot loaded may be out of date and nothing else will reload it:
   * a replay returned changes newer than it, or the socket reconnected.
   */
  onStale(cb: () => void): () => void {
    this.staleListeners.add(cb);
    return () => {
      this.staleListeners.delete(cb);
    };
  }

  /**
   * The socket went down. A request sent on it can never be answered, and none can be sent
   * until it is back, so stop every timer but stay `waiting`: an outage is not a reason to
   * give up on events the server still holds.
   */
  disconnected(): void {
    this.offline = true;
    this.cancelResolution();
  }

  /**
   * A socket is open (again). If still waiting, ask on it after the usual wait, which lets the
   * reload a reconnect triggers land first and raise the target, with a fresh retry budget.
   */
  connected(): void {
    this.offline = false;
    // Normally `disconnected()` already did this, but a socket replaced while still closing
    // never reports its close: drop anything left from it.
    this.cancelResolution();
    if (this.state.value === 'waiting') this.armGapTimer();
  }

  /** Tell the adopter to reload (see `onStale`). */
  markStale(): void {
    // A copy, so a listener that subscribes or unsubscribes does not change this round.
    for (const listener of [...this.staleListeners]) {
      try {
        listener();
      } catch (error) {
        log.error(`Stale listener for ${this.name} failed`, error);
      }
    }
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
  adoptSnapshot(position: SnapshotPosition, scope: string | null = null): void {
    if (this.epoch !== position.epoch || this.scopeValue !== scope) {
      this.reset(position, scope);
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
    if (this.state.value === 'waiting' && this.requestId === null) this.armGapTimer();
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
      this.rebase(reply.reset ? 'the server said reset' : 'the reply was for another epoch');
      return;
    }
    const snapshotVersion = this.target;
    const replayed = reply.events ?? [];
    for (const event of replayed) {
      this.ingest({
        epoch: reply.epoch,
        version: event.version,
        action: event.action,
        data: event.data,
        scope: event.scope,
      });
    }
    if (this.state.value === 'waiting') {
      // A newer snapshot can arrive after the server answered; what it needs may just be later
      // than the reply, so wait and ask again. Otherwise the reply left a real gap.
      if (reply.version < this.target && this.retries < MAX_REPLAY_RETRIES) {
        this.retries += 1;
        this.armGapTimer();
      } else {
        this.rebase('the reply left a gap');
      }
    }
    // Changes newer than the snapshot never arrived live, so nothing has reloaded for them.
    if (replayed.some((event) => event.version > snapshotVersion)) this.markStale();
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
      this.notify(next);
    }
    if (this.state.value === 'waiting' && this.contiguous >= this.target) {
      this.cancelResolution();
      this.setState('settled');
    } else if (moved && this.state.value === 'unknown') {
      this.setState('settled');
    }
  }

  private notify(event: ChannelEvent): void {
    // A copy, so subscribing during a dispatch does not change who hears this event.
    for (const listener of [...this.listeners]) {
      try {
        listener(event);
      } catch (error) {
        log.error(`Event listener for ${this.name} failed`, error);
      }
    }
  }

  private armGapTimer(): void {
    // Offline, `connected()` arms it once there is a socket to ask on.
    if (this.offline || this.gapTimer !== null) return;
    this.gapTimer = setTimeout(() => this.startReplay(), GAP_WAIT_MS);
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
      this.rebase('the socket is not open');
      return;
    }
    this.replayTimer = setTimeout(() => {
      this.replayTimer = null;
      this.rebase('the replay timed out');
    }, REPLAY_TIMEOUT_MS);
  }

  /**
   * Give up on the missing events: take the snapshot's version as the cursor so later events
   * are heard again, and flag the channel `unknown` until it next hears something.
   */
  private rebase(reason: string): void {
    log.warn(
      `Giving up on missed events for ${this.name}: ${reason} ` +
        `(received up to ${this.contiguous}, snapshot at ${this.target})`
    );
    this.cancelResolution();
    this.contiguous = Math.max(this.contiguous, this.target);
    // Events that did arrive are still delivered, in order, even with others missing between.
    const held = [...this.pending.values()]
      .filter((event) => event.version <= this.contiguous)
      .sort((a, b) => a.version - b.version);
    for (const event of held) {
      this.pending.delete(event.version);
      this.notify(event);
    }
    this.setState('unknown');
    // Events beyond the snapshot that were already waiting are real and now contiguous.
    this.advance();
  }

  private cancelResolution(): void {
    if (this.gapTimer !== null) clearTimeout(this.gapTimer);
    this.gapTimer = null;
    this.clearReplayTimer();
    this.requestId = null;
    this.retries = 0;
  }

  private clearReplayTimer(): void {
    if (this.replayTimer !== null) clearTimeout(this.replayTimer);
    this.replayTimer = null;
  }

  private setState(next: EventChannelState): void {
    this.stateRef.value = next;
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
    channel = new EventChannel(name, { send: (message) => sender(message) }, socketDown);
    channels.set(name, channel);
  }
  return channel;
}

/**
 * Whether the socket is down, for channels created meanwhile. It starts down: until the first
 * socket opens no replay can be sent, so a gap found before then waits for it rather than giving
 * up. A channel whose socket never opens therefore stays `waiting`.
 */
const STARTS_DOWN = true;
let socketDown = STARTS_DOWN;

/** The socket closed: hold every channel's gap resolution until it is back. */
export function markEventChannelsDisconnected(): void {
  socketDown = true;
  for (const channel of channels.values()) channel.disconnected();
}

/** A socket opened: resume gap resolution on it. */
export function markEventChannelsConnected(): void {
  socketDown = false;
  for (const channel of channels.values()) channel.connected();
}

/** After a reconnect, events may have been missed with nothing to say so: reload adopters. */
export function markEventChannelsStale(): void {
  for (const channel of channels.values()) channel.markStale();
}

/** Drop every channel (tests). */
export function resetEventChannels(): void {
  channels.clear();
  socketDown = STARTS_DOWN;
}
