/* eslint-disable vue/one-component-per-file -- small inline stubs */
import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { defineComponent, h } from 'vue';
import ConfigCues from './ConfigCues.vue';
import { passthrough } from '@/components/show/config/script/testStubs';
import { toast } from '@/js/toast';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import type { CountChip } from '@/js/cueCounts';

// Records what the page asks the Cue Types tab to do.
const startNew = vi.fn();
const openImport = vi.fn();
const TypesTabStub = defineComponent({
  setup(_, { expose }) {
    expose({ startNew, openImport });
    return () => h('div', { class: 'types-tab' });
  },
});

// Records what the page asks the script editor to do.
const showCue = vi.fn();
const EditorStub = defineComponent({
  emits: ['new-type', 'import'],
  setup(_, { expose }) {
    expose({ showCue });
    return () => h('div', { class: 'editor' });
  },
});

// Stands in for the counts, taking the one prop and sending the two events.
const CountsStub = defineComponent({
  props: { active: { type: Boolean, default: false } },
  emits: ['go-to', 'open-cue'],
  setup() {
    return () => h('div', { class: 'counts' });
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

vi.mock('@/js/toast', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const push = vi.fn();
// The stores import the real router, so only what this page uses is replaced.
vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRouter: () => ({ push }),
}));

function mountView() {
  return mount(ConfigCues, {
    global: {
      stubs: {
        CueEditor: EditorStub,
        CueCountStats: CountsStub,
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

type Wrapper = ReturnType<typeof mountView>;

const tabIndex = (w: Wrapper) => w.findComponent(TabsStub).props('index');
const showTab = (w: Wrapper, index: number) =>
  w.findComponent(TabsStub).vm.$emit('update:index', index);
const counts = (w: Wrapper) => w.findComponent(CountsStub);

describe('ConfigCues', () => {
  enableAutoUnmount(afterEach);

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    vi.spyOn(useShowStore(), 'getCueTypes').mockResolvedValue(true);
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
    expect(w.find('section[data-title="Cue Counts"] .counts').exists()).toBe(true);
  });

  describe('hand-off from the Script Cues empty state', () => {
    it('a suggested type opens the Cue Types tab and the new type panel, filled in', async () => {
      const w = mountView();
      const suggestion = { prefix: 'LX', description: 'Lighting', colour: '#ffd23f' };

      w.findComponent(EditorStub).vm.$emit('new-type', suggestion);
      await flushPromises();

      expect(tabIndex(w)).toBe(1);
      expect(startNew).toHaveBeenCalledTimes(1);
      expect(startNew).toHaveBeenCalledWith(suggestion);
    });

    it('"New Cue Type" with no suggestion opens the panel empty', async () => {
      const w = mountView();

      w.findComponent(EditorStub).vm.$emit('new-type', null);
      await flushPromises();

      expect(tabIndex(w)).toBe(1);
      expect(startNew).toHaveBeenCalledWith(null);
    });

    it('"Import from Another Show" opens the Cue Types tab and the import dialog', async () => {
      const w = mountView();

      w.findComponent(EditorStub).vm.$emit('import');
      await flushPromises();

      expect(tabIndex(w)).toBe(1);
      expect(openImport).toHaveBeenCalledTimes(1);
      expect(startNew).not.toHaveBeenCalled();
    });
  });

  describe('Cue Counts', () => {
    it('tells the counts when their tab is showing', async () => {
      const w = mountView();
      expect(counts(w).props('active')).toBe(false);

      await showTab(w, 2);
      expect(counts(w).props('active')).toBe(true);

      await showTab(w, 0);
      expect(counts(w).props('active')).toBe(false);
    });

    it('goes to the Cue Types tab, the Script Cues tab and Acts & Scenes from the empty states', async () => {
      const w = mountView();
      await showTab(w, 2);

      counts(w).vm.$emit('go-to', 'types');
      await flushPromises();
      expect(tabIndex(w)).toBe(1);

      await showTab(w, 2);
      counts(w).vm.$emit('go-to', 'script');
      await flushPromises();
      expect(tabIndex(w)).toBe(0);

      counts(w).vm.$emit('go-to', 'acts');
      await flushPromises();
      expect(push).toHaveBeenCalledWith({ name: 'show-config-acts-scenes' });
    });

    describe('opening a counted cue in the script', () => {
      const LX = { id: 1, show_id: 1, prefix: 'LX', description: 'Lighting', colour: '#ffd23f' };
      const chip = (over: Partial<CountChip> = {}): CountChip => ({
        key: 'cue_5',
        cues: [
          {
            id: 5,
            cue_type_id: 1,
            ident: '14',
            group_id: null,
            sort_order: null,
            line_position: 0,
          },
        ],
        group: null,
        lineId: 30,
        page: 4,
        ...over,
      });

      beforeEach(() => {
        useShowStore().cueTypes = [LX];
        useScriptStore().linePositions = {
          '30': { page: 4, index: 2, act_id: 1, scene_id: 7 },
        };
      });

      it('shows the Script Cues tab first, then opens the cue’s line', async () => {
        const w = mountView();
        await showTab(w, 2);

        counts(w).vm.$emit('open-cue', chip(), { setFilter: true });
        await flushPromises();

        expect(tabIndex(w)).toBe(0);
        expect(showCue).toHaveBeenCalledTimes(1);
        expect(showCue).toHaveBeenCalledWith(
          {
            cue: { id: 5, ident: '14', cue_type_id: 1 },
            cue_type: LX,
            location: { page: 4, line_id: 30, act_id: 1, scene_id: 7 },
          },
          { setFilter: true }
        );
      });

      it('passes on that the filter is to be left alone for a chosen cue', async () => {
        const w = mountView();

        counts(w).vm.$emit('open-cue', chip(), { setFilter: false });
        await flushPromises();

        expect(showCue.mock.calls[0][1]).toEqual({ setFilter: false });
      });

      it('takes the first cue of a group chip, and its line’s page', async () => {
        const w = mountView();
        const first = chip().cues[0];
        const group = chip({
          key: 'group_9',
          group: { id: 9, cue_type_id: 1, label_override: null },
          cues: [first, { ...first, id: 6, ident: '15' }],
          page: null,
        });

        counts(w).vm.$emit('open-cue', group, { setFilter: false });
        await flushPromises();

        const [match] = showCue.mock.calls[0];
        expect(match.cue.id).toBe(5);
        expect(match.location.page).toBeNull();
      });

      it('copes with a line whose position is not known', async () => {
        useScriptStore().linePositions = {};
        const w = mountView();

        counts(w).vm.$emit('open-cue', chip(), { setFilter: false });
        await flushPromises();

        expect(showCue.mock.calls[0][0].location).toEqual({
          page: 4,
          line_id: 30,
          act_id: null,
          scene_id: null,
        });
      });

      it('says so, and stays on the counts, for a cue whose type has gone', async () => {
        useShowStore().cueTypes = [];
        const w = mountView();
        await showTab(w, 2);

        counts(w).vm.$emit('open-cue', chip(), { setFilter: true });
        await flushPromises();

        expect(showCue).not.toHaveBeenCalled();
        expect(tabIndex(w)).toBe(2);
        expect(toast.error).toHaveBeenCalledWith('That cue type no longer exists.');
      });
    });
  });
});
