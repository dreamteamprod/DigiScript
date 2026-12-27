import { afterEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises } from '@vue/test-utils';
import { useSystemStore } from './system';

const forced = vi.hoisted(() => [] as boolean[]);
vi.mock('@/router', () => ({
  default: {
    currentRoute: { value: { path: '/show-config/script' } },
    push: vi.fn(async () => {
      const { isLeaveForced } = await import('@/js/forcedLeave');
      forced.push(isLeaveForced());
    }),
  },
}));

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

describe('system store: the current show being removed', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('moves the user off the show’s pages without letting them refuse', async () => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}')));
    const store = useSystemStore();
    store.settings = {} as never;

    await store.settingsChanged();
    await flushPromises();

    expect(forced).toEqual([true]);
  });
});

describe('system store: draft edits lost as the room closed', () => {
  it('says so until the user dismisses it', async () => {
    setActivePinia(createPinia());
    const { toast } = await import('@/js/toast');
    const error = vi.spyOn(toast, 'error');

    await useSystemStore().draftEditsLost({ error: 'Changes have been lost' });

    expect(error).toHaveBeenCalledWith('Changes have been lost', {
      duration: 0,
      dismissible: true,
    });
  });
});
