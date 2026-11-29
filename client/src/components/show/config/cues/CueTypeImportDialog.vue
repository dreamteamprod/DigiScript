<template>
  <BModal
    :model-value="modelValue"
    title="Import Cue Types"
    size="lg"
    :no-close-on-esc="busy"
    :no-close-on-backdrop="busy"
    :no-header-close="busy"
    @update:model-value="(value: boolean) => emit('update:modelValue', value)"
    @hidden="reset"
  >
    <div v-if="phase === 'loading'" class="text-center">
      <BSpinner />
    </div>

    <div v-else-if="phase === 'failed'" class="import-error" role="alert">
      Unable to load cue types from other shows.
    </div>

    <p v-else-if="phase === 'empty'" class="mb-0">
      No cue types available to import from other shows.
    </p>

    <div v-else-if="phase === 'partial'" class="import-error" role="alert">
      {{ partialText }}
    </div>

    <template v-else>
      <p class="hint">
        Copies are independent. Changing them here does not change the other show. Cues are not
        copied.
      </p>
      <BCard v-for="show in groups" :key="show.id" no-body class="mb-2">
        <BCardHeader>{{ show.name }}</BCardHeader>
        <label
          v-for="type in show.cue_types"
          :key="type.id"
          class="import-row"
          :class="{ 'import-row-off': busy }"
        >
          <input
            type="checkbox"
            class="form-check-input"
            :checked="selected.has(type.id)"
            :disabled="busy"
            @change="toggle(type.id)"
          />
          <span class="chip" :style="chipStyle(type)">{{ type.prefix }}</span>
          <span>{{ type.description }}</span>
          <span v-if="alreadyHas(type)" class="dup-note">
            This show already has {{ type.prefix }}
          </span>
        </label>
      </BCard>
      <output v-if="locked" class="d-block hint">
        Cue types cannot be changed while a show is running.
      </output>
    </template>

    <template #footer="{ cancel }">
      <template v-if="phase === 'choose'">
        <BButton variant="secondary" :disabled="busy" @click="cancel()">Cancel</BButton>
        <BButton variant="success" :disabled="!canImport" @click="importSelected">
          Import {{ selected.size }} Cue {{ selected.size === 1 ? 'Type' : 'Types' }}
        </BButton>
      </template>
      <template v-else>
        <BButton variant="secondary" :disabled="busy" @click="cancel()">Close</BButton>
        <BButton v-if="phase === 'failed'" variant="outline-light" @click="load">
          Try Again
        </BButton>
        <BButton
          v-if="phase === 'partial'"
          variant="success"
          :disabled="busy || locked"
          @click="retryFailed"
        >
          {{ failed.length === 1 ? `Try ${failed[0].prefix} Again` : 'Try Again' }}
        </BButton>
      </template>
    </template>
  </BModal>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import log from 'loglevel';
import { toast } from '@/js/toast';
import { contrastColor } from '@/js/utils';
import { useShowStore } from '@/stores/show';
import type { CueType } from '@/types/api/cues';

interface ShowGroup {
  id: number;
  name: string;
  cue_types: CueType[];
}

type Phase = 'loading' | 'failed' | 'empty' | 'choose' | 'partial';

const props = defineProps<{
  modelValue: boolean;
  /** A show is running, so nothing can be imported. */
  locked: boolean;
}>();

const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>();

const showStore = useShowStore();

const phase = ref<Phase>('loading');
const groups = ref<ShowGroup[]>([]);
const selected = ref<Set<number>>(new Set());
const busy = ref(false);
// What an import attempt set out to do, and what is left to do after some failed.
const total = ref(0);
const imported = ref(0);
const failed = ref<CueType[]>([]);

const normalise = (prefix: string | null) => (prefix ?? '').trim().toLowerCase();
const canImport = computed(() => selected.value.size > 0 && !busy.value && !props.locked);

const partialText = computed(() => {
  const names = failed.value.map((t) => t.prefix);
  const list =
    names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : (names[0] ?? '');
  const noun = total.value === 1 ? 'cue type' : 'cue types';
  const was = imported.value === 1 ? 'was' : 'were';
  const notWas = failed.value.length === 1 ? 'was' : 'were';
  return `${imported.value} of ${total.value} ${noun} ${was} imported. ${list} ${notWas} not imported.`;
});

function chipStyle(type: CueType) {
  const background = type.colour ?? '#000000';
  return { background, color: contrastColor(background) };
}

/** This show already has a cue type with that prefix (ignoring case). */
function alreadyHas(type: CueType): boolean {
  const wanted = normalise(type.prefix);
  return !!wanted && showStore.cueTypes.some((t) => normalise(t.prefix) === wanted);
}

function toggle(id: number): void {
  const next = new Set(selected.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  selected.value = next;
}

async function load(): Promise<void> {
  phase.value = 'loading';
  try {
    const data = (await showStore.getImportableCueTypes()) as { cue_type_groups?: ShowGroup[] };
    // An answer without the list is a failure to load, not an empty list.
    if (!Array.isArray(data?.cue_type_groups)) throw new Error('unexpected response');
    groups.value = data.cue_type_groups;
  } catch (err) {
    log.error('Error loading importable cue types:', err);
    phase.value = 'failed';
    return;
  }
  const all = groups.value.flatMap((g) => g.cue_types);
  if (all.length === 0) {
    phase.value = 'empty';
    return;
  }
  // A type this show already has starts unticked, but can still be ticked.
  selected.value = new Set(all.filter((t) => !alreadyHas(t)).map((t) => t.id));
  phase.value = 'choose';
}

function addOne(type: CueType): Promise<boolean> {
  return showStore.addCueType(
    { prefix: type.prefix, description: type.description, colour: type.colour },
    { quiet: true }
  );
}

/**
 * Add the given types one at a time, then refresh the list once and report once. The dialog
 * cannot be closed while this runs, so the counts below can only belong to this attempt.
 */
async function run(types: CueType[]): Promise<void> {
  if (busy.value) return;
  busy.value = true;
  const missed: CueType[] = [];
  let refreshed = true;
  try {
    for (const type of types) {
      // One at a time on purpose: each failure is recorded against its own type, and the
      // order the types were chosen in is kept.
      const ok = await addOne(type); // NOSONAR
      if (ok) imported.value += 1;
      else missed.push(type);
    }
    // The types were added without refreshing, so the list is brought up to date once.
    if (missed.length < types.length) refreshed = await showStore.getCueTypes();
  } finally {
    busy.value = false;
  }
  failed.value = missed;
  if (!refreshed) {
    toast.warning('Imported, but the cue types could not be refreshed. Reload the page.');
  }
  if (missed.length === 0) {
    toast.success(`Imported ${imported.value} cue ${imported.value === 1 ? 'type' : 'types'}`);
    emit('update:modelValue', false);
  } else {
    phase.value = 'partial';
  }
}

async function importSelected(): Promise<void> {
  const chosen = groups.value.flatMap((g) => g.cue_types).filter((t) => selected.value.has(t.id));
  if (chosen.length === 0 || !canImport.value) return;
  total.value = chosen.length;
  imported.value = 0;
  await run(chosen);
}

async function retryFailed(): Promise<void> {
  if (busy.value || props.locked) return;
  await run([...failed.value]);
}

function reset(): void {
  phase.value = 'loading';
  groups.value = [];
  selected.value = new Set();
  busy.value = false;
  total.value = 0;
  imported.value = 0;
  failed.value = [];
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) void load();
  },
  { immediate: true }
);
</script>

<style scoped>
.hint {
  color: var(--bs-gray-500);
  font-size: 0.875rem;
}

.import-row {
  display: grid;
  grid-template-columns: 24px 6rem 1fr auto;
  gap: 0.75rem;
  align-items: center;
  padding: 0.5625rem 0.875rem;
  border-top: 1px solid var(--bs-border-color, #444);
  cursor: pointer;
}

.import-row-off {
  cursor: default;
}

.chip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 32px;
  padding: 0 0.625rem;
  border-radius: 0.25rem;
  font-size: 0.875rem;
  font-weight: 700;
}

.dup-note {
  color: var(--bs-warning);
  font-size: 0.8125rem;
  font-weight: 700;
}

.import-error {
  padding: 0.625rem 0.875rem;
  border: 2px solid var(--bs-danger);
  border-radius: 0.25rem;
  color: #fff;
  font-weight: 700;
}
</style>
