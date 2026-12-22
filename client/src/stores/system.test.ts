import { afterEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useSystemStore } from './system';

describe('system store: checkForUpdates', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('rejects when the check fails, so that no older result is reported', async () => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 500 })));

    await expect(useSystemStore().checkForUpdates()).rejects.toThrow('500');
  });
});

describe('system store: whether the server answered', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  describe.each(['getSettings', 'getRbacRoles'] as const)('%s', (getter) => {
    it.each([
      [403, true],
      [502, false],
    ])('after a %i resolves to %s', async (status, answered) => {
      setActivePinia(createPinia());
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status })));

      await expect(useSystemStore()[getter]()).resolves.toBe(answered);
    });
  });
});
