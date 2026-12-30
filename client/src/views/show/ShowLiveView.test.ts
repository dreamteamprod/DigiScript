import { flushPromises, shallowMount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ShowLiveView from './ShowLiveView.vue';
import ScriptViewPane from '@/components/show/live/ScriptViewPane.vue';
import CurrentCueFooter from '@/components/show/live/CurrentCueFooter.vue';
import { useShowStore } from '@/stores/show';
import { useUserStore } from '@/stores/user';

const slot = { template: '<div><slot /></div>' };

describe('ShowLiveView current cue footer', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.spyOn(useShowStore(), 'getShowSessionData').mockResolvedValue(true);
    vi.spyOn(useShowStore(), 'getActList').mockResolvedValue(true);
  });

  it.each([
    { name: 'hidden when turned off', token: 'token', stored: false, shown: false },
    { name: 'shown until the settings load', token: 'token', stored: undefined, shown: true },
    { name: 'shown to guests', token: null, stored: undefined, shown: true },
  ])('is $name', async ({ token, stored, shown }) => {
    const userStore = useUserStore();
    userStore.authToken = token;
    userStore.userSettings = stored === undefined ? {} : { show_current_cue_footer: stored };

    const wrapper = shallowMount(ShowLiveView, {
      global: { stubs: { Splitpanes: slot, Pane: slot } },
    });
    await flushPromises();

    expect(wrapper.findComponent(CurrentCueFooter).exists()).toBe(shown);
    expect(wrapper.findComponent(ScriptViewPane).props('showCurrentCueFooter')).toBe(shown);
    wrapper.unmount();
  });
});

describe('ShowLiveView loaded session', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    useShowStore().currentSession = { id: 7 } as never;
    vi.spyOn(useShowStore(), 'getShowSessionData').mockResolvedValue(true);
    vi.spyOn(useShowStore(), 'getActList').mockResolvedValue(true);
  });

  const mount = (errorHandler?: () => void) =>
    shallowMount(ShowLiveView, {
      global: { stubs: { Splitpanes: slot, Pane: slot }, config: { errorHandler } },
    });

  it('records the session it loaded until it is left', async () => {
    useShowStore().currentSession = null;
    vi.mocked(useShowStore().getShowSessionData).mockImplementation(async () => {
      useShowStore().currentSession = { id: 7 } as never;
      return true;
    });

    const wrapper = mount();
    await flushPromises();
    expect(useShowStore().liveViewSessionId).toBe(7);

    wrapper.unmount();
    expect(useShowStore().liveViewSessionId).toBeNull();
  });

  // It is only ever set by the leader scrolling, so would otherwise outlive its session
  it('forgets where an earlier visit was following the leader to', async () => {
    useShowStore().sessionFollowData = { current_line: 'page_4_line_1' };

    const wrapper = mount();
    await flushPromises();

    expect(wrapper.findComponent(ScriptViewPane).props('sessionFollowData')).toEqual({});
    wrapper.unmount();
  });

  // So that a later reconnect can still tell if this view's session has been replaced
  it('records the session even if one of its requests fails', async () => {
    vi.mocked(useShowStore().getActList).mockRejectedValue(new TypeError('offline'));
    const failed = vi.fn();

    const wrapper = mount(failed);
    await flushPromises();

    expect(useShowStore().liveViewSessionId).toBe(7);
    expect(failed).toHaveBeenCalled();
    wrapper.unmount();
  });

  it('records nothing if it is left before it has loaded', async () => {
    let load: (answered: boolean) => void = () => {};
    vi.mocked(useShowStore().getActList).mockReturnValue(
      new Promise((resolve) => (load = resolve))
    );

    mount().unmount();
    load(true);
    await flushPromises();

    expect(useShowStore().liveViewSessionId).toBeNull();
  });
});
