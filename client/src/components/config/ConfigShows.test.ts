import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, mount } from '@vue/test-utils';
import ConfigShows from './ConfigShows.vue';
import { toast } from '@/js/toast';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';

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
