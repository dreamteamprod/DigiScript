/* eslint-disable vue/one-component-per-file -- small inline stubs */
import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { defineComponent, h } from 'vue';
import ConfigCues from './ConfigCues.vue';
import { passthrough } from '@/components/show/config/script/testStubs';
import { useShowStore } from '@/stores/show';
import CueEditor from '@/components/show/config/cues/CueEditor.vue';

// Records what the page asks the Cue Types tab to do.
const startNew = vi.fn();
const openImport = vi.fn();
const TypesTabStub = defineComponent({
  setup(_, { expose }) {
    expose({ startNew, openImport });
    return () => h('div', { class: 'types-tab' });
  },
});

const TabsStub = defineComponent({
  props: { index: { type: Number, default: 0 } },
  emits: ['update:index'],
  setup(_, { slots }) {
    return () => h('div', slots.default?.());
  },
});

// Shows each tab's title, so the order can be checked.
const TabStub = defineComponent({
  props: { title: { type: String, default: '' } },
  setup(props, { slots }) {
    return () => h('section', { 'data-title': props.title }, slots.default?.());
  },
});

function mountView() {
  return mount(ConfigCues, {
    global: {
      stubs: {
        CueEditor: true,
        CueCountStats: true,
        CueTypesTab: TypesTabStub,
        BContainer: passthrough('div'),
        BRow: passthrough('div'),
        BCol: passthrough('div'),
        BTabs: TabsStub,
        BTab: TabStub,
      },
    },
  });
}

const tabIndex = (w: ReturnType<typeof mountView>) => w.findComponent(TabsStub).props('index');

describe('ConfigCues', () => {
  enableAutoUnmount(afterEach);

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    vi.spyOn(useShowStore(), 'getCueTypes').mockResolvedValue(undefined as never);
  });

  it('starts on the Script Cues tab and loads the cue types', async () => {
    const w = mountView();
    await flushPromises();

    expect(tabIndex(w)).toBe(0);
    expect(useShowStore().getCueTypes).toHaveBeenCalledTimes(1);
  });

  it('has the Script Cues, Cue Types and Cue Counts tabs, in that order', () => {
    const w = mountView();

    const titles = w.findAll('section[data-title]').map((t) => t.attributes('data-title'));
    expect(titles).toEqual(['Script Cues', 'Cue Types', 'Cue Counts']);
    expect(w.find('section[data-title="Cue Types"] .types-tab').exists()).toBe(true);
  });

  describe('hand-off from the Script Cues empty state', () => {
    it('a suggested type opens the Cue Types tab and the new type panel, filled in', async () => {
      const w = mountView();
      const suggestion = { prefix: 'LX', description: 'Lighting', colour: '#ffd23f' };

      w.findComponent(CueEditor).vm.$emit('new-type', suggestion);
      await flushPromises();

      expect(tabIndex(w)).toBe(1);
      expect(startNew).toHaveBeenCalledTimes(1);
      expect(startNew).toHaveBeenCalledWith(suggestion);
    });

    it('"New Cue Type" with no suggestion opens the panel empty', async () => {
      const w = mountView();

      w.findComponent(CueEditor).vm.$emit('new-type', null);
      await flushPromises();

      expect(tabIndex(w)).toBe(1);
      expect(startNew).toHaveBeenCalledWith(null);
    });

    it('"Import from Another Show" opens the Cue Types tab and the import dialog', async () => {
      const w = mountView();

      w.findComponent(CueEditor).vm.$emit('import');
      await flushPromises();

      expect(tabIndex(w)).toBe(1);
      expect(openImport).toHaveBeenCalledTimes(1);
      expect(startNew).not.toHaveBeenCalled();
    });
  });
});
