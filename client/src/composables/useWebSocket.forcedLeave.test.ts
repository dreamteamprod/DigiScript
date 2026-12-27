import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises } from '@vue/test-utils';
import { resetReconnectStateForTests, useWebSocket } from './useWebSocket';
import { isLeaveForced, resetForcedLeaveForTests } from '@/js/forcedLeave';
import { useWebSocketStore } from '@/stores/websocket';

// The user cannot refuse these moves, so they must not be asked about unsaved changes
const route = vi.hoisted(() => ({ path: '/show-config/script' }));
const forced = vi.hoisted(() => [] as boolean[]);
vi.mock('@/router', () => ({
  default: {
    currentRoute: { value: route },
    push: vi.fn(async () => {
      const { isLeaveForced } = await import('@/js/forcedLeave');
      forced.push(isLeaveForced());
    }),
  },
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

  send(): void {}
}

describe('navigation the server makes', () => {
  let socket: FakeWebSocket;
  const reload = vi.fn(() => forced.push(isLeaveForced()));

  async function deliver(message: object): Promise<void> {
    socket.onmessage?.({ data: JSON.stringify({ DATA: {}, ...message }) });
    await flushPromises();
  }

  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    vi.stubGlobal('location', { ...window.location, reload });
    setActivePinia(createPinia());
    resetReconnectStateForTests();
    resetForcedLeaveForTests();
    useWebSocketStore().isConnected = true;
    useWebSocketStore().authenticated = true;
    useWebSocket().connect();
    socket = FakeWebSocket.instances.at(-1)!;
    forced.length = 0;
  });

  afterEach(() => vi.unstubAllGlobals());

  it.each([
    [{ OP: 'START_SHOW' }],
    [{ OP: 'STOP_SHOW' }],
    [{ OP: 'RELOAD_CLIENT' }],
    [{ OP: 'NOOP', ACTION: 'SHOW_CHANGED' }],
  ])('is not held back for %o', async (message) => {
    await deliver(message);

    expect(forced).toEqual([true]);
  });
});
