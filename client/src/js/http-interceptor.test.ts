import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import log from 'loglevel';
import setupHttpInterceptor from './http-interceptor';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';

const userStore = vi.hoisted(() => ({
  authToken: 'old-token',
  refreshToken: vi.fn<() => Promise<boolean>>(),
  logout: vi.fn<() => Promise<void>>(),
}));

vi.mock('@/stores/user', () => ({ useUserStore: () => userStore }));
vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

describe('token refresh and retry after a 401', () => {
  const url = makeURL('/api/v1/show');
  const fetchMock = vi.fn<typeof fetch>();
  const realFetch = window.fetch;

  beforeEach(() => {
    userStore.logout.mockReset();
    userStore.authToken = 'old-token';
    userStore.refreshToken.mockReset().mockImplementation(async () => {
      userStore.authToken = 'new-token';
      return true;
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
          new Promise<boolean>((resolve) => {
            finishRefresh = () => {
              userStore.authToken = `token-${cycle}`;
              resolve(true);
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

  it('logs out and returns the 401 if the refresh fails', async () => {
    userStore.refreshToken.mockResolvedValue(false);

    const response = await window.fetch(url);

    expect(response.status).toBe(401);
    expect(userStore.logout).toHaveBeenCalled();
    expect(toast.warning).toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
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

  it('logs out and returns the 401 if the refresh itself throws', async () => {
    userStore.refreshToken.mockRejectedValue(new Error('refresh blew up'));

    const response = await window.fetch(url);

    expect(response.status).toBe(401);
    expect(userStore.logout).toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
