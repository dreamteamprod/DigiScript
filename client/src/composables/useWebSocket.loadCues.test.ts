import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useWebSocket } from './useWebSocket';
import { useScriptStore } from '@/stores/script';
import { useWebSocketStore } from '@/stores/websocket';

// A forked cue or group is only reported to other clients through the DATA of a `LOAD_CUES`
// message. The store tests call `loadCues(payload)` directly, so if the dispatcher stopped
// passing DATA through, every one of them would stay green while every other client fell back
// to treating a fork as a deletion. This drives a real server-shaped message through the real
// ACTION → camelCase dispatch.

vi.mock('@/router', () => ({ default: { currentRoute: { value: { path: '/' } }, push: vi.fn() } }));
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

  send(): void {}
}

async function deliver(socket: FakeWebSocket, action: string, data: object): Promise<void> {
  socket.onmessage?.({ data: JSON.stringify({ OP: 'NOOP', ACTION: action, DATA: data }) });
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
});
