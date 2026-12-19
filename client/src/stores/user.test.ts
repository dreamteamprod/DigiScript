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
