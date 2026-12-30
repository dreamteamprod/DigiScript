import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, shallowMount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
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
        },
      },
    });
    await flushPromises();
    return wrapper.find('.current-scene .scene-title').text();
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
});
