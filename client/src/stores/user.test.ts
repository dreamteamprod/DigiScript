import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useUserStore } from './user';
import { useWebSocketStore } from './websocket';
import setupHttpInterceptor from '@/js/http-interceptor';
import { makeURL } from '@/js/utils';
import type { User } from '@/types/api/user';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

const existing = { id: 3, settings: { id: 1, colour: '#00ff00' } };

function response(status: number, body: unknown) {
  return { ok: status < 400, status, json: () => Promise.resolve(body) };
}

describe('user store: addCueColourOverride', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('shows the server message and reloads the list if one already exists', async () => {
    fetchMock
      .mockResolvedValueOnce(response(409, { message: 'Already exists' }))
      .mockResolvedValueOnce(response(200, { overrides: [existing] }));
    const store = useUserStore();

    await expect(store.addCueColourOverride({})).resolves.toBe(true);
    expect(toast.error).toHaveBeenCalledWith('Already exists');
    expect(store.cueColourOverrides).toEqual([existing]);
  });

  it('asks for a retry on any other failure', async () => {
    fetchMock.mockResolvedValueOnce(response(500, {}));

    await expect(useUserStore().addCueColourOverride({})).resolves.toBe(false);
  });
});

describe('user store: failed override saves', () => {
  const flags = { bold: false, italic: false, underline: false };
  const newOverride = {
    ...flags,
    styleId: 1,
    textFormat: 'default',
    textColour: '#ffffff',
    enableBackgroundColour: false,
    backgroundColour: '#000000',
  };
  const editedOverride = {
    ...flags,
    id: 3,
    text_format: 'default',
    text_colour: '#ffffff',
    enable_background_colour: false,
    background_colour: '#000000',
  };

  const fetchMock = vi.fn();

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  type Store = ReturnType<typeof useUserStore>;
  const saves: [string, (store: Store) => Promise<boolean>, string][] = [
    [
      'addStageDirectionStyleOverride',
      (store) => store.addStageDirectionStyleOverride(newOverride),
      'Unable to add new stage direction style override',
    ],
    [
      'updateStageDirectionStyleOverride',
      (store) => store.updateStageDirectionStyleOverride(editedOverride),
      'Unable to edit stage direction style override',
    ],
    [
      'updateDefaultStageDirectionStyle',
      (store) => store.updateDefaultStageDirectionStyle({ default_sd_text_colour: null }),
      'Unable to update default stage direction style',
    ],
    [
      'addCueColourOverride',
      (store) => store.addCueColourOverride({}),
      'Unable to add new cue colour override',
    ],
    [
      'updateCueColourOverride',
      (store) => store.updateCueColourOverride({}),
      'Unable to edit cue colour override',
    ],
  ];

  it.each(saves)('%s reports failure with the server message', async (_name, save) => {
    fetchMock.mockResolvedValueOnce(response(400, { message: 'Bad colour' }));

    await expect(save(useUserStore())).resolves.toBe(false);
    expect(toast.error).toHaveBeenCalledWith('Bad colour');
  });

  it.each(saves)('%s copes with an empty response body', async (_name, save, fallback) => {
    // Some errors have no JSON body, such as the ownership 403 on override PATCH and DELETE
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 403 }));

    await expect(save(useUserStore())).resolves.toBe(false);
    expect(toast.error).toHaveBeenCalledWith(fallback);
  });

  it.each<[string, (store: Store) => Promise<void>]>([
    ['deleteStageDirectionStyleOverride', (store) => store.deleteStageDirectionStyleOverride(1)],
    ['deleteCueColourOverride', (store) => store.deleteCueColourOverride(1)],
  ])('%s shows the server message', async (_name, remove) => {
    fetchMock.mockResolvedValueOnce(response(404, { message: 'Override not found' }));

    await remove(useUserStore());
    expect(toast.error).toHaveBeenCalledWith('Override not found');
  });
});

describe('user store: refreshToken', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  function loggedIn() {
    const store = useUserStore();
    store.authToken = 'old-token';
    return store;
  }

  it('reports unauthorised without a token, and sends nothing', async () => {
    const store = useUserStore();
    store.authToken = null;

    await expect(store.refreshToken()).resolves.toEqual({ status: 'unauthorised' });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('stores the new token and passes it to the websocket when refreshed', async () => {
    fetchMock.mockResolvedValueOnce(response(200, { access_token: 'new-token' }));
    const refreshWsToken = vi
      .spyOn(useWebSocketStore(), 'refreshWsToken')
      .mockImplementation(() => {});
    const store = loggedIn();

    await expect(store.refreshToken()).resolves.toEqual({ status: 'refreshed' });
    expect(store.authToken).toBe('new-token');
    expect(localStorage.getItem('digiscript_auth_token')).toBe('new-token');
    expect(refreshWsToken).toHaveBeenCalled();
  });

  it('reports unauthorised for a 401', async () => {
    fetchMock.mockResolvedValueOnce(response(401, {}));

    await expect(loggedIn().refreshToken()).resolves.toEqual({ status: 'unauthorised' });
  });

  it.each([403, 500, 503])('reports a %i as a failure, with the response', async (status) => {
    const failed = response(status, {});
    fetchMock.mockResolvedValueOnce(failed);

    await expect(loggedIn().refreshToken()).resolves.toEqual({
      status: 'failed',
      response: failed,
    });
  });

  it('reports a network error as a failure, with the error', async () => {
    const error = new TypeError('Failed to fetch');
    fetchMock.mockRejectedValueOnce(error);

    await expect(loggedIn().refreshToken()).resolves.toEqual({ status: 'failed', error });
  });
});

describe('user store: the list cannot be reloaded after a save', () => {
  const fetchMock = vi.fn();
  const warning = 'Your change was saved, but the list could not be refreshed';

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  type Store = ReturnType<typeof useUserStore>;
  const saves: [string, (store: Store) => Promise<unknown>, string][] = [
    [
      'addStageDirectionStyleOverride',
      (s) => s.addStageDirectionStyleOverride({} as never),
      'Added new stage direction style override!',
    ],
    [
      'updateStageDirectionStyleOverride',
      (s) => s.updateStageDirectionStyleOverride({} as never),
      'Updated stage direction style override!',
    ],
    [
      'deleteStageDirectionStyleOverride',
      (s) => s.deleteStageDirectionStyleOverride(1),
      'Deleted stage direction style override!',
    ],
    ['addCueColourOverride', (s) => s.addCueColourOverride({}), 'Added new cue colour override!'],
    [
      'updateCueColourOverride',
      (s) => s.updateCueColourOverride({}),
      'Updated cue colour override!',
    ],
    [
      'deleteCueColourOverride',
      (s) => s.deleteCueColourOverride(1),
      'Deleted cue colour override!',
    ],
  ];
  const reloadFailures: [string, () => unknown][] = [
    ['rejects', () => Promise.reject(new TypeError('Failed to fetch'))],
    ['answers with an error', () => response(500, {})],
  ];

  describe.each(reloadFailures)('when the reload %s', (_, failure) => {
    it.each(saves)(
      '%s still succeeds, and warns that the list is stale',
      async (_n, save, success) => {
        fetchMock
          .mockResolvedValueOnce(response(200, {}))
          .mockImplementationOnce(async () => failure());

        await save(useUserStore());

        expect(toast.success).toHaveBeenCalledWith(success);
        expect(toast.warning).toHaveBeenCalledWith(warning);
      }
    );
  });

  it('does not claim a 409 saved anything when the reload fails', async () => {
    fetchMock
      .mockResolvedValueOnce(response(409, { message: 'Already exists' }))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await expect(useUserStore().addCueColourOverride({})).resolves.toBe(true);
    expect(toast.error).toHaveBeenCalledWith('Already exists');
    expect(toast.warning).not.toHaveBeenCalled();
  });
});

type Held = ((response: Response) => void) & { fail: (error: unknown) => void };

describe('user store: a refresh which overlaps other changes', () => {
  const fetchMock = vi.fn<typeof fetch>();
  const realFetch = window.fetch;
  const refreshed = () => new Response(JSON.stringify({ access_token: 'refreshed-token' }));
  const refused = () => new Response('{}', { status: 401 });

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.spyOn(useWebSocketStore(), 'refreshWsToken').mockImplementation(() => {});
    fetchMock.mockReset();
    window.fetch = fetchMock;
  });

  afterEach(() => {
    window.fetch = realFetch;
    vi.clearAllMocks();
  });

  function loggedIn() {
    const store = useUserStore();
    store.authToken = 'old-token';
    return store;
  }

  /** Hold the next request open, and return the function which answers it. */
  function holdRequest(): Held {
    let answer: (response: Response) => void = () => {};
    let reject: (error: unknown) => void = () => {};
    fetchMock.mockImplementationOnce(
      () =>
        new Promise((resolve, fail) => {
          answer = resolve;
          reject = fail;
        })
    );
    return Object.assign((response: Response) => answer(response), {
      fail: (error: unknown) => reject(error),
    });
  }

  /** Each way a held refresh can end. */
  const outcomes: [string, (held: Held) => void][] = [
    ['succeeds', (held) => held(refreshed())],
    ['is refused', (held) => held(refused())],
    ['cannot reach the server', (held) => held.fail(new TypeError('offline'))],
  ];

  it('sends one request however many callers ask at once', async () => {
    const answer = holdRequest();
    const store = loggedIn();

    const first = store.refreshToken();
    const second = store.refreshToken();
    answer(refreshed());

    await expect(first).resolves.toEqual({ status: 'refreshed' });
    await expect(second).resolves.toEqual({ status: 'refreshed' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('warns and logs out once when a timer refresh overlaps an intercepted one', async () => {
    setupHttpInterceptor();
    const store = loggedIn();
    const logout = vi.spyOn(store, 'logout').mockImplementation(async () => store._clearToken());
    let refreshes = 0;
    let answer: (response: Response) => void = () => {};
    fetchMock.mockImplementation((resource) => {
      if (!String(resource).includes('refresh-token')) return Promise.resolve(refused());
      refreshes += 1;
      return new Promise((resolve) => (answer = resolve));
    });

    const fromTimer = store.refreshToken();
    const request = window.fetch(makeURL('/api/v1/show'));
    await vi.waitFor(() => expect(refreshes).toBe(1));
    // Let the intercepted request reach the refresh before it is answered
    await new Promise((resolve) => setTimeout(resolve, 10));
    answer(refused());

    await expect(fromTimer).resolves.toEqual({ status: 'unauthorised' });
    await expect(request).resolves.toHaveProperty('status', 401);
    expect(refreshes).toBe(1);
    expect(toast.warning).toHaveBeenCalledTimes(1);
    expect(logout).toHaveBeenCalledTimes(1);
  });

  it('leaves a session opened by logging in alone when an older refresh is refused', async () => {
    const answer = holdRequest();
    fetchMock.mockImplementation(
      async () => new Response(JSON.stringify({ access_token: 'login-token', roles: [] }))
    );
    const store = loggedIn();

    const result = store.refreshToken();
    await store.login('sam', 'password');
    answer(refused());

    await expect(result).resolves.toEqual({ status: 'unauthorised' });
    expect(store.authToken).toBe('login-token');
    store._stopTokenRefresh();
  });

  it('does not share a refresh of another token', async () => {
    const answer = holdRequest();
    fetchMock.mockImplementationOnce(async () => refreshed());
    const store = loggedIn();

    const first = store.refreshToken();
    store._setToken('other-token');
    await store.refreshToken();
    answer(refreshed());
    await first;

    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('goes on sharing a newer refresh when an older one finishes', async () => {
    const answerFirst = holdRequest();
    const answerSecond = holdRequest();
    const store = loggedIn();

    const first = store.refreshToken();
    store._setToken('other-token');
    const second = store.refreshToken();
    answerFirst(refreshed());
    await first;
    const third = store.refreshToken();
    answerSecond(refreshed());
    await Promise.all([second, third]);

    expect(fetchMock).toHaveBeenCalledTimes(2);
    store._stopTokenRefresh();
  });

  it('discards a token which arrives after logging out', async () => {
    const answer = holdRequest();
    const store = loggedIn();

    const result = store.refreshToken();
    store._clearToken();
    answer(refreshed());

    await expect(result).resolves.toEqual({ status: 'unauthorised' });
    expect(store.authToken).toBeNull();
    expect(localStorage.getItem('digiscript_auth_token')).toBeNull();
  });

  it.each(outcomes)('leaves a new login alone when the old refresh %s', async (_, outcome) => {
    setupHttpInterceptor();
    const answer = holdRequest();
    const store = loggedIn();
    const logout = vi.spyOn(store, 'logout').mockResolvedValue();

    const result = store.refreshToken();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
    store._clearToken();
    store._setToken('next-login-token');
    outcome(answer);

    await expect(result).resolves.toEqual({ status: 'unauthorised' });
    expect(store.authToken).toBe('next-login-token');
    expect(logout).not.toHaveBeenCalled();
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it.each(outcomes)(
    'keeps a token pushed by the server when the refresh %s',
    async (_, outcome) => {
      setupHttpInterceptor();
      const answer = holdRequest();
      const store = loggedIn();
      const logout = vi.spyOn(store, 'logout').mockResolvedValue();

      const result = store.refreshToken();
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
      await store.tokenRefreshFromServer('pushed-token');
      outcome(answer);

      await expect(result).resolves.toEqual({ status: 'refreshed' });
      expect(store.authToken).toBe('pushed-token');
      expect(logout).not.toHaveBeenCalled();
    }
  );

  describe('on the timer', () => {
    const minute = 60 * 1000;

    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it('retries a failed refresh after a minute, then returns to every 30', async () => {
      fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));
      fetchMock.mockImplementation(async () => refreshed());
      const store = loggedIn();
      store.setupTokenRefresh();

      await vi.advanceTimersByTimeAsync(30 * minute);
      expect(fetchMock).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(minute);
      expect(fetchMock).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(29 * minute);
      expect(fetchMock).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(minute);
      expect(fetchMock).toHaveBeenCalledTimes(3);
    });

    it('retries after a minute when the refresh passed to it failed', async () => {
      fetchMock.mockImplementation(async () => refreshed());

      loggedIn().setupTokenRefresh({ status: 'failed', error: new Error('offline') });
      await vi.advanceTimersByTimeAsync(minute);

      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it('leaves a newer timer in place when an older refresh finishes', async () => {
      const answer = holdRequest();
      const store = loggedIn();
      store.setupTokenRefresh();
      await vi.advanceTimersByTimeAsync(30 * minute);

      store.setupTokenRefresh();
      const newer = store.tokenRefreshTimer;
      answer(refreshed());
      await vi.advanceTimersByTimeAsync(0);

      expect(store.tokenRefreshTimer).toBe(newer);
      expect(vi.getTimerCount()).toBe(1);
    });

    it('retries after a minute when the server returned a 5xx', async () => {
      fetchMock.mockImplementation(async () => refreshed());

      loggedIn().setupTokenRefresh({
        status: 'failed',
        response: new Response('{}', { status: 502 }),
      });
      await vi.advanceTimersByTimeAsync(minute);

      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it('does not retry a refusal early', async () => {
      fetchMock.mockImplementation(async () => refreshed());

      loggedIn().setupTokenRefresh({
        status: 'failed',
        response: new Response('{}', { status: 403 }),
      });
      await vi.advanceTimersByTimeAsync(29 * minute);

      expect(fetchMock).not.toHaveBeenCalled();
    });

    it('does not start again after a logout during a refresh', async () => {
      const answer = holdRequest();
      const store = loggedIn();
      store.setupTokenRefresh();
      await vi.advanceTimersByTimeAsync(30 * minute);

      store._stopTokenRefresh();
      store._clearToken();
      answer(refreshed());
      await vi.advanceTimersByTimeAsync(60 * minute);

      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(store.tokenRefreshTimer).toBeNull();
    });
  });
});

describe('user store: changePassword', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('reports success, and lifts the forced change, when the user cannot be reloaded', async () => {
    fetchMock.mockResolvedValueOnce(response(200, {}));
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const store = useUserStore();
    store.currentUser = { id: 1, requires_password_change: true } as User;

    await expect(store.changePassword('a-new-password')).resolves.toBe(true);

    expect(store.currentUser.requires_password_change).toBe(false);
    expect(toast.success).toHaveBeenCalledWith('Password changed successfully!');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('says so when the server cannot be reached', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await expect(useUserStore().changePassword('a-new-password')).resolves.toBe(false);

    expect(toast.error).toHaveBeenCalledWith('Failed to change password');
  });

  it('stays signed out when the reply arrives after logging out', async () => {
    const store = useUserStore();
    store.authToken = 'old-token';
    fetchMock.mockImplementationOnce(async () => {
      store._clearToken();
      return response(200, { access_token: 'new-token' });
    });

    await expect(store.changePassword('a-new-password')).resolves.toBe(true);

    expect(store.authToken).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe('user store: whether the server answered', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each([
    [200, true],
    [401, true],
    [403, true],
    [500, false],
    [502, false],
  ])('getCurrentUser after a %i resolves to %s', async (status, answered) => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(status, {})));

    await expect(useUserStore().getCurrentUser()).resolves.toBe(answered);
  });

  it.each([
    [403, true],
    [502, false],
  ])('getCurrentRbac after a %i resolves to %s', async (status, answered) => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(status, {})));

    await expect(useUserStore().getCurrentRbac()).resolves.toBe(answered);
  });
});

describe('user store: login when the server fails', () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it.each(['/api/v1/rbac/roles', '/api/v1/auth', '/api/v1/rbac/user/roles'])(
    'does not report success when %s then fails',
    async (failing) => {
      const replies: Record<string, unknown> = {
        '/api/v1/auth/login': { access_token: 'a-token' },
        '/api/v1/rbac/roles': { roles: [] },
        '/api/v1/auth': { id: 1 },
        '/api/v1/rbac/user/roles': { roles: {} },
      };
      fetchMock.mockImplementation(async (resource) => {
        const path = new URL(String(resource)).pathname;
        if (path === failing) return new Response('', { status: 502 });
        return new Response(JSON.stringify(replies[path] ?? {}));
      });
      const store = useUserStore();

      await expect(store.login('sam', 'password')).resolves.toBe(false);

      expect(store.authToken).toBeNull();
      expect(store.currentUser).toBeNull();
      expect(store.currentRbac).toBeNull();
      expect(toast.success).not.toHaveBeenCalled();
    }
  );

  it('says so when the reply is not JSON', async () => {
    fetchMock.mockResolvedValue(new Response('<html></html>', { status: 502 }));

    await expect(useUserStore().login('sam', 'password')).resolves.toBe(false);

    expect(toast.error).toHaveBeenCalledWith('Unable to log in! The server returned an error.');
  });
});

describe('user store: updateTablePageSize', () => {
  const warning = "Couldn't remember your page size";
  const fetchMock = vi.fn();

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it.each([
    ['other sizes are saved', { table_page_sizes: { config_scenes: 50, config_acts: 10 } }],
    ['the settings are not loaded', {}],
  ])('sends only the changed table and says nothing when %s', async (_, settings) => {
    fetchMock.mockResolvedValueOnce(response(200, {}));
    const store = useUserStore();
    store.userSettings = settings;

    await expect(store.updateTablePageSize('config_acts', 25)).resolves.toBe(true);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(makeURL('/api/v1/user/settings'));
    expect(init.method).toBe('PATCH');
    expect(JSON.parse(init.body)).toEqual({
      table_page_sizes: { config_acts: 25 },
    });
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it.each([
    ['the server rejects the save', () => Promise.resolve(response(500, { message: 'Boom' }))],
    [
      'the rejection has no JSON body',
      () =>
        Promise.resolve({
          ...response(502, null),
          json: () => Promise.reject(new SyntaxError('Unexpected token')),
        }),
    ],
    ['the server cannot be reached', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('warns when %s', async (_, outcome) => {
    fetchMock.mockImplementationOnce(outcome);

    await expect(useUserStore().updateTablePageSize('config_acts', 25)).resolves.toBe(false);

    expect(toast.warning).toHaveBeenCalledWith(warning);
  });
});

describe('user store: settings which fail to load', () => {
  const fetchMock = vi.fn();
  const stored = { show_current_cue_footer: false };

  beforeEach(() => {
    vi.useFakeTimers();
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
    useUserStore().authToken = 'token';
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetAllMocks();
  });

  it.each([
    ['refuses', () => Promise.resolve(response(500, {}))],
    ['cannot be reached', () => Promise.reject(new TypeError('offline'))],
  ])('fetches them again while the server %s', async (_, failure) => {
    fetchMock.mockImplementation(failure);
    const store = useUserStore();
    await expect(store.getUserSettings()).resolves.toBe(false);

    await vi.advanceTimersByTimeAsync(5_000);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    // Each wait is twice the last
    await vi.advanceTimersByTimeAsync(9_999);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    fetchMock.mockResolvedValue(response(200, stored));
    await vi.advanceTimersByTimeAsync(1);
    expect(store.userSettings).toEqual(stored);

    await vi.advanceTimersByTimeAsync(600_000);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('never waits longer than a minute', async () => {
    fetchMock.mockResolvedValue(response(500, {}));
    await useUserStore().getUserSettings();
    await vi.advanceTimersByTimeAsync(600_000);
    fetchMock.mockClear();

    await vi.advanceTimersByTimeAsync(60_000);

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('keeps one retry pending however often the fetch fails', async () => {
    fetchMock.mockResolvedValue(response(500, {}));
    const store = useUserStore();
    await store.getUserSettings();
    await store.getUserSettings();
    fetchMock.mockClear();

    await vi.advanceTimersByTimeAsync(5_000);

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('stops trying once the user logs out', async () => {
    fetchMock.mockResolvedValue(response(500, {}));
    const store = useUserStore();
    await store.getUserSettings();
    store._clearToken();
    fetchMock.mockClear();

    await vi.advanceTimersByTimeAsync(600_000);

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('ignores an answer which arrives after the session has ended', async () => {
    let answer!: (value: unknown) => void;
    fetchMock.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const store = useUserStore();
    const fetched = store.getUserSettings();

    store._clearToken();
    answer(response(200, stored));

    await expect(fetched).resolves.toBe(false);
    expect(store.userSettings).toEqual({});
  });

  it('drops the pending retry, and starts the waits again, once a fetch succeeds', async () => {
    fetchMock.mockResolvedValue(response(500, {}));
    const store = useUserStore();
    await store.getUserSettings();
    await vi.advanceTimersByTimeAsync(5_000);

    fetchMock.mockResolvedValue(response(200, stored));
    await store.getUserSettings();
    fetchMock.mockClear();
    await vi.advanceTimersByTimeAsync(600_000);
    expect(fetchMock).not.toHaveBeenCalled();

    fetchMock.mockResolvedValue(response(500, {}));
    await store.getUserSettings();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('keeps retrying when an older fetch succeeds after a newer one has failed', async () => {
    let answer!: (value: unknown) => void;
    fetchMock.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    fetchMock.mockResolvedValue(response(500, {}));
    const store = useUserStore();
    const older = store.getUserSettings();
    await store.getUserSettings();

    answer(response(200, stored));
    await older;
    fetchMock.mockClear();
    await vi.advanceTimersByTimeAsync(5_000);

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('schedules no retry for a fetch which fails after logout', async () => {
    let answer!: (value: unknown) => void;
    fetchMock.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const store = useUserStore();
    const fetched = store.getUserSettings();

    store._clearToken();
    // Signed in again by the time the answer arrives, so the token is no guard
    store.authToken = 'another';
    answer(response(500, {}));
    await fetched;
    fetchMock.mockClear();
    await vi.advanceTimersByTimeAsync(600_000);

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('logs in when only the settings cannot be fetched, and tries them again', async () => {
    let settingsFail = true;
    fetchMock.mockImplementation((url: string) => {
      if (url.includes('/auth/login')) return Promise.resolve(response(200, {}));
      if (url.includes('/user/settings') && settingsFail) {
        return Promise.reject(new TypeError('offline'));
      }
      return Promise.resolve(response(200, stored));
    });
    const store = useUserStore();

    await expect(store.login('admin', 'password')).resolves.toBe(true);

    settingsFail = false;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(store.userSettings).toEqual(stored);
    store._stopTokenRefresh();
  });

  it('ignores an older answer which arrives after a newer one', async () => {
    let answer!: (value: unknown) => void;
    fetchMock.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    fetchMock.mockResolvedValue(response(200, stored));
    const store = useUserStore();
    const older = store.getUserSettings();
    await store.getUserSettings();

    answer(response(200, { show_current_cue_footer: true }));

    await expect(older).resolves.toBe(true);
    expect(store.userSettings).toEqual(stored);
  });
});
