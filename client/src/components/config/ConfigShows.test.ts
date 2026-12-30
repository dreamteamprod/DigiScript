import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { BAlert, BButton } from 'bootstrap-vue-next';
import ConfigShows from './ConfigShows.vue';
import { toast } from '@/js/toast';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import type { Show } from '@/types/api/show';
import type { ShowSession } from '@/types/api/session';

vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: vi.fn().mockResolvedValue(true) }),
}));

vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

enableAutoUnmount(afterEach);

describe('ConfigShows new show', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.spyOn(useSystemStore(), 'getAvailableShows').mockResolvedValue(true);
    vi.spyOn(useShowStore(), 'getScriptModes').mockResolvedValue(undefined);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('says why the server refused to create the show', async () => {
    const message = 'Cannot change show while a script draft is active';
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: false, status: 409, json: async () => ({ message }) })
    );
    const wrapper = mount(ConfigShows);
    const vm = wrapper.vm as unknown as {
      formState: { name: string; start: string; end: string; script_mode: number };
      submit: (load: boolean) => Promise<void>;
    };
    Object.assign(vm.formState, {
      name: 'New',
      start: '2026-01-01',
      end: '2026-01-02',
      script_mode: 1,
    });

    await vm.submit(true);

    expect(toast.error).toHaveBeenCalledWith(message);
  });
});

describe('ConfigShows load and delete', () => {
  const show = { id: 2, name: 'Other' } as Show;

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.spyOn(useSystemStore(), 'getAvailableShows').mockResolvedValue(true);
    vi.spyOn(useShowStore(), 'getScriptModes').mockResolvedValue(undefined);
    useSystemStore().$patch({ availableShows: [show] });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each(['loadShow', 'deleteShow'] as const)('says why the server refused %s', async (action) => {
    const message = 'Current session in progress';
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: false, status: 409, json: async () => ({ message }) })
    );
    const wrapper = mount(ConfigShows);
    const vm = wrapper.vm as unknown as Record<typeof action, (show: Show) => Promise<void>>;

    await vm[action](show);

    expect(toast.error).toHaveBeenCalledWith(message);
  });

  it('disables loading and deleting during a live session', async () => {
    // Components are auto-imported by the build, not by Vitest, so the ones under test
    // have to be given to it
    const wrapper = mount(ConfigShows, {
      global: {
        components: { BAlert, BButton },
        stubs: {
          BTable: { template: '<div><slot name="cell(btn)" :item="{ id: 2 }" /></div>' },
          BContainer: { template: '<div><slot /></div>' },
          BRow: { template: '<div><slot /></div>' },
          BCol: { template: '<div><slot /></div>' },
          BButtonGroup: { template: '<div><slot /></div>' },
        },
      },
    });
    await flushPromises();
    const buttons = () =>
      wrapper
        .findAll('button')
        .filter((b) => ['Load Show', 'Delete'].includes(b.text()))
        .map((b) => b.attributes('disabled') !== undefined);
    expect(buttons()).toEqual([false, false]);

    useShowStore().$patch({ currentSession: { id: 1 } as ShowSession });
    await flushPromises();

    expect(buttons()).toEqual([true, true]);
    expect(wrapper.text()).toContain("can't be loaded or deleted during a live session");
  });
});
