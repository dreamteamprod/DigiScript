import { describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import ConfigShow from './ConfigShow.vue';
import { passthrough } from '@/components/show/config/script/testStubs';
import { useSystemStore } from '@/stores/system';
import { useShowStore } from '@/stores/show';

function mountView() {
  return mount(ConfigShow, {
    global: {
      stubs: {
        BContainer: passthrough('div'),
        BRow: passthrough('div'),
        BCol: passthrough('div'),
        BButton: passthrough('button'),
        BModal: true,
        BTableSimple: true,
        BTbody: true,
        BTr: true,
        BTh: true,
        BTd: true,
        BForm: true,
        BFormGroup: true,
        BFormInput: true,
        BFormSelect: true,
        BFormInvalidFeedback: true,
      },
    },
  });
}

describe('ConfigShow', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    const systemStore = useSystemStore();
    vi.spyOn(systemStore, 'getShowDetails').mockResolvedValue(true);
    vi.spyOn(systemStore, 'isShowEditor', 'get').mockReturnValue(true);
    vi.spyOn(useShowStore(), 'getActList').mockResolvedValue(undefined as never);
  });

  it('stops the show being edited while a session is live', async () => {
    const wrapper = mountView();
    const button = () => wrapper.get('button');
    expect(button().attributes('disabled')).toBeUndefined();
    expect(wrapper.text()).not.toContain('during a live session');

    useShowStore().currentSession = { id: 1 } as never;
    await nextTick();

    expect(button().attributes('disabled')).toBeDefined();
    expect(wrapper.text()).toContain('during a live session');
  });
});
