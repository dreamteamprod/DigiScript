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

  it('shows what the server holds once a save has been reloaded', async () => {
    let server = { ...stored };
    useUserStore().userSettings = { ...server };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        if (init?.method === 'PATCH') server = { ...server, ...JSON.parse(init.body as string) };
        return { ok: true, json: async () => ({ ...server }) };
      })
    );
    const wrapper = mount(UserSettingsConfig);
    await flushPromises();
    const vm = wrapper.vm as unknown as Vm;

    server.console_log_level = 'ERROR'; // changed elsewhere
    vm.state.script_auto_save_interval = 20;
    await wrapper.find('bform').trigger('submit');
    await flushPromises();

    expect(vm.state.console_log_level).toBe('ERROR');
    expect(vm.state.script_auto_save_interval).toBe(20);
  });

  it('copes with a reload after a save which cannot reach the server', async () => {
    useUserStore().userSettings = { ...stored };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        if (init?.method === 'PATCH') return { ok: true };
        throw new TypeError('offline');
      })
    );
    const errorHandler = vi.fn();
    const wrapper = mount(UserSettingsConfig, { global: { config: { errorHandler } } });
    await flushPromises();

    (wrapper.vm as unknown as Vm).state.script_auto_save_interval = 20;
    await wrapper.find('bform').trigger('submit');
    await flushPromises();

    expect(errorHandler).not.toHaveBeenCalled();
  });

  it('resets to the last saved values, even if they could not be reloaded', async () => {
    const { wrapper, state, submit, sentBodies } = await mountWithSettings(true, false);
    const vm = wrapper.vm as unknown as Vm;
    state.script_auto_save_interval = 20;
    await submit();

    vm.state.cue_position_right = false;
    await wrapper.find('bform').trigger('reset');
    await flushPromises();

    expect(vm.state.script_auto_save_interval).toBe(20);
    expect(vm.state.cue_position_right).toBe(true);

    // An edit made after a reset still counts as a change
    vm.state.character_mru_sort = true;
    await submit();
    expect(sentBodies()[1]).toEqual({ character_mru_sort: true });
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
    expect(toast.error).toHaveBeenCalledWith('Unable to load your settings');
    expect(wrapper.find('bbutton').attributes('disabled')).toBe('false');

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
    expect(wrapper.find('bform').exists()).toBe(false);
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toEqual([]);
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

  async function refetch(changes: Record<string, unknown>) {
    const userStore = useUserStore();
    userStore.userSettings = { ...userStore.userSettings, ...changes };
    await flushPromises();
  }

  it('keeps unsubmitted edits, and updates the other fields, on a refetch', async () => {
    const { wrapper, submit, sentBodies } = await mountWithSettings();
    const vm = wrapper.vm as unknown as Vm;
    vm.state.script_auto_save_interval = 20;

    await refetch({ table_page_sizes: { config_cast: 10 }, console_log_level: 'DEBUG' });

    expect(vm.state.script_auto_save_interval).toBe(20);
    expect(vm.state.console_log_level).toBe('DEBUG');
    await submit();
    expect(sentBodies()).toEqual([{ script_auto_save_interval: 20 }]);
  });

  it('keeps an edit to a field changed elsewhere, and resets to the newer value', async () => {
    const { wrapper } = await mountWithSettings();
    const vm = wrapper.vm as unknown as Vm;
    vm.state.script_auto_save_interval = 20;

    await refetch({ script_auto_save_interval: 30 });
    expect(vm.state.script_auto_save_interval).toBe(20);

    await wrapper.find('bform').trigger('reset');
    expect(vm.state.script_auto_save_interval).toBe(30);
  });

  it('discards unsubmitted edits when the settings are cleared', async () => {
    const { userStore, wrapper } = await mountWithSettings();
    const vm = wrapper.vm as unknown as Vm;
    vm.state.script_auto_save_interval = 20;

    userStore.userSettings = {};
    await flushPromises();
    userStore.userSettings = { ...stored };
    await flushPromises();

    expect(vm.state.script_auto_save_interval).toBe(15);
  });

  // The server sends the websocket message before it answers the save
  it('keeps an edit made while saving, when the refetch arrives first', async () => {
    const { userStore, wrapper, submit, sentBodies } = await mountWithSettings();
    const vm = wrapper.vm as unknown as Vm;
    let answer!: () => void;
    vi.mocked(fetch).mockImplementationOnce(
      () => new Promise<Response>((resolve) => (answer = () => resolve({ ok: true } as Response)))
    );
    vm.state.script_auto_save_interval = 20;
    await submit();

    vm.state.character_mru_sort = true;
    await refetch({ script_auto_save_interval: 20 });
    answer();
    await flushPromises();

    expect(userStore.userSettings.script_auto_save_interval).toBe(20);
    expect(vm.state.script_auto_save_interval).toBe(20);
    expect(vm.state.character_mru_sort).toBe(true);
    await submit();
    expect(sentBodies().at(-1)).toEqual({ character_mru_sort: true });
  });

  /** Makes the next save wait to be answered. */
  function holdNextSave() {
    let answer!: (ok?: boolean) => void;
    vi.mocked(fetch).mockImplementationOnce(
      () =>
        new Promise<Response>((resolve) => (answer = (ok = true) => resolve({ ok } as Response)))
    );
    return async (ok?: boolean) => {
      answer(ok);
      await flushPromises();
    };
  }

  it('keeps a change back to the old value made while saving', async () => {
    const { wrapper, submit, sentBodies } = await mountWithSettings();
    const vm = wrapper.vm as unknown as Vm;
    const answer = holdNextSave();
    vm.state.script_auto_save_interval = 20;
    await submit();

    vm.state.script_auto_save_interval = 15;
    await refetch({ script_auto_save_interval: 20 });
    await answer();

    expect(vm.state.script_auto_save_interval).toBe(15);
    await submit();
    expect(sentBodies().at(-1)).toEqual({ script_auto_save_interval: 15 });
  });

  it('sends one save at a time', async () => {
    const { wrapper, submit, sentBodies } = await mountWithSettings();
    const answer = holdNextSave();
    (wrapper.vm as unknown as Vm).state.script_auto_save_interval = 20;

    await submit();
    const disabled = () => wrapper.findAll('bbutton').map((b) => b.attributes('disabled'));
    expect(disabled()).toEqual(['true', 'true']);
    await submit();
    await answer(false);
    expect(disabled()).not.toContain('true');

    expect(sentBodies()).toHaveLength(1);
    await submit();
    expect(sentBodies()).toHaveLength(2);
  });

  it('keeps the validation error of an edit made while saving', async () => {
    const { wrapper, submit } = await mountWithSettings();
    const vm = wrapper.vm as unknown as Vm & { v$: { $errors: unknown[] } };
    const answer = holdNextSave();
    vm.state.script_auto_save_interval = 20;
    await submit();

    vm.state.script_auto_save_interval = -1;
    await flushPromises();
    await answer();

    expect(vm.v$.$errors).not.toEqual([]);
  });

  it.each([
    { outcome: 'fails', ok: false, unsaved: true },
    { outcome: 'succeeds', ok: true, unsaved: false },
  ])(
    'keeps the value being saved over an unrelated refetch, when the save $outcome',
    async ({ ok, unsaved }) => {
      const { wrapper, submit, sentBodies } = await mountWithSettings();
      const vm = wrapper.vm as unknown as Vm;
      const answer = holdNextSave();
      vm.state.script_auto_save_interval = 20;
      await submit();

      await refetch({ table_page_sizes: { config_cast: 10 } });
      expect(vm.state.script_auto_save_interval).toBe(20);
      await answer(ok);

      expect(vm.state.script_auto_save_interval).toBe(20);
      // Only a save which failed leaves the form with something to send
      const [reset] = wrapper.findAll('bbutton');
      expect(reset.attributes('disabled')).toBe(String(!unsaved));
    }
  );
});
