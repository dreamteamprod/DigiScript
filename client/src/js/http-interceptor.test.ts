import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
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

describe('retrying a request after a token refresh', () => {
  const url = makeURL('/api/v1/show');
  const fetchMock = vi.fn<typeof fetch>();
  const realFetch = window.fetch;

  beforeEach(() => {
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

  it('returns the response to the retry, sent with the new token', async () => {
    const retried = new Response('{}', { status: 200 });
    fetchMock.mockResolvedValueOnce(retried);

    await expect(window.fetch(url)).resolves.toBe(retried);
    expect(fetchMock).toHaveBeenLastCalledWith(url, {
      headers: { Authorization: 'Bearer new-token' },
    });
  });

  it('passes a network error on the retry to the caller without logging out', async () => {
    const networkError = new TypeError('Failed to fetch');
    fetchMock.mockRejectedValueOnce(networkError);

    await expect(window.fetch(url)).rejects.toBe(networkError);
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
