<template>
  <BContainer class="mx-0" fluid>
    <BRow>
      <BCol>
        <BTabs v-model:index="activeTab" content-class="mt-3">
          <BTab title="Script Cues">
            <CueEditor
              ref="editor"
              @new-type="openNewTypeFromSuggestion"
              @import="openImportFromEmptyState"
            />
          </BTab>
          <BTab title="Cue Types">
            <CueTypesTab ref="typesTab" />
          </BTab>
          <BTab title="Cue Counts">
            <CueCountStats
              :active="activeTab === CUE_COUNTS_TAB"
              @go-to="goTo"
              @open-cue="showCountedCue"
            />
          </BTab>
        </BTabs>
      </BCol>
    </BRow>
  </BContainer>
</template>

<script setup lang="ts">
import { ref, onMounted, nextTick } from 'vue';
import { useRouter } from 'vue-router';
import { toast } from '@/js/toast';
import { useShowStore } from '@/stores/show';
import { useScriptStore } from '@/stores/script';
import type { CountChip } from '@/js/cueCounts';
import type { FindMatch } from '@/js/cueFind';
import CueCountStats from '@/components/show/config/cues/CueCountStats.vue';
import CueEditor from '@/components/show/config/cues/CueEditor.vue';
import CueTypesTab from '@/components/show/config/cues/CueTypesTab.vue';
import type { SuggestedCueType } from '@/constants/cueTypeSuggestions';

const showStore = useShowStore();
const scriptStore = useScriptStore();
const router = useRouter();

/** Tab order: 0 Script Cues, 1 Cue Types, 2 Cue Counts. */
const activeTab = ref(0);
const SCRIPT_CUES_TAB = 0;
const CUE_TYPES_TAB = 1;
const CUE_COUNTS_TAB = 2;

const typesTab = ref<InstanceType<typeof CueTypesTab> | null>(null);
const editor = ref<InstanceType<typeof CueEditor> | null>(null);

/** A suggestion (or none) chosen on the Script Cues empty state opens the new type panel. */
async function openNewTypeFromSuggestion(suggestion: SuggestedCueType | null): Promise<void> {
  activeTab.value = CUE_TYPES_TAB;
  await nextTick();
  typesTab.value?.startNew(suggestion);
}

async function openImportFromEmptyState(): Promise<void> {
  activeTab.value = CUE_TYPES_TAB;
  await nextTick();
  typesTab.value?.openImport();
}

/** Somewhere to go from an empty state on the Cue Counts tab. */
function goTo(target: 'acts' | 'types' | 'script'): void {
  if (target === 'acts') void router.push({ name: 'show-config-acts-scenes' });
  else activeTab.value = target === 'types' ? CUE_TYPES_TAB : SCRIPT_CUES_TAB;
}

/** Open the line of a cue from the Cue Counts tab in the script, filtered to its type if asked. */
async function showCountedCue(chip: CountChip, options: { setFilter: boolean }): Promise<void> {
  const cue = chip.cues[0];
  const type = showStore.cueTypeById(cue.cue_type_id);
  if (!type) {
    toast.error('That cue type no longer exists.');
    return;
  }
  const position = scriptStore.linePositions[String(chip.lineId)];
  const match: FindMatch = {
    cue: { id: cue.id, ident: cue.ident, cue_type_id: cue.cue_type_id },
    cue_type: type,
    location: {
      page: chip.page,
      line_id: chip.lineId,
      act_id: position?.act_id ?? null,
      scene_id: position?.scene_id ?? null,
    },
  };
  // The script is shown first, so that anything it asks (such as discarding a card) is seen.
  activeTab.value = SCRIPT_CUES_TAB;
  await nextTick();
  if (!editor.value) {
    toast.error('The script could not be shown.');
    return;
  }
  await editor.value.showCue(match, options);
}

onMounted(async () => {
  await showStore.getCueTypes();
});
</script>
