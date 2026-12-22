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
