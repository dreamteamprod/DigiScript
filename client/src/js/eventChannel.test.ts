import { describe, it, expect, beforeEach, afterEach, vi, type Mock } from 'vitest';
import {
  EventChannel,
  GAP_WAIT_MS,
  MAX_REPLAY_RETRIES,
  REPLAY_TIMEOUT_MS,
  getEventChannel,
  markEventChannelsConnected,
  markEventChannelsDisconnected,
  resetEventChannels,
  setEventChannelSender,
} from './eventChannel';
import type { ChannelEvent, EventSender, EventsReplayReply } from '@/types/api/events';

// A made-up channel name throughout: nothing in the framework is specific to any resource.
const CH = 'widgets';
const EPOCH = 'epoch-a';

function ev(version: number, over: Partial<ChannelEvent> = {}): ChannelEvent {
  return { epoch: EPOCH, version, action: 'LOAD_WIDGETS', data: { v: version }, ...over };
}

describe('EventChannel', () => {
  let send: Mock<EventSender>;
  let channel: EventChannel;
  let seen: number[];

  beforeEach(() => {
    vi.useFakeTimers();
    send = vi.fn<EventSender>(() => true);
    channel = new EventChannel(CH, { send });
    seen = [];
    channel.onEvent((e) => seen.push(e.version));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  function lastRequestId(): string {
    const msg = send.mock.calls.at(-1)![0] as { DATA: { request_id: string } };
    return msg.DATA.request_id;
  }

  function reply(over: Partial<EventsReplayReply> = {}): EventsReplayReply {
    return {
      channel: CH,
      epoch: EPOCH,
      version: 0,
      request_id: lastRequestId(),
      reset: false,
      events: [],
      ...over,
    };
  }

  it('starts settled and stays settled for an adopted snapshot with nothing missing', () => {
    expect(channel.state.value).toBe('settled');
    channel.adoptSnapshot({ epoch: EPOCH, version: 3 });
    expect(channel.state.value).toBe('settled');
  });

  it('delivers in-order events and advances the cursor', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 3 });
    channel.ingest(ev(4));
    channel.ingest(ev(5));
    expect(seen).toEqual([4, 5]);
  });

  it('holds an out-of-order event until the one before it arrives', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.ingest(ev(2));
    expect(seen).toEqual([]);
    channel.ingest(ev(1));
    expect(seen).toEqual([1, 2]);
  });

  it('ignores duplicates and events the snapshot already reflects', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 3 });
    channel.ingest(ev(2));
    channel.ingest(ev(3));
    channel.ingest(ev(4));
    channel.ingest(ev(4));
    expect(seen).toEqual([4]);
  });

  it('keeps an event that arrives before the snapshot and uses it once the snapshot is adopted', () => {
    channel.ingest(ev(5));
    channel.ingest(ev(6));
    expect(seen).toEqual([]);
    channel.adoptSnapshot({ epoch: EPOCH, version: 5 });
    expect(seen).toEqual([6]);
    expect(channel.state.value).toBe('settled');
  });

  it('does not advance on events for a different epoch than the adopted one', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.ingest(ev(1, { epoch: 'other' }));
    expect(seen).toEqual([]);
  });

  it('waits when the snapshot is ahead of the cursor, then settles when the live events arrive', async () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    expect(channel.state.value).toBe('waiting');
    const settled = vi.fn();
    channel.settled().then(settled);

    channel.ingest(ev(1));
    expect(channel.state.value).toBe('waiting');
    channel.ingest(ev(2));
    expect(channel.state.value).toBe('settled');
    await Promise.resolve();
    expect(settled).toHaveBeenCalled();

    vi.advanceTimersByTime(GAP_WAIT_MS + REPLAY_TIMEOUT_MS);
    expect(send).not.toHaveBeenCalled();
  });

  it('settled() resolves at once when not waiting', async () => {
    await expect(channel.settled()).resolves.toBeUndefined();
  });

  it('asks for a replay after the gap wait and ingests what comes back', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 1 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 3 });
    vi.advanceTimersByTime(GAP_WAIT_MS - 1);
    expect(send).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(send).toHaveBeenCalledTimes(1);
    expect(send.mock.calls[0][0]).toMatchObject({
      OP: 'EVENTS_REPLAY',
      DATA: { channel: CH, epoch: EPOCH, since: 1 },
    });

    channel.handleReplay(reply({ version: 3, events: [ev(2), ev(3)] }));
    expect(seen).toEqual([2, 3]);
    expect(channel.state.value).toBe('settled');

    // The replay timeout is cancelled once the reply lands.
    vi.advanceTimersByTime(REPLAY_TIMEOUT_MS * 2);
    expect(channel.state.value).toBe('settled');
  });

  it('rebases onto the snapshot, as unknown, when the server says reset', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 4 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ reset: true }));
    expect(channel.state.value).toBe('unknown');

    // The cursor is at the snapshot, so later events are heard rather than parked.
    channel.ingest(ev(5));
    expect(seen).toEqual([5]);
    expect(channel.state.value).toBe('settled');
  });

  it('rebases when the reply leaves a gap', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 4 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ version: 4, events: [ev(1), ev(2)] }));
    expect(channel.state.value).toBe('unknown');
    channel.ingest(ev(5));
    expect(seen).toEqual([1, 2, 5]);
  });

  it('never stays waiting when the reply never arrives', async () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    const settled = vi.fn();
    channel.settled().then(settled);
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(channel.state.value).toBe('waiting');
    vi.advanceTimersByTime(REPLAY_TIMEOUT_MS);
    expect(channel.state.value).toBe('unknown');
    await Promise.resolve();
    expect(settled).toHaveBeenCalled();

    channel.ingest(ev(3));
    expect(seen).toEqual([3]);
  });

  it('goes unknown straight away when the socket is not open at send time', () => {
    send.mockReturnValue(false);
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(send).toHaveBeenCalledTimes(1);
    expect(channel.state.value).toBe('unknown');
    channel.ingest(ev(3));
    expect(seen).toEqual([3]);
  });

  it('ignores a late reply for an abandoned request', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    const abandoned = lastRequestId();
    vi.advanceTimersByTime(REPLAY_TIMEOUT_MS);
    expect(channel.state.value).toBe('unknown');

    // A new gap starts a new request; the old reply must not satisfy it.
    channel.adoptSnapshot({ epoch: EPOCH, version: 5 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(lastRequestId()).not.toBe(abandoned);
    channel.handleReplay(reply({ request_id: abandoned, events: [ev(3), ev(4), ev(5)] }));
    expect(seen).toEqual([]);
    expect(channel.state.value).toBe('waiting');

    channel.handleReplay(reply({ events: [ev(3), ev(4), ev(5)] }));
    expect(seen).toEqual([3, 4, 5]);
    expect(channel.state.value).toBe('settled');
  });

  it('keeps one gap resolution in flight and extends its target for a newer snapshot', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS / 2);
    channel.adoptSnapshot({ epoch: EPOCH, version: 4 });
    vi.advanceTimersByTime(GAP_WAIT_MS / 2);
    expect(send).toHaveBeenCalledTimes(1);

    // A newer snapshot during the replay does not start a second request.
    channel.adoptSnapshot({ epoch: EPOCH, version: 5 });
    expect(send).toHaveBeenCalledTimes(1);

    // The server answered before version 5 existed: wait for it, and ask again if need be.
    channel.handleReplay(reply({ version: 4, events: [ev(1), ev(2), ev(3), ev(4)] }));
    expect(channel.state.value).toBe('waiting');
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(send).toHaveBeenCalledTimes(2);
    channel.ingest(ev(5));
    expect(channel.state.value).toBe('settled');
    expect(seen).toEqual([1, 2, 3, 4, 5]);
  });

  it('asks again on a new socket for a replay stranded by a reconnect', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(send).toHaveBeenCalledTimes(1);
    const stranded = lastRequestId();

    channel.disconnected();
    channel.connected();
    // No new snapshot needed: the channel re-arms on its own.
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(send).toHaveBeenCalledTimes(2);
    expect(lastRequestId()).not.toBe(stranded);

    channel.handleReplay(reply({ version: 2, events: [ev(1), ev(2)] }));
    expect(channel.state.value).toBe('settled');
    expect(seen).toEqual([1, 2]);
    // The stranded request's timeout was cleared, so it cannot rebase later.
    vi.advanceTimersByTime(REPLAY_TIMEOUT_MS * 2);
    expect(channel.state.value).toBe('settled');
  });

  it('holds a gap through an outage longer than the replay timeout', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.disconnected();

    vi.advanceTimersByTime((GAP_WAIT_MS + REPLAY_TIMEOUT_MS) * 4);
    expect(channel.state.value).toBe('waiting');
    expect(send).toHaveBeenCalledTimes(1);

    channel.connected();
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(send).toHaveBeenCalledTimes(2);
    channel.handleReplay(reply({ version: 2, events: [ev(1), ev(2)] }));
    expect(seen).toEqual([1, 2]);
  });

  it('does not ask while offline, even for a gap found then', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.disconnected();
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS * 4);
    expect(send).not.toHaveBeenCalled();
    expect(channel.state.value).toBe('waiting');
    channel.connected();
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('drops a request left by a socket that never reported its close', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(send).toHaveBeenCalledTimes(1);

    // No disconnected(): the new socket opens while the old one is still closing.
    channel.connected();
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(send).toHaveBeenCalledTimes(2);
    channel.handleReplay(reply({ version: 2, events: [ev(1), ev(2)] }));
    // The old request's timeout was cleared with it.
    vi.advanceTimersByTime(REPLAY_TIMEOUT_MS * 2);
    expect(channel.state.value).toBe('settled');
  });

  it('does nothing on a reconnect with nothing missing', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.disconnected();
    channel.connected();
    vi.advanceTimersByTime(GAP_WAIT_MS + REPLAY_TIMEOUT_MS);
    expect(send).not.toHaveBeenCalled();
    expect(channel.state.value).toBe('settled');
  });

  it('gives a gap a fresh retry budget on a new socket', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    for (let i = 0; i < MAX_REPLAY_RETRIES; i++) {
      vi.advanceTimersByTime(GAP_WAIT_MS);
      channel.handleReplay(reply({ version: 1 }));
    }
    channel.disconnected();
    channel.connected();
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ version: 1 }));
    expect(channel.state.value).toBe('waiting');
  });

  it('marks every channel disconnected and connected, including ones made while down', () => {
    resetEventChannels();
    setEventChannelSender(send);
    try {
      const existing = getEventChannel('one');
      existing.adoptSnapshot({ epoch: EPOCH, version: 0 });
      markEventChannelsDisconnected();
      existing.adoptSnapshot({ epoch: EPOCH, version: 1 });
      const later = getEventChannel('two');
      later.adoptSnapshot({ epoch: EPOCH, version: 0 });
      later.adoptSnapshot({ epoch: EPOCH, version: 1 });
      vi.advanceTimersByTime(GAP_WAIT_MS * 2);
      expect(send).not.toHaveBeenCalled();

      markEventChannelsConnected();
      vi.advanceTimersByTime(GAP_WAIT_MS);
      expect(send).toHaveBeenCalledTimes(2);
    } finally {
      setEventChannelSender(() => false);
      resetEventChannels();
    }
  });

  it('starts each new gap with a fresh retry budget', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    for (let i = 0; i < MAX_REPLAY_RETRIES; i++) {
      vi.advanceTimersByTime(GAP_WAIT_MS);
      channel.handleReplay(reply({ version: 1 }));
    }
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ version: 2, events: [ev(1), ev(2)] }));
    expect(channel.state.value).toBe('settled');

    channel.adoptSnapshot({ epoch: EPOCH, version: 4 });
    for (let i = 0; i < MAX_REPLAY_RETRIES; i++) {
      vi.advanceTimersByTime(GAP_WAIT_MS);
      channel.handleReplay(reply({ version: 2 }));
    }
    // Still asking: the earlier gap's retries were not carried over.
    expect(channel.state.value).toBe('waiting');
  });

  it('arms only one gap timer however many newer snapshots arrive', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS / 2);
    channel.adoptSnapshot({ epoch: EPOCH, version: 3 });
    vi.advanceTimersByTime(GAP_WAIT_MS * 2);
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('gives up after a bounded number of replies that predate the snapshot', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    for (let i = 0; i <= MAX_REPLAY_RETRIES; i++) {
      vi.advanceTimersByTime(GAP_WAIT_MS);
      channel.handleReplay(reply({ version: 1 }));
    }
    expect(send).toHaveBeenCalledTimes(MAX_REPLAY_RETRIES + 1);
    expect(channel.state.value).toBe('unknown');
  });

  it('delivers events it did receive when it gives up on the ones between', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.ingest(ev(3));
    channel.ingest(ev(2));
    channel.adoptSnapshot({ epoch: EPOCH, version: 3 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ reset: true }));
    expect(seen).toEqual([2, 3]);
    expect(channel.state.value).toBe('unknown');
  });

  it('moves on to events beyond the snapshot that were waiting when it gave up', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.ingest(ev(4));
    channel.adoptSnapshot({ epoch: EPOCH, version: 3 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ reset: true }));
    expect(seen).toEqual([4]);
    expect(channel.state.value).toBe('settled');
  });

  it('settles again from unknown on a snapshot with nothing missing', () => {
    send.mockReturnValue(false);
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    expect(channel.state.value).toBe('unknown');
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    expect(channel.state.value).toBe('settled');
  });

  it('cancels a replay in flight when the scope changes', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 }, 'one');
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 }, 'one');
    vi.advanceTimersByTime(GAP_WAIT_MS);
    const abandoned = lastRequestId();
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 }, 'two');
    channel.handleReplay(reply({ request_id: abandoned, reset: true }));
    vi.advanceTimersByTime(REPLAY_TIMEOUT_MS);
    expect(channel.state.value).toBe('settled');
  });

  it('passes the scope of replayed events to listeners', () => {
    const scopes: unknown[] = [];
    channel.onEvent((e) => scopes.push(e.scope));
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 1 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ version: 1, events: [ev(1, { scope: 'one' })] }));
    expect(scopes).toEqual(['one']);
  });

  it('reports the snapshot stale only when a replay goes beyond it', () => {
    const stale = vi.fn();
    channel.onStale(stale);
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 1 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ version: 1, events: [ev(1)] }));
    expect(stale).not.toHaveBeenCalled();

    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.handleReplay(reply({ version: 3, events: [ev(2), ev(3)] }));
    expect(stale).toHaveBeenCalledTimes(1);
  });

  it('caps the events and epochs held for snapshots not yet adopted', () => {
    for (let v = 1; v <= 501; v++) channel.ingest(ev(v));
    // Version 1 was evicted, so adopting just below it leaves nothing contiguous.
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    expect(seen).toEqual([]);

    for (const epoch of ['b', 'c', 'd', 'e']) channel.ingest(ev(1, { epoch }));
    channel.adoptSnapshot({ epoch: 'b', version: 0 });
    expect(seen).toEqual([]);
    channel.adoptSnapshot({ epoch: 'e', version: 0 });
    expect(seen).toEqual([1]);
  });

  it('settles on the extended target when the reply covers it', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    vi.advanceTimersByTime(GAP_WAIT_MS);
    channel.adoptSnapshot({ epoch: EPOCH, version: 4 });
    channel.handleReplay(reply({ events: [ev(1), ev(2), ev(3), ev(4)] }));
    expect(channel.state.value).toBe('settled');
    expect(seen).toEqual([1, 2, 3, 4]);
  });

  it('resets on an epoch change, cancelling a gap in progress', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.adoptSnapshot({ epoch: EPOCH, version: 3 });
    expect(channel.state.value).toBe('waiting');
    channel.adoptSnapshot({ epoch: 'epoch-b', version: 1 });
    expect(channel.state.value).toBe('settled');
    vi.advanceTimersByTime(GAP_WAIT_MS + REPLAY_TIMEOUT_MS);
    expect(send).not.toHaveBeenCalled();

    channel.ingest(ev(2, { epoch: 'epoch-b' }));
    expect(seen).toEqual([2]);
  });

  it('resets on a scope change even in the same epoch', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 10 }, 'one');
    channel.adoptSnapshot({ epoch: EPOCH, version: 12 }, 'two');
    expect(channel.state.value).toBe('settled');
    expect(channel.scope).toBe('two');
    channel.ingest(ev(13));
    expect(seen).toEqual([13]);
  });

  it('does not wait for a snapshot older than the cursor', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 5 });
    channel.ingest(ev(6));
    channel.adoptSnapshot({ epoch: EPOCH, version: 4 });
    expect(channel.state.value).toBe('settled');
  });

  it('uses events held ahead of the snapshot to close the gap without a replay', () => {
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.ingest(ev(2));
    channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
    expect(channel.state.value).toBe('waiting');
    channel.ingest(ev(1));
    expect(channel.state.value).toBe('settled');
    expect(send).not.toHaveBeenCalled();
  });

  it('survives a listener that throws', () => {
    channel.onEvent(() => {
      throw new Error('boom');
    });
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.ingest(ev(1));
    expect(seen).toEqual([1]);
  });

  it('stops notifying an unsubscribed listener', () => {
    const cb = vi.fn();
    const off = channel.onEvent(cb);
    off();
    channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
    channel.ingest(ev(1));
    expect(cb).not.toHaveBeenCalled();
  });
});

describe('getEventChannel', () => {
  beforeEach(() => {
    resetEventChannels();
  });

  it('returns the same channel for the same name and a different one otherwise', () => {
    expect(getEventChannel('a')).toBe(getEventChannel('a'));
    expect(getEventChannel('a')).not.toBe(getEventChannel('b'));
  });

  it('holds a gap found before the first socket opens, rather than giving up', () => {
    vi.useFakeTimers();
    try {
      const send = vi.fn(() => false);
      setEventChannelSender(send);
      const channel = getEventChannel('early');
      channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
      channel.adoptSnapshot({ epoch: EPOCH, version: 2 });
      vi.advanceTimersByTime(GAP_WAIT_MS * 4);
      expect(send).not.toHaveBeenCalled();
      expect(channel.state.value).toBe('waiting');

      send.mockReturnValue(true);
      markEventChannelsConnected();
      vi.advanceTimersByTime(GAP_WAIT_MS);
      expect(send).toHaveBeenCalledTimes(1);
    } finally {
      setEventChannelSender(() => false);
      vi.useRealTimers();
    }
  });

  it('sends through the wired sender', () => {
    vi.useFakeTimers();
    try {
      const send = vi.fn<EventSender>(() => true);
      setEventChannelSender(send);
      markEventChannelsConnected();
      const channel = getEventChannel('gadgets');
      channel.adoptSnapshot({ epoch: EPOCH, version: 0 });
      channel.adoptSnapshot({ epoch: EPOCH, version: 1 });
      vi.advanceTimersByTime(GAP_WAIT_MS);
      expect(send).toHaveBeenCalledWith(
        expect.objectContaining({
          OP: 'EVENTS_REPLAY',
          DATA: expect.objectContaining({ channel: 'gadgets' }),
        })
      );
    } finally {
      setEventChannelSender(() => false);
      vi.useRealTimers();
    }
  });
});
