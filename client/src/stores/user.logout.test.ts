import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useUserStore } from './user';
import { useWebSocketStore } from './websocket';
import router from '@/router';
import { toast } from '@/js/toast';

// An in-app logout followed by a login (no page reload) must re-authenticate the
// existing WebSocket, so the server can settle ownership (and, for a different
// user, move this tab to a fresh client id). Logout must also leave the page before
// the server replies.

vi.mock('@/router', () => ({
  default: { currentRoute: { value: { path: '/' } }, push: vi.fn() },
}));
vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

describe('logout', () => {
  beforeEach(() => {
    vi.mocked(router.push).mockClear();
    router.currentRoute.value.path = '/';
    setActivePinia(createPinia());
    localStorage.clear();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({}), { status: 200 }))
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('marks the socket as waiting for authentication', async () => {
    const wsStore = useWebSocketStore();
    const send = vi.fn();
    wsStore.registerSend(send);
    // As after an earlier successful WS authentication.
    wsStore.$patch({ authenticated: true, authSucceeded: true, pendingAuthentication: false });
    const userStore = useUserStore();
    userStore._setToken('old-token');

    await userStore.logout();
    expect(wsStore.pendingAuthentication).toBe(true);

    // The next login stores a token and triggers WS authentication.
    localStorage.setItem('digiscript_auth_token', 'new-token');
    wsStore.triggerAuthentication();
    expect(send).toHaveBeenCalledWith({ OP: 'AUTHENTICATE', DATA: { token: 'new-token' } });
  });

  // Redirecting after the server replied undid any navigation the user made meanwhile.
  it('leaves a protected page without waiting for the server', async () => {
    let reply: (response: Response) => void = () => {};
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) =>
        url.includes('/auth/logout')
          ? new Promise<Response>((resolve) => (reply = resolve))
          : Promise.resolve(new Response('{}', { status: 200 }))
      )
    );
    router.currentRoute.value.path = '/config';
    const userStore = useUserStore();
    userStore._setToken('old-token');

    const loggingOut = userStore.logout();
    expect(router.push).toHaveBeenCalledWith('/');

    reply(new Response('{}', { status: 200 }));
    await loggingOut;
    expect(router.push).toHaveBeenCalledTimes(1);
  });

  // A refused request and a refused socket can each end the same session
  it('says so only once when a session is ended twice', async () => {
    vi.mocked(toast.success).mockClear();
    const userStore = useUserStore();
    userStore._setToken('old-token');

    await Promise.all([userStore.logout(), userStore.logout()]);

    expect(toast.success).toHaveBeenCalledTimes(1);
  });

  // The WS_AUTH_ERROR handler clears the flag and then logs out, possibly a second time
  it('leaves the socket waiting for the next login when ended twice', async () => {
    const wsStore = useWebSocketStore();
    const userStore = useUserStore();
    userStore._setToken('old-token');
    await userStore.logout();

    wsStore.$patch({ pendingAuthentication: false });
    await userStore.logout();

    expect(wsStore.pendingAuthentication).toBe(true);
  });
});
