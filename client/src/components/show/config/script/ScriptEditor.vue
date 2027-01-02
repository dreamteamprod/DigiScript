<template>
  <BContainer v-if="loaded" class="mx-0 px-0 script-editor-container" fluid>
    <div class="sticky-header" :style="{ top: navbarHeight + 'px' }">
      <BRow class="script-row">
        <BCol cols="2">
          <BButton variant="success" @click="openGoToPage">Go to Page</BButton>
        </BCol>
        <BCol cols="2" style="text-align: right">
          <BButton variant="success" :disabled="currentPage === 1" @click="decrPage">
            Prev Page
          </BButton>
        </BCol>
        <BCol cols="4">
          <p>Current Page: {{ currentPage }}</p>
        </BCol>
        <BCol cols="2" style="text-align: left">
          <BButton variant="success" @click="incrPage">Next Page</BButton>
        </BCol>
        <BCol cols="2">
          <BButtonGroup v-if="systemStore.isScriptEditor">
            <template v-if="!isEditor">
              <BButton
                variant="warning"
                :disabled="!scriptConfigStore.editStatus.canRequestEdit || earlierSaveRunning"
                @click="requestEdit"
              >
                Edit
              </BButton>
              <BButton
                variant="warning"
                :disabled="
                  !scriptConfigStore.editStatus.canRequestEdit ||
                  savingInProgress ||
                  isAutoSaving ||
                  earlierSaveRunning
                "
                @click="requestCutEdit"
              >
                Cuts
              </BButton>
            </template>
            <template v-else>
              <BButton
                variant="warning"
                :disabled="savingInProgress || isAutoSaving || earlierSaveRunning"
                @click="stopEditing"
              >
                Stop Editing
              </BButton>
              <BButton
                variant="success"
                :disabled="savingInProgress || earlierSaveRunning || (!canSave && !isAutoSaving)"
                :title="saveDisabledReason ?? undefined"
                @click="saveScript"
              >
                Save
              </BButton>
            </template>
          </BButtonGroup>
        </BCol>
      </BRow>
      <!-- A disabled button's own title attribute never shows as a tooltip — Chromium
           (and most browsers) suppress hover events, including the ones a native
           tooltip needs, for a disabled form control entirely. The title is kept on
           the button too (for anything that does read it, e.g. assistive tech), but
           this is the only thing that actually puts the reason somewhere visible. -->
      <BRow v-if="saveDisabledReason" class="script-row">
        <BCol cols="12" class="text-end">
          <small class="text-muted save-disabled-reason">{{ saveDisabledReason }}</small>
        </BCol>
      </BRow>
      <BRow
        v-if="
          scriptConfigStore.autosavePaused &&
          autosaveEnabled &&
          isEditor &&
          !scriptConfigStore.cutMode
        "
        class="script-row"
      >
        <BCol cols="12" class="text-end">
          <small class="text-warning" data-testid="autosave-paused">
            {{
              scriptConfigStore.autosavePaused === 'unknown'
                ? 'Autosave is paused. Check the saved script before saving again, or lines could be added twice'
                : 'Autosave is paused until the script is saved successfully'
            }}
          </small>
        </BCol>
      </BRow>
      <BRow class="script-row">
        <BCol cols="1" />
        <BCol cols="1">Act</BCol>
        <BCol cols="1">Scene</BCol>
        <BCol>Line</BCol>
      </BRow>
    </div>

    <BRow v-if="earlierSaveRunning" class="script-row">
      <BCol cols="12">
        <BAlert variant="info" :model-value="true" data-testid="earlier-save-running">
          An earlier save is still running{{ earlierSaveProgress }}. You can edit again once it has
          finished.
        </BAlert>
      </BCol>
    </BRow>

    <SelectionBar
      v-if="selectionCount > 0"
      :count="selectionCount"
      :range-label="selectionRangeLabel"
      @set-character="openSetCharacterDialog"
      @move-to-scene="openMoveToSceneDialog"
      @delete="onDeleteSelection"
      @clear="clearSelection"
    />

    <BRow v-if="!pageLoaded && !reloadingPage" class="script-row">
      <BCol cols="12">
        <PageLoadAlert
          :page="currentPage"
          :damaged="scriptStore.damagedPages.includes(currentPage)"
          retryable
          @retry="retryPageLoad"
        />
      </BCol>
    </BRow>

    <BRow class="script-row">
      <BCol cols="12">
        <template
          v-for="(line, index) in currentPageLines"
          :key="scriptConfigStore.getLineKey(currentPage, index)"
        >
          <template v-if="!deletedLines.includes(index)">
            <ScriptLineEditor
              v-if="editingLines.has(`page_${currentPage}_line_${index}`)"
              :line-index="index"
              :current-edit-page="currentPage"
              :acts="showStore.actList"
              :scenes="showStore.sceneList"
              :characters="showStore.characterList"
              :character-groups="showStore.characterGroupList"
              :model-value="line"
              :previous-line="getPreviousLine(index)"
              :next-line="getNextLine(index)"
              :stage-direction-styles="scriptStore.stageDirectionStyles"
              @update:model-value="onLineChange(index, $event)"
              @done-editing="doneEditingLine(currentPage, index)"
              @finish-and-add-line="finishAndAddLine(currentPage, index)"
              @delete-line="deleteLine(currentPage, index)"
              @navigate-up="navigateUp(currentPage, index)"
              @navigate-down="navigateDown(currentPage, index)"
            />
            <ScriptLineViewer
              v-else
              :line-index="index"
              :line="line"
              :page="currentPageLines"
              :acts="showStore.actList"
              :scenes="showStore.sceneList"
              :characters="showStore.characterList"
              :character-groups="showStore.characterGroupList"
              :previous-line="currentPageLines[index - 1] ?? null"
              :can-edit="scriptConfigStore.cutMode ? cutsReady : canEdit"
              :line-part-cuts="linePartCuts"
              :stage-direction-styles="scriptStore.stageDirectionStyles"
              :stage-direction-style-overrides="userStore.stageDirectionStyleOverrides"
              :selected="isLineSelected(index)"
              :previewed="isLinePreviewChanging(index)"
              @edit-line="beginEditingLine(currentPage, index)"
              @cut-line-part="cutLinePart"
              @toggle-select="onToggleSelect(index)"
              @hover-checkbox="onHoverCheckbox(index)"
              @unhover-checkbox="onUnhoverCheckbox(index)"
            />
            <BRow
              v-if="canEdit && !scriptConfigStore.cutMode && index < currentPageLines.length - 1"
              :class="{
                'add-line-divider-row-selected': isLineSelected(index) || isLineSelected(index + 1),
              }"
            >
              <BCol cols="1" />
              <BCol cols="1" />
              <BCol cols="1" />
              <BCol>
                <AddLineDivider
                  :line-number="index + 1"
                  @add="insertLineAt(currentPage, index, $event)"
                />
              </BCol>
              <BCol cols="1" />
            </BRow>
          </template>
        </template>
      </BCol>
    </BRow>
    <BRow
      v-if="canEdit && pageLoaded && !scriptConfigStore.cutMode"
      class="script-row add-end-footer"
    >
      <BCol cols="12" class="d-flex align-items-center flex-wrap gap-2">
        <span class="text-muted small me-1">Add to end of page</span>
        <BButton variant="primary" @click="addNewLine(LINE_TYPES.DIALOGUE)">Add Dialogue</BButton>
        <BButton variant="outline-light" @click="addNewLine(LINE_TYPES.STAGE_DIRECTION)"
          >Add Direction</BButton
        >
        <BButton variant="outline-light" @click="addNewLine(LINE_TYPES.CUE_LINE)">Add Cue</BButton>
        <BButton variant="outline-light" @click="addNewLine(LINE_TYPES.SPACING)">Add Gap</BButton>
      </BCol>
    </BRow>

    <SaveProgressModal
      ref="saveModal"
      :in-progress="savingInProgress"
      :current-page="curSavePage"
      :total-pages="totalSavePages ?? 0"
      :error="saveError"
    />

    <SetCharacterOrGroupDialog
      ref="setCharDialog"
      :lines="selectionPreviewLines"
      :characters="showStore.characterList"
      :character-groups="showStore.characterGroupList"
      @apply="onSetCharacterApply"
    />

    <BulkActSceneModal
      ref="moveToSceneModal"
      :previous-line-of-start="previousLineOfStart"
      :next-line-of-end="nextLineOfEnd"
      :acts="showStore.actList"
      :scenes="showStore.sceneList"
      @apply="onMoveToSceneApply"
    />

    <!-- Go-to-page modal -->
    <BModal
      ref="goToPageModal"
      title="Go to Page"
      size="sm"
      :no-header-close="changingPage"
      :no-footer="changingPage"
      :no-close-on-backdrop="changingPage"
      :no-close-on-esc="changingPage"
      @ok.prevent="goToPage"
    >
      <BForm @submit.stop.prevent="">
        <BFormGroup label="Page" label-for="page-input" label-cols="auto">
          <BFormInput id="page-input" v-model.number="pageInputNo" type="number" :min="1" />
        </BFormGroup>
        <p v-if="pageError" class="text-danger mb-0" data-testid="page-error">{{ pageError }}</p>
      </BForm>
    </BModal>
  </BContainer>

  <BContainer v-else class="mx-0 px-0 script-editor-container" fluid>
    <BRow>
      <BCol class="text-center py-5"><BSpinner label="Loading" /></BCol>
    </BRow>
  </BContainer>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue';
import log from 'loglevel';
import type { BModal } from 'bootstrap-vue-next';
import { LINE_TYPES } from '@/constants/lineTypes';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useScriptStore } from '@/stores/script';
import { useScriptConfigStore, computePageStatus } from '@/stores/scriptConfig';
import { useUserStore } from '@/stores/user';
import { useWebSocket } from '@/composables/useWebSocket';
import { useWebSocketStore } from '@/stores/websocket';
import { useConfirm } from '@/composables/useConfirm';
import { useAutoSave, autoSaveSettings } from '@/composables/useAutoSave';
import { useCutEditing } from '@/composables/useCutEditing';
import { useLeaveWarning } from '@/composables/useLeaveWarning';
import {
  describeSaveFailure,
  shouldPauseAutosave,
  type SaveError,
  type SaveFailure,
} from '@/js/scriptSaveFailure';
import type { SavePageResult } from '@/stores/script';
import { toast } from '@/js/toast';
import { damagedPageMessage } from '@/js/damagedPage';
import PageLoadAlert from './PageLoadAlert.vue';
import { lineTypeLabel } from '@/js/lineTypeLabels';
import { firstInvalidScriptLine } from '@/js/scriptDraftValidation';
import { nextSelectionRange, type SelectionRange } from '@/js/scriptSelectionModel';
import ScriptLineEditor from './ScriptLineEditor.vue';
import ScriptLineViewer from './ScriptLineViewer.vue';
import AddLineDivider from './AddLineDivider.vue';
import SelectionBar from './SelectionBar.vue';
import SetCharacterOrGroupDialog, {
  type SelectedLinePreview,
} from './SetCharacterOrGroupDialog.vue';
import BulkActSceneModal from './BulkActSceneModal.vue';
import SaveProgressModal from './SaveProgressModal.vue';
import type { ScriptLine } from '@/types/api/script';
import type { BulkEditPayload, CharacterAssignee } from '@/types/bulkEdit';
import { applyBulkPayloadToLine } from '@/js/bulkEditLine';

const showStore = useShowStore();
const systemStore = useSystemStore();
const scriptStore = useScriptStore();
const scriptConfigStore = useScriptConfigStore();
const userStore = useUserStore();
const { sendObj } = useWebSocket();
const wsStore = useWebSocketStore();
const { confirm } = useConfirm();

const loaded = ref(false);
const currentPage = ref(1);
const navbarHeight = ref(56);
const editingLines = ref(new Set<string>());
const savingInProgress = ref(false);
const saveError = ref<string | null>(null);
const curSavePage = ref(0);
const totalSavePages = ref<number | null>(null);
const changingPage = ref(false);
const reloadingPage = ref(false);
const isAutoSaving = ref(false);
// Selection range (Design E's "tick a line number"), confined to the current page —
// navigating pages clears it (see decrPage/incrPage/goToPage below). Kept as the same
// {page, lineIndex} shape the old Bulk Edit used, since Move to Scene's valid-act/
// scene calculation still needs the line just before/after the range.
const bulkEditStart = ref<{ page: number; lineIndex: number } | null>(null);
const bulkEditEnd = ref<{ page: number; lineIndex: number } | null>(null);
const previousLineOfStart = ref<ScriptLine | null>(null);
const nextLineOfEnd = ref<ScriptLine | null>(null);
const pageInputNo = ref(1);
const pageError = ref<string | null>(null);

const saveModal = ref<InstanceType<typeof SaveProgressModal>>();
const goToPageModal = ref<InstanceType<typeof BModal>>();
const setCharDialog = ref<InstanceType<typeof SetCharacterOrGroupDialog>>();
const moveToSceneModal = ref<InstanceType<typeof BulkActSceneModal>>();

const currentPageLines = computed(() => scriptConfigStore.getTmpPage(currentPage.value));
/** False while the current page has no editable copy: still reloading, or it failed to load. */
const pageLoaded = computed(() => String(currentPage.value) in scriptConfigStore.tmpScript);
const deletedLines = computed(() => scriptConfigStore.getDeletedLines(currentPage.value));

const isEditor = computed(
  () =>
    wsStore.internalUUID !== null &&
    wsStore.internalUUID === scriptConfigStore.editStatus.currentEditor
);
const {
  linePartCuts,
  cutsReady,
  cutsChanged,
  cutLinePart,
  resetCuts,
  saveCuts,
  unsavedCutsWarning,
  loadForDisplay,
} = useCutEditing(() => isEditor.value, stopEditing);
useLeaveWarning(unsavedCutsWarning);
/** True while a save started by an editor which has since been closed is running. */
const earlierSaveRunning = computed(
  () => scriptConfigStore.pageSave !== null && !savingInProgress.value
);
const earlierSaveProgress = computed(() => {
  const save = scriptConfigStore.pageSave;
  return save && save.total > 0 ? ` (page ${save.page} of ${save.total})` : '';
});
const canEdit = computed(() => isEditor.value && !earlierSaveRunning.value);
const autosaveEnabled = computed(() => autoSaveSettings(userStore.userSettings).enabled);

const pagesWithOpenEdits = computed(() =>
  [...editingLines.value].map((x) => Number.parseInt(x.split('_')[1], 10))
);

const scriptChanges = computed<boolean>(() => {
  if (scriptConfigStore.cutMode) {
    return cutsChanged.value;
  }
  return Object.keys(scriptConfigStore.tmpScript).some((pageStr) => {
    const actual = scriptStore.getScriptPage(pageStr);
    const tmp = scriptConfigStore.getTmpPage(pageStr);
    const deleted = scriptConfigStore.getDeletedLines(pageStr);
    const inserted = scriptConfigStore.getInsertedLines(pageStr);
    if (deleted.length > 0 || inserted.length > 0) return true;
    if (actual.length !== tmp.length) return true;
    return JSON.stringify(actual) !== JSON.stringify(tmp);
  });
});

// Only the loaded pages (scriptConfigStore.tmpScript) are checked — an unloaded page
// is untouched saved data, already valid when it was last saved.
//
// Within a loaded page, only lines this session actually added or changed are
// validated — not every line on it. Two reasons: a soft-deleted line is a
// tombstone still sitting in the array (see scriptConfig.ts's deleteLine),
// hidden from the viewer with nothing on screen to fix it if it fails; and a
// pre-existing line the server already accepted (e.g. a legacy null act/scene,
// which the DB allows but this validator doesn't) must not block Save just for
// having been on a page this session happened to load, when it was never
// touched. computePageStatus (the same diff saveScript() itself uses to decide
// what to send) is what already answers "added or changed" correctly, splice
// shifts and all — reusing it here keeps this in sync with that for free.
const isCompactMode = computed(() => systemStore.currentShow?.script_mode !== 1);
const firstInvalidLine = computed(() => {
  if (scriptConfigStore.cutMode) return null;
  const toValidate: Record<string, ScriptLine[]> = {};
  for (const pageStr of Object.keys(scriptConfigStore.tmpScript)) {
    const tmpPage = scriptConfigStore.getTmpPage(pageStr);
    if (tmpPage.length === 0) continue;
    const deletedOnPage = scriptConfigStore.getDeletedLines(pageStr);
    const status = computePageStatus(
      scriptStore.getScriptPage(pageStr),
      tmpPage,
      deletedOnPage,
      scriptConfigStore.getInsertedLines(pageStr)
    );
    // computePageStatus splices every inserted line into its own comparison copy
    // at the same index before diffing, so an inserted line always equals
    // itself and lands in neither added nor updated — status.inserted is the
    // only place it's tracked at all, and must be included explicitly here.
    const toCheck = new Set(
      [...status.added, ...status.updated, ...status.inserted].filter(
        (i) => !deletedOnPage.includes(i)
      )
    );
    toValidate[pageStr] = tmpPage.filter((_, i) => toCheck.has(i));
  }
  return firstInvalidScriptLine(toValidate, isCompactMode.value);
});

const canSave = computed(() => {
  if (scriptConfigStore.cutMode) return scriptChanges.value;
  return scriptChanges.value && editingLines.value.size === 0 && firstInvalidLine.value === null;
});
const saveDisabledReason = computed<string | null>(() => {
  if (canSave.value || scriptConfigStore.cutMode) return null;
  if (editingLines.value.size > 0) return 'Finish editing the open line(s) before saving';
  if (firstInvalidLine.value) {
    return `Page ${firstInvalidLine.value.page}: ${firstInvalidLine.value.error}`;
  }
  return null;
});

// Previous/next line helpers (synchronous — adjacent pages preloaded)
function getPreviousLine(lineIndex: number): ScriptLine | null {
  const deletedOnPage = scriptConfigStore.getDeletedLines(currentPage.value);
  const pageLines = scriptConfigStore.getTmpPage(currentPage.value);
  for (let i = lineIndex - 1; i >= 0; i--) {
    if (!deletedOnPage.includes(i)) return pageLines[i];
  }
  if (currentPage.value > 1) {
    const prevLines = scriptConfigStore.getTmpPage(currentPage.value - 1);
    const deletedOnPrev = scriptConfigStore.getDeletedLines(currentPage.value - 1);
    for (let i = prevLines.length - 1; i >= 0; i--) {
      if (!deletedOnPrev.includes(i)) return prevLines[i];
    }
  }
  return null;
}

function getNextLine(lineIndex: number): ScriptLine | null {
  const deletedOnPage = scriptConfigStore.getDeletedLines(currentPage.value);
  const pageLines = scriptConfigStore.getTmpPage(currentPage.value);
  for (let i = lineIndex + 1; i < pageLines.length; i++) {
    if (!deletedOnPage.includes(i)) return pageLines[i];
  }
  // Check next preloaded page
  const nextPageLines = scriptConfigStore.getTmpPage(currentPage.value + 1);
  const deletedOnNext = scriptConfigStore.getDeletedLines(currentPage.value + 1);
  for (let i = 0; i < nextPageLines.length; i++) {
    if (!deletedOnNext.includes(i)) return nextPageLines[i];
  }
  return null;
}

function requestEdit(): void {
  scriptConfigStore.setCutMode(false);
  // A lock asked for again must not be released as one given up earlier. Cuts use the
  // same lock, but cut mode itself shows that it is wanted
  if (sendObj({ OP: 'REQUEST_SCRIPT_EDIT', DATA: {} })) {
    scriptConfigStore.releaseUnconfirmed = false;
    scriptConfigStore.editReleaseUnconfirmed = false;
    scriptConfigStore.editRequested = true;
  }
}

function requestCutEdit(): void {
  scriptConfigStore.setCutMode(true);
  sendObj({ OP: 'REQUEST_SCRIPT_EDIT', DATA: {} });
}

/** :returns: false if editing was not stopped. */
async function stopEditing(): Promise<boolean> {
  if (scriptChanges.value) {
    const ok = await confirm(
      'Are you sure you want to stop editing the script? This will cause all unsaved changes to be lost.'
    );
    if (!ok) return false;
  }
  // An autosave may have started while the user was being asked
  if (scriptConfigStore.pageSave) {
    toast.warning('The script is being saved. Stop editing once it has finished.');
    return false;
  }
  // The server would refuse a cut save which arrived after the lock was given up
  if (scriptStore.isCutSavePending()) {
    toast.warning('The cuts are being saved. Stop editing once it has finished.');
    return false;
  }
  const wasCutMode = scriptConfigStore.cutMode;
  // Stay in cut mode if the server cannot be told, as it still holds the lock
  if (wasCutMode && !sendObj({ OP: 'STOP_SCRIPT_EDIT', DATA: {} })) {
    toast.error('Cannot stop cutting: not connected to the server');
    return false;
  }
  editingLines.value.clear();
  clearSelection();
  resetCuts();
  scriptConfigStore.editRequested = false;
  scriptConfigStore.setCutMode(false);
  scriptConfigStore.setEditStatus({
    canRequestEdit: scriptConfigStore.editStatus.canRequestEdit,
    currentEditor: null,
  });
  if (!wasCutMode) {
    sendObj({ OP: 'STOP_SCRIPT_EDIT', DATA: {} });
    reloadingPage.value = true;
    scriptConfigStore.emptyScript();
    await loadPage(currentPage.value);
    reloadingPage.value = false;
  }
  return true;
}

/** Make `page` editable. False if the server could not supply it. */
async function loadPage(page: number): Promise<boolean> {
  const key = String(page);
  if (scriptConfigStore.tmpScript[key]) return true;
  if (!(await scriptStore.loadScriptPage(page))) return false;
  // A second load of the same page may have finished first, and been edited since
  if (!scriptConfigStore.tmpScript[key]) {
    scriptConfigStore.addPage(page, scriptStore.getScriptPage(page));
  }
  return true;
}

function pageLoadErrorToast(page: number): void {
  // The page being looked at already says so where its lines would be
  if (page === currentPage.value && scriptStore.damagedPages.includes(page)) return;
  toast.error(
    scriptStore.damagedPages.includes(page)
      ? damagedPageMessage(page)
      : `Unable to load page ${page}. Please try again.`
  );
}

async function decrPage(): Promise<void> {
  const from = currentPage.value;
  if (from <= 1) return;
  clearSelection();
  // A damaged page is stepped onto, so that the pages beyond it can be reached
  if (!(await loadPage(from - 1)) && !scriptStore.damagedPages.includes(from - 1)) {
    pageLoadErrorToast(from - 1);
    return;
  }
  // Another navigation finished while this one was loading
  if (currentPage.value !== from) return;
  if (currentPageLines.value.length === 0) {
    scriptConfigStore.removePage(from);
  }
  currentPage.value = from - 1;
  // Preload page before
  if (currentPage.value > 1) {
    await loadPage(currentPage.value - 1);
  }
}

async function incrPage(): Promise<void> {
  const from = currentPage.value;
  clearSelection();
  if (!(await loadPage(from + 1)) && !scriptStore.damagedPages.includes(from + 1)) {
    pageLoadErrorToast(from + 1);
    return;
  }
  if (currentPage.value !== from) return;
  currentPage.value = from + 1;
  // Preload next page
  await loadPage(from + 2);
}

/** Move to `page`. False, leaving the current page as it was, if it could not be loaded.
 * Its neighbours are only preloaded, so failing to load one of those is not fatal. */
async function goToPageInner(page: number): Promise<boolean> {
  const MRU_LOOK_BACK = 4;
  const lookBackStart = Math.max(1, page - MRU_LOOK_BACK);
  for (let p = lookBackStart; p < page; p++) {
    await loadPage(p);
  }
  if (!(await loadPage(page))) return false;
  currentPage.value = page;
  await loadPage(page + 1);
  return true;
}

function openGoToPage(): void {
  pageError.value = null;
  goToPageModal.value?.show();
}

async function goToPage(): Promise<void> {
  const target = pageInputNo.value;
  if (!Number.isInteger(target) || target < 1) {
    pageError.value = 'Enter a whole page number of 1 or more.';
    return;
  }
  pageError.value = null;
  clearSelection();
  changingPage.value = true;
  try {
    if (await goToPageInner(target)) {
      goToPageModal.value?.hide();
    } else {
      pageError.value = scriptStore.damagedPages.includes(target)
        ? damagedPageMessage(target)
        : 'Could not load that page — check the connection and try again.';
    }
  } finally {
    changingPage.value = false;
  }
}

/** Loads the current page again without moving, as the user may leave it meanwhile. */
async function retryPageLoad(): Promise<void> {
  const page = currentPage.value;
  if (!(await loadPage(page))) {
    pageLoadErrorToast(page);
    return;
  }
  if (page > 1) await loadPage(page - 1);
  await loadPage(page + 1);
}

function blankLine(lineType: number): ScriptLine {
  return {
    id: null,
    act_id: null,
    scene_id: null,
    page: currentPage.value,
    line_type: lineType,
    line_parts: [],
    stage_direction_style_id: null,
  };
}

function addNewLine(lineType: number): void {
  const line = blankLine(lineType);
  scriptConfigStore.addBlankLine(currentPage.value, line);
  const pageLines = scriptConfigStore.getTmpPage(currentPage.value);
  const lineIndex = pageLines.length - 1;
  const lineIdent = `page_${currentPage.value}_line_${lineIndex}`;
  editingLines.value.add(lineIdent);
  const prev = getPreviousLine(lineIndex);
  if (prev) {
    scriptConfigStore.setLine(currentPage.value, lineIndex, {
      ...pageLines[lineIndex],
      act_id: prev.act_id,
      scene_id: prev.scene_id,
    });
  }
}

function insertLineAt(pageIndex: number, lineIndex: number, lineType: number): void {
  const pageLines = scriptConfigStore.getTmpPage(pageIndex);
  if (pageLines.length - 1 === lineIndex) {
    addNewLine(lineType);
    return;
  }
  const newLineIndex = lineIndex + 1;
  // insertBlankLine takes one of two paths depending on whether newLineIndex is
  // already a tombstoned slot: a real splice (every later index shifts up), or a
  // same-length replace into that slot (nothing shifts — see scriptConfig.ts's
  // own comment on this). editingLines must only shift for the former, or an
  // open editor past the reused slot ends up pointing at the wrong line.
  const willSplice = !scriptConfigStore.getDeletedLines(pageIndex).includes(newLineIndex);
  const line = blankLine(lineType);
  scriptConfigStore.insertBlankLine(pageIndex, newLineIndex, line);
  // The selection is raw-index-based and only remapped after a save (unlike
  // editingLines just below, which is remapped here) — clearing it is simpler and safer than
  // trying to shift it too, and inserting mid-selection is a narrow enough case
  // that losing the selection there is an acceptable trade.
  clearSelection();

  if (willSplice) {
    // Shift all open edit indices that are >= newLineIndex up by 1
    const shifted = new Set<string>();
    editingLines.value.forEach((ident) => {
      const parts = ident.split('_');
      const ep = Number.parseInt(parts[1], 10);
      const ei = Number.parseInt(parts[3], 10);
      if (ep === pageIndex && ei >= newLineIndex) {
        shifted.add(`page_${ep}_line_${ei + 1}`);
      } else {
        shifted.add(ident);
      }
    });
    editingLines.value = shifted;
  }

  const newIdent = `page_${currentPage.value}_line_${newLineIndex}`;
  editingLines.value.add(newIdent);

  const prev = getPreviousLine(newLineIndex);
  if (prev) {
    const updatedLines = scriptConfigStore.getTmpPage(pageIndex);
    scriptConfigStore.setLine(pageIndex, newLineIndex, {
      ...updatedLines[newLineIndex],
      act_id: prev.act_id,
      scene_id: prev.scene_id,
    });
  }
}

function onLineChange(lineIndex: number, line: ScriptLine): void {
  scriptConfigStore.setLine(currentPage.value, lineIndex, line);
}

function beginEditingLine(pageIndex: number, lineIndex: number): void {
  editingLines.value.add(`page_${pageIndex}_line_${lineIndex}`);
  // The checkbox the hover-preview is tracking is about to disappear (this
  // row turns into an edit card) — Chrome fires neither blur nor mouseleave
  // for a removed element, so without this the dashed preview could linger
  // on other rows until the mouse happens to cross another checkbox.
  hoveredIndex.value = null;
}

function doneEditingLine(pageIndex: number, lineIndex: number): void {
  editingLines.value.delete(`page_${pageIndex}_line_${lineIndex}`);
}

/** Enter in the text field (Design E's keyboard flow): close this line and open a
 * fresh blank dialogue line right below it. Distinct from plain `doneEditingLine`
 * (Done/Esc), which never adds anything — see ScriptLineEditor.vue's own emits. */
function finishAndAddLine(pageIndex: number, lineIndex: number): void {
  doneEditingLine(pageIndex, lineIndex);
  try {
    insertLineAt(pageIndex, lineIndex, LINE_TYPES.DIALOGUE);
  } catch (err) {
    log.error('Failed to add new line', err);
    toast.error('Unable to add a new line. Please try again.');
  }
}

/** Up/Down close the current line without validating it, unlike Esc/Enter. That is
 * intentional: arrow keys are navigation, not "I'm finished with this line", and
 * blocking them on a half-filled line would trap the keyboard user. Nothing is lost
 * or committed invalid — the line stays in the temp script and `firstInvalidLine`
 * disables Save (naming the offending line) until it's fixed. */
function navigateUp(pageIndex: number, lineIndex: number): void {
  const deletedOnPage = scriptConfigStore.getDeletedLines(pageIndex);
  let target = lineIndex - 1;
  while (target >= 0 && deletedOnPage.includes(target)) target--;
  if (target < 0) return;
  doneEditingLine(pageIndex, lineIndex);
  beginEditingLine(pageIndex, target);
}

function navigateDown(pageIndex: number, lineIndex: number): void {
  const pageLines = scriptConfigStore.getTmpPage(pageIndex);
  const deletedOnPage = scriptConfigStore.getDeletedLines(pageIndex);
  let target = lineIndex + 1;
  while (target < pageLines.length && deletedOnPage.includes(target)) target++;
  if (target >= pageLines.length) return;
  doneEditingLine(pageIndex, lineIndex);
  beginEditingLine(pageIndex, target);
}

function deleteLine(pageIndex: number, lineIndex: number): void {
  const lineIdent = `page_${pageIndex}_line_${lineIndex}`;
  // A saved line (id != null) is tombstoned in place — nothing splices, so no
  // other index moves. Only an unsaved line is actually spliced out. Checked
  // before the store call below, which is what makes that same decision.
  const willSplice = scriptConfigStore.getTmpPage(pageIndex)[lineIndex]?.id == null;
  scriptConfigStore.deleteLine(pageIndex, lineIndex);
  editingLines.value.delete(lineIdent);
  // See insertLineAt's own comment: the selection is not remapped on this shift,
  // so clear it rather than let it silently point at the wrong lines.
  clearSelection();

  if (willSplice) {
    const shifted = new Set<string>();
    editingLines.value.forEach((ident) => {
      const parts = ident.split('_');
      const ep = Number.parseInt(parts[1], 10);
      const ei = Number.parseInt(parts[3], 10);
      if (ep === pageIndex && ei >= lineIndex) {
        shifted.add(`page_${ep}_line_${ei - 1}`);
      } else {
        shifted.add(ident);
      }
    });
    editingLines.value = shifted;
  }
}

/** The cut-mode half of `saveScript`: persists the cut line parts. */
async function saveCutsOnly(): Promise<boolean> {
  savingInProgress.value = true;
  try {
    return await saveCuts();
  } finally {
    setupAutoSave();
    savingInProgress.value = false;
  }
}

function pageStatus(pageNo: number) {
  return computePageStatus(
    scriptStore.getScriptPage(pageNo),
    scriptConfigStore.getTmpPage(pageNo),
    scriptConfigStore.getDeletedLines(pageNo),
    scriptConfigStore.getInsertedLines(pageNo)
  );
}

/** Whether `savePage` has anything to send for this page. */
function pageHasChanges(pageNo: number): boolean {
  if (scriptConfigStore.getTmpPage(pageNo).length === 0) return false;
  if (scriptStore.getScriptPage(pageNo).length === 0) return true;
  const status = pageStatus(pageNo);
  return [status.added, status.updated, status.deleted, status.inserted].some((x) => x.length > 0);
}

/** A saved page no longer holds its deleted lines, so the lines below them move up. Keeps
 * the same lines selected. Positions are the only option, as added and changed lines get
 * new ids when saved. */
function shiftSelection(pageNo: number, removed: number[]): void {
  const start = bulkEditStart.value;
  const end = bulkEditEnd.value;
  if (start?.page !== pageNo || end?.page !== pageNo) return;
  const startIndex = start.lineIndex - removed.filter((i) => i < start.lineIndex).length;
  // Unticking can leave the end on a deleted line, which must not hand the selection to
  // the line which moves into its place
  const endIndex = end.lineIndex - removed.filter((i) => i <= end.lineIndex).length;
  if (endIndex < startIndex) {
    clearSelection();
    return;
  }
  // Left alone if nothing moved: an opening Move to Scene dialog compares these
  if (startIndex === start.lineIndex && endIndex === end.lineIndex) return;
  bulkEditStart.value = { page: pageNo, lineIndex: startIndex };
  bulkEditEnd.value = { page: pageNo, lineIndex: endIndex };
}

/** Saves one page of `saveScript`'s page loop. `'skipped'` when the page is empty or has
 * nothing to send, `'ok'` once it is saved and its local copy refreshed (or dropped, if it
 * could not be reloaded), otherwise why the save failed (the caller reports that and
 * stops). */
async function savePage(pageNo: number): Promise<'skipped' | 'ok' | SaveError> {
  if (!pageHasChanges(pageNo)) return 'skipped';

  const tmpPage = scriptConfigStore.getTmpPage(pageNo);
  const removed = [...scriptConfigStore.getDeletedLines(pageNo)];
  const isNewPage = scriptStore.getScriptPage(pageNo).length === 0;
  const status = isNewPage ? null : pageStatus(pageNo);
  let result: SavePageResult;
  try {
    result = isNewPage
      ? await scriptStore.saveNewPage(
          pageNo,
          tmpPage.filter((_, i) => !removed.includes(i))
        )
      : await scriptStore.saveChangedPage(pageNo, { page: tmpPage, status });
  } catch (error) {
    log.error(`Unable to reach the server to save page ${pageNo}:`, error);
    return { status: null };
  }
  if (!result.ok) return result;

  if (await scriptStore.loadScriptPage(pageNo)) {
    scriptConfigStore.addPage(pageNo, scriptStore.getScriptPage(pageNo));
    scriptConfigStore.resetTracking(pageNo);
    shiftSelection(pageNo, removed);
  } else {
    // The local copy no longer matches what is stored, so it must not be edited or
    // saved again. It is fetched afresh when next needed
    scriptConfigStore.removePage(pageNo);
    if (pageNo === currentPage.value) {
      // A bulk dialog open on those lines would have nothing left to apply to
      setCharDialog.value?.hide();
      moveToSceneModal.value?.hide();
      clearSelection();
    }
    toast.warning(`Page ${pageNo} was saved, but could not be reloaded.`);
  }
  return 'ok';
}

function reportSaveFailure(failure: SaveFailure): void {
  saveError.value = describeSaveFailure(failure);
  toast.error(saveError.value);
  if (failure.status === null) {
    scriptConfigStore.autosavePaused = 'unknown';
  } else if (shouldPauseAutosave(failure.status)) {
    // An earlier save whose result is unknown still needs checking
    scriptConfigStore.autosavePaused ??= 'rejected';
  }
}

/** Saves every changed page in turn, stopping at the first which fails. */
async function savePages(maxPage: number): Promise<boolean> {
  const saved: number[] = [];
  for (let pageNo = 1; pageNo <= maxPage; pageNo++) {
    curSavePage.value = pageNo;
    scriptConfigStore.pageSave = { page: pageNo, total: maxPage };
    const outcome = await savePage(pageNo);
    if (outcome === 'ok') {
      saved.push(pageNo);
    } else if (outcome !== 'skipped') {
      const unsaved: number[] = [];
      for (let later = pageNo + 1; later <= maxPage; later++) {
        if (pageHasChanges(later)) unsaved.push(later);
      }
      reportSaveFailure({ ...outcome, page: pageNo, saved, unsaved });
      return false;
    }
  }
  scriptConfigStore.autosavePaused = null;
  return true;
}

async function saveScript(): Promise<boolean> {
  if (scriptConfigStore.cutMode) {
    return saveCutsOnly();
  }
  if (earlierSaveRunning.value) return false;

  if (!scriptChanges.value) {
    toast.warning('No changes to save!');
    return false;
  }
  // The Save button is disabled whenever !canSave, but autosave calls this
  // function directly on a timer regardless — without this, it could persist a
  // half-typed open line, or one firstInvalidLine would otherwise catch, that
  // the button itself would never have let through.
  if (editingLines.value.size > 0 || firstInvalidLine.value !== null) return false;

  savingInProgress.value = true;
  scriptConfigStore.pageSave = { page: 0, total: 0 };
  saveError.value = null;
  let saved: boolean;
  try {
    const maxPageOk = await scriptStore.getMaxPage();
    if (!maxPageOk) {
      toast.error('Unable to save script — could not determine page count. Please try again.');
      return false;
    }
    const tmpPageKeys = Object.keys(scriptConfigStore.tmpScript).map((x) => Number.parseInt(x, 10));
    const maxPage = Math.max(scriptStore.maxPage, ...tmpPageKeys, 0);
    totalSavePages.value = maxPage;
    curSavePage.value = 0;
    saveModal.value?.show();

    saved = await savePages(maxPage);
  } catch (error) {
    log.error('Error saving the script:', error);
    saveError.value = 'Unable to save script. Please try again.';
    toast.error(saveError.value);
    return false;
  } finally {
    scriptConfigStore.pageSave = null;
    savingInProgress.value = false;
  }
  setupAutoSave();
  // Only refreshes the page count, so a failure here doesn't change whether the save worked
  await scriptStore.getMaxPage().catch((error) => log.error('Unable to fetch max page:', error));
  return saved;
}

const autoSave = useAutoSave(autosave);

function setupAutoSave(): void {
  const { enabled, intervalMinutes } = autoSaveSettings(userStore.userSettings);
  autoSave.restart(isEditor.value && enabled, intervalMinutes);
}

async function autosave(): Promise<void> {
  // Same gate the Save button's own :disabled already enforces — checked here,
  // before either toast, so a tick that can't actually save anything (an open
  // editor, an invalid line) stays silent instead of claiming success for
  // nothing. saveScript()'s own copy of this guard stays as a backstop.
  if (isAutoSaving.value || savingInProgress.value || !canSave.value) return;
  if (earlierSaveRunning.value) return;
  // Only page saves pause autosave
  if (scriptConfigStore.autosavePaused && !scriptConfigStore.cutMode) return;
  isAutoSaving.value = true;
  toast.info('Performing autosave...');
  try {
    // A save which failed has already said why
    if (await saveScript()) toast.success('Autosave successful');
  } catch {
    toast.error('Autosave failed');
  } finally {
    isAutoSaving.value = false;
  }
}

function calculateNavbarHeight(): void {
  const navbar = document.querySelector('.navbar');
  navbarHeight.value = navbar ? (navbar as HTMLElement).offsetHeight : 56;
}

// ── Selection (Design E's checkboxes, replacing the old Bulk Edit mode toggle) ────

function clearSelection(): void {
  bulkEditStart.value = null;
  bulkEditEnd.value = null;
  previousLineOfStart.value = null;
  nextLineOfEnd.value = null;
}

/** A plain click always extends/shrinks/collapses the range to the clicked
 * line — no modifier key required, so the whole flow works from the keyboard
 * (Space on a focused checkbox). See nextSelectionRange's own doc comment for
 * exactly what each case does; the range-transition logic itself lives there
 * (shared with the hover preview below, and with CollabScriptEditor.vue) so
 * there's exactly one place that decides what a tick does. */
function onToggleSelect(index: number): void {
  const current = bulkEditStart.value && bulkEditEnd.value ? currentSelectionRange.value : null;
  const next = nextSelectionRange(current, index);
  if (!next) {
    clearSelection();
    return;
  }
  bulkEditStart.value = { page: currentPage.value, lineIndex: next.startIndex };
  bulkEditEnd.value = { page: currentPage.value, lineIndex: next.endIndex };
}

const currentSelectionRange = computed<SelectionRange | null>(() => {
  if (!bulkEditStart.value || !bulkEditEnd.value) return null;
  if (bulkEditStart.value.page !== currentPage.value) return null;
  return { startIndex: bulkEditStart.value.lineIndex, endIndex: bulkEditEnd.value.lineIndex };
});

function isLineSelected(index: number): boolean {
  const range = currentSelectionRange.value;
  return range != null && index >= range.startIndex && index <= range.endIndex;
}

// ── Hover preview (shows which lines would change before the user commits to
// a click — Tim found the contiguous-range model non-obvious until he'd
// already clicked) ─────────────────────────────────────────────────────────

const hoveredIndex = ref<number | null>(null);

function onHoverCheckbox(index: number): void {
  hoveredIndex.value = index;
}

function onUnhoverCheckbox(index: number): void {
  if (hoveredIndex.value === index) hoveredIndex.value = null;
}

const previewRange = computed<SelectionRange | null>(() => {
  if (hoveredIndex.value == null) return null;
  return nextSelectionRange(currentSelectionRange.value, hoveredIndex.value);
});

/** True while hovering shows this line's selected state is about to flip —
 * whichever direction, added to the range or dropped from it. */
function isLinePreviewChanging(index: number): boolean {
  if (hoveredIndex.value == null) return false;
  const inPreview = previewRange.value != null && isInRange(previewRange.value, index);
  return inPreview !== isLineSelected(index);
}

function isInRange(range: SelectionRange, index: number): boolean {
  return index >= range.startIndex && index <= range.endIndex;
}

/** Soft-deleted lines within [startIndex, endIndex] are tombstones still sitting
 * in the array (see scriptConfig.ts's deleteLine) — hidden from the viewer, so
 * they must stay out of anything the user sees as "N lines selected" or that
 * acts on the selection, or a 3-line visible selection containing one hidden
 * tombstone would show as "3 lines selected" with only 2 rows on screen. */
function visibleIndicesInRange(startIndex: number, endIndex: number): number[] {
  const deletedOnPage = scriptConfigStore.getDeletedLines(currentPage.value);
  const indices: number[] = [];
  for (let i = startIndex; i <= endIndex; i++) {
    if (!deletedOnPage.includes(i)) indices.push(i);
  }
  return indices;
}

const selectionCount = computed(() => {
  if (!bulkEditStart.value || !bulkEditEnd.value) return 0;
  return visibleIndicesInRange(bulkEditStart.value.lineIndex, bulkEditEnd.value.lineIndex).length;
});

const selectionRangeLabel = computed(() => {
  if (!bulkEditStart.value || !bulkEditEnd.value) return '';
  const first = bulkEditStart.value.lineIndex + 1;
  const last = bulkEditEnd.value.lineIndex + 1;
  return first === last ? `Line ${first}` : `Lines ${first} to ${last}`;
});

const selectionPreviewLines = computed<SelectedLinePreview[]>(() => {
  if (!bulkEditStart.value || !bulkEditEnd.value) return [];
  const pageLines = scriptConfigStore.getTmpPage(currentPage.value);
  const result: SelectedLinePreview[] = [];
  for (const i of visibleIndicesInRange(
    bulkEditStart.value.lineIndex,
    bulkEditEnd.value.lineIndex
  )) {
    const line = pageLines[i];
    if (!line) continue;
    result.push({
      label: `Line ${i + 1}`,
      lineTypeLabel: lineTypeLabel(line.line_type),
      parts: line.line_parts.map((p) => ({
        characterId: p.character_id,
        characterGroupId: p.character_group_id,
      })),
    });
  }
  return result;
});

/** False if the lines either side of the selection could not be found, or the
 * selection changed while looking for them. */
async function loadBoundaryLines(): Promise<boolean> {
  const start = bulkEditStart.value;
  const end = bulkEditEnd.value;
  if (!start || !end) return false;
  const { page: startPage, lineIndex: startIndex } = start;
  const { page: endPage, lineIndex: endIndex } = end;

  // The neighbours may sit on an adjacent page (a soft-deleted row can push the nearest
  // live one past the page edge), so make sure both are loaded.
  // A page which failed to load would look like the start or end of the script
  if (startPage > 1 && !(await loadPage(startPage - 1))) return false;
  if (!(await loadPage(endPage + 1))) return false;

  if (bulkEditStart.value !== start || bulkEditEnd.value !== end) return false;

  // getPreviousLine/getNextLine skip soft-deleted rows, which a raw `lines[i - 1]` would
  // wrongly offer as the boundary. The selection never leaves the current page (it is
  // cleared on page change), so currentPage is both the start and end page here.
  previousLineOfStart.value = getPreviousLine(startIndex);
  nextLineOfEnd.value = getNextLine(endIndex);
  return true;
}

function openSetCharacterDialog(): void {
  setCharDialog.value?.show();
}

async function openMoveToSceneDialog(): Promise<void> {
  const start = bulkEditStart.value;
  const end = bulkEditEnd.value;
  const found = await loadBoundaryLines();
  // The selection can be cleared or changed while the pages are loading
  if (bulkEditStart.value !== start || bulkEditEnd.value !== end) return;
  if (!found) {
    toast.error('Unable to load the surrounding pages. Please try again.');
    return;
  }
  moveToSceneModal.value?.show();
}

/** Applies a change to every line in the active selection — shared by both the
 * "Set Character or Group" and "Move to Scene" actions, each building its own kind
 * of `BulkEditPayload`. */
function applyToSelection(payload: BulkEditPayload): void {
  if (!bulkEditStart.value || !bulkEditEnd.value) return;
  const pageLines = scriptConfigStore.getTmpPage(currentPage.value);
  for (const i of visibleIndicesInRange(
    bulkEditStart.value.lineIndex,
    bulkEditEnd.value.lineIndex
  )) {
    if (!pageLines[i]) continue;
    scriptConfigStore.setLine(currentPage.value, i, applyBulkPayloadToLine(pageLines[i]!, payload));
  }
}

function onSetCharacterApply(assignee: CharacterAssignee): void {
  applyToSelection({ kind: 'assignee', ...assignee });
  setCharDialog.value?.hide();
  clearSelection();
}

function onMoveToSceneApply(payload: { actId: number; sceneId: number }): void {
  applyToSelection({ kind: 'actScene', ...payload });
  moveToSceneModal.value?.hide();
  clearSelection();
}

/** Deletes the whole selection in descending index order — each `deleteLine` call
 * only shifts indices at or above the one it removed, so working top-down means
 * every earlier index in the loop is still the right one when its turn comes. */
function onDeleteSelection(): void {
  if (!bulkEditStart.value || !bulkEditEnd.value) return;
  const visible = visibleIndicesInRange(bulkEditStart.value.lineIndex, bulkEditEnd.value.lineIndex);
  // Descending order: each deleteLine call only shifts indices at or above the
  // one it removed (an unsaved line splices out), so working top-down means
  // every earlier index in this loop is still the right one when its turn comes.
  for (let i = visible.length - 1; i >= 0; i--) {
    deleteLine(currentPage.value, visible[i]!);
  }
  clearSelection();
}

watch(isEditor, () => setupAutoSave());
// An earlier save drops a page which it could not reload
watch(earlierSaveRunning, (running) => {
  if (!running && loaded.value && !pageLoaded.value) void retryPageLoad();
});
watch(
  [
    () => autoSaveSettings(userStore.userSettings).enabled,
    () => autoSaveSettings(userStore.userSettings).intervalMinutes,
  ],
  () => setupAutoSave()
);

// A page dropped for being damaged can be loaded again by someone else's fetch, such as
// after a revision change. Only a new fetch counts: after a failed reload of a save, the
// lines the store still holds are out of date
watch(
  [currentPage, () => scriptStore.script[String(currentPage.value)]],
  ([page, lines], [previousPage]) => {
    if (page !== previousPage || !lines || !loaded.value) return;
    if (pageLoaded.value || reloadingPage.value || isEditor.value) return;
    scriptConfigStore.addPage(page, scriptStore.getScriptPage(page));
  }
);

watch(currentPage, (val) => {
  localStorage.setItem('scriptEditPage', val.toString());
  hoveredIndex.value = null;
  // The old page stays usable while the new one loads, and the selection is held as
  // positions, so anything ticked meanwhile would name lines on the new page
  setCharDialog.value?.hide();
  moveToSceneModal.value?.hide();
  clearSelection();
});

onMounted(async () => {
  window.addEventListener('resize', calculateNavbarHeight);
  calculateNavbarHeight();

  await Promise.all([
    showStore.getActList(),
    showStore.getSceneList(),
    showStore.getCharacterList(),
    showStore.getCharacterGroupList(),
    scriptStore.getStageDirectionStyles(),
    scriptConfigStore.getScriptConfigStatus().then((ok) => {
      if (!ok) toast.error('Could not load editor status — try refreshing the page');
    }),
    loadForDisplay(),
  ]);

  const storedPage = Number(localStorage.getItem('scriptEditPage') ?? 1);
  const startPage = Number.isInteger(storedPage) && storedPage >= 1 ? storedPage : 1;
  // Stay on that page if it fails to load, so that Retry asks for it again
  if (!(await goToPageInner(startPage))) currentPage.value = startPage;

  loaded.value = true;
  setupAutoSave();
});

onUnmounted(() => {
  window.removeEventListener('resize', calculateNavbarHeight);
});
</script>

<style scoped>
.script-editor-container {
  position: relative;
}
.sticky-header {
  position: sticky;
  z-index: 100;
  padding: 10px 0;
  border-bottom: 1px solid #dee2e6;
  background: var(--body-background);
}
/* Matches .line-row-selected in ScriptLineViewer.vue exactly (that rule is
   scoped there and can't be reused directly) — applied to the whole wrapping
   row, not AddLineDivider's own inner element, so it's flush with the line
   rows' own left edge instead of starting a few columns in. Without this a
   selected range's background read as separate highlighted rows with a plain
   gap between each, rather than one continuous block. */
.add-line-divider-row-selected {
  background-color: rgba(var(--bs-success-rgb), 0.08);
  box-shadow: inset 3px 0 0 var(--bs-success);
}
.add-end-footer {
  /* Pinned to the bottom of the viewport regardless of scroll position, like
     .sticky-header is pinned to the top — Tim asked for this after the first
     build only showed it once scrolled all the way to the last line. */
  position: sticky;
  bottom: 0;
  z-index: 90;
  padding: 14px 12px;
  background: var(--body-background);
  /* box-shadow, not border-top: CollabScriptEditor.vue's own .sticky-header
     documents why a border on a sticky element paints over a popover that
     should sit above it in Chromium — same fix applied here pre-emptively.
     --bs-border-color (what the old border-top used) also resolves to
     Bootstrap's light default on this theme — --bs-gray-700 instead, same
     reasoning as ScriptLineEditor.vue's --bs-dark note. */
  box-shadow: 0 -1px 0 0 var(--bs-gray-700);
}
</style>
