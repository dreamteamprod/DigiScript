<template>
  <BModal
    :model-value="modelValue"
    title="Delete Cue Type"
    size="md"
    :no-close-on-esc="busy"
    :no-close-on-backdrop="busy"
    :no-header-close="busy"
    @update:model-value="(value: boolean) => emit('update:modelValue', value)"
    @hidden="reset"
  >
    <template v-if="cueType">
      <p class="lead-text">
        Delete
        <span class="chip" :style="chipStyle">{{ cueType.prefix }}</span>
        {{ ' ' }}<b>{{ cueType.description }}</b> and all of its cues?
      </p>
      <div class="impact">
        <template v-if="cueCount != null">
          <b>{{ countText }}</b>
          {{ ' ' }}in the current script revision will be deleted.
        </template>
        <template v-else>
          The cues of this type in the current script revision will be deleted.
        </template>
        <div class="impact-note">
          {{ cueType.prefix }} cues and cue groups in every other revision are deleted too.
        </div>
      </div>
      <label class="confirm-tick">
        <input v-model="understood" type="checkbox" class="form-check-input" :disabled="busy" />
        <span>I want to delete these cues</span>
      </label>
      <div v-if="error" class="delete-error" role="alert">{{ error }}</div>
      <output v-if="locked" class="d-block mt-2 hint">
        Cue types cannot be changed while a show is running.
      </output>
    </template>

    <template #footer="{ cancel }">
      <BButton variant="secondary" :disabled="busy" @click="cancel()">
        Keep {{ cueType?.prefix }}
      </BButton>
      <BButton variant="danger" :disabled="!canDelete" @click="remove">
        Delete {{ cueType?.prefix }} and Its Cues
      </BButton>
    </template>
  </BModal>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import log from 'loglevel';
import { useShowStore } from '@/stores/show';
import { useCueDisplay } from '@/composables/useCueDisplay';
import type { CueType } from '@/types/api/cues';

const props = defineProps<{
  modelValue: boolean;
  cueType: CueType | null;
  /** Cues of this type in the current revision, or null while they are not loaded. */
  cueCount: number | null;
  /** A show is running, so nothing can be deleted. */
  locked: boolean;
}>();

const emit = defineEmits<{
  'update:modelValue': [value: boolean];
  deleted: [];
}>();

const showStore = useShowStore();
const { typeColour, contrastColor } = useCueDisplay();

const understood = ref(false);
const busy = ref(false);
const error = ref<string | null>(null);

const canDelete = computed(() => understood.value && !busy.value && !props.locked);
const countText = computed(() => {
  if (props.cueCount == null) return '';
  return props.cueCount === 1 ? '1 cue' : `${props.cueCount} cues`;
});
const chipStyle = computed(() => {
  const background = typeColour(props.cueType?.id);
  return { background, color: contrastColor(background) };
});

function reset(): void {
  understood.value = false;
  busy.value = false;
  error.value = null;
}

async function remove(): Promise<void> {
  if (!props.cueType || !canDelete.value || busy.value) return;
  busy.value = true;
  error.value = null;
  let ok = false;
  try {
    ok = await showStore.deleteCueType(props.cueType.id);
  } catch (err) {
    log.error('Unable to delete the cue type', err);
  } finally {
    busy.value = false;
  }
  if (ok) {
    emit('deleted');
    emit('update:modelValue', false);
  } else {
    error.value = 'The cue type could not be deleted. Nothing was changed.';
  }
}
</script>

<style scoped>
.lead-text {
  font-size: 1.0625rem;
}

.chip {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  padding: 0 0.625rem;
  border-radius: 0.25rem;
  font-size: 0.875rem;
  font-weight: 700;
}

.impact {
  padding: 0.75rem 0.875rem;
  border: 1px solid var(--bs-danger);
  border-radius: 0.25rem;
}

.impact-note,
.hint {
  margin-top: 0.25rem;
  color: var(--bs-gray-500);
  font-size: 0.8125rem;
}

.confirm-tick {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.875rem;
  cursor: pointer;
}

.delete-error {
  margin-top: 0.75rem;
  padding: 0.625rem 0.875rem;
  border: 2px solid var(--bs-danger);
  border-radius: 0.25rem;
  color: #fff;
  font-weight: 700;
}
</style>
