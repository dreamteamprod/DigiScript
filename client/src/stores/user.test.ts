import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useUserStore } from './user';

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
      (store) => store.updateDefaultStageDirectionStyle(null, null),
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

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('still reports the save as successful, and warns that the list is stale', async () => {
    fetchMock
      .mockResolvedValueOnce(response(200, {}))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await expect(useUserStore().addCueColourOverride({})).resolves.toBe(true);
    expect(toast.success).toHaveBeenCalledWith('Added new cue colour override!');
    expect(toast.warning).toHaveBeenCalledWith(
      'Your change was saved, but the list could not be refreshed'
    );
  });
});
