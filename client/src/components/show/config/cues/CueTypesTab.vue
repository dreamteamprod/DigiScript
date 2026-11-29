<template>
  <div>
    <output v-if="isLiveSession" class="live-banner">
      A show is running. Cue types cannot be changed until the session ends.
    </output>

    <output v-if="countsMissing" class="counts-banner">
      The number of cues of each type could not be loaded.
      <BButton size="sm" variant="outline-light" class="ms-2" @click="loadCounts">
        Try Again
      </BButton>
    </output>

    <div v-if="hasTypes" class="header">
      <span class="caption flex-fill">
        The kinds of cue used in this show.
        <template v-if="!canEditShow">Only people who can edit the show can change them.</template>
      </span>
      <template v-if="canEditShow">
        <BButton variant="outline-info" :disabled="isLiveSession" @click="openImport">
          Import from Another Show
        </BButton>
        <BButton
          ref="newButton"
          variant="success"
          :disabled="isLiveSession"
          @click="startNew(null, $event.currentTarget as HTMLElement)"
        >
          New Cue Type
        </BButton>
      </template>
    </div>

    <div class="body">
      <div class="list">
        <CueTypeList
          v-if="hasTypes"
          :cue-types="showStore.cueTypes"
          :counts="counts"
          :can-change="canEditShow"
          :disabled="isLiveSession"
          :editing-id="panel?.mode === 'edit' ? panel.id : null"
          @edit="startEdit"
          @delete="startDelete"
        />
        <div v-else-if="typesFailed" class="empty-panel">
          <output class="d-block">The cue types could not be loaded.</output>
          <BButton class="mt-2" variant="outline-light" @click="loadTypes">Try Again</BButton>
        </div>
        <div v-else class="empty-panel">
          <h5>No cue types yet</h5>
          <template v-if="canEditShow">
            <p class="caption">
              Add the kinds of cue this show uses, or copy them from another show.
            </p>
            <div class="empty-actions">
              <BButton
                ref="emptyNewButton"
                variant="success"
                :disabled="isLiveSession"
                @click="startNew(null, $event.currentTarget as HTMLElement)"
              >
                New Cue Type
              </BButton>
              <BButton variant="outline-info" :disabled="isLiveSession" @click="openImport">
                Import from Another Show
              </BButton>
            </div>
          </template>
          <p v-else class="caption mb-0">
            Cue types can only be added by people who can edit the show.
          </p>
        </div>
      </div>
      <CueTypeForm
        v-if="panel"
        :key="panelKey"
        :mode="panel.mode"
        :cue-type="editedType"
        :prefill="panel.mode === 'new' ? panel.prefill : null"
        :locked="isLiveSession"
        @done="closePanel"
        @cancel="closePanel"
      />
    </div>

    <CueTypeDeleteDialog
      v-model="deleteOpen"
      :cue-type="deleting"
      :cue-count="deleteCount"
      :locked="isLiveSession"
    />
    <CueTypeImportDialog v-model="importOpen" :locked="isLiveSession" />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useShowStore } from '@/stores/show';
import { useScriptStore } from '@/stores/script';
import { useSystemStore } from '@/stores/system';
import { useCuePermissions } from '@/composables/useCuePermissions';
import CueTypeDeleteDialog from '@/components/show/config/cues/CueTypeDeleteDialog.vue';
import CueTypeForm from '@/components/show/config/cues/CueTypeForm.vue';
import CueTypeImportDialog from '@/components/show/config/cues/CueTypeImportDialog.vue';
import CueTypeList from '@/components/show/config/cues/CueTypeList.vue';
import type { CueType } from '@/types/api/cues';
import type { SuggestedCueType } from '@/constants/cueTypeSuggestions';

type Panel = { mode: 'new'; prefill: SuggestedCueType | null } | { mode: 'edit'; id: number };

const showStore = useShowStore();
const scriptStore = useScriptStore();
const systemStore = useSystemStore();
const { isLiveSession } = useCuePermissions();

const canEditShow = computed(() => systemStore.isShowEditor);
const hasTypes = computed(() => showStore.cueTypes.length > 0);

const panel = ref<Panel | null>(null);
const panelCounter = ref(0);
const deleting = ref<CueType | null>(null);
const deleteOpen = ref(false);
const importOpen = ref(false);
const newButton = ref<{ $el?: HTMLElement } | null>(null);
const emptyNewButton = ref<{ $el?: HTMLElement } | null>(null);
// Where focus goes back to when the panel closes, and when the delete dialog does. They are kept
// apart so that opening one while the other is open does not lose the first one's place.
let opener: HTMLElement | null = null;
let deleteOpener: HTMLElement | null = null;

/** Starts afresh whenever a different panel opens, so it takes its own starting values. */
const panelKey = computed(() => `panel_${panelCounter.value}`);
const editedType = computed<CueType | null>(() =>
  panel.value?.mode === 'edit' ? (showStore.cueTypeById(panel.value.id) ?? null) : null
);

/** Cues in the current revision for each cue type, or null until they are loaded. */
const counts = computed<Map<number, number> | null>(() => {
  if (!scriptStore.cuesLoaded) return null;
  const map = new Map<number, number>();
  for (const cues of Object.values(scriptStore.cues)) {
    for (const cue of cues) {
      if (cue.cue_type_id != null) map.set(cue.cue_type_id, (map.get(cue.cue_type_id) ?? 0) + 1);
    }
  }
  return map;
});

/** The current-revision cues of the type being deleted, or null while they are not loaded. */
const deleteCount = computed<number | null>(() => {
  if (!deleting.value || !counts.value) return null;
  return counts.value.get(deleting.value.id) ?? 0;
});

function startNew(prefill: SuggestedCueType | null, from: HTMLElement | null = null): void {
  if (isLiveSession.value) return;
  opener = from ?? newButton.value?.$el ?? null;
  panelCounter.value += 1;
  panel.value = { mode: 'new', prefill };
}

function startEdit(type: CueType, from: HTMLElement): void {
  if (isLiveSession.value) return;
  opener = from;
  panelCounter.value += 1;
  panel.value = { mode: 'edit', id: type.id };
}

function startDelete(type: CueType, from: HTMLElement): void {
  if (isLiveSession.value) return;
  deleteOpener = from;
  deleting.value = type;
  deleteOpen.value = true;
}

function openImport(): void {
  if (isLiveSession.value) return;
  importOpen.value = true;
}

/**
 * Give the focus back to where it came from. That control may be gone by now (a deleted row, the
 * empty state once a first type exists), and the focus must not fall to the page, so then it
 * goes to the New Cue Type button, wherever that is now.
 */
function restoreFocus(target: HTMLElement | null): void {
  void nextTick(() => {
    const fallback = newButton.value?.$el ?? emptyNewButton.value?.$el ?? null;
    (target?.isConnected ? target : fallback)?.focus();
  });
}

function closePanel(): void {
  panel.value = null;
  const target = opener;
  opener = null;
  restoreFocus(target);
}

// Someone else deleting the type being edited, or about to be deleted, closes the panel or dialog.
watch(
  () => showStore.cueTypes.map((t) => t.id),
  (ids) => {
    const gone = (id: number | undefined) => id != null && !ids.includes(id);
    if (panel.value?.mode === 'edit' && gone(panel.value.id)) closePanel();
    if (deleteOpen.value && gone(deleting.value?.id)) deleteOpen.value = false;
  }
);

// The delete dialog gives the focus back to the Delete button it came from.
watch(deleteOpen, (open) => {
  if (open) return;
  const target = deleteOpener;
  deleteOpener = null;
  restoreFocus(target);
});

// Loading from the start when the cues are not there yet, so the first render is not mistaken
// for a failure.
const loadingCues = ref(!scriptStore.cuesLoaded);
/** The counts are blank because the cues could not be loaded, which the person is told. */
const countsMissing = computed(() => !scriptStore.cuesLoaded && !loadingCues.value);

async function loadCounts(): Promise<void> {
  loadingCues.value = true;
  try {
    await scriptStore.loadCues();
  } finally {
    loadingCues.value = false;
  }
}

// The same for the cue types themselves: not arriving is not the same as there being none.
const loadingTypes = ref(!showStore.cueTypesLoaded);
const typesFailed = computed(
  () => !hasTypes.value && !showStore.cueTypesLoaded && !loadingTypes.value
);

async function loadTypes(): Promise<void> {
  loadingTypes.value = true;
  try {
    await showStore.getCueTypes();
  } finally {
    loadingTypes.value = false;
  }
}

onMounted(async () => {
  await Promise.all([
    scriptStore.cuesLoaded ? undefined : loadCounts(),
    showStore.cueTypesLoaded ? undefined : loadTypes(),
  ]);
});

defineExpose({ startNew: (prefill: SuggestedCueType | null) => startNew(prefill), openImport });
</script>

<style scoped>
.caption {
  color: var(--bs-gray-500);
  font-size: 0.8125rem;
}

.counts-banner {
  display: block;
  margin-bottom: 0.625rem;
  padding: 0.625rem 0.875rem;
  border: 1px solid var(--bs-warning);
  border-radius: 0.25rem;
  color: var(--bs-warning);
  font-size: 0.875rem;
  font-weight: 700;
}

.live-banner {
  display: block;
  margin-bottom: 0.625rem;
  padding: 0.625rem 0.875rem;
  border: 1px solid var(--bs-warning);
  border-radius: 0.25rem;
  color: var(--bs-warning);
  font-size: 0.875rem;
  font-weight: 700;
}

.header .caption {
  text-align: left;
}

.header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.625rem;
  padding: 0.875rem 0;
}

.body {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 1.25rem;
}

.list {
  flex: 1 1 520px;
  min-width: 0;
}

.body > aside {
  flex: 0 0 380px;
  max-width: 100%;
}

.empty-panel {
  padding: 1.75rem;
  border: 1px solid var(--bs-border-color, #444);
  border-radius: 0.25rem;
  text-align: center;
}

.empty-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 0.625rem;
}
</style>
