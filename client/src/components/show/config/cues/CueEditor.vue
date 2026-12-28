<template>
  <BContainer class="mx-0 px-0" fluid>
    <div v-if="loadError" class="cue-load-error" role="alert">
      <p>The cues could not be loaded. Check the connection and try again.</p>
      <button type="button" class="btn btn-outline-light" @click="loadEverything">Try Again</button>
    </div>

    <div v-else-if="!loaded" class="text-center py-5"><BSpinner /></div>

    <CueEmptyState
      v-else-if="showStore.cueTypes.length === 0"
      :can-edit-show="systemStore.isShowEditor"
      :locked="isLiveSession"
      @new-type="(suggestion) => emit('new-type', suggestion)"
      @import="emit('import')"
    />

    <template v-else>
      <CueToolbar
        v-model:filter-type-id="filterTypeId"
        :current-page="currentEditPage"
        :max-page="currentMaxPage"
        :busy="changingPage"
        :cue-types="showStore.cueTypes"
        @go-to-page="requestGoToPage"
        @prev="decrPage"
        @next="incrPage"
        @jump="onJump"
      />

      <output v-if="isLiveSession" class="cue-banner">
        A show is running. You can add cues, but editing and deleting cues is paused until the
        session ends.
      </output>
      <output v-if="!canAddCues" class="cue-banner">
        View only. You can look at cues but you do not have permission to change them.
      </output>
      <output v-if="notice" class="cue-banner">{{ notice }}</output>

      <div v-if="pageFailed" class="cue-page-error" role="alert">
        <p>{{ pageErrorText }}</p>
        <button
          type="button"
          class="btn btn-outline-light"
          :disabled="changingPage"
          @click="retryPage"
        >
          Retry
        </button>
      </div>

      <BRow class="script-row cue-colhead">
        <BCol cols="3">Cues</BCol>
        <BCol>Script</BCol>
      </BRow>
      <hr />
      <BRow v-if="!pageFailed" class="script-row">
        <BCol cols="12">
          <template
            v-for="(line, index) in scriptStore.getScriptPage(currentEditPage)"
            :key="`page_${currentEditPage}_${line.id != null ? `id_${line.id}` : `idx_${index}`}`"
          >
            <ScriptLineCueEditor
              :line="line"
              :line-index="index"
              :previous-line="scriptStore.getScriptPage(currentEditPage)[index - 1] ?? null"
              :acts="showStore.actList"
              :scenes="showStore.sceneList"
              :characters="showStore.characterList"
              :character-groups="showStore.characterGroupList"
              :cues="scriptStore.cuesForLine(line.id)"
              :cue-types="showStore.cueTypes"
              :cuts="scriptStore.cuts"
              :active-card="activeCard"
              :filter-type-id="filterTypeId"
              :highlight-line-id="jumpLineId"
              @open="onOpen"
              @close-card="closeCard()"
              @cancel-card="onCancelCard"
              @added="onAdded"
              @dirty="(value) => (groupDirty = value)"
              @target-gone="onTargetGone"
              @follow="onFollow"
            />
          </template>
        </BCol>
      </BRow>
    </template>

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
      </BForm>
    </BModal>
  </BContainer>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeMount, onBeforeUnmount, ref, watch } from 'vue';
import log from 'loglevel';
import type { BModal } from 'bootstrap-vue-next';
import CueEmptyState from '@/components/show/config/cues/CueEmptyState.vue';
import CueToolbar from '@/components/show/config/cues/CueToolbar.vue';
import ScriptLineCueEditor from '@/components/show/config/cues/ScriptLineCueEditor.vue';
import { useConfirm } from '@/composables/useConfirm';
import { useCueDisplay } from '@/composables/useCueDisplay';
import { useCuePermissions } from '@/composables/useCuePermissions';
import type { SuggestedCueType } from '@/constants/cueTypeSuggestions';
import type { FindMatch } from '@/js/cueFind';
import { toast } from '@/js/toast';
import { damagedPageMessage } from '@/js/damagedPage';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import type { ActiveCueCard } from '@/types/cueCard';

const emit = defineEmits<{
  /** Empty state: open the new cue type form, pre-filled when a suggestion was chosen. */
  'new-type': [suggestion: SuggestedCueType | null];
  /** Empty state: open the import-from-another-show form. */
  import: [];
}>();

const scriptStore = useScriptStore();
const showStore = useShowStore();
const systemStore = useSystemStore();
const userStore = useUserStore();
const { confirm } = useConfirm();
const { cueLabel, cueGroupLabel } = useCueDisplay();
const { isLiveSession, canAddCues } = useCuePermissions();

const loaded = ref(false);
const currentEditPage = ref(1);
const currentMaxPage = computed(() => scriptStore.maxPage);
const changingPage = ref(false);
const pageInputNo = ref(1);
const goToPageModal = ref<InstanceType<typeof BModal> | null>(null);

// ── Type filter ─────────────────────────────────────────────────────────────

function storedFilter(): number | null {
  try {
    const raw = Number(localStorage.getItem('cueEditFilter'));
    return raw || null;
  } catch {
    return null;
  }
}
const filterChoice = ref<number | null>(storedFilter());

/** A remembered type that no longer exists is the same as "All". */
const filterTypeId = computed<number | null>({
  get: () =>
    filterChoice.value != null && showStore.cueTypes.some((t) => t.id === filterChoice.value)
      ? filterChoice.value
      : null,
  set: (value) => {
    filterChoice.value = value;
  },
});

watch(filterChoice, (value) => {
  try {
    localStorage.setItem('cueEditFilter', value == null ? '' : String(value));
  } catch {
    // Storage can be unavailable; remembering the filter is only a convenience.
  }
});

watch(currentEditPage, (val) => {
  try {
    localStorage.setItem('cueEditPage', String(val));
  } catch {
    // As above.
  }
});

// ── Loading ─────────────────────────────────────────────────────────────────

function readStoredPage(): string | null {
  try {
    return localStorage.getItem('cueEditPage');
  } catch {
    return null;
  }
}

const loadError = ref(false);
/** Also true when a reload fails under the editor, such as after a revision change. */
const pageFailed = computed(() => scriptStore.failedPages.includes(currentEditPage.value));
const pageErrorText = computed(() =>
  scriptStore.damagedPages.includes(currentEditPage.value)
    ? damagedPageMessage(currentEditPage.value)
    : `Unable to load page ${currentEditPage.value}.`
);

/** Keep a page number inside the script (a remembered or typed page can be past its end now). */
function clampPage(pageNo: number): number {
  const last = Math.max(1, currentMaxPage.value);
  return Math.min(Math.max(1, Math.trunc(pageNo) || 1), last);
}

async function loadEverything(): Promise<void> {
  loadError.value = false;
  // Replacements are only useful for ids from this session of the editor.
  scriptStore.clearCueReplacements();
  let cuesLoaded = true;
  let maxPageLoaded = true;
  let typesLoaded = true;
  try {
    await Promise.all([
      userStore.getCurrentUser().then(async () => {
        if (userStore.currentUser != null) {
          await Promise.all([
            userStore.getStageDirectionStyleOverrides(),
            userStore.getCueColourOverrides(),
          ]);
        }
      }),
      showStore.getActList(),
      showStore.getSceneList(),
      showStore.getCharacterList(),
      showStore.getCharacterGroupList(),
      showStore.getCueTypes().then((ok) => {
        typesLoaded = ok;
      }),
      showStore.getShowSessionData(),
      scriptStore.loadCues().then((ok) => {
        cuesLoaded = ok;
      }),
      scriptStore.getCuts(),
      scriptStore.getStageDirectionStyles(),
      scriptStore.getMaxPage().then((ok) => {
        maxPageLoaded = ok;
      }),
    ]);
    // Showing "no cues" (or "add your cue types first") for things that simply did not
    // arrive would be a lie.
    if (!cuesLoaded || !maxPageLoaded || !typesLoaded) {
      throw new Error('cues, cue types or page count not loaded');
    }

    const storedPage = readStoredPage();
    currentEditPage.value = clampPage(storedPage == null ? 1 : Number.parseInt(storedPage, 10));
    // A page which can't be loaded says so itself. The rest of the editor still works
    await goToPageInner(currentEditPage.value);
    loaded.value = true;
  } catch (error) {
    log.error('Unable to load the cue editor', error);
    loadError.value = true;
  }
}

onBeforeMount(loadEverything);

// Another revision may be shorter than the page being shown
watch(currentMaxPage, async (max) => {
  const last = Math.max(1, max);
  if (!loaded.value || currentEditPage.value <= last) return;
  changingPage.value = true;
  try {
    // Past the end there is nothing to stay on, so move even if it can't be loaded and let
    // the page show its error
    if (!(await goToPageInner(last))) currentEditPage.value = last;
  } finally {
    changingPage.value = false;
  }
});

// Cue and group ids replaced in one revision mean nothing in another. Only a switch from one
// revision to another counts: the revision going from unknown to loaded (or being reset and
// reloaded) is the same revision, and what was recorded for it is still good.
watch(
  () => showStore.currentRevision,
  (next, previous) => {
    if (next != null && previous != null && next !== previous) scriptStore.clearCueReplacements();
  }
);

/** Load a page and the one before and after it. Only the page itself decides the result. */
async function goToPageInner(pageNo: number): Promise<boolean> {
  if (pageNo > 1) await scriptStore.loadScriptPage(pageNo - 1);
  if (!(await scriptStore.loadScriptPage(pageNo))) return false;
  currentEditPage.value = pageNo;
  await scriptStore.loadScriptPage(pageNo + 1);
  return true;
}

function pageFailureToast(page: number): void {
  toast.error(
    scriptStore.damagedPages.includes(page)
      ? damagedPageMessage(page)
      : `Could not load page ${page}.`
  );
}

async function retryPage(): Promise<void> {
  const page = currentEditPage.value;
  changingPage.value = true;
  try {
    if (!(await goToPageInner(page))) pageFailureToast(page);
  } finally {
    changingPage.value = false;
  }
}

// ── The open card ───────────────────────────────────────────────────────────

const activeCard = ref<ActiveCueCard | null>(null);
const groupDirty = ref(false);
const notice = ref('');
const jumpLineId = ref<number | null>(null);
let openerElement: HTMLElement | null = null;
let openerLineId: number | null = null;
let activeLabel = '';

// The ids the open card moved to when someone else replaced what it was editing, so that
// clicking the highlighted cue or group still counts as clicking the open card.
const followed = ref<{ cueId?: number; groupId?: number }>({});

function onFollow(ids: { cueId?: number; groupId?: number }): void {
  followed.value = { ...followed.value, ...ids };
  const card = currentCard();
  // If what it follows later goes, the notice should name it as it is now.
  if (card) activeLabel = labelFor(card);
}

function currentCard(): ActiveCueCard | null {
  const card = activeCard.value;
  if (!card) return null;
  return {
    ...card,
    cueId: followed.value.cueId ?? card.cueId,
    groupId: followed.value.groupId ?? card.groupId,
  };
}

function sameCard(a: ActiveCueCard | null, b: ActiveCueCard): boolean {
  if (a?.lineId !== b.lineId || a?.kind !== b.kind || a?.groupId !== b.groupId) return false;
  // A group card also carries one of its cues, which a forked group replaces.
  return b.groupId != null || a?.cueId === b.cueId;
}

/**
 * Ask before throwing away unsaved group changes. Only group cards report them
 * (`groupDirty`); a single cue has little to lose, so its card closes without asking.
 */
async function confirmDiscard(): Promise<boolean> {
  if (!groupDirty.value) return true;
  return confirm('Discard your changes to this group?', {
    title: 'Discard Changes',
    okVariant: 'danger',
    okTitle: 'Discard Changes',
    cancelTitle: 'Keep Editing',
  });
}

function labelFor(card: ActiveCueCard): string {
  // A group first: a view-only group also carries one of its cues.
  if (card.groupId != null) {
    const entry = scriptStore
      .groupedCuesForLine(card.lineId)
      .groups.find((g) => g.group.id === card.groupId);
    return entry ? cueGroupLabel(entry.group, entry.cues) : 'The group';
  }
  if (card.cueId != null) {
    const cue = scriptStore.cuesForLine(card.lineId).find((c) => c.id === card.cueId);
    return cue ? cueLabel(cue) : 'The cue';
  }
  return '';
}

function closeCard(refocus = true): void {
  const opener = openerElement;
  const lineId = openerLineId;
  activeCard.value = null;
  followed.value = {};
  groupDirty.value = false;
  openerElement = null;
  openerLineId = null;
  if (!refocus) return;
  // Hand focus back to the control that opened the card (or the line's "+ Cue" if it is gone).
  void nextTick(() => {
    const target =
      opener?.isConnected && !(opener as HTMLButtonElement).disabled
        ? opener
        : document.querySelector<HTMLElement>(
            `[data-line-id="${lineId}"] .add-cue-btn:not(:disabled)`
          );
    target?.focus();
  });
}

async function onOpen(card: ActiveCueCard, opener: HTMLElement | null): Promise<void> {
  if (sameCard(currentCard(), card)) {
    closeCard();
    return;
  }
  if (!(await confirmDiscard())) return;
  notice.value = '';
  activeLabel = labelFor(card);
  activeCard.value = card;
  followed.value = {};
  groupDirty.value = false;
  openerElement = opener;
  openerLineId = card.lineId;
}

async function onCancelCard(): Promise<void> {
  if (await confirmDiscard()) closeCard();
}

function onAdded(typeId: number): void {
  // Someone who adds a cue of a hidden type needs to see it.
  if (filterTypeId.value != null && filterTypeId.value !== typeId) filterTypeId.value = null;
}

function onTargetGone(): void {
  const label = activeLabel || 'The item you were editing';
  closeCard(false);
  notice.value = `${label} was changed or removed by someone else, so the card was closed.`;
}

/**
 * If someone else edits the line the card is on, it gets a new id and the page reloads without
 * it, so the card would vanish with nothing said (and a dirty group would be remembered).
 * Close it and tell the person instead.
 */
watch(
  () => scriptStore.getScriptPage(currentEditPage.value),
  (lines) => {
    const card = activeCard.value;
    if (!card || lines.length === 0) return;
    if (lines.some((l) => l.id === card.lineId)) return;
    closeCard(false);
    notice.value =
      'The line you were working on was changed or removed by someone else, so the card was closed.';
  }
);

// ── Pages ───────────────────────────────────────────────────────────────────

/** Changing page closes the card without asking, unless a group has unsaved changes. */
async function leaveCard(): Promise<boolean> {
  if (!(await confirmDiscard())) return false;
  closeCard(false);
  return true;
}

async function requestGoToPage(): Promise<void> {
  if (!(await leaveCard())) return;
  goToPageModal.value?.show();
}

async function goToPage(): Promise<void> {
  if (!pageInputNo.value || pageInputNo.value < 1) return;
  const target = clampPage(pageInputNo.value);
  pageInputNo.value = target;
  changingPage.value = true;
  try {
    if (!(await goToPageInner(target))) {
      pageFailureToast(target);
      return;
    }
    goToPageModal.value?.hide();
  } finally {
    changingPage.value = false;
  }
}

/** Step to a neighbouring page. Stays put if it cannot be loaded, unless it is damaged. */
async function stepPage(by: -1 | 1): Promise<void> {
  const target = currentEditPage.value + by;
  if (target < 1 || target > currentMaxPage.value || !(await leaveCard())) return;
  changingPage.value = true;
  try {
    // Lines the live view loaded from a damaged page don't count
    const loadedAlready =
      scriptStore.getScriptPage(target).length > 0 && !scriptStore.incompletePages.includes(target);
    const loaded = loadedAlready || (await scriptStore.loadScriptPage(target));
    // A damaged page is stepped onto, so that the pages beyond it can be reached
    if (!loaded && !scriptStore.damagedPages.includes(target)) {
      pageFailureToast(target);
      return;
    }
    currentEditPage.value = target;
    const ahead = target + by;
    if (ahead >= 1) await scriptStore.loadScriptPage(ahead);
  } finally {
    changingPage.value = false;
  }
}

const decrPage = () => stepPage(-1);
const incrPage = () => stepPage(1);

// ── Find ────────────────────────────────────────────────────────────────────

/**
 * Open the page a cue is on and mark its line. Used by Find, and by the Cue Counts tab, which can
 * also ask for the script to be filtered to the cue's type (`setFilter`).
 */
async function onJump(match: FindMatch, options: { setFilter?: boolean } = {}): Promise<void> {
  const page = match.location.page;
  if (page == null) {
    toast.error('That cue is not on a page that can be shown.');
    return;
  }
  // Find is only offered once the script has loaded; the Cue Counts tab can ask at any time.
  if (!loaded.value) {
    toast.error('The script is not ready yet. Try again in a moment.');
    return;
  }
  if (!(await leaveCard())) return;
  changingPage.value = true;
  try {
    if (!(await goToPageInner(page))) {
      pageFailureToast(page);
      return;
    }
  } finally {
    changingPage.value = false;
  }
  // Only once the page is there, so that a jump that fails leaves the filter and the page as
  // they were (a card that was discarded to make the jump stays discarded).
  if (options.setFilter) {
    filterTypeId.value = match.cue_type.id;
  } else if (filterTypeId.value != null && filterTypeId.value !== match.cue_type.id) {
    // A hidden type would hide the cue we are jumping to.
    filterTypeId.value = null;
  }
  jumpLineId.value = match.location.line_id;
  await nextTick();
  document
    .querySelector(`[data-line-id="${match.location.line_id}"]`)
    ?.scrollIntoView?.({ block: 'center' });
  toast.success(`Jumped to ${match.cue_type.prefix} ${match.cue.ident} on page ${page}`);
  if (jumpTimer != null) clearTimeout(jumpTimer);
  jumpTimer = setTimeout(() => {
    jumpTimer = null;
    jumpLineId.value = null;
  }, 2000);
}

defineExpose({ showCue: onJump });

let jumpTimer: ReturnType<typeof setTimeout> | null = null;
onBeforeUnmount(() => {
  if (jumpTimer != null) clearTimeout(jumpTimer);
});
</script>

<style scoped>
.cue-banner {
  display: block;
  margin-top: 10px;
  padding: 10px 14px;
  border: 1px solid var(--bs-warning);
  border-radius: 0.25rem;
  color: var(--bs-warning);
  font-size: 0.875rem;
  font-weight: 700;
}

.cue-page-error,
.cue-load-error {
  max-width: 560px;
  margin: 32px auto;
  padding: 20px;
  border: 2px solid var(--bs-danger);
  border-radius: 0.25rem;
  text-align: center;
}

.cue-colhead {
  margin-top: 12px;
  text-align: center;
  font-size: 1rem;
}
</style>
