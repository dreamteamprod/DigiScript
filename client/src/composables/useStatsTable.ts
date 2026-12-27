import { computed } from 'vue';
import { useSystemStore } from '@/stores/system';
import { useShowStore } from '@/stores/show';
import { walkChain } from '@/js/chainUtils';
import type { Act, Scene } from '@/types/api/show';

function getHeaderName(sceneId: number): string {
  return `head(${sceneId})`;
}

function getCellName(sceneId: number): string {
  return `cell(${sceneId})`;
}

export function useStatsTable() {
  const systemStore = useSystemStore();
  const showStore = useShowStore();

  const sortedActs = computed((): Act[] => {
    const firstActId = systemStore.currentShow?.first_act_id;
    if (firstActId == null) return [];
    return walkChain(showStore.actById(firstActId), (act) => showStore.actById(act.next_act));
  });

  const sortedScenes = computed((): Scene[] => {
    if (sortedActs.value[0]?.first_scene == null) return [];
    return sortedActs.value.flatMap((act) =>
      walkChain(showStore.sceneById(act.first_scene), (scene) =>
        showStore.sceneById(scene.next_scene)
      )
    );
  });

  function numScenesPerAct(actId: number): number {
    return sortedScenes.value.filter((scene) => scene.act === actId).length;
  }

  return { sortedActs, sortedScenes, numScenesPerAct, getHeaderName, getCellName };
}
