<template>
  <BRow
    ref="scriptContainerRow"
    :aria-hidden="intervalActive ? 'true' : null"
    :style="{ 'margin-right': stageManagerMode ? '0px' : '-15px' }"
  >
    <BCol
      id="script-container"
      cols="12"
      class="script-container"
      :data-following="isScriptFollowing"
    >
      <div v-if="!initialLoad" class="text-center center-spinner">
        <BSpinner style="width: 10rem; height: 10rem" variant="info" />
      </div>
      <template v-else>
        <template v-if="scriptMode === 2">
          <template v-for="page in pageIter" :key="`page_${page}`">
            <BAlert
              v-if="scriptStore.incompletePages.includes(page)"
              :model-value="true"
              variant="warning"
              class="incomplete-page-warning"
            >
              Page {{ page }} is damaged: its lines may be incomplete or out of order.
            </BAlert>
            <BAlert
              v-if="missingPages.includes(page)"
              :model-value="true"
              variant="warning"
              class="failed-page-notice"
            >
              Page {{ page }} could not be loaded. Retrying…
            </BAlert>
            <ScriptLineViewerCompact
              v-for="(line, index) in scriptStore.getScriptPage(page)"
              v-show="
                !isWholeLineCut(line, scriptStore.cuts) && line.line_type !== LINE_TYPES.SPACING
              "
              :id="`page_${page}_line_${index}`"
              :key="`page_${page}_line_${index}_ADDMODE:${cueAddMode}_CUES:${scriptStore.cuesForLine(line.id).length}`"
              class="script-item"
              :line-index="index"
              :line="line"
              :acts="showStore.actList"
              :scenes="showStore.sceneList"
              :characters="showStore.characterList"
              :character-groups="showStore.characterGroupList"
              :previous-line="getPreviousLineForIndex(page, index)"
              :previous-line-index="getPreviousLineIndex(page, index)"
              :cue-types="showStore.cueTypes"
              :cues="scriptStore.cuesForLine(line.id)"
              :cuts="scriptStore.cuts"
              :stage-direction-styles="scriptStore.stageDirectionStyles"
              :stage-direction-style-overrides="userStore.stageDirectionStyleOverrides"
              :is-script-leader="isScriptLeader"
              :cue-add-mode="cueAddMode"
              :spacing-before="getSpacingBefore(page, index)"
              @last-line-change="handleLastLineChange"
              @first-line-change="handleFirstLineChange"
              @start-interval="configureInterval"
              @add-cue="openNewCueModal"
            />
          </template>
        </template>
        <template v-else>
          <template v-for="page in pageIter" :key="`page_${page}`">
            <BAlert
              v-if="scriptStore.incompletePages.includes(page)"
              :model-value="true"
              variant="warning"
              class="incomplete-page-warning"
            >
              Page {{ page }} is damaged: its lines may be incomplete or out of order.
            </BAlert>
            <BAlert
              v-if="missingPages.includes(page)"
              :model-value="true"
              variant="warning"
              class="failed-page-notice"
            >
              Page {{ page }} could not be loaded. Retrying…
            </BAlert>
            <ScriptLineViewer
              v-for="(line, index) in scriptStore.getScriptPage(page)"
              v-show="
                !isWholeLineCut(line, scriptStore.cuts) && line.line_type !== LINE_TYPES.SPACING
              "
              :id="`page_${page}_line_${index}`"
              :key="`page_${page}_line_${index}_ADDMODE:${cueAddMode}_CUES:${scriptStore.cuesForLine(line.id).length}`"
              class="script-item"
              :line-index="index"
              :line="line"
              :acts="showStore.actList"
              :scenes="showStore.sceneList"
              :characters="showStore.characterList"
              :character-groups="showStore.characterGroupList"
              :previous-line="getPreviousLineForIndex(page, index)"
              :previous-line-index="getPreviousLineIndex(page, index)"
              :cue-types="showStore.cueTypes"
              :cues="scriptStore.cuesForLine(line.id)"
              :cuts="scriptStore.cuts"
              :stage-direction-styles="scriptStore.stageDirectionStyles"
              :stage-direction-style-overrides="userStore.stageDirectionStyleOverrides"
              :is-script-leader="isScriptLeader"
              :cue-add-mode="cueAddMode"
              :spacing-before="getSpacingBefore(page, index)"
              @last-line-change="handleLastLineChange"
              @first-line-change="handleFirstLineChange"
              @start-interval="configureInterval"
              @add-cue="openNewCueModal"
            />
          </template>
        </template>
        <BRow class="script-footer">
          <BCol>
            <BButtonGroup>
              <BButton variant="danger" :disabled="stoppingSession" @click.stop="stopShow">
                End Show
              </BButton>
            </BButtonGroup>
          </BCol>
        </BRow>
      </template>
    </BCol>

    <!-- Start Interval Modal -->
    <BModal
      ref="intervalModal"
      title="Start Interval"
      ok-title="Start"
      :ok-disabled="intervalTimerLength === 0"
      ok-only
      ok-variant="success"
      @show="
        intervalModalOpen = true;
        resetIntervalState();
      "
      @hidden="
        intervalModalOpen = false;
        resetIntervalState();
      "
      @ok="startInterval"
    >
      <BContainer fluid class="mx-0">
        <BRow class="justify-content-center mb-3">
          <BCol md="auto">
            <div class="d-flex align-items-center gap-2">
              <div class="text-center">
                <label class="form-label" for="interval-hours">Hours</label>
                <BFormInput
                  id="interval-hours"
                  v-model.number="intervalHours"
                  type="number"
                  min="0"
                  max="23"
                  style="width: 5rem; text-align: center"
                />
              </div>
              <span class="fs-4 pt-3">:</span>
              <div class="text-center">
                <label class="form-label" for="interval-minutes">Minutes</label>
                <BFormInput
                  id="interval-minutes"
                  v-model.number="intervalMinutes"
                  type="number"
                  min="0"
                  max="59"
                  style="width: 5rem; text-align: center"
                />
              </div>
              <span class="fs-4 pt-3">:</span>
              <div class="text-center">
                <label class="form-label" for="interval-seconds">Seconds</label>
                <BFormInput
                  id="interval-seconds"
                  v-model.number="intervalSeconds"
                  type="number"
                  min="0"
                  max="59"
                  style="width: 5rem; text-align: center"
                />
              </div>
            </div>
          </BCol>
        </BRow>
        <BRow class="justify-content-center">
          <BCol md="auto">
            <BAlert variant="info" :model-value="true">
              Select the length of the interval (HH:MM:SS)
            </BAlert>
          </BCol>
        </BRow>
      </BContainer>
    </BModal>

    <!-- Add Cue Modal (tabs: Individual Cue / Cue Group) -->
    <BModal
      ref="newCueModal"
      title="Add Cue"
      size="lg"
      scrollable
      @show="newCueModalOpen = true"
      @hidden="onNewCueHidden"
    >
      <fieldset :disabled="lockedNewCue">
        <BTabs v-model:index="activeTab" class="mt-1">
          <BTab title="Individual Cue">
            <BForm class="mt-3" @submit.stop.prevent="onSubmitNewCue">
              <BFormGroup label="Cue Type" label-for="cue-type-input">
                <BFormSelect
                  id="cue-type-input"
                  :model-value="newCueFormState.cueType"
                  :options="cueTypeOptions"
                  :state="validateFieldState('cueType')"
                  @update:model-value="v$.newCueFormState.cueType.$model = $event"
                />
                <BFormInvalidFeedback>This is a required field.</BFormInvalidFeedback>
              </BFormGroup>
              <BFormGroup label="Identifier" label-for="ident-input">
                <BFormInput
                  id="ident-input"
                  :model-value="newCueFormState.ident"
                  :state="validateFieldState('ident')"
                  @update:model-value="v$.newCueFormState.ident.$model = $event"
                />
                <BFormInvalidFeedback>This is a required field.</BFormInvalidFeedback>
                <BFormText v-if="isDuplicateCue" class="text-warning">
                  A cue with this identifier already exists for this cue type
                </BFormText>
              </BFormGroup>
            </BForm>
          </BTab>
          <BTab title="Cue Group">
            <CueGroupForm
              ref="newGroupForm"
              :cue-type-options="cueTypeOptions"
              class="mt-3"
              @update:valid="newGroupFormValid = $event"
            />
          </BTab>
        </BTabs>
      </fieldset>
      <template #footer>
        <BButton variant="secondary" @click="(newCueModal as any)?.hide()">Cancel</BButton>
        <template v-if="activeTab === 0">
          <BButton
            variant="primary"
            :disabled="v$.newCueFormState.$invalid || submittingNewCue"
            @click="onSubmitNewCue"
          >
            {{ submittingNewCue ? 'Adding…' : 'Add Cue' }}
          </BButton>
        </template>
        <template v-else>
          <BButton
            variant="primary"
            :disabled="!newGroupFormValid || submittingNewCue"
            @click="onSubmitNewCueGroup"
          >
            {{ submittingNewCue ? 'Saving…' : 'Save Group' }}
          </BButton>
        </template>
      </template>
    </BModal>
  </BRow>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useVuelidate } from '@vuelidate/core';
import { required } from '@vuelidate/validators';
import { debounce } from 'lodash';
import log from 'loglevel';

import { makeURL } from '@/js/utils';
import { isWholeLineCut } from '@/js/scriptUtils';
import { LINE_TYPES } from '@/constants/lineTypes';
import { useShowStore } from '@/stores/show';
import { useScriptStore } from '@/stores/script';
import { useUserStore } from '@/stores/user';
import { useSystemStore } from '@/stores/system';
import { useWebSocket } from '@/composables/useWebSocket';
import { toast } from '@/js/toast';
import { useModalSave } from '@/composables/useModalSave';
import ScriptLineViewer from './ScriptLineViewer.vue';
import ScriptLineViewerCompact from './ScriptLineViewerCompact.vue';
import CueGroupForm from '@/components/show/config/cues/CueGroupForm.vue';
import type { ScriptLine } from '@/types/api/script';

const props = defineProps<{
  isScriptFollowing: boolean;
  isScriptLeader: boolean;
  sessionFollowData: Record<string, unknown>;
  initialLineRef: string | null;
  intervalActive: boolean;
  scriptMode: number;
  stageManagerMode: boolean;
  showCurrentCueFooter: boolean;
}>();

const emit = defineEmits<{
  'page-change': [page: number];
  'current-line-change': [lineOnPage: number];
  'script-loaded': [];
}>();

const showStore = useShowStore();
const scriptStore = useScriptStore();
const userStore = useUserStore();
const systemStore = useSystemStore();
const { sendObj } = useWebSocket();

// Template refs
const intervalModal = ref<InstanceType<(typeof import('bootstrap-vue-next'))['BModal']> | null>(
  null
);
const newCueModal = ref<InstanceType<(typeof import('bootstrap-vue-next'))['BModal']> | null>(null);
const newGroupForm = ref<InstanceType<typeof CueGroupForm> | null>(null);

// Page loading state
const currentLoadedPage = ref(0);
const currentMaxPage = ref(0);
const currentFirstPage = ref(1);
const currentLastPage = ref(1);
const currentMinLoadedPage = ref<number | null>(null);
const pageBatchSize = 3;
// How long to wait before asking for a failed page again. The last is repeated
const retryDelaysMs = [2000, 4000, 8000, 15000];
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let retrying = false;
let retryCount = 0;
let unmounted = false;
// Where the view should be, while the page it is on has not arrived
let awaitedPosition: { page: number; line: number } | null = null;
const assignedLastLine = ref(false);

// Script load state
const initialLoad = ref(false);
const fullLoad = ref(false);

// Navigation state
const currentPage = ref(1);
const currentLineOnPage = ref(0);
const currentLine = ref<string | null>(null);
const previousLine = ref<string | null>(null);
const isScrollingProgrammatically = ref(false);

// UI state
const cueAddMode = ref(false);
const intervalModalOpen = ref(false);
const newCueModalOpen = ref(false);

// Cue modal state
const newCueFormState = ref({
  cueType: null as number | null,
  ident: null as string | null,
  lineId: null as number | null,
});
// One for both tabs, so that neither can be submitted while the other is saving
const {
  saving: submittingNewCue,
  locked: lockedNewCue,
  save: saveNewCue,
  dismiss: dismissNewCue,
} = useModalSave('new cue');
const activeTab = ref(0);
const newGroupFormValid = ref(false);

// Interval modal state
const intervalActId = ref<number | null>(null);
const intervalHours = ref(0);
const intervalMinutes = ref(0);
const intervalSeconds = ref(0);

// Session control
const stoppingSession = ref(false);

// Vuelidate
const rules = {
  newCueFormState: {
    cueType: { required },
    ident: { required },
    lineId: { required },
  },
};
const v$ = useVuelidate(rules, { newCueFormState });

// Computed
const pageIter = computed(() => [...new Array(currentMaxPage.value).keys()].map((i) => i + 1));

/** Pages this view has asked for and does not have. */
const missingPages = computed(() =>
  pageIter.value.filter(
    (page) =>
      page >= (currentMinLoadedPage.value ?? 1) &&
      page <= currentLoadedPage.value &&
      scriptStore.failedPages.includes(page)
  )
);

const intervalTimerLength = computed(
  () => intervalHours.value * 3600 + intervalMinutes.value * 60 + intervalSeconds.value
);

const cueTypeOptions = computed(() => [
  { value: null, text: 'N/A' },
  ...showStore.cueTypes.map((ct) => ({ value: ct.id, text: `${ct.prefix}: ${ct.description}` })),
]);

const isDuplicateCue = computed(() => {
  if (!newCueFormState.value.ident || !newCueFormState.value.cueType) return false;
  const allCues = Object.values(scriptStore.cues).flat();
  return allCues.some(
    (cue) =>
      cue.cue_type_id === newCueFormState.value.cueType && cue.ident === newCueFormState.value.ident
  );
});

// Debounced resize handler
const debounceContentSize = debounce(computeContentSize, 100);

// --- Navigation ---

function getPreviousLineForIndex(pageIndex: number, lineIndex: number): ScriptLine | null {
  if (lineIndex > 0) {
    return scriptStore.getScriptPage(pageIndex)[lineIndex - 1] ?? null;
  }
  let loopPageNo = pageIndex - 1;
  while (loopPageNo >= 1) {
    const loopPage = scriptStore.getScriptPage(loopPageNo);
    if (loopPage.length > 0) return loopPage[loopPage.length - 1];
    loopPageNo--;
  }
  return null;
}

function getPreviousLineIndex(pageIndex: number, lineIndex: number): number | null {
  if (lineIndex > 0) return lineIndex - 1;
  let loopPageNo = pageIndex - 1;
  while (loopPageNo >= 1) {
    const loopPage = scriptStore.getScriptPage(loopPageNo);
    if (loopPage.length > 0) return loopPage.length - 1;
    loopPageNo--;
  }
  return null;
}

function getSpacingBefore(page: number, index: number): number {
  let spacingCount = 0;
  let currentPageIdx = page;
  let currentIndex = index - 1;

  while (currentPageIdx >= 1) {
    if (currentIndex < 0) {
      currentPageIdx--;
      if (currentPageIdx < 1) break;
      const prevPageLines = scriptStore.getScriptPage(currentPageIdx);
      if (!prevPageLines || prevPageLines.length === 0) break;
      currentIndex = prevPageLines.length - 1;
      continue;
    }
    const pageLines = scriptStore.getScriptPage(currentPageIdx);
    if (!pageLines || currentIndex >= pageLines.length) break;
    const line = pageLines[currentIndex];
    if (line.line_type === LINE_TYPES.SPACING) {
      spacingCount++;
      currentIndex--;
    } else {
      break;
    }
  }
  return spacingCount;
}

function scrollToElement(element: Element | null): void {
  const container = document.getElementById('script-container');
  if (!container || !element) return;
  const elementRect = element.getBoundingClientRect();
  const containerRect = container.getBoundingClientRect();
  container.scrollTop = elementRect.top - containerRect.top + container.scrollTop;
}

function getPreviousLinePosition(
  curPage: number,
  curLine: number
): { page: number; line: number; atStart: boolean } {
  const line = curLine - 1;
  if (line >= 0) return { page: curPage, line, atStart: false };
  const prevPage = curPage - 1;
  if (prevPage < 1) return { page: 1, line: 0, atStart: true };
  const prevPageLines = scriptStore.getScriptPage(prevPage);
  if (!prevPageLines || prevPageLines.length === 0)
    return { page: prevPage, line: -1, atStart: false };
  return { page: prevPage, line: prevPageLines.length - 1, atStart: false };
}

function isLineVisible(page: number, line: number): boolean {
  const pageLines = scriptStore.getScriptPage(page);
  return !!(
    pageLines &&
    line < pageLines.length &&
    !isWholeLineCut(pageLines[line], scriptStore.cuts)
  );
}

function findContextElement(
  targetPage: number,
  targetLineOnPage: number,
  contextLines: number
): Element | null {
  let curPage = targetPage;
  let curLine = targetLineOnPage;
  let visibleLinesFound = 0;

  while (visibleLinesFound < contextLines && curPage >= 1) {
    const pos = getPreviousLinePosition(curPage, curLine);
    if (pos.atStart) return document.getElementById('page_1_line_0');
    curPage = pos.page;
    curLine = pos.line;
    if (curLine < 0) continue;
    if (isLineVisible(curPage, curLine)) {
      visibleLinesFound++;
      if (visibleLinesFound >= contextLines) {
        return document.getElementById(`page_${curPage}_line_${curLine}`);
      }
    }
  }
  return visibleLinesFound > 0 ? document.getElementById(`page_${curPage}_line_${curLine}`) : null;
}

function navigateTo(targetPage: number, targetLineOnPage: number, preventScroll = false): boolean {
  if (targetPage > currentLoadedPage.value) return false;
  const pageLines = scriptStore.getScriptPage(targetPage);
  if (!pageLines || targetLineOnPage >= pageLines.length) return false;

  currentPage.value = targetPage;
  currentLineOnPage.value = targetLineOnPage;
  awaitedPosition = null;
  emit('page-change', targetPage);
  emit('current-line-change', targetLineOnPage);

  const targetElementId = `page_${targetPage}_line_${targetLineOnPage}`;
  const targetElement = document.getElementById(targetElementId);
  if (!targetElement) {
    log.error(`Could not find element for line: ${targetElementId}`);
    return false;
  }

  document.querySelectorAll('.script-item').forEach((el) => el.classList.remove('current-line'));
  targetElement.classList.add('current-line');

  previousLine.value = currentLine.value;
  currentLine.value = targetElementId;

  if (!preventScroll) {
    isScrollingProgrammatically.value = true;
    const contextElement = findContextElement(targetPage, targetLineOnPage, 3);
    scrollToElement(contextElement ?? targetElement);

    if (fullLoad.value && props.isScriptLeader) {
      sendObj({
        OP: 'SCRIPT_SCROLL',
        DATA: { previous_line: previousLine.value, current_line: currentLine.value },
      });
    }

    setTimeout(() => {
      isScrollingProgrammatically.value = false;
      computeScriptBoundaries();
    }, 50);
  }

  return true;
}

function moveBackwardOnePage(newPage: number): { page: number; line: number; done: boolean } {
  const prevPage = newPage - 1;
  if (prevPage < 1) return { page: 1, line: 0, done: true };
  const prevPageLines = scriptStore.getScriptPage(prevPage);
  if (!prevPageLines) return { page: prevPage, line: 0, done: true };
  return { page: prevPage, line: Math.max(prevPageLines.length - 1, 0), done: false };
}

function moveForwardOnePage(
  newPage: number,
  currentPageLines: unknown[]
): { page: number; line: number; done: boolean } {
  const nextPage = newPage + 1;
  if (nextPage > currentLoadedPage.value) {
    return { page: currentLoadedPage.value, line: currentPageLines.length - 1, done: true };
  }
  return { page: nextPage, line: 0, done: false };
}

function navigateRelative(deltaLine: number): boolean {
  if (deltaLine === 0) return true;
  const direction = deltaLine > 0 ? 1 : -1;
  let newPage = currentPage.value;
  let newLineOnPage = currentLineOnPage.value;
  let visibleLinesMoved = 0;
  if (missingPages.value.includes(newPage)) {
    if (deltaLine > 0) return false;
    // Back to the page before, as there are no lines here to step through
    newLineOnPage = 0;
  }

  while (visibleLinesMoved < Math.abs(deltaLine)) {
    newLineOnPage += direction;
    let done = false;
    if (newLineOnPage < 0) {
      ({ page: newPage, line: newLineOnPage, done } = moveBackwardOnePage(newPage));
    } else {
      const currentPageLines = scriptStore.getScriptPage(newPage);
      if (!currentPageLines) break;
      if (newLineOnPage >= currentPageLines.length) {
        ({
          page: newPage,
          line: newLineOnPage,
          done,
        } = moveForwardOnePage(newPage, currentPageLines));
      }
    }
    if (done) break;
    const pageLines = scriptStore.getScriptPage(newPage);
    if (!pageLines || newLineOnPage >= pageLines.length) break;
    if (!isWholeLineCut(pageLines[newLineOnPage], scriptStore.cuts)) visibleLinesMoved++;
    if (visibleLinesMoved >= Math.abs(deltaLine)) break;
  }
  return navigateTo(newPage, newLineOnPage);
}

// --- Keyboard/wheel handlers ---

function handleKeyPress(event: KeyboardEvent): void {
  if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
    handleKeyNavigation(event);
  } else if (event.key === 'PageUp' || event.key === 'PageDown') {
    handlePageNavigation(event);
  } else if (event.key === 'C') {
    handleCueEditToggle(event);
  }
}

function handleCueEditToggle(event: KeyboardEvent): void {
  event.preventDefault();
  if (systemStore.isShowEditor) {
    cueAddMode.value = !cueAddMode.value;
  } else {
    cueAddMode.value = false;
  }
}

function handleKeyNavigation(event: KeyboardEvent): void {
  if (
    !props.isScriptLeader ||
    !initialLoad.value ||
    isScrollingProgrammatically.value ||
    props.intervalActive ||
    intervalModalOpen.value ||
    newCueModalOpen.value
  )
    return;
  event.preventDefault();
  navigateRelative(event.key === 'ArrowDown' ? 1 : -1);
}

function handlePageNavigation(event: KeyboardEvent): void {
  if (
    !props.isScriptLeader ||
    !initialLoad.value ||
    isScrollingProgrammatically.value ||
    props.intervalActive ||
    intervalModalOpen.value ||
    newCueModalOpen.value
  )
    return;
  event.preventDefault();
  const isPageDown = event.key === 'PageDown';
  if (isPageDown && missingPages.value.includes(currentPage.value)) return;
  let targetPage = currentPage.value + (isPageDown ? 1 : -1);
  if (targetPage < 1) targetPage = 1;
  else if (targetPage > currentLoadedPage.value) return;
  navigateTo(targetPage, 0);
}

function handleWheelNavigation(event: WheelEvent): void {
  if (
    !props.isScriptLeader ||
    !initialLoad.value ||
    isScrollingProgrammatically.value ||
    props.intervalActive ||
    intervalModalOpen.value ||
    newCueModalOpen.value
  )
    return;
  const scriptContainer = document.getElementById('script-container');
  if (!scriptContainer) return;
  const isAtTop = scriptContainer.scrollTop === 0;
  const isAtBottom =
    scriptContainer.scrollHeight - scriptContainer.scrollTop === scriptContainer.clientHeight;
  if ((event.deltaY > 0 && !isAtBottom) || (event.deltaY < 0 && !isAtTop)) {
    event.preventDefault();
    navigateRelative(event.deltaY > 0 ? 1 : -1);
  }
}

// --- Follow watcher ---

function handleFollowDataChange(): void {
  const followData = props.sessionFollowData;
  if (props.isScriptFollowing && followData.current_line) {
    // The leader is elsewhere now, even if that page isn't held
    awaitedPosition = null;
    const lineRef = followData.current_line as string;
    const currentLineElement = document.getElementById(lineRef);
    if (currentLineElement != null) {
      const idParts = lineRef.split('_');
      const page = Number.parseInt(idParts[1], 10);
      const line = Number.parseInt(idParts[3], 10);

      document
        .querySelectorAll('.script-item')
        .forEach((el) => el.classList.remove('current-line'));
      currentLineElement.classList.add('current-line');

      const contextElement = findContextElement(page, line, 3);
      scrollToElement(contextElement ?? currentLineElement);

      currentPage.value = page;
      currentLineOnPage.value = line;
      emit('page-change', page);
      emit('current-line-change', line);
      computeScriptBoundaries();
    } else {
      const parts = lineRef.split('_');
      awaitPosition(Number.parseInt(parts[1], 10), Number.parseInt(parts[3], 10));
    }
  }
}

// --- Script boundaries ---

function computeScriptBoundaries(): void {
  if (isScrollingProgrammatically.value) return;
  const scriptContainer = document.getElementById('script-container');
  if (!scriptContainer) return;

  const containerRect = scriptContainer.getBoundingClientRect();
  const cutoffTop = containerRect.top;
  const cutoffBottom = containerRect.top + scriptContainer.clientHeight;
  const scriptItems = scriptContainer.querySelectorAll<HTMLElement>('.script-item');

  let firstAssigned = false;
  scriptItems.forEach((el) => el.classList.remove('first-script-element'));
  for (const el of Array.from(scriptItems)) {
    const rect = el.getBoundingClientRect();
    if (rect.top >= cutoffTop) {
      el.classList.add('first-script-element');
      firstAssigned = true;
      break;
    }
  }
  if (!firstAssigned && scriptItems.length > 0) {
    scriptItems[0].classList.add('first-script-element');
  }

  let lastObject: HTMLElement | null = null;
  let assignedLast = false;
  scriptItems.forEach((el) => el.classList.remove('last-script-element'));
  for (const el of Array.from(scriptItems)) {
    const rect = el.getBoundingClientRect();
    if (rect.top >= cutoffBottom) {
      el.classList.add('last-script-element');
      assignedLast = true;
      break;
    }
    if (rect.top < cutoffBottom) lastObject = el;
  }
  assignedLastLine.value = assignedLast;
  if (!assignedLast && lastObject) {
    lastObject.classList.add('last-script-element');
  }
}

function computeContentSize(): void {
  const scriptContainer = document.getElementById('script-container');
  if (!scriptContainer) return;
  const footer = document.getElementById('current-cue-footer');
  const footerHeight = footer ? footer.getBoundingClientRect().height : 0;
  const startPos = scriptContainer.getBoundingClientRect().top;
  const boxHeight = document.documentElement.clientHeight - startPos - footerHeight;
  scriptContainer.style.height = `${boxHeight - 10}px`;
  computeScriptBoundaries();
}

let footerResizeObserver: ResizeObserver | null = null;

function observeFooterResize(): void {
  footerResizeObserver?.disconnect();
  footerResizeObserver = null;
  const footer = document.getElementById('current-cue-footer');
  if (footer) {
    footerResizeObserver = new ResizeObserver(() => debounceContentSize());
    footerResizeObserver.observe(footer);
  }
}

// --- Script loading ---

async function loadCompiledScript(): Promise<boolean> {
  const response = await fetch(makeURL('/api/v1/show/script/compiled'));
  if (!response.ok) return false;
  const respJson = await response.json();
  let maxLoadedPage = 1;
  let minLoadedPage = Number.POSITIVE_INFINITY;
  Object.entries(respJson).forEach(([pageStr, pageContents]) => {
    const pageNumber = Number.parseInt(pageStr, 10);
    if (pageNumber > maxLoadedPage) maxLoadedPage = pageNumber;
    if (pageNumber < minLoadedPage) minLoadedPage = pageNumber;
    scriptStore.script[String(pageNumber)] = pageContents as ScriptLine[];
    scriptStore.markPageComplete(pageNumber);
  });
  currentLoadedPage.value = maxLoadedPage;
  currentMinLoadedPage.value = minLoadedPage;
  return true;
}

async function loadNextPage(): Promise<void> {
  if (currentLoadedPage.value < currentMaxPage.value) {
    currentLoadedPage.value++;
    await scriptStore.loadScriptPage(currentLoadedPage.value, { partial: true });
  }
}

// --- Failed pages ---

function scheduleRetry(): void {
  if (retryTimer || retrying || unmounted) return;
  if (missingPages.value.length === 0) {
    retryCount = 0;
    return;
  }
  const delay = retryDelaysMs[Math.min(retryCount, retryDelaysMs.length - 1)];
  retryTimer = setTimeout(retryMissingPages, delay);
}

async function retryMissingPages(): Promise<void> {
  retryTimer = null;
  retrying = true;
  retryCount++;
  await Promise.all(
    missingPages.value.map((page) => scriptStore.loadScriptPage(page, { partial: true }))
  );
  retrying = false;
  scheduleRetry();
}

function isInView(element: Element, container: Element): boolean {
  const offset = element.getBoundingClientRect().top - container.getBoundingClientRect().top;
  return offset >= 0 && offset < container.clientHeight;
}

/** Keep the view where it is as a page arrives, then go to anything which was waiting for it. */
async function showArrivedPages(): Promise<void> {
  const container = document.getElementById('script-container');
  // Measured before the page is drawn, so this must be called ahead of the render
  // The current line, unless the viewer has scrolled away from it
  const current = container?.querySelector('.current-line');
  const anchor =
    container && current && isInView(current, container)
      ? current
      : container?.querySelector('.first-script-element');
  const top = anchor?.getBoundingClientRect().top ?? 0;
  await nextTick();
  if (unmounted || !fullLoad.value) return;
  if (container && anchor) container.scrollTop += anchor.getBoundingClientRect().top - top;
  if (props.isScriptFollowing && props.sessionFollowData.current_line) {
    handleFollowDataChange();
  } else if (awaitedPosition) {
    navigateTo(awaitedPosition.page, awaitedPosition.line);
  }
  computeScriptBoundaries();
}

watch(missingPages, (pages, before) => {
  if (before.some((page) => !pages.includes(page))) void showArrivedPages();
  scheduleRetry();
});

// --- Lazy-load handlers from line components ---

async function handleLastLineChange(lastPage: number, _lineIndex: number): Promise<void> {
  currentLastPage.value = lastPage;
  const cutoffPage = currentLoadedPage.value - pageBatchSize;
  if (lastPage >= cutoffPage && currentLoadedPage.value < currentMaxPage.value) {
    for (let i = 0; i < pageBatchSize; i++) await loadNextPage();
    computeScriptBoundaries();
    while (!assignedLastLine.value && currentLoadedPage.value < currentMaxPage.value) {
      await loadNextPage();
      // Once drawn, so that the new lines are measured
      await nextTick();
      computeScriptBoundaries();
    }
  }
  await nextTick();
}

async function handleFirstLineChange(
  firstPage: number,
  lineIndex: number,
  prevLine: string | null
): Promise<void> {
  currentFirstPage.value = firstPage;
  previousLine.value = prevLine;
  currentLine.value = `page_${firstPage}_line_${lineIndex}`;

  const cutoffPage = firstPage - pageBatchSize;
  if ((currentMinLoadedPage.value ?? 0) > cutoffPage) {
    for (let i = 0; i < pageBatchSize; i++) {
      if ((currentMinLoadedPage.value ?? 0) > 1) {
        currentMinLoadedPage.value = (currentMinLoadedPage.value ?? 1) - 1;
        await scriptStore.loadScriptPage(currentMinLoadedPage.value, { partial: true });
      }
    }
  }
}

// --- Interval modal ---

function configureInterval(actId: number): void {
  intervalActId.value = actId;
  (intervalModal.value as any)?.show();
}

function resetIntervalState(): void {
  intervalHours.value = 0;
  intervalMinutes.value = 0;
  intervalSeconds.value = 0;
}

function startInterval(): void {
  sendObj({
    OP: 'BEGIN_INTERVAL',
    DATA: { actId: intervalActId.value, length: intervalTimerLength.value },
  });
  toast.success('Interval started!');
}

// --- Cue modal ---

function openNewCueModal(lineId: number): void {
  activeTab.value = 0;
  newGroupFormValid.value = false;
  newCueFormState.value = { cueType: null, ident: null, lineId: lineId };
  nextTick(() => {
    v$.value.$reset();
    newGroupForm.value?.reset();
  });
  (newCueModal.value as any)?.show();
}

function onNewCueHidden(): void {
  newCueModalOpen.value = false;
  resetNewCueForm();
}

function resetNewCueForm(): void {
  newCueFormState.value = { cueType: null, ident: null, lineId: null };
  activeTab.value = 0;
  newGroupFormValid.value = false;
  dismissNewCue();
  nextTick(() => {
    v$.value.$reset();
    newGroupForm.value?.reset();
  });
}

function validateFieldState(field: 'cueType' | 'ident'): boolean | null {
  const f = v$.value.newCueFormState[field];
  return f.$dirty ? !f.$error : null;
}

async function onSubmitNewCue(): Promise<void> {
  v$.value.newCueFormState.$touch();
  if (v$.value.newCueFormState.$invalid) return;
  await saveNewCue(
    () =>
      scriptStore.addNewCue({
        cueType: newCueFormState.value.cueType!,
        ident: newCueFormState.value.ident!,
        lineId: newCueFormState.value.lineId!,
      }),
    () => (newCueModal.value as any)?.hide()
  );
}

async function onSubmitNewCueGroup(): Promise<void> {
  if (!newGroupFormValid.value || !newGroupForm.value) return;
  const data = newGroupForm.value.getFormData();
  await saveNewCue(
    () =>
      scriptStore.addCueGroup({
        cueTypeId: data.cueTypeId!,
        labelOverride: data.labelOverride || undefined,
        lineId: newCueFormState.value.lineId!,
        cues: data.cues.map((c, i) => ({ ident: c.ident, sortOrder: i })),
      }),
    () => (newCueModal.value as any)?.hide()
  );
}

// --- Stop show ---

async function stopShow(): Promise<void> {
  stoppingSession.value = true;
  try {
    const response = await fetch(makeURL('/api/v1/show/sessions/stop'), { method: 'POST' });
    if (response.ok) {
      toast.success('Stopped show session');
    } else {
      log.error('Unable to stop show session');
      toast.error('Unable to stop show session');
    }
  } catch (error) {
    log.error('Unable to stop show session', error);
    toast.error('Unable to stop show session');
  } finally {
    stoppingSession.value = false;
  }
}

// --- Lifecycle ---

/** Take up a position on a page which hasn't arrived, to be shown when it does. */
function awaitPosition(page: number, line: number): void {
  if (!missingPages.value.includes(page)) return;
  currentPage.value = page;
  currentLineOnPage.value = line;
  awaitedPosition = { page, line };
}

function goToInitialPosition(page: number, line: number): void {
  if (!navigateTo(page, line)) awaitPosition(page, line);
}

onMounted(async () => {
  await Promise.all([
    userStore.getCurrentUser().then(async () => {
      if (userStore.currentUser != null) {
        await Promise.all([
          userStore.getStageDirectionStyleOverrides(),
          userStore.getCueColourOverrides(),
        ]);
      }
    }),
    showStore.getSceneList(),
    showStore.getCharacterList(),
    showStore.getCharacterGroupList(),
    showStore.getCueTypes(),
    scriptStore.loadCues(),
    scriptStore.getCuts(),
    scriptStore.getStageDirectionStyles(),
    scriptStore.getMaxPage().then(() => {
      currentMaxPage.value = scriptStore.maxPage;
    }),
  ]);

  computeContentSize();
  observeFooterResize();

  const loadedCompiledScript = await loadCompiledScript();

  if (!loadedCompiledScript) {
    currentMinLoadedPage.value = 1;
    for (let i = 0; i < currentMaxPage.value; i++) await loadNextPage();
  }

  initialLoad.value = true;
  await nextTick();
  computeScriptBoundaries();

  if (props.initialLineRef) {
    scrollToElement(document.getElementById(props.initialLineRef));
    const parts = props.initialLineRef.split('_');
    if (parts.length >= 4) {
      goToInitialPosition(Number.parseInt(parts[1], 10), Number.parseInt(parts[3], 10));
    }
    await nextTick();
    computeScriptBoundaries();
  } else {
    goToInitialPosition(1, 0);
  }

  fullLoad.value = true;

  window.addEventListener('keydown', handleKeyPress);
  const scriptContainer = document.getElementById('script-container');
  if (scriptContainer) {
    scriptContainer.addEventListener('wheel', handleWheelNavigation, { passive: false });
  }
  window.addEventListener('resize', debounceContentSize);

  emit('script-loaded');
});

watch(
  () => props.showCurrentCueFooter,
  async () => {
    await nextTick();
    computeContentSize();
    observeFooterResize();
  }
);

onUnmounted(() => {
  unmounted = true;
  if (retryTimer) clearTimeout(retryTimer);
  footerResizeObserver?.disconnect();
  window.removeEventListener('keydown', handleKeyPress);
  const scriptContainer = document.getElementById('script-container');
  if (scriptContainer) {
    scriptContainer.removeEventListener('wheel', handleWheelNavigation);
  }
  window.removeEventListener('resize', debounceContentSize);
});

// Watch follow data reactively
watch(() => props.sessionFollowData, handleFollowDataChange, { deep: true });
</script>

<style scoped>
.script-container {
  overflow: scroll;
  overflow-x: auto;
  width: 100vw;
  -ms-overflow-style: none;
  scrollbar-width: none;
}

.script-container::-webkit-scrollbar {
  display: none;
  width: 0 !important;
}

.script-container[data-following='true'] {
  overflow: hidden !important;
}

.script-footer {
  border-top: 0.1rem solid #3498db;
  padding-top: 0.5rem;
  padding-bottom: 0.1rem;
}

.center-spinner {
  margin-top: 20vh;
}
</style>
