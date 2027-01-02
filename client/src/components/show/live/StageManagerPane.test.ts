import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, shallowMount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { defineComponent, h } from 'vue';
import StageManagerPane from './StageManagerPane.vue';
import { makeLine } from './liveViewerTestUtils';
import { layoutStubs } from '../config/script/testStubs';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useStageStore } from '@/stores/stage';

const scene = (id: number) => ({ id, name: `Scene ${id}`, act: 1 });

describe('StageManagerPane current scene', () => {
  let wrapper: VueWrapper;

  beforeEach(() => {
    setActivePinia(createPinia());
    const showStore = useShowStore();
    const stageStore = useStageStore();
    for (const action of ['getActList', 'getSceneList'] as const) {
      vi.spyOn(showStore, action).mockResolvedValue(undefined as never);
    }
    for (const action of [
      'getPropsList',
      'getSceneryList',
      'getPropsAllocations',
      'getSceneryAllocations',
      'getPropTypes',
      'getSceneryTypes',
      'getCrewList',
      'getCrewAssignments',
    ] as const) {
      vi.spyOn(stageStore, action).mockResolvedValue(undefined as never);
    }
    vi.spyOn(showStore, 'orderedScenes', 'get').mockReturnValue([1, 2, 3].map(scene) as never);
    // makeLine gives a line the scene numbered like its act
    useScriptStore().script = { 1: [makeLine(1, 1, 'One'), makeLine(2, 2, 'Two')] };
  });

  afterEach(() => {
    wrapper.unmount();
    vi.restoreAllMocks();
  });

  async function currentScene(sessionFollowData: Record<string, unknown>) {
    wrapper = shallowMount(StageManagerPane, {
      props: { sessionFollowData },
      global: {
        stubs: {
          ...layoutStubs,
          BCard: layoutStubs.BContainer,
          BCardHeader: layoutStubs.BContainer,
          BBadge: layoutStubs.BContainer,
          BCollapse: defineComponent({
            props: { modelValue: Boolean },
            setup: (props) => () =>
              h('div', { class: ['collapse-stub', { open: props.modelValue }] }),
          }),
        },
      },
    });
    await flushPromises();
    const current = wrapper.find('.current-scene .scene-title');
    return current.exists() ? current.text() : null;
  }

  // As on rejoining the live view during a session, before the leader next scrolls
  it('uses the line the session is on when no scroll has arrived', async () => {
    useShowStore().currentSession = { latest_line_ref: 'page_1_line_1' } as never;

    expect(await currentScene({})).toContain('Scene 2');
  });

  it('prefers the line the leader has since scrolled to', async () => {
    useShowStore().currentSession = { latest_line_ref: 'page_1_line_1' } as never;

    expect(await currentScene({ current_line: 'page_1_line_0' })).toContain('Scene 1');
  });

  const open = () => wrapper.findAll('.collapse-stub').map((c) => c.classes('open'));

  it('opens the current and next scenes on arrival', async () => {
    useShowStore().currentSession = { latest_line_ref: 'page_1_line_1' } as never;

    await currentScene({});

    expect(open()).toEqual([false, true, true]);
  });

  it('opens the scenes when the page arrives afterwards', async () => {
    useShowStore().currentSession = { latest_line_ref: 'page_1_line_1' } as never;
    const script = useScriptStore().script;
    useScriptStore().script = {};
    await currentScene({});
    expect(open()).toEqual([true, false, false]);

    useScriptStore().script = script;
    await flushPromises();

    expect(open()).toEqual([false, true, true]);
  });
});
