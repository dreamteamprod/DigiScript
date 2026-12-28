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
  it('records the session it loaded until it is left', async () => {
    setActivePinia(createPinia());
    const showStore = useShowStore();
    vi.spyOn(showStore, 'getShowSessionData').mockImplementation(async () => {
      showStore.currentSession = { id: 7 } as never;
      return true;
    });
    vi.spyOn(showStore, 'getActList').mockResolvedValue(true);

    const wrapper = shallowMount(ShowLiveView, {
      global: { stubs: { Splitpanes: slot, Pane: slot } },
    });
    await flushPromises();
    expect(showStore.liveViewSessionId).toBe(7);

    wrapper.unmount();
    expect(showStore.liveViewSessionId).toBeNull();
  });
});
