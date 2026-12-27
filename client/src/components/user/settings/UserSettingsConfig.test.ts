import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import UserSettingsConfig from './UserSettingsConfig.vue';
import { useUserStore } from '@/stores/user';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

// The backend's EDITABLE_USER_SETTINGS allowlist silently drops any field it
// doesn't recognise (logged, not errored) — a stray or re-added field such as
// the retired `preferred_ui` would be dropped there with nothing failing here.
// This test pins the wire payload shape so that kind of mismatch is caught
// on the frontend instead.
describe('UserSettingsConfig', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const stored = {
    enable_script_auto_save: true,
    script_auto_save_interval: 15,
    cue_position_right: true,
    script_text_alignment: 2,
    console_log_level: 'WARN',
    character_mru_sort: false,
    character_combined_dropdown: false,
    table_page_sizes: { config_cast: 50 },
    default_sd_text_colour: null,
    default_sd_background_colour: null,
    show_current_cue_footer: true,
  };

  type Vm = { state: Record<string, unknown> };

  async function mountWithSettings(patchOk = true, reloadOk = true) {
    const userStore = useUserStore();
    userStore.userSettings = { ...stored };
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => ({
      ok: init?.method === 'PATCH' ? patchOk : reloadOk,
      json: async () => userStore.userSettings,
    }));
    vi.stubGlobal('fetch', fetchMock);
    const wrapper = mount(UserSettingsConfig);
    await flushPromises();
    const { state } = wrapper.vm as unknown as Vm;
    // BForm doesn't resolve in this unit-test environment (no BVN resolver registered),
    // so it renders as a literal <bform> custom element rather than a real <form>.
    const submit = async () => {
      await wrapper.find('bform').trigger('submit');
      await flushPromises();
    };
    const sentBodies = () =>
      fetchMock.mock.calls
        .filter(([, init]) => init?.method === 'PATCH')
        .map(([, init]) => JSON.parse(init!.body as string));
    return { userStore, wrapper, state, submit, sentBodies };
  }

  // The page sizes and colours are saved from elsewhere, so sending them back could
  // overwrite a newer value
  it('PATCHes no more than the fields the form edits', async () => {
    const { wrapper, submit, sentBodies } = await mountWithSettings();
    const changed = {
      enable_script_auto_save: false,
      script_auto_save_interval: 20,
      cue_position_right: false,
      script_text_alignment: 1,
      console_log_level: 'DEBUG',
      character_mru_sort: true,
      character_combined_dropdown: true,
      show_current_cue_footer: false,
    };

    Object.assign((wrapper.vm as unknown as Vm).state, changed);
    await submit();

    expect(sentBodies()).toEqual([changed]);
  });

  it('PATCHes only the fields the user changed, even after a refetch', async () => {
    const { userStore, wrapper, submit, sentBodies } = await mountWithSettings();
    userStore.userSettings = { ...userStore.userSettings, script_auto_save_interval: 20 };
    await flushPromises();

    (wrapper.vm as unknown as Vm).state.cue_position_right = false;
    await submit();

    expect(sentBodies()).toEqual([{ cue_position_right: false }]);
  });

  it('can change a saved value back when the settings cannot be reloaded', async () => {
    const { wrapper, submit, sentBodies } = await mountWithSettings(true, false);
    const vm = wrapper.vm as unknown as Vm;

    vm.state.script_auto_save_interval = 20;
    await submit();
    vm.state.script_auto_save_interval = 15;
    await submit();

    expect(sentBodies()).toEqual([
      { script_auto_save_interval: 20 },
      { script_auto_save_interval: 15 },
    ]);
  });

  it('sends a change again when saving it failed', async () => {
    const { state, submit, sentBodies } = await mountWithSettings(false);

    state.script_auto_save_interval = 20;
    await submit();
    await submit();

    expect(sentBodies()).toEqual([
      { script_auto_save_interval: 20 },
      { script_auto_save_interval: 20 },
    ]);
  });

  it.each([
    ['refuses', () => Promise.resolve({ ok: false, status: 500 })],
    ['cannot be reached', () => Promise.reject(new TypeError('offline'))],
  ])('offers a retry, and no form, while the server %s', async (_, failure) => {
    const fetchMock = vi.fn(failure);
    vi.stubGlobal('fetch', fetchMock);
    const wrapper = mount(UserSettingsConfig);
    await flushPromises();
    expect(wrapper.find('bform').exists()).toBe(false);

    await wrapper.find('bbutton').trigger('click');
    await flushPromises();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(wrapper.find('bform').exists()).toBe(false);

    fetchMock.mockResolvedValue({ ok: true, json: async () => stored } as never);
    await wrapper.find('bbutton').trigger('click');
    await flushPromises();

    expect(wrapper.find('bform').exists()).toBe(true);
    expect((wrapper.vm as unknown as Vm).state.script_auto_save_interval).toBe(15);
  });

  it('does not overwrite stored settings with its defaults when they failed to load', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 500 });
    vi.stubGlobal('fetch', fetchMock);
    await useUserStore().getUserSettings();

    const wrapper = mount(UserSettingsConfig);
    await flushPromises();
    // The user changes one field and saves, if the form lets them
    if (wrapper.find('bform').exists()) {
      const vm = wrapper.vm as unknown as { state: { script_auto_save_interval: number } };
      vm.state.script_auto_save_interval = 20;
      await wrapper.find('bform').trigger('submit');
      await flushPromises();
    }

    const sent = fetchMock.mock.calls
      .filter(([, init]) => init?.method === 'PATCH')
      .flatMap(([, init]) => Object.keys(JSON.parse(init.body as string)));
    expect(sent.filter((key) => key !== 'script_auto_save_interval')).toEqual([]);
  });

  it('says so when the server cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
    useUserStore().userSettings = { script_auto_save_interval: 15 };
    const wrapper = mount(UserSettingsConfig);
    await flushPromises();

    (wrapper.vm as unknown as Vm).state.script_auto_save_interval = 20;
    await wrapper.find('bform').trigger('submit');
    await flushPromises();

    expect(toast.error).toHaveBeenCalledWith('Unable to save settings');
  });
});
