import log from 'loglevel';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';
import type { RefreshResult, useUserStore } from '@/stores/user';

type UserStore = ReturnType<typeof useUserStore>;

/** Names this tab's WebSocket session, which holds any script locks the tab has. */
export const CLIENT_SESSION_HEADER = 'X-Client-Session-ID';

function buildAuthenticatedOptions(
  options: RequestInit,
  token: string | null,
  clientId: string | null
): RequestInit & { headers: Record<string, string> } {
  const headers = { ...(options.headers as Record<string, string>) };
  if (token && !Object.keys(headers).includes('Authorization')) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  if (clientId) {
    headers[CLIENT_SESSION_HEADER] = clientId;
  }
  if (!headers['Content-Type'] && (options.method === 'POST' || options.method === 'PUT')) {
    headers['Content-Type'] = 'application/json';
  }
  return { ...options, headers };
}

type QueueEntry = {
  resolve: (r: Response) => void;
  reject: (e: unknown) => void;
  resource: string;
  options: RequestInit & { headers: Record<string, string> };
};

export default function setupHttpInterceptor(): void {
  const originalFetch = window.fetch;
  const refreshState = { isRefreshing: false, queue: [] as QueueEntry[] };

  /** Give every request waiting on the refresh the outcome that `settle` produces for it. */
  function flushQueue(settle: (entry: QueueEntry) => Promise<Response>): void {
    refreshState.queue.splice(0).forEach((entry) => {
      settle(entry).then(entry.resolve, entry.reject);
    });
  }

  const sessionExpired: () => Promise<Response> = async () =>
    new Response(JSON.stringify({ message: 'Session expired' }), { status: 401 });

  const retryWithToken = (
    { resource, options }: Pick<QueueEntry, 'resource' | 'options'>,
    token: string | null
  ): Promise<Response> =>
    originalFetch(resource, {
      ...options,
      headers: { ...options.headers, Authorization: `Bearer ${token}` },
    });

  async function handle401Response(
    resource: string,
    newOptions: RequestInit & { headers: Record<string, string> },
    userStore: UserStore,
    isRefreshRequest: boolean,
    response: Response
  ): Promise<Response> {
    // The one place a rejected refresh ends the session, whoever asked for the refresh
    if (isRefreshRequest) {
      // A refusal of a token which has since gone says nothing about the current session.
      // Whoever asked for this refresh decides what becomes of the requests waiting on it.
      if (newOptions.headers.Authorization !== `Bearer ${userStore.authToken}`) return response;

      log.warn('Token refresh request received 401, logging out');
      flushQueue(sessionExpired);
      toast.warning('Your session has expired. Please log in again.');
      await userStore.logout();
      return response;
    }

    if (refreshState.isRefreshing) {
      return new Promise<Response>((resolve, reject) => {
        refreshState.queue.push({ resolve, reject, resource, options: newOptions });
      });
    }

    log.info('Attempting token refresh');
    if (!userStore.authToken) {
      log.warn('401 received with no token present');
      flushQueue(sessionExpired);
      await userStore.logout();
      return response;
    }

    let result: RefreshResult;
    try {
      refreshState.isRefreshing = true;
      result = await userStore.refreshToken();
    } catch (error) {
      result = { status: 'failed', error };
    } finally {
      refreshState.isRefreshing = false;
    }

    if (result.status === 'unauthorised') {
      flushQueue(sessionExpired);
      return response;
    }

    if (result.status === 'failed') {
      // The session may well still be valid, so the requests fail but the user stays logged in
      const failure = result;
      const fail: () => Promise<Response> = async () => {
        if ('response' in failure) return failure.response.clone();
        throw failure.error;
      };
      flushQueue(fail);
      return fail();
    }

    log.info('Token refresh successful, retrying original request');
    const token = userStore.authToken;
    flushQueue((entry) => retryWithToken(entry, token));
    return retryWithToken({ resource, options: newOptions }, token);
  }

  window.fetch = async (resource, options = {}) => {
    if (typeof resource !== 'string' || !resource.startsWith(makeURL('/api/'))) {
      return originalFetch(resource, options);
    }

    // Import store inside the override — Pinia context isn't active at module load time
    const { useUserStore } = await import('@/stores/user');
    const { useWebSocketStore } = await import('@/stores/websocket');
    const userStore = useUserStore();

    const newOptions = buildAuthenticatedOptions(
      options,
      userStore.authToken,
      useWebSocketStore().internalUUID
    );
    const isLogoutRequest = resource.includes('/api/v1/auth/logout');
    const isLoginRequest = resource.includes('/api/v1/auth/login');
    const isRefreshRequest = resource.includes('/api/v1/auth/refresh-token');

    try {
      const response = await originalFetch(resource, newOptions);

      if (response.status === 401 && !isLogoutRequest && !isLoginRequest) {
        log.warn('Received 401 Unauthorized response');
        return await handle401Response(resource, newOptions, userStore, isRefreshRequest, response);
      }

      return response;
    } catch (error) {
      log.error('Fetch error:', error);
      throw error;
    }
  };
}
