import { describe, it, expect, beforeEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useStatsTable } from './useStatsTable';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { loopedActs, loopedScenes } from '@/js/chainTestUtils';

describe('useStatsTable', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('lists each act and scene once when their chains loop', () => {
    const acts = loopedActs();
    acts[0].first_scene = 11;
    const showStore = useShowStore();
    useSystemStore().currentShow = { id: 1, first_act_id: 1 } as never;
    showStore.actList = acts;
    showStore.sceneList = loopedScenes();

    const { sortedActs, sortedScenes } = useStatsTable();

    expect(sortedActs.value.map((a) => a.id)).toEqual([1, 2, 3]);
    expect(sortedScenes.value.map((s) => s.id)).toEqual([11, 12, 13]);
  });
});
