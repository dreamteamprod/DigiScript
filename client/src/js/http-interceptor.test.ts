import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import log from 'loglevel';
import setupHttpInterceptor from './http-interceptor';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';
import type { RefreshResult } from '@/stores/user';

const userStore = vi.hoisted(() => ({
  authToken: 'old-token',
  refreshToken: vi.fn<() => Promise<RefreshResult>>(),
  logout: vi.fn<() => Promise<void>>(),
}));

const wsStore = vi.hoisted(() => ({ internalUUID: null as string | null }));

vi.mock('@/stores/user', () => ({ useUserStore: () => userStore }));
vi.mock('@/stores/websocket', () => ({ useWebSocketStore: () => wsStore }));
vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

describe('token refresh and retry after a 401', () => {
  const url = makeURL('/api/v1/show');
  const fetchMock = vi.fn<typeof fetch>();
  const realFetch = window.fetch;

  beforeEach(() => {
    vi.clearAllMocks();
    userStore.logout.mockReset();
    userStore.authToken = 'old-token';
    wsStore.internalUUID = null;
    userStore.refreshToken.mockReset().mockImplementation(async () => {
      userStore.authToken = 'new-token';
      return { status: 'refreshed' };
    });
    fetchMock.mockReset().mockResolvedValueOnce(new Response('{}', { status: 401 }));
    window.fetch = fetchMock;
    setupHttpInterceptor();
  });

  afterEach(() => {
    window.fetch = realFetch;
  });

  const unauthorised = () => new Response('{}', { status: 401 });

  it('returns the response to the retry, sent with the new token', async () => {
    const retried = new Response('{}', { status: 200 });
    fetchMock.mockResolvedValueOnce(retried);

    await expect(window.fetch(url)).resolves.toBe(retried);
    expect(fetchMock).toHaveBeenLastCalledWith(url, {
      headers: { Authorization: 'Bearer new-token' },
    });
  });

  it('names the WebSocket session on API requests, including the retry', async () => {
    wsStore.internalUUID = 'this-tab';
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 200 }));

    await window.fetch(url);

    expect(fetchMock).toHaveBeenCalledTimes(2);
    for (const [, options] of fetchMock.mock.calls) {
      expect(options?.headers).toMatchObject({ 'X-Client-Session-ID': 'this-tab' });
    }
  });

  it('does not name the session to anything but the API', async () => {
    wsStore.internalUUID = 'this-tab';
    fetchMock.mockReset().mockResolvedValue(new Response('{}'));

    await window.fetch('https://example.com/api/v1/show');

    expect(fetchMock).toHaveBeenCalledWith('https://example.com/api/v1/show', {});
  });

  it('keeps the method, body and content type on the retry', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 200 }));

    await window.fetch(url, { method: 'POST', body: '{"name":"Act 1"}' });

    expect(fetchMock).toHaveBeenLastCalledWith(url, {
      method: 'POST',
      body: '{"name":"Act 1"}',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer new-token' },
    });
  });

  it('retries requests queued behind one refresh, and can refresh again afterwards', async () => {
    fetchMock.mockReset();
    for (const cycle of [1, 2]) {
      let finishRefresh: () => void = () => {};
      userStore.refreshToken.mockReset().mockImplementation(
        () =>
          new Promise<RefreshResult>((resolve) => {
            finishRefresh = () => {
              userStore.authToken = `token-${cycle}`;
              resolve({ status: 'refreshed' });
            };
          })
      );
      fetchMock
        .mockClear()
        .mockResolvedValueOnce(unauthorised())
        .mockResolvedValueOnce(unauthorised())
        .mockImplementation(async () => new Response('{}', { status: 200 }));

      // The second request gets its 401 while the first one's refresh is still running.
      // Don't start both at once: their concurrent import() of the store can give one of
      // them the real module instead of the mock under Vitest.
      const first = window.fetch(url);
      await vi.waitFor(() => expect(userStore.refreshToken).toHaveBeenCalled());
      const second = window.fetch(url);
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
      // Let the second 401 reach the queue before the refresh finishes.
      await new Promise((resolve) => setTimeout(resolve));
      finishRefresh();

      expect((await Promise.all([first, second])).map((r) => r.status)).toEqual([200, 200]);
      expect(userStore.refreshToken).toHaveBeenCalledTimes(1);
      expect(fetchMock.mock.calls.slice(2).map(([, options]) => options?.headers)).toEqual([
        { Authorization: `Bearer token-${cycle}` },
        { Authorization: `Bearer token-${cycle}` },
      ]);
    }
  });

  /** Make the refresh go through the interceptor, as the real store's does. */
  function refreshThroughInterceptor(): void {
    userStore.refreshToken.mockImplementation(async () => {
      const response = await window.fetch(makeURL('/api/v1/auth/refresh-token'));
      return response.status === 401 ? { status: 'unauthorised' } : { status: 'refreshed' };
    });
  }

  /**
   * Start two requests which both get a 401, the second while the first one's refresh is still
   * running, then finish that refresh with `outcome`.
   */
  async function twoRequestsBehindOneRefresh(
    outcome: () => Promise<RefreshResult>,
    options?: RequestInit
  ) {
    let finishRefresh: () => void = () => {};
    userStore.refreshToken.mockReset().mockImplementation(
      () =>
        new Promise<RefreshResult>((resolve, reject) => {
          finishRefresh = () => void outcome().then(resolve, reject);
        })
    );
    fetchMock
      .mockReset()
      .mockResolvedValueOnce(unauthorised())
      .mockResolvedValueOnce(unauthorised())
      .mockImplementation(async () => new Response('{}', { status: 200 }));

    // Don't start both at once: their concurrent import() of the store can give one of them
    // the real module instead of the mock under Vitest.
    const first = window.fetch(url);
    await vi.waitFor(() => expect(userStore.refreshToken).toHaveBeenCalled());
    const second = window.fetch(url, options);
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    // Let the second 401 reach the queue before the refresh finishes.
    await new Promise((resolve) => setTimeout(resolve));
    const settled = Promise.allSettled([first, second]);
    finishRefresh();
    return settled;
  }

  it('logs out once, with one warning, when the refresh gets a 401', async () => {
    refreshThroughInterceptor();
    fetchMock.mockResolvedValueOnce(unauthorised());

    const response = await window.fetch(url);

    expect(response.status).toBe(401);
    expect(userStore.logout).toHaveBeenCalledTimes(1);
    expect(toast.warning).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('gives queued requests a 401 when the session has expired', async () => {
    const results = await twoRequestsBehindOneRefresh(async () => ({ status: 'unauthorised' }));

    expect(results).toMatchObject([{ value: { status: 401 } }, { value: { status: 401 } }]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it.each([403, 500, 503])(
    'stays logged in and returns the %i from the refresh, to queued requests too',
    async (status) => {
      const results = await twoRequestsBehindOneRefresh(async () => ({
        status: 'failed',
        response: new Response('{"message":"Server trouble"}', { status }),
      }));

      // Both bodies must be readable
      for (const result of results) {
        const response = (result as PromiseFulfilledResult<Response>).value;
        expect(response.status).toBe(status);
        await expect(response.json()).resolves.toEqual({ message: 'Server trouble' });
      }
      expect(userStore.logout).not.toHaveBeenCalled();
      expect(toast.warning).not.toHaveBeenCalled();
    }
  );

  it.each<[string, (error: Error) => Promise<RefreshResult>]>([
    ['cannot reach the server', async (error) => ({ status: 'failed', error })],
    ['throws', (error) => Promise.reject(error)],
  ])('stays logged in and rejects every waiting request if the refresh %s', async (_, outcome) => {
    const error = new TypeError('Failed to fetch');

    const results = await twoRequestsBehindOneRefresh(() => outcome(error));

    expect(results).toEqual([
      { status: 'rejected', reason: error },
      { status: 'rejected', reason: error },
    ]);
    expect(userStore.logout).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();

    // A later 401 starts a new refresh instead of queueing behind the finished one
    userStore.refreshToken.mockReset().mockResolvedValue({ status: 'refreshed' });
    fetchMock.mockResolvedValueOnce(unauthorised());
    await expect(window.fetch(url)).resolves.toMatchObject({ status: 200 });
    expect(userStore.refreshToken).toHaveBeenCalledTimes(1);
  });

  it('keeps the method and body of a queued request when replaying it', async () => {
    await twoRequestsBehindOneRefresh(
      async () => {
        userStore.authToken = 'new-token';
        return { status: 'refreshed' };
      },
      { method: 'POST', body: '{"name":"Act 1"}' }
    );

    expect(fetchMock.mock.calls.slice(2).map(([, options]) => options)).toContainEqual({
      method: 'POST',
      body: '{"name":"Act 1"}',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer new-token' },
    });
  });

  it('passes a network error on the retry to the caller without logging out', async () => {
    const networkError = new TypeError('Failed to fetch');
    fetchMock.mockRejectedValueOnce(networkError);
    const errorLog = vi.spyOn(log, 'error');

    await expect(window.fetch(url)).rejects.toBe(networkError);
    expect(errorLog).toHaveBeenCalledWith('Fetch error:', networkError);
    expect(userStore.logout).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });
});
