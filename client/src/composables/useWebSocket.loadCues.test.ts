import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { watch } from 'vue';
import { toast } from '@/js/toast';
import { resetReconnectStateForTests, useWebSocket } from './useWebSocket';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useUserStore } from '@/stores/user';
import { useWebSocketStore } from '@/stores/websocket';
import router from '@/router';
import { forceReload } from '@/js/forcedLeave';
import { getEventChannel, markEventChannelsStale, resetEventChannels } from '@/js/eventChannel';

// A forked cue or group is only reported to other clients through the DATA of a `LOAD_CUES`
// message. The store tests call `loadCues(payload)` directly, so if the dispatcher stopped
// passing DATA through, every one of them would stay green while every other client fell back
// to treating a fork as a deletion. This drives a real server-shaped message through the real
// ACTION → camelCase dispatch.

vi.mock('@/router', () => ({ default: { currentRoute: { value: { path: '/' } }, push: vi.fn() } }));
vi.mock('@/js/forcedLeave', () => ({
  forceLeave: vi.fn(async (navigate: () => unknown) => navigate()),
  forceReload: vi.fn(),
}));
vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

class FakeWebSocket {
  static OPEN = 1;
  static CONNECTING = 0;
  static instances: FakeWebSocket[] = [];
  readyState = FakeWebSocket.OPEN;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor() {
    FakeWebSocket.instances.push(this);
  }

  sent: string[] = [];
  send(data: string): void {
    this.sent.push(data);
  }
}

async function deliver(
  socket: FakeWebSocket,
  action: string,
  data: object,
  extra: object = {}
): Promise<void> {
  socket.onmessage?.({
    data: JSON.stringify({ OP: 'NOOP', ACTION: action, DATA: data, ...extra }),
  });
  // handleMessage is async; let its dispatch settle.
  await new Promise((resolve) => setTimeout(resolve, 0));
}

describe('LOAD_CUES dispatched through the real useWebSocket dispatcher', () => {
  let socket: FakeWebSocket;

  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ cues: {}, cue_groups: [], line_positions: {} }),
      }))
    );
    setActivePinia(createPinia());
    resetEventChannels();
    resetReconnectStateForTests();
    useWebSocketStore().isConnected = true;
    useWebSocketStore().authenticated = true;
    // useWebSocket keeps one module-level socket for the life of the module, so the
    // first connect() creates it and later ones are no-ops — reuse that one instance.
    useWebSocket().connect();
    // The newest one is the live socket, even if an earlier test reconnected.
    socket = FakeWebSocket.instances.at(-1)!;
    // Instantiate the store so it's registered for convention-based dispatch, exactly
    // as it would be once a component uses it.
    useScriptStore();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('records the replacements the message carries, and reloads the cues', async () => {
    const store = useScriptStore();

    await deliver(socket, 'LOAD_CUES', {
      replaced_cues: { '5': 6 },
      replaced_groups: { '9': 12 },
    });

    expect(store.replacementCueId(5)).toBe(6);
    expect(store.replacementGroupId(9)).toBe(12);
    expect(store.cuesLoaded).toBe(true);
  });

  it('reloads the cues for a message with no replacements', async () => {
    const store = useScriptStore();

    await deliver(socket, 'LOAD_CUES', {});

    expect(store.replacedCueIds).toEqual({});
    expect(store.cuesLoaded).toBe(true);
  });

  it('ingests the EVENT envelope of a message into its channel', async () => {
    const store = useScriptStore();
    // A snapshot at version 1 (the stubbed fetch has no position, so adopt it directly).
    getEventChannel('cues').adoptSnapshot({ epoch: 'e1', version: 1 }, '1');
    store.subscribeToCueEvents();

    await deliver(
      socket,
      'LOAD_CUES',
      { replaced_cues: { '5': 6 } },
      { EVENT: { channel: 'cues', epoch: 'e1', version: 2, scope: '1' } }
    );

    expect(store.replacementCueId(5)).toBe(6);
    // Ingested once: the version-2 event is not replayed to listeners a second time.
    const seen: number[] = [];
    getEventChannel('cues').onEvent((e) => seen.push(e.version));
    getEventChannel('cues').ingest({
      epoch: 'e1',
      version: 2,
      action: 'LOAD_CUES',
      data: {},
      scope: '1',
    });
    expect(seen).toEqual([]);
  });

  it('routes an EVENTS_REPLAY reply to its channel and does not dispatch an action', async () => {
    const channel = getEventChannel('widgets');
    const handleReplay = vi.spyOn(channel, 'handleReplay');
    const reply = {
      channel: 'widgets',
      epoch: 'e1',
      version: 3,
      request_id: 'r1',
      reset: false,
      events: [{ version: 3, action: 'LOAD_CUES', data: {}, scope: null }],
    };
    const loadCues = vi.spyOn(useScriptStore(), 'loadCues');

    socket.onmessage?.({
      data: JSON.stringify({ OP: 'EVENTS_REPLAY', ACTION: 'NOOP', DATA: reply }),
    });
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(handleReplay).toHaveBeenCalledWith(reply);
    expect(loadCues).not.toHaveBeenCalled();
  });

  it('ingests the EVENT before the action reloads, so the reload never looks short of it', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ cues: {}, channel: 'cues', epoch: 'e1', version: 2, revision_id: 1 }),
      }))
    );
    const store = useScriptStore();
    getEventChannel('cues').adoptSnapshot({ epoch: 'e1', version: 1 }, '1');
    const states: string[] = [];
    const stop = watch(
      () => store.cueSyncState,
      (state) => states.push(state),
      { flush: 'sync' }
    );

    await deliver(
      socket,
      'LOAD_CUES',
      {},
      { EVENT: { channel: 'cues', epoch: 'e1', version: 2, scope: '1' } }
    );
    stop();

    expect(store.cuesLoaded).toBe(true);
    expect(states).toEqual([]);
  });

  it('reloads loaded cues when channels are marked stale after a reconnect', async () => {
    const store = useScriptStore();
    await store.loadCues();
    getEventChannel('cues');
    markEventChannelsStale();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('holds channels while the socket is closed and resumes them when it opens', async () => {
    const channel = getEventChannel('widgets');
    const disconnected = vi.spyOn(channel, 'disconnected');
    const connected = vi.spyOn(channel, 'connected');
    vi.useFakeTimers();
    try {
      socket.readyState = 3;
      socket.onclose?.();
      expect(disconnected).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(60_000);
      FakeWebSocket.instances.at(-1)!.onopen?.();
      await vi.advanceTimersByTimeAsync(0);
      expect(connected).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('resumes channels, and reloads them, on open even if the reconnect toast throws', async () => {
    vi.useFakeTimers();
    try {
      socket.onopen?.();
      await vi.advanceTimersByTimeAsync(0);
      socket.onerror?.();
      socket.readyState = 3;
      socket.onclose?.();
      await vi.advanceTimersByTimeAsync(60_000);
      const next = FakeWebSocket.instances.at(-1)!;
      const channel = getEventChannel('widgets');
      const connected = vi.spyOn(channel, 'connected');
      const stale = vi.fn();
      channel.onStale(stale);
      vi.mocked(toast.success).mockImplementationOnce(() => {
        throw new Error('toast failed');
      });
      await next.onopen?.();
      expect(toast.success).toHaveBeenCalled();
      expect(connected).toHaveBeenCalledTimes(1);
      expect(stale).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('ignores a late close from a socket that was already replaced', async () => {
    vi.useFakeTimers();
    try {
      const old = socket;
      old.readyState = 3;
      old.onclose?.();
      await vi.advanceTimersByTimeAsync(60_000);
      const next = FakeWebSocket.instances.at(-1)!;
      expect(next).not.toBe(old);
      next.onopen?.();
      const channel = getEventChannel('widgets');
      const disconnected = vi.spyOn(channel, 'disconnected');

      old.onclose?.();
      expect(disconnected).not.toHaveBeenCalled();
      next.readyState = 3;
      next.onclose?.();
      expect(disconnected).toHaveBeenCalledTimes(1);
      // Let the reconnect this schedules happen, so later tests start on an open socket.
      await vi.advanceTimersByTimeAsync(60_000);
    } finally {
      vi.useRealTimers();
    }
  });

  it('marks channels stale on a reconnect, but not on the first open', async () => {
    const stale = vi.fn();
    getEventChannel('widgets').onStale(stale);
    vi.useFakeTimers();
    try {
      socket.onopen?.();
      await vi.advanceTimersByTimeAsync(0);
      expect(stale).not.toHaveBeenCalled();
      socket.readyState = 3;
      socket.onclose?.();
      await vi.advanceTimersByTimeAsync(60_000);
      const reopened = FakeWebSocket.instances.at(-1)!;
      expect(reopened).not.toBe(socket);
      reopened.onopen?.();
      await vi.advanceTimersByTimeAsync(0);
      expect(stale).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('sends replay requests over the socket, and reports false when it is not open', async () => {
    vi.useFakeTimers();
    try {
      socket.onopen?.();
      const channel = getEventChannel('widgets');
      channel.adoptSnapshot({ epoch: 'e1', version: 0 });
      channel.adoptSnapshot({ epoch: 'e1', version: 2 });
      await vi.advanceTimersByTimeAsync(1500);
      expect(socket.sent.map((m) => JSON.parse(m))).toContainEqual({
        OP: 'EVENTS_REPLAY',
        DATA: expect.objectContaining({ channel: 'widgets', epoch: 'e1', since: 0 }),
      });

      // A socket that fails to send without having closed: the channel gives up rather than wait.
      socket.readyState = 3;
      const other = getEventChannel('gadgets');
      other.adoptSnapshot({ epoch: 'e1', version: 0 });
      other.adoptSnapshot({ epoch: 'e1', version: 2 });
      await vi.advanceTimersByTimeAsync(1500);
      expect(other.state.value).toBe('unknown');
    } finally {
      socket.readyState = FakeWebSocket.OPEN;
      vi.useRealTimers();
    }
  });
});

describe('reloading what a disconnected client missed', () => {
  const session = { id: 3, client_internal_id: null };
  let fetched: string[];
  /** What the server says is running, and how it answers for the next session requests. */
  let running: typeof session | null;
  let failures: (number | 'unreachable')[];

  const open = () => FakeWebSocket.instances.at(-1)!;

  /** Close the live socket, let the reconnect timer run, and open the new one. */
  async function reconnect({ errored = false, downtime = 60_000 } = {}): Promise<void> {
    const old = open();
    if (errored) old.onerror?.();
    old.readyState = 3;
    old.onclose?.();
    await vi.advanceTimersByTimeAsync(downtime);
    expect(open()).not.toBe(old);
    open().onopen?.();
    await vi.advanceTimersByTimeAsync(0);
  }

  /** As the live view does once it has loaded this session. */
  function onLiveView(sessionId: number): void {
    router.currentRoute.value.path = '/live';
    useShowStore().$patch({ currentSession: { id: sessionId }, liveViewSessionId: sessionId });
  }

  const sessionRequests = () => fetched.filter((path) => path.endsWith('/sessions')).length;

  /** The server accepting the socket, which clears the count of errors. */
  const authenticate = () =>
    open().onmessage?.({ data: JSON.stringify({ OP: 'WS_AUTH_SUCCESS', DATA: {} }) });

  beforeEach(async () => {
    vi.useFakeTimers();
    vi.stubGlobal('WebSocket', FakeWebSocket);
    fetched = [];
    running = session;
    failures = [];
    router.currentRoute.value.path = '/';
    vi.mocked(router.push).mockClear();
    vi.mocked(forceReload).mockClear();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        fetched.push(new URL(url).pathname);
        if (url.endsWith('/user/settings')) {
          return { ok: true, json: async () => ({ cue_position_right: true }) };
        }
        const failure = failures.shift();
        if (failure === 'unreachable') throw new TypeError('offline');
        if (failure) return { ok: false, status: failure, json: async () => ({}) };
        return {
          ok: true,
          json: async () => ({ sessions: [], current_session: running, current_interval: null }),
        };
      })
    );
    setActivePinia(createPinia());
    resetEventChannels();
    resetReconnectStateForTests();
    useUserStore().authToken = 'token';
    useWebSocket().connect();
    open().onopen?.();
    // Earlier tests leave errors behind, which would make a later close look like one
    authenticate();
    await vi.advanceTimersByTimeAsync(0);
    useShowStore();
  });

  afterEach(async () => {
    authenticate();
    await vi.advanceTimersByTimeAsync(0);
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('fetches nothing when the first socket opens', () => {
    expect(fetched).toEqual([]);
  });

  it.each([
    ['a clean close', false],
    ['an error', true],
  ])('loads a session which started before a reconnect after %s', async (_, errored) => {
    await reconnect({ errored });

    expect(useShowStore().currentSession).toEqual(session);
  });

  it('refetches the user settings on a reconnect', async () => {
    await reconnect();

    expect(useUserStore().userSettings).toEqual({ cue_position_right: true });
  });

  it('asks for no user settings when signed out, but still loads the session', async () => {
    useUserStore().authToken = null;

    await reconnect();

    expect(fetched).toEqual(['/api/v1/show/sessions']);
  });

  it('reloads both even if the reconnect toast throws', async () => {
    vi.mocked(toast.success).mockImplementationOnce(() => {
      throw new Error('toast failed');
    });

    await reconnect({ errored: true });

    expect(useShowStore().currentSession).toEqual(session);
    expect(useUserStore().userSettings).toEqual({ cue_position_right: true });
  });

  it.each([
    ['is refused', 502],
    ['cannot reach the server', 'unreachable' as const],
  ])('tries again if the session request %s', async (_, failure) => {
    failures = [failure, failure];

    await reconnect();
    expect(useShowStore().currentSession).toBeNull();
    await vi.advanceTimersByTimeAsync(20_000);

    expect(useShowStore().currentSession).toEqual(session);
  });

  it('does not retry when no show is loaded', async () => {
    failures = [400];

    await reconnect();
    await vi.advanceTimersByTimeAsync(120_000);

    expect(sessionRequests()).toBe(1);
  });

  it.each([
    ['stopped', null],
    ['replaced', { id: 4, client_internal_id: null }],
  ])('moves a live view on when its session was %s while away', async (_, now) => {
    onLiveView(session.id);
    running = now;

    await reconnect();

    expect(useShowStore().currentSession).toEqual(now);
    expect(router.push).toHaveBeenCalledTimes(now ? 0 : 1);
    expect(forceReload).toHaveBeenCalledTimes(now ? 1 : 0);
  });

  it('leaves a live view whose session is still running alone', async () => {
    onLiveView(session.id);

    await reconnect();

    expect(router.push).not.toHaveBeenCalled();
    expect(forceReload).not.toHaveBeenCalled();
  });

  it('moves a live view on once a retried request succeeds', async () => {
    onLiveView(session.id);
    running = null;
    failures = [502];

    await reconnect();
    expect(router.push).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(20_000);

    expect(router.push).toHaveBeenCalledWith('/');
  });

  it('leaves a live view which has since loaded the new session alone', async () => {
    onLiveView(session.id);
    running = { id: 4, client_internal_id: null };
    failures = [502];
    await reconnect();

    // Mounted again on the new session before the retry
    onLiveView(4);
    await vi.advanceTimersByTimeAsync(20_000);

    expect(forceReload).not.toHaveBeenCalled();
  });

  it('reloads a live view showing an older session than the one already stored', async () => {
    onLiveView(session.id);
    running = { id: 4, client_internal_id: null };
    // As a broadcast would, without the view being mounted again
    useShowStore().currentSession = running as never;

    await reconnect();

    expect(forceReload).toHaveBeenCalledTimes(1);
  });

  it('leaves a live view which is still loading alone', async () => {
    router.currentRoute.value.path = '/live';

    await reconnect();

    expect(router.push).not.toHaveBeenCalled();
    expect(forceReload).not.toHaveBeenCalled();
  });

  it('stays on another page when no session is running', async () => {
    router.currentRoute.value.path = '/show-config';
    running = null;

    await reconnect();

    expect(router.push).not.toHaveBeenCalled();
  });

  it('waits longer between each retry, up to a minute', async () => {
    failures = Array(20).fill(502);
    await reconnect();

    for (const seconds of [5, 10, 20, 40, 60, 60]) {
      const before = sessionRequests();
      await vi.advanceTimersByTimeAsync(seconds * 1000 - 1);
      expect(sessionRequests()).toBe(before);
      await vi.advanceTimersByTimeAsync(1);
      expect(sessionRequests()).toBe(before + 1);
    }
  });

  it('drops a pending retry at the next reconnect', async () => {
    failures = [502];
    await reconnect();

    // Back before the retry is due
    await reconnect({ downtime: 1_000 });
    const after = sessionRequests();
    await vi.advanceTimersByTimeAsync(120_000);

    expect(sessionRequests()).toBe(after);
  });

  it('does not retry a request which fails after a later reconnect', async () => {
    let fail: () => void = () => {};
    const answer = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementationOnce((url) => {
      // Only the session request is held, and no settings are asked for
      void answer(url);
      return new Promise((_, reject) => (fail = () => reject(new TypeError('offline'))));
    });
    useUserStore().authToken = null;
    await reconnect();
    await reconnect();

    fail();
    const after = sessionRequests();
    await vi.advanceTimersByTimeAsync(120_000);

    expect(sessionRequests()).toBe(after);
  });

  it('does not ask for the session while a password change is required', async () => {
    useUserStore().currentUser = { requires_password_change: true } as never;

    await reconnect();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(sessionRequests()).toBe(0);

    useUserStore().currentUser = { requires_password_change: false } as never;
    await vi.advanceTimersByTimeAsync(60_000);

    expect(useShowStore().currentSession).toEqual(session);
  });
});
