<template>
  <div class="cue-counts">
    <output v-if="phase === 'loading'" class="counts-panel counts-center">
      <span class="counts-spinner" aria-hidden="true" />
      <div class="counts-caption mt-3">Loading cue counts…</div>
    </output>

    <div v-else-if="phase === 'failed'" class="counts-panel counts-failed">
      <div class="counts-error" role="alert">Unable to load cue counts.</div>
      <button type="button" class="btn btn-outline-light" @click="load()">Try Again</button>
    </div>

    <div v-else-if="sortedScenes.length === 0" class="counts-panel counts-center counts-empty">
      <h5>Cue counts need an act and scene order</h5>
      <p class="counts-caption">Set the first act, the order of acts and the order of scenes.</p>
      <button type="button" class="btn btn-outline-info" @click="emit('go-to', 'acts')">
        Go to Acts &amp; Scenes
      </button>
    </div>

    <div
      v-else-if="showStore.cueTypes.length === 0"
      class="counts-panel counts-center counts-empty"
    >
      <h5>No cue types yet</h5>
      <p class="counts-caption">Counts appear once the show has cue types and cues.</p>
      <button type="button" class="btn btn-outline-info" @click="emit('go-to', 'types')">
        Go to Cue Types
      </button>
    </div>

    <template v-else>
      <p v-if="grandTotal > 0" class="counts-caption counts-lead">
        Current script revision. Select a number to see those cues.
      </p>
      <div class="table-scroll">
        <table class="counts-table" aria-label="Cue counts">
          <thead>
            <tr>
              <th rowspan="2" scope="col" class="type-col type-head">Cue type</th>
              <template v-for="act in sortedActs" :key="act.id">
                <th
                  v-if="numScenesPerAct(act.id) > 0"
                  scope="colgroup"
                  :colspan="numScenesPerAct(act.id)"
                  class="act-head"
                >
                  {{ act.name }}
                </th>
              </template>
              <th rowspan="2" scope="col">Total</th>
            </tr>
            <tr>
              <th v-for="scene in sortedScenes" :key="scene.id" scope="col">{{ scene.name }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="type in showStore.cueTypes" :key="type.id">
              <th scope="row" class="type-col">
                <span class="swatch" :style="{ background: typeColour(type.id) }" />
                {{ type.prefix }}
                <span v-if="type.description" class="counts-caption">{{ type.description }}</span>
              </th>
              <td v-for="scene in sortedScenes" :key="scene.id">
                <button
                  v-if="countAt(type.id, scene) > 0"
                  type="button"
                  class="cell"
                  :class="{ 'cell-on': isSelected(type.id, scene.id) }"
                  :aria-label="cellLabel(type, scene)"
                  :aria-pressed="isSelected(type.id, scene.id)"
                  @click="select(type.id, scene.id)"
                >
                  {{ countAt(type.id, scene) }}
                </button>
                <span v-else class="counts-caption">–</span>
              </td>
              <td>
                <b>{{ rowTotal(type.id) }}</b>
              </td>
            </tr>
            <tr>
              <th scope="row" class="type-col">All cues</th>
              <td v-for="scene in sortedScenes" :key="scene.id">
                <b>{{ columnTotal(scene) }}</b>
              </td>
              <td>
                <b>{{ grandTotal }}</b>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="grandTotal === 0" class="no-cues">
        <span class="counts-caption flex-fill">No cues in the script yet.</span>
        <button type="button" class="btn btn-success" @click="emit('go-to', 'script')">
          Go to Script Cues
        </button>
      </div>

      <section v-if="selected" class="drill" :aria-label="selected.title">
        <div class="drill-head">
          <h5 class="flex-fill">{{ selected.title }}</h5>
          <button
            type="button"
            class="btn btn-success"
            :disabled="chips.length === 0"
            @click="emit('open-cue', chips[0], { setFilter: true })"
          >
            Show in Script
          </button>
        </div>
        <div class="chips">
          <button
            v-for="chip in chips"
            :key="chip.key"
            type="button"
            class="chip"
            :class="{ 'chip-group': chip.group }"
            :style="chipStyle(chip)"
            @click="emit('open-cue', chip, { setFilter: false })"
          >
            {{ chipLabel(chip) }}
          </button>
        </div>
        <div class="counts-caption mt-2">Select a cue to open the script at its line.</div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import log from 'loglevel';
import { makeURL } from '@/js/utils';
import { countFor, cuesInCell, type CountChip, type CueCounts } from '@/js/cueCounts';
import { useShowStore } from '@/stores/show';
import { useScriptStore } from '@/stores/script';
import { useSystemStore } from '@/stores/system';
import { useCueDisplay } from '@/composables/useCueDisplay';
import { useStatsTable } from '@/composables/useStatsTable';
import type { CueType } from '@/types/api/cues';
import type { Scene } from '@/types/api/show';

const props = defineProps<{
  /** This tab is showing: counts are fetched then, and kept up to date while it is. */
  active: boolean;
}>();

const emit = defineEmits<{
  /** Somewhere else to go from an empty state. */
  'go-to': [target: 'acts' | 'types' | 'script'];
  /** Open a cue's line in the script; `setFilter` also filters the script to its type. */
  'open-cue': [chip: CountChip, options: { setFilter: boolean }];
}>();

type Phase = 'loading' | 'ready' | 'failed';

const showStore = useShowStore();
const scriptStore = useScriptStore();
const systemStore = useSystemStore();
const { typeColour, contrastColor, cueLabel, cueGroupLabel } = useCueDisplay();
const { sortedActs, sortedScenes, numScenesPerAct } = useStatsTable();

const phase = ref<Phase>('loading');
const counts = ref<CueCounts>({});
const selection = ref<{ typeId: number; sceneId: number } | null>(null);

// ── Loading ─────────────────────────────────────────────────────────────────

let latest = 0;
// Whether what the table is built from (the show, acts, scenes and cue types) still has to be
// loaded. A load that is replaced by a newer one hands this on, so that its failure is not lost.
let setupNeeded = true;

async function fetchCounts(): Promise<CueCounts | null> {
  try {
    const response = await fetch(makeURL('/api/v1/show/cues/stats'));
    if (!response.ok) {
      log.error('Unable to get cue counts');
      return null;
    }
    const data = await response.json();
    if (typeof data?.cue_counts !== 'object' || data.cue_counts === null) {
      log.error('Unable to get cue counts: unexpected response');
      return null;
    }
    return data.cue_counts as CueCounts;
  } catch (error) {
    log.error('Unable to get cue counts', error);
    return null;
  }
}

/** The cues behind each count, which the lists under it are made from. */
async function ensureCues(): Promise<boolean> {
  return scriptStore.cuesLoaded ? true : await scriptStore.loadCues();
}

/** The order of acts and scenes, and which cue types there are, as they are now. */
async function loadSetup(): Promise<boolean> {
  const answers = await Promise.all([
    systemStore.getShowDetails(),
    showStore.getActList(),
    showStore.getSceneList(),
    showStore.getCueTypes(),
  ]);
  return answers.every(Boolean);
}

/**
 * Load the counts. Showing the tab loads everything the table is built from (`full`); a change to
 * the cues while it is showing only needs the counts again.
 */
async function load(full = true): Promise<void> {
  if (full) setupNeeded = true;
  const withSetup = setupNeeded;
  latest += 1;
  const mine = latest;
  // A refresh keeps the table on screen, so that it does not flash.
  if (phase.value !== 'ready') phase.value = 'loading';
  let loaded: CueCounts | null = null;
  try {
    const [fetched, cuesOk, setupOk] = await Promise.all([
      fetchCounts(),
      ensureCues(),
      withSetup ? loadSetup() : true,
    ]);
    // Anything that did not arrive is a failure to say so: a missing order or missing cue types
    // would otherwise be shown as "needs an order" or "no cue types", sending someone to fix
    // data that is there.
    if (cuesOk && setupOk) loaded = fetched;
  } catch (error) {
    log.error('Unable to load cue counts', error);
  }
  // Something newer has started since: that one reports.
  if (mine !== latest) return;
  if (loaded === null) {
    phase.value = 'failed';
    return;
  }
  if (withSetup) setupNeeded = false;
  counts.value = loaded;
  phase.value = 'ready';
}

onMounted(() => {
  if (props.active) void load();
});
watch(
  () => props.active,
  (active) => {
    if (active) void load();
  }
);
// While the tab is showing, a change to the cues or the cue types changes the counts.
watch(
  () => scriptStore.cues,
  () => {
    if (props.active && phase.value === 'ready') void load(false);
  }
);
watch(
  () => showStore.cueTypes.map((t) => t.id).join(','),
  () => {
    if (props.active && phase.value === 'ready') void load(false);
  }
);

// ── The table ───────────────────────────────────────────────────────────────

function countAt(typeId: number, scene: Scene): number {
  return countFor(counts.value, typeId, scene.act, scene.id);
}

function rowTotal(typeId: number): number {
  return sortedScenes.value.reduce((sum, scene) => sum + countAt(typeId, scene), 0);
}

function columnTotal(scene: Scene): number {
  return showStore.cueTypes.reduce((sum, type) => sum + countAt(type.id, scene), 0);
}

const grandTotal = computed(() =>
  showStore.cueTypes.reduce((sum, type) => sum + rowTotal(type.id), 0)
);

function sceneName(scene: Scene): string {
  const act = sortedActs.value.find((a) => a.id === scene.act);
  return act ? `${act.name} ${scene.name}` : (scene.name ?? '');
}

function cuesText(n: number): string {
  return n === 1 ? '1 cue' : `${n} cues`;
}

function cellLabel(type: CueType, scene: Scene): string {
  return `${type.prefix}, ${sceneName(scene)}: ${cuesText(countAt(type.id, scene))}`;
}

// ── The cues behind a count ─────────────────────────────────────────────────

function isSelected(typeId: number, sceneId: number): boolean {
  return selection.value?.typeId === typeId && selection.value?.sceneId === sceneId;
}

function select(typeId: number, sceneId: number): void {
  selection.value = isSelected(typeId, sceneId) ? null : { typeId, sceneId };
}

const selected = computed(() => {
  const sel = selection.value;
  if (!sel) return null;
  const type = showStore.cueTypeById(sel.typeId);
  const scene = sortedScenes.value.find((s) => s.id === sel.sceneId);
  if (!type || !scene) return null;
  const n = countAt(type.id, scene);
  if (n === 0) return null;
  const act = sortedActs.value.find((a) => a.id === scene.act);
  const actPrefix = act ? `${act.name} · ` : '';
  return {
    type,
    scene,
    title: `${type.prefix} in ${actPrefix}${scene.name}: ${cuesText(n)}`,
  };
});

const chips = computed<CountChip[]>(() => {
  const sel = selected.value;
  if (!sel) return [];
  return cuesInCell({
    cuesByLine: scriptStore.cues,
    groups: scriptStore.cueGroups,
    linePositions: scriptStore.linePositions,
    typeId: sel.type.id,
    actId: sel.scene.act,
    sceneId: sel.scene.id,
  });
});

// A selection whose type or scene has gone, or whose cues have all gone, is dropped.
watch(selected, (value) => {
  if (!value) selection.value = null;
});

function chipLabel(chip: CountChip): string {
  return chip.group ? cueGroupLabel(chip.group, chip.cues) : cueLabel(chip.cues[0]);
}

function chipStyle(chip: CountChip) {
  const background = typeColour(chip.cues[0].cue_type_id);
  return { background, color: contrastColor(background) };
}
</script>

<style scoped>
.cue-counts {
  min-width: 0;
}

.counts-caption {
  color: var(--bs-gray-500);
  font-size: 0.8125rem;
}

.counts-lead {
  text-align: left;
  padding: 0.25rem 0 0.75rem;
  margin: 0;
}

.counts-panel {
  display: block;
  padding: 1.75rem;
  border: 1px solid var(--bs-border-color, #444);
  border-radius: 0.25rem;
}

.counts-center {
  text-align: center;
}

.counts-spinner {
  display: inline-block;
  width: 44px;
  height: 44px;
  border: 5px solid var(--bs-info);
  border-right-color: transparent;
  border-radius: 50%;
  animation: counts-spin 0.9s linear infinite;
}

@keyframes counts-spin {
  to {
    transform: rotate(360deg);
  }
}

.counts-failed {
  display: flex;
  align-items: center;
  gap: 0.75rem;
}

.counts-error {
  flex: 1;
  padding: 0.625rem 0.875rem;
  border: 2px solid var(--bs-danger);
  border-radius: 0.25rem;
  color: #fff;
  font-weight: 700;
}

.table-scroll {
  overflow-x: auto;
}

/* Separate borders, so that the first column can stay put (and keep its edge) when the table
   scrolls sideways. */
.counts-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-variant-numeric: tabular-nums;
}

.counts-table th,
.counts-table td {
  padding: 0.625rem 0.5rem;
  border-right: 1px solid var(--bs-border-color, #444);
  border-bottom: 1px solid var(--bs-border-color, #444);
  text-align: center;
  white-space: nowrap;
}

.counts-table thead th {
  border-top: 1px solid var(--bs-border-color, #444);
}

.type-col {
  position: sticky;
  left: 0;
  z-index: 1;
  background: var(--bs-body-bg, #222);
  border-left: 1px solid var(--bs-border-color, #444);
  text-align: left !important;
}

.act-head {
  background: var(--bs-primary);
}

.swatch {
  display: inline-block;
  width: 14px;
  height: 14px;
  margin-right: 0.25rem;
  border-radius: 3px;
  vertical-align: -2px;
}

.cell {
  width: 100%;
  min-height: 32px;
  padding: 0 0.5rem;
  border: 0;
  border-radius: 0.25rem;
  background: transparent;
  color: #fff;
  font: inherit;
  text-decoration: underline;
  text-underline-offset: 3px;
  text-decoration-color: var(--bs-gray-600);
  cursor: pointer;
}

.cell-on {
  background: var(--bs-primary);
  outline: 2px solid #fff;
}

.cell:focus-visible,
.chip:focus-visible {
  outline: 2px solid #fff;
  outline-offset: 2px;
}

.no-cues {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin-top: 0.75rem;
}

.drill {
  margin-top: 1.25rem;
  padding: 1rem;
  background: var(--bs-card-bg, #303030);
  border: 1px solid var(--bs-border-color, #444);
  border-radius: 0.25rem;
  text-align: left;
}

.drill-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}

.drill-head h5 {
  margin: 0;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.75rem;
}

.chip {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  padding: 0 0.625rem;
  border: 1px solid transparent;
  border-radius: 0.25rem;
  font-size: 0.875rem;
  font-weight: 700;
  white-space: nowrap;
  cursor: pointer;
}

.chip-group {
  border: 2px dashed #fff;
}
</style>
