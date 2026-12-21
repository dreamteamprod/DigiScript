import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { BTable } from 'bootstrap-vue-next';
import ConfigScenes from './ConfigScenes.vue';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import type { Act, Scene } from '@/types/api/show';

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

async function listedScenes(acts: Act[], scenes: Scene[]): Promise<string[]> {
  const showStore = useShowStore();
  useSystemStore().currentShow = { id: 1, first_act_id: acts[0].id } as never;
  showStore.actList = acts;
  showStore.sceneList = scenes;
  vi.spyOn(showStore, 'getActList').mockResolvedValue(true);
  vi.spyOn(showStore, 'getSceneList').mockResolvedValue(true);

  // The real table, so that rows come from the component's own items. Other Bootstrap
  // components are left unresolved, as nothing here depends on them.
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
      [act(1, 11, 2), act(2, 21)],
      [scene(21, 2), scene(11, 1, 12), scene(12, 1)]
    );

    expect(names).toEqual(['Scene 11', 'Scene 12', 'Scene 21']);
  });

  it('lists a scene once when a chain runs into another act', async () => {
    const names = await listedScenes(
      [act(1, 11, 2), act(2, 22)],
      [scene(11, 1, 21), scene(21, 2), scene(22, 2)]
    );

    expect(names).toEqual(['Scene 11', 'Scene 21', 'Scene 22']);
  });

  it('stops when the chain loops back on itself', async () => {
    const names = await listedScenes([act(1, 11)], [scene(11, 1, 12), scene(12, 1, 11)]);

    expect(names).toEqual(['Scene 11', 'Scene 12']);
  });
});
