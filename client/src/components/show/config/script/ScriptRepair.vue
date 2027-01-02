<template>
  <BContainer class="mx-0 px-0" fluid data-testid="script-repair">
    <div class="d-flex justify-content-between align-items-center mb-2">
      <h4 class="mb-0">Repair revision {{ revisionNumber }}</h4>
      <BButton
        v-if="!isReady"
        variant="outline-light"
        :to="{ name: 'show-config-script-revisions' }"
      >
        Back to Revisions
      </BButton>
    </div>

    <BAlert v-if="loadError" variant="danger" :model-value="true" data-testid="repair-load-error">
      {{ loadError }}
      <BButton variant="link" size="sm" class="btn-alert-action ms-2" @click="refresh">
        Retry
      </BButton>
    </BAlert>

    <div v-if="loading && !summary" class="text-center py-5"><BSpinner label="Loading" /></div>

    <template v-if="summary">
      <BAlert v-if="isReady" variant="success" :model-value="true" data-testid="repair-ready">
        <div class="d-flex w-100 justify-content-between align-items-center gap-3">
          <span>All pages saved. This revision is ready for a live show.</span>
          <BButton
            variant="link"
            class="btn-alert-action"
            :to="{ name: 'show-config-script-revisions' }"
          >
            Back to Revisions
          </BButton>
        </div>
      </BAlert>
      <template v-else>
        <p v-if="summary.fixable" class="text-start mb-2">
          Check each listed page and save it, so this revision can be used live.
        </p>
        <div class="d-flex align-items-center gap-3 pb-3 mb-3 border-bottom">
          <strong data-testid="repair-count">{{ remaining }}</strong>
          <BButton
            size="sm"
            variant="outline-light"
            data-testid="repair-view-all"
            @click="problemsShown = true"
          >
            All problems
          </BButton>
        </div>
        <ReadinessProblemsModal
          v-model="problemsShown"
          :problems="summary.problems"
          :revision="revisionNumber"
          :can-go="summary.fixable && lockHeld && !saving"
          @goto="selectPage"
        />

        <BAlert
          v-if="!summary.fixable"
          variant="danger"
          :model-value="true"
          data-testid="repair-unfixable"
        >
          This revision can't be repaired here.
        </BAlert>
        <BAlert
          v-else-if="lockMessage"
          variant="warning"
          :model-value="true"
          data-testid="repair-lock-status"
        >
          <div class="d-flex w-100 justify-content-between align-items-center gap-3">
            <span>
              <BSpinner v-if="lock === 'requested'" small class="me-2" />
              {{ lockMessage }}
            </span>
            <BButton
              v-if="lock === 'refused' || lock === 'lost'"
              variant="link"
              size="sm"
              class="btn-alert-action"
              @click="retryLock"
            >
              Try again
            </BButton>
          </div>
        </BAlert>
      </template>

      <BAlert v-if="saveError" variant="danger" :model-value="true" data-testid="repair-save-error">
        {{ saveError }}
        <BButton
          v-if="outcomeUnknown"
          variant="link"
          size="sm"
          class="btn-alert-action ms-2"
          @click="discardAndReload"
        >
          Reload the page
        </BButton>
      </BAlert>

      <template v-if="page !== null">
        <div class="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
          <h5 class="mb-0" data-testid="repair-page-heading">Page {{ page }}</h5>
          <div class="d-flex gap-2">
            <BButton
              size="sm"
              variant="outline-light"
              data-testid="repair-page-prev"
              :disabled="!lockHeld || saving || pageIndex <= 0"
              @click="selectPage(summary.pages[pageIndex - 1])"
            >
              <IMdiChevronLeft /> Previous to fix
            </BButton>
            <BDropdown
              size="sm"
              variant="outline-light"
              menu-class="repair-page-menu"
              data-testid="repair-page-select"
              text="Choose page"
              :disabled="!lockHeld || saving"
            >
              <BDropdownItemButton
                v-for="number in summary.pages"
                :key="number"
                :active="number === page"
                @click="selectPage(number)"
              >
                Page {{ number }}
              </BDropdownItemButton>
            </BDropdown>
            <BButton
              size="sm"
              variant="outline-light"
              data-testid="repair-page-next"
              :disabled="!lockHeld || saving || pageIndex >= summary.pages.length - 1"
              @click="selectPage(summary.pages[pageIndex + 1])"
            >
              Next to fix <IMdiChevronRight />
            </BButton>
          </div>
        </div>
        <div class="repair-panel text-start" data-testid="repair-what-to-do">
          <h6>What to do</h6>
          <p class="mb-2">{{ instruction }} Already right? Just save.</p>
          <template v-if="pageProblems.length">
            <div class="text-muted small">Why this page is listed:</div>
            <ul class="small text-muted mb-0" data-testid="repair-problems">
              <li v-for="(problem, index) in pageProblems" :key="index">{{ problem.message }}</li>
            </ul>
          </template>
        </div>
        <div v-if="previousLine" class="repair-context" data-testid="repair-context-before" inert>
          <div class="repair-context-label">
            Last line of page {{ previousLine.page }} (for reference)
          </div>
          <div class="d-flex gap-2">
            <div class="flex-grow-1 min-width-0">
              <ScriptLineViewer
                :line-index="0"
                :line="previousLine"
                :page="[previousLine]"
                :acts="showStore.actList"
                :scenes="showStore.sceneList"
                :characters="showStore.characterList"
                :character-groups="showStore.characterGroupList"
                :previous-line="null"
                :can-edit="canEdit"
                :line-part-cuts="[]"
                :stage-direction-styles="scriptStore.stageDirectionStyles"
                :stage-direction-style-overrides="userStore.stageDirectionStyleOverrides"
                no-select
                ignore-cut-mode
              />
            </div>
            <div class="repair-actions-column" />
          </div>
        </div>
        <template v-for="(row, index) in rows" :key="row.key">
          <div v-if="isBreak(index)" class="repair-break" data-testid="repair-break" role="note">
            Order unknown here. Does the next line follow on?
          </div>
          <div v-if="isUnnumbered(row)" class="repair-unnumbered-label">
            This line has no page number
          </div>
          <div
            class="d-flex align-items-start gap-2"
            :class="{ 'repair-unnumbered': isUnnumbered(row) }"
            data-testid="repair-line"
          >
            <div class="flex-grow-1 min-width-0">
              <ScriptLineEditor
                v-if="canEdit && editing.has(row.key)"
                :line-index="index"
                :current-edit-page="page"
                :acts="showStore.actList"
                :scenes="showStore.sceneList"
                :characters="showStore.characterList"
                :character-groups="showStore.characterGroupList"
                :model-value="row.line"
                :previous-line="lineBefore(index)"
                :next-line="lineAfter(index)"
                :stage-direction-styles="scriptStore.stageDirectionStyles"
                :recent-lines="recentLines"
                no-add-line
                @update:model-value="row.line = $event"
                @done-editing="editing.delete(row.key)"
                @delete-line="deleteLine(row.key)"
                @navigate-up="navigate(index, -1)"
                @navigate-down="navigate(index, 1)"
              />
              <ScriptLineViewer
                v-else
                :line-index="index"
                :line="row.line"
                :page="pageLines"
                :acts="showStore.actList"
                :scenes="showStore.sceneList"
                :characters="showStore.characterList"
                :character-groups="showStore.characterGroupList"
                :previous-line="pageLines[index - 1] ?? null"
                :can-edit="canEdit"
                :line-part-cuts="[]"
                :stage-direction-styles="scriptStore.stageDirectionStyles"
                :stage-direction-style-overrides="userStore.stageDirectionStyleOverrides"
                no-select
                ignore-cut-mode
                @edit-line="editing.add(row.key)"
              />
            </div>
            <div class="repair-actions-column">
              <BButtonGroup v-if="canEdit" size="sm" class="repair-line-actions">
                <BButton
                  variant="outline-light"
                  :disabled="index === 0"
                  :aria-label="`Move line ${index + 1} up`"
                  title="Move up"
                  data-testid="repair-move-up"
                  @click="move(index, -1)"
                >
                  <IMdiChevronUp />
                </BButton>
                <BButton
                  variant="outline-light"
                  :disabled="index === rows.length - 1"
                  :aria-label="`Move line ${index + 1} down`"
                  title="Move down"
                  data-testid="repair-move-down"
                  @click="move(index, 1)"
                >
                  <IMdiChevronDown />
                </BButton>
                <BButton
                  variant="outline-danger"
                  :aria-label="`Delete line ${index + 1}`"
                  title="Delete line"
                  data-testid="repair-delete"
                  @click="deleteLine(row.key)"
                >
                  <IMdiTrashCan />
                </BButton>
              </BButtonGroup>
            </div>
          </div>
          <div v-if="index < rows.length - 1" class="repair-line-spacer" aria-hidden="true" />
        </template>

        <div v-if="nextLine" class="repair-context" data-testid="repair-context-after" inert>
          <div class="repair-context-label">
            First line of page {{ nextLine.page }} (for reference)
          </div>
          <div class="d-flex gap-2">
            <div class="flex-grow-1 min-width-0">
              <ScriptLineViewer
                :line-index="0"
                :line="nextLine"
                :page="[nextLine]"
                :acts="showStore.actList"
                :scenes="showStore.sceneList"
                :characters="showStore.characterList"
                :character-groups="showStore.characterGroupList"
                :previous-line="null"
                :can-edit="canEdit"
                :line-part-cuts="[]"
                :stage-direction-styles="scriptStore.stageDirectionStyles"
                :stage-direction-style-overrides="userStore.stageDirectionStyleOverrides"
                no-select
                ignore-cut-mode
              />
            </div>
            <div class="repair-actions-column" />
          </div>
        </div>

        <div class="repair-save-bar" data-testid="repair-save-bar">
          <span class="text-muted text-start">
            {{
              saveDisabledReason ??
              "Saving confirms this page's order. Check to the bottom of the page."
            }}
          </span>
          <BButton
            variant="success"
            class="flex-shrink-0"
            data-testid="repair-save"
            :disabled="!canEdit || saveDisabledReason !== null"
            @click="savePage"
          >
            Save page {{ page }}
          </BButton>
        </div>
      </template>
    </template>
  </BContainer>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import log from 'loglevel';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useScriptStore } from '@/stores/script';
import { useScriptConfigStore } from '@/stores/scriptConfig';
import { useUserStore } from '@/stores/user';
import { useWebSocketStore } from '@/stores/websocket';
import { useWebSocket } from '@/composables/useWebSocket';
import { useConfirm } from '@/composables/useConfirm';
import { useLeaveWarning } from '@/composables/useLeaveWarning';
import { validateDraftLine } from '@/js/scriptDraftValidation';
import { errorMessage } from '@/js/sendWrite';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';
import ScriptLineEditor from './ScriptLineEditor.vue';
import ScriptLineViewer from './ScriptLineViewer.vue';
import ReadinessProblemsModal from './ReadinessProblemsModal.vue';
import type { RepairPage, RepairSummary, ScriptLine } from '@/types/api/script';

const props = defineProps<{ revisionId: number }>();

const showStore = useShowStore();
const systemStore = useSystemStore();
const scriptStore = useScriptStore();
const scriptConfigStore = useScriptConfigStore();
const userStore = useUserStore();
const wsStore = useWebSocketStore();
const { sendObj } = useWebSocket();
const { confirm } = useConfirm();

// The lines being repaired are held here alone: the script stores are about the current
// revision, and this may be any other
interface Row {
  /** Follows the line as it is moved, so that its open editor goes with it. */
  key: number;
  line: ScriptLine;
}

const summary = ref<RepairSummary | null>(null);
const loading = ref(true);
const pageLoading = ref(false);
const loadError = ref<string | null>(null);
const page = ref<number | null>(null);
const rows = ref<Row[]>([]);
const loadedLines = ref<ScriptLine[]>([]);
const previousLine = ref<ScriptLine | null>(null);
const nextLine = ref<ScriptLine | null>(null);
/** Lines stored with no page number, which the server shows on this one. */
const unnumbered = ref(new Set<number>());
/** Pairs of row keys between which the stored order says nothing. */
const breakPairs = ref(new Set<string>());
const editing = ref(new Set<number>());
const saving = ref(false);
const saveError = ref<string | null>(null);
const outcomeUnknown = ref(false);
let nextKey = 0;
let pageRequest = 0;

const revisionNumber = computed(
  () => showStore.scriptRevisionById(props.revisionId)?.revision ?? ''
);
const problemsShown = ref(false);
const pageIndex = computed(() =>
  page.value === null ? -1 : (summary.value?.pages.indexOf(page.value) ?? -1)
);
/** Only those of the page in view, so the list stays short however many there are. */
const pageProblems = computed(() =>
  page.value === null
    ? []
    : (summary.value?.problems.filter((problem) => problem.pages.includes(page.value!)) ?? [])
);
const remaining = computed(() => {
  const pages = summary.value?.fixable ? summary.value.pages.length : 0;
  if (pages) return `${pagesLeft(pages)} to save`;
  const problems = summary.value?.problems.length ?? 0;
  return `${problems} ${problems === 1 ? 'problem' : 'problems'}`;
});
const isReady = computed(() => summary.value?.problems.length === 0);
/** What to do on the page in view, whatever is wrong with it. */
const instruction = computed(() => {
  const check =
    breakPairs.value.size > 0
      ? 'Check the order, especially at each dashed orange line.'
      : 'Check the line order, including the first and last lines.';
  return `${check} Move, edit or delete lines if needed.`;
});

function pagesLeft(pages: number): string {
  return `${pages} ${pages === 1 ? 'page' : 'pages'} left`;
}
const pageLines = computed(() => rows.value.map((row) => row.line));
const recentLines = computed(() => ({ [String(page.value)]: pageLines.value }));

// ── Changes ─────────────────────────────────────────────────────────────────

const loadedById = computed(
  () => new Map(loadedLines.value.map((line) => [line.id, JSON.stringify(line)]))
);
const changedLines = computed(() =>
  pageLines.value.filter((line) => loadedById.value.get(line.id) !== JSON.stringify(line))
);
const dirty = computed(() => JSON.stringify(pageLines.value) !== JSON.stringify(loadedLines.value));
const invalidReason = computed<string | null>(() => {
  const compact = systemStore.currentShow?.script_mode !== 1;
  // Lines which were not touched are not validated, by this page or by the server
  for (const line of changedLines.value) {
    const result = validateDraftLine(line, compact);
    if (!result.isValid) {
      return `Line ${pageLines.value.indexOf(line) + 1}: ${result.error}`;
    }
  }
  return null;
});
const saveDisabledReason = computed<string | null>(() => {
  if (saving.value) return 'Saving…';
  if (editing.value.size > 0) return 'Finish editing the open line(s) before saving';
  return invalidReason.value;
});

useLeaveWarning(() => {
  if (saving.value) return 'This page is still saving. If the save fails, your changes are lost.';
  if (dirty.value) return 'You have unsaved changes to this page. If you leave, they will be lost.';
  return null;
});

// ── Repair lock ─────────────────────────────────────────────────────────────

const lock = ref<'idle' | 'requested' | 'held' | 'refused' | 'lost'>('idle');
const refusalReason = ref<string | null>(null);
let statusAtRequest: unknown = null;
let pendingSave: Promise<void> | null = null;
/** Set when the connection dropped with the lock: the server keeps it for a grace period. */
let mayStillHold = false;

const wantsLock = computed(
  () =>
    systemStore.isScriptEditor &&
    summary.value !== null &&
    summary.value.fixable &&
    summary.value.problems.length > 0
);
const lockHeld = computed(() => lock.value === 'held' && wsStore.authenticated);
// Not while loading, as what is typed then would be replaced by what arrives
const canEdit = computed(
  () => lockHeld.value && !saving.value && !loading.value && !pageLoading.value
);

const lockMessage = computed<string | null>(() => {
  if (!systemStore.isScriptEditor) return "You don't have permission to repair the script.";
  if (scriptConfigStore.cutMode) return 'Stop cutting on the Script tab before repairing.';
  if (lock.value === 'refused') {
    return refusalReason.value
      ? `You can't repair this yet: ${refusalReason.value}`
      : "You can't repair this yet.";
  }
  if (lock.value === 'lost') return 'You can no longer save this page.';
  if (!lockHeld.value) return 'Getting the script ready for repair…';
  return null;
});

function requestLock(): void {
  if (lock.value !== 'idle' || !wantsLock.value || !wsStore.authenticated) return;
  // A refusal ends cut mode in the store, which would strand the lock cuts are made under
  if (scriptConfigStore.cutMode) return;
  statusAtRequest = scriptConfigStore.statusResult;
  if (!sendObj({ OP: 'REQUEST_SCRIPT_EDIT', DATA: { repair: true } })) return;
  lock.value = 'requested';
  // Wanted again, so must not be released as one given up earlier
  mayStillHold = false;
  scriptConfigStore.editReleaseUnconfirmed = false;
}

function retryLock(): void {
  lock.value = 'idle';
  requestLock();
}

/** Only what this page asked for is given up: the tab may hold the lock for another reason. */
function releaseLock(): void {
  if (lock.value !== 'requested' && lock.value !== 'held' && !mayStillHold) return;
  lock.value = 'idle';
  mayStillHold = false;
  const release = () => {
    if (!wsStore.authenticated || !sendObj({ OP: 'STOP_SCRIPT_EDIT', DATA: {} })) {
      // The script editors release this once they are next connected
      scriptConfigStore.editReleaseUnconfirmed = true;
      return;
    }
    if (scriptConfigStore.editStatus.currentEditor === wsStore.internalUUID) {
      scriptConfigStore.setEditStatus({
        canRequestEdit: scriptConfigStore.editStatus.canRequestEdit,
        currentEditor: null,
      });
    }
  };
  // The server refuses a save which arrives after the lock is given up
  if (pendingSave) void pendingSave.finally(release);
  else release();
}

scriptConfigStore.$onAction(({ name, args }) => {
  if (name !== 'requestEditFailure' || lock.value !== 'requested') return;
  refusalReason.value = (args as [{ reason?: string }?])[0]?.reason ?? null;
  lock.value = 'refused';
});

watch(
  [() => scriptConfigStore.statusResult, () => scriptConfigStore.editStatus.currentEditor],
  ([status, editor]) => {
    const mine = editor !== null && editor === wsStore.internalUUID;
    const answered = lock.value === 'requested' && status !== statusAtRequest;
    if (answered && status && !status.ok) {
      // The server may have granted it, and it can't be checked, so it is given back
      releaseLock();
      lock.value = 'lost';
    } else if (answered && status?.ok && mine) {
      lock.value = 'held';
      // Someone else may have changed the script before the lock was granted
      if (!dirty.value) void refresh();
    } else if (lock.value === 'held' && !mine && wsStore.authenticated) {
      lock.value = 'lost';
    }
  }
);

watch([() => wsStore.authenticated, wantsLock], ([authenticated, wanted]) => {
  // The server gives up the lock of a client which disconnects
  if (!authenticated) {
    mayStillHold ||= lock.value === 'requested' || lock.value === 'held';
    lock.value = 'idle';
  } else if (!wanted) releaseLock();
  else requestLock();
});

// ── Loading ─────────────────────────────────────────────────────────────────

function repairURL(pageNo?: number): string {
  const params = new URLSearchParams({ revision_id: String(props.revisionId) });
  if (pageNo !== undefined) params.set('page', String(pageNo));
  return `${makeURL('/api/v1/show/script/repair')}?${params}`;
}

async function getJSON<T>(url: string, failure: string): Promise<T | null> {
  try {
    const response = await fetch(url);
    if (response.ok) return (await response.json()) as T;
    loadError.value = await errorMessage(response, failure);
  } catch (error) {
    log.error(failure, error);
    loadError.value = failure;
  }
  return null;
}

function clearPage(): void {
  pageRequest += 1;
  pageLoading.value = false;
  page.value = null;
  rows.value = [];
  loadedLines.value = [];
  previousLine.value = null;
  nextLine.value = null;
  unnumbered.value = new Set();
  breakPairs.value = new Set();
  editing.value = new Set();
}

async function loadPage(pageNo: number): Promise<void> {
  const request = ++pageRequest;
  loadError.value = null;
  pageLoading.value = true;
  const data = await getJSON<RepairPage>(repairURL(pageNo), `Unable to load page ${pageNo}`);
  if (request !== pageRequest) return;
  pageLoading.value = false;
  if (data === null) {
    clearPage();
    return;
  }
  const loaded = data.lines.map((line) => ({ key: nextKey++, line }));
  page.value = data.page;
  loadedLines.value = JSON.parse(JSON.stringify(data.lines)); // NOSONAR
  rows.value = loaded;
  previousLine.value = data.previous_line;
  nextLine.value = data.next_line;
  unnumbered.value = new Set(data.unnumbered);
  breakPairs.value = new Set(
    data.breaks
      .filter((n) => n > 0 && n < loaded.length)
      .map((n) => pairKey(loaded[n - 1].key, loaded[n].key))
  );
  editing.value = new Set();
}

/** Load the page being looked at, or the first of those to save if it is no longer one. */
async function showListedPage(): Promise<void> {
  const pages = summary.value?.fixable ? summary.value.pages : [];
  if (pages.length === 0) {
    clearPage();
    return;
  }
  const current = page.value;
  if (current !== null && pages.includes(current)) {
    await loadPage(current);
    return;
  }
  // Carry on through the script from where the user was, rather than going back
  await loadPage(pages.find((number) => current !== null && number > current) ?? pages[0]);
}

async function refresh(): Promise<void> {
  loading.value = true;
  loadError.value = null;
  const data = await getJSON<RepairSummary>(repairURL(), 'Unable to check this revision');
  loading.value = false;
  if (data === null) return;
  summary.value = data;
  // The lines are only fetched once they can be repaired
  if (lockHeld.value) await showListedPage();
  else if (data.problems.length === 0) clearPage();
}

async function selectPage(pageNo: number): Promise<void> {
  if (pageNo === page.value) return;
  if (dirty.value) {
    const ok = await confirm('Discard your unsaved changes to this page?', {
      title: 'Unsaved changes',
      okVariant: 'danger',
      okTitle: 'Discard',
    });
    if (!ok) return;
  }
  saveError.value = null;
  outcomeUnknown.value = false;
  await loadPage(pageNo);
}

async function discardAndReload(): Promise<void> {
  saveError.value = null;
  outcomeUnknown.value = false;
  await refresh();
}

// ── Editing ─────────────────────────────────────────────────────────────────

function pairKey(before: number, after: number): string {
  return `${before}|${after}`;
}

function isUnnumbered(row: Row): boolean {
  return row.line.id !== null && unnumbered.value.has(row.line.id);
}

function isBreak(index: number): boolean {
  if (index === 0) return false;
  return breakPairs.value.has(pairKey(rows.value[index - 1].key, rows.value[index].key));
}

function lineBefore(index: number): ScriptLine | null {
  return rows.value[index - 1]?.line ?? previousLine.value;
}

function lineAfter(index: number): ScriptLine | null {
  return rows.value[index + 1]?.line ?? nextLine.value;
}

function move(index: number, by: -1 | 1): void {
  const target = index + by;
  if (target < 0 || target >= rows.value.length) return;
  const [row] = rows.value.splice(index, 1);
  rows.value.splice(target, 0, row);
}

function navigate(index: number, by: -1 | 1): void {
  const target = rows.value[index + by];
  if (!target) return;
  editing.value.delete(rows.value[index].key);
  editing.value.add(target.key);
}

async function deleteLine(key: number): Promise<void> {
  const row = rows.value.find((r) => r.key === key);
  if (!row) return;
  if (row.line.id !== null) {
    const ok = await confirm('Delete this line? Any cues on it are removed too.', {
      title: 'Delete Line',
      okVariant: 'danger',
      okTitle: 'Delete',
    });
    if (!ok) return;
  }
  const index = rows.value.findIndex((r) => r.key === key);
  if (index === -1) return;
  // What is not known about the order is still not known once the line between has gone
  const before = rows.value[index - 1];
  const after = rows.value[index + 1];
  if (before && after && (isBreak(index) || isBreak(index + 1))) {
    breakPairs.value.add(pairKey(before.key, after.key));
  }
  rows.value.splice(index, 1);
  editing.value.delete(key);
}

// ── Saving ──────────────────────────────────────────────────────────────────

async function sendPage(pageNo: number): Promise<RepairSummary | null> {
  const kept = new Set(pageLines.value.map((line) => line.id));
  const body = {
    lines: pageLines.value,
    updated: changedLines.value.map((line) => line.id).filter((id) => id !== null),
    deleted: loadedLines.value.map((line) => line.id).filter((id) => !kept.has(id)),
  };
  try {
    const response = await fetch(repairURL(pageNo), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (response.ok) return (await response.json()) as RepairSummary;
    saveError.value = await errorMessage(response, `Unable to save page ${pageNo}`);
  } catch (error) {
    log.error('Unable to save the repaired page', error);
    outcomeUnknown.value = true;
    saveError.value = `Unable to reach the server. Page ${pageNo} may or may not have been saved.`;
  }
  toast.error(saveError.value);
  return null;
}

async function savePage(): Promise<void> {
  const pageNo = page.value;
  if (pageNo === null || !canEdit.value || saveDisabledReason.value !== null) return;
  saving.value = true;
  saveError.value = null;
  outcomeUnknown.value = false;
  const sent = sendPage(pageNo);
  pendingSave = sent.then(() => undefined);
  try {
    const result = await sent;
    if (result === null) return;
    const left = result.pages.length;
    toast.success(`Page ${pageNo} saved.${left ? ` ${pagesLeft(left)}.` : ''}`);
    // What was saved is no longer unsaved, whether or not the next page loads
    clearPage();
    page.value = pageNo;
    summary.value = result;
    await showListedPage();
  } finally {
    pendingSave = null;
    saving.value = false;
  }
}

onMounted(async () => {
  await Promise.all([
    showStore.getActList(),
    showStore.getSceneList(),
    showStore.getCharacterList(),
    showStore.getCharacterGroupList(),
    showStore.getScriptRevisions(),
    scriptStore.getStageDirectionStyles(),
    scriptConfigStore.getScriptConfigStatus(),
  ]).catch((error) => log.error('Unable to load the show for repair', error));
  await refresh();
});

onUnmounted(releaseLock);
</script>

<style scoped>
.min-width-0 {
  min-width: 0;
}
/* Lines are spaced as in the script editor: by the height of its resting
   AddLineDivider, with nothing beside a line making its row any taller */
.repair-line-spacer {
  height: 8px;
}
.repair-line-actions :deep(.btn) {
  display: inline-flex;
  align-items: center;
  height: 1.5rem;
  padding: 0 0.4rem;
}
:deep(.repair-page-menu) {
  max-height: 20rem;
  overflow-y: auto;
}
.repair-actions-column {
  flex: 0 0 6rem;
  text-align: right;
}
.repair-panel {
  margin-bottom: 1rem;
  padding: 0.75rem 1rem;
  border: 1px solid var(--bs-gray-700);
  border-radius: 0.375rem;
  background: rgba(255, 255, 255, 0.04);
}
.repair-unnumbered-label {
  color: var(--bs-warning);
  font-size: 0.8125rem;
  text-align: center;
}
.repair-unnumbered {
  outline: 1px solid var(--bs-warning);
  outline-offset: 3px;
  border-radius: 0.375rem;
}
/* Always in reach, as the editor's own footer is */
.repair-save-bar {
  position: sticky;
  bottom: 0;
  z-index: 90;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  margin-top: 1rem;
  padding: 0.75rem 0;
  background: var(--body-background);
  box-shadow: 0 -1px 0 0 var(--bs-gray-700);
}
.repair-context {
  margin: 0.5rem 0;
  padding: 0.25rem 0;
  /* An outline takes no width, where a border would shift the text inside it */
  outline: 1px dashed var(--bs-gray-600);
  border-radius: 0.375rem;
  opacity: 0.65;
}
.repair-context-label {
  font-size: 0.8125rem;
  text-align: center;
}
/* A neighbour is laid out as the page's own lines are, so that its text lines up with
   theirs, but shows neither its position, which isn't known here, nor a way to edit */
.repair-context :deep(.line-number),
.repair-context :deep(.line-edit-trigger) {
  visibility: hidden;
}
.repair-break {
  margin: 0.75rem 0;
  padding: 0.25rem 0;
  border-top: 2px dashed var(--bs-warning);
  color: var(--bs-warning);
  text-align: center;
  font-size: 0.875rem;
}
</style>
