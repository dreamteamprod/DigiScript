<template>
  <BContainer class="mx-0" fluid>
    <BRow>
      <BCol>
        <BTabs v-model:index="activeTab" content-class="mt-3">
          <BTab title="Script Cues">
            <CueEditor @new-type="openNewTypeFromSuggestion" @import="openImportFromEmptyState" />
          </BTab>
          <BTab title="Cue Types">
            <CueTypesTab ref="typesTab" />
          </BTab>
          <BTab title="Cue Counts">
            <CueCountStats />
          </BTab>
        </BTabs>
      </BCol>
    </BRow>
  </BContainer>
</template>

<script setup lang="ts">
import { ref, onMounted, nextTick } from 'vue';
import { useShowStore } from '@/stores/show';
import CueCountStats from '@/components/show/config/cues/CueCountStats.vue';
import CueEditor from '@/components/show/config/cues/CueEditor.vue';
import CueTypesTab from '@/components/show/config/cues/CueTypesTab.vue';
import type { SuggestedCueType } from '@/constants/cueTypeSuggestions';

const showStore = useShowStore();

/** Tab order: 0 Script Cues, 1 Cue Types, 2 Cue Counts. */
const activeTab = ref(0);
const CUE_TYPES_TAB = 1;

const typesTab = ref<InstanceType<typeof CueTypesTab> | null>(null);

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

onMounted(async () => {
  await showStore.getCueTypes();
});
</script>
