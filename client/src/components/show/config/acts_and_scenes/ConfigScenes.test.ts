import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { BTable } from 'bootstrap-vue-next';
import ConfigScenes from './ConfigScenes.vue';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import type { Act, Scene } from '@/types/api/show';
import { loopedActs } from '@/js/chainTestUtils';

enableAutoUnmount(afterEach);

const act = (id: number, first: number | null, next: number | null = null): Act => ({
  id,
  show_id: 1,
  name: `Act ${id}`,
  interval_after: false,
  first_scene: first,
  next_act: next,
  previous_act: null,
});
const scene = (id: number, actId: number, next: number | null = null): Scene => ({
  id,
  show_id: 1,
  act: actId,
  name: `Scene ${id}`,
  next_scene: next,
  previous_scene: null,
});

async function listedScenes(
  acts: Act[],
  scenes: Scene[],
  firstActId = acts[0].id
): Promise<string[]> {
  const showStore = useShowStore();
  useSystemStore().currentShow = { id: 1, first_act_id: firstActId } as never;
  showStore.actList = acts;
  showStore.sceneList = scenes;
  vi.spyOn(showStore, 'getActList').mockResolvedValue(true);
  vi.spyOn(showStore, 'getSceneList').mockResolvedValue(true);

  // The real table, so that rows come from the component's own items. Other Bootstrap
  // components which the component doesn't import itself are left unresolved, as nothing
  // here depends on them.
  const wrapper = mount(ConfigScenes, { global: { components: { BTable } } });
  await flushPromises();
  return wrapper.findAll('#scene-table tbody tr').map((row) => row.find('td').text());
}

describe('ConfigScenes scene table', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('lists the first-scene chain in order, then the unlinked scenes, each once', async () => {
    const names = await listedScenes([act(1, 12)], [scene(11, 1), scene(12, 1, 13), scene(13, 1)]);

    expect(names).toEqual(['Scene 12', 'Scene 13', 'Scene 11']);
  });

  it('lists each scene once across several acts, in act order', async () => {
    const names = await listedScenes(
      // Listed out of order, so only following next_act from the first act puts act 1 first.
      [act(3, 31), act(2, 21, 3), act(1, 11, 2)],
      [scene(31, 3), scene(21, 2), scene(11, 1, 12), scene(12, 1)],
      1
    );

    expect(names).toEqual(['Scene 11', 'Scene 12', 'Scene 21', 'Scene 31']);
  });

  it('lists a scene once when a chain runs into another act', async () => {
    const names = await listedScenes(
      [act(1, 11, 2), act(2, 22)],
      [scene(11, 1, 21), scene(21, 2), scene(22, 2)]
    );

    expect(names).toEqual(['Scene 11', 'Scene 21', 'Scene 22']);
  });

  it('stops when the chain loops back on itself', async () => {
    const looped = [scene(11, 1, 12), scene(12, 1, 11)];
    // A walk which never stops is synchronous, so Vitest's timeout couldn't interrupt it.
    let reads = 0;
    Object.defineProperty(looped[0], 'next_scene', {
      get: () => {
        if (++reads > 100) throw new Error('the scene chain walk did not stop');
        return 12;
      },
    });

    const names = await listedScenes([act(1, 11)], looped);

    expect(names).toEqual(['Scene 11', 'Scene 12']);
  });
});

describe('ConfigScenes act order', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('stops when the act chain loops back on itself', async () => {
    const names = await listedScenes(loopedActs(), [scene(21, 2), scene(31, 3)]);

    expect(names).toEqual(['Scene 21', 'Scene 31']);
  });
});

describe('ConfigScenes previous scene validator', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('accepts a chain which does not loop', async () => {
    const showStore = useShowStore();
    showStore.sceneList = [scene(11, 1), { ...scene(12, 1), previous_scene: 11 }, scene(13, 1)];
    vi.spyOn(showStore, 'getActList').mockResolvedValue(true);
    vi.spyOn(showStore, 'getSceneList').mockResolvedValue(true);
    const wrapper = mount(ConfigScenes, { global: { components: { BTable } } });
    await flushPromises();
    const vm = wrapper.vm as unknown as {
      editFormState: { scene_id: number; previous_scene_id: number };
      editV$: { editFormState: { previous_scene_id: { $invalid: boolean } } };
    };

    vm.editFormState.scene_id = 13;
    vm.editFormState.previous_scene_id = 12;

    expect(vm.editV$.editFormState.previous_scene_id.$invalid).toBe(false);
  });

  it('rejects a chain which loops without reaching the edited scene', async () => {
    const showStore = useShowStore();
    let reads = 0;
    const looped = [scene(11, 1), scene(12, 1)];
    looped.forEach((entry, index) =>
      // A walk which never stops is synchronous, so Vitest's timeout couldn't interrupt it.
      Object.defineProperty(entry, 'previous_scene', {
        get: () => {
          if (++reads > 100) throw new Error('the scene chain walk did not stop');
          return looped[1 - index].id;
        },
      })
    );
    showStore.sceneList = [...looped, scene(13, 1)];
    vi.spyOn(showStore, 'getActList').mockResolvedValue(true);
    vi.spyOn(showStore, 'getSceneList').mockResolvedValue(true);
    const wrapper = mount(ConfigScenes, { global: { components: { BTable } } });
    await flushPromises();
    const vm = wrapper.vm as unknown as {
      editFormState: { scene_id: number; previous_scene_id: number };
      editV$: { editFormState: { previous_scene_id: { $invalid: boolean } } };
    };

    vm.editFormState.scene_id = 13;
    vm.editFormState.previous_scene_id = 11;

    expect(vm.editV$.editFormState.previous_scene_id.$invalid).toBe(true);
  });
});
