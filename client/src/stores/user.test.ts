import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useUserStore } from './user';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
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
      (store) => store.addStageDirectionStyleOverride({}),
      'Unable to add new stage direction style override',
    ],
    [
      'updateStageDirectionStyleOverride',
      (store) => store.updateStageDirectionStyleOverride({}),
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
    // The override endpoints send no body with a 403
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 403 }));

    await expect(save(useUserStore())).resolves.toBe(false);
    expect(toast.error).toHaveBeenCalledWith(fallback);
  });
});
