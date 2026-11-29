<template>
  <div>
    <BTable
      id="cue-types-table"
      :items="cueTypes"
      :fields="fields"
      :per-page="perPage"
      :current-page="currentPage"
      :tbody-tr-class="rowClass"
    >
      <template #head(sample)>In the script</template>
      <template #head(count)><span class="count-head">Cues</span></template>
      <template #head(actions)><span class="visually-hidden">Actions</span></template>
      <template #cell(sample)="data">
        <span class="chip" :style="chipStyle(data.item)">{{ data.item.prefix }} 1</span>
      </template>
      <template #cell(prefix)="data">
        <b>{{ data.item.prefix }}</b>
      </template>
      <template #cell(count)="data">
        <span class="count">{{ countText(data.item) }}</span>
      </template>
      <template #cell(actions)="data">
        <div class="row-actions">
          <BButton
            size="sm"
            variant="outline-warning"
            :disabled="disabled"
            :aria-label="`Edit ${data.item.prefix}`"
            @click="emit('edit', data.item, $event.currentTarget as HTMLElement)"
          >
            Edit
          </BButton>
          <BButton
            size="sm"
            variant="danger"
            :disabled="disabled"
            :aria-label="`Delete ${data.item.prefix}`"
            @click="emit('delete', data.item, $event.currentTarget as HTMLElement)"
          >
            Delete
          </BButton>
        </div>
      </template>
    </BTable>
    <PaginationControls
      v-model:per-page="perPage"
      v-model:current-page="currentPage"
      :total-rows="cueTypes.length"
      aria-controls="cue-types-table"
    />
    <div class="caption">Cue totals are for the current script revision.</div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { usePagination } from '@/composables/usePagination';
import { useCueDisplay } from '@/composables/useCueDisplay';
import type { CueType } from '@/types/api/cues';

const props = defineProps<{
  cueTypes: CueType[];
  /** Cues in the current revision for each cue type id, or null while they are not loaded. */
  counts: Map<number, number> | null;
  /** Show Edit and Delete. */
  canChange: boolean;
  /** The buttons are shown but cannot be used (a show is running, or a request is in flight). */
  disabled: boolean;
  /** The type whose panel is open. */
  editingId: number | null;
}>();

const emit = defineEmits<{
  edit: [cueType: CueType, opener: HTMLElement];
  delete: [cueType: CueType, opener: HTMLElement];
}>();

const { perPage, currentPage } = usePagination(15, 'config_cues');
const { typeColour, contrastColor } = useCueDisplay();

const fields = computed(() => [
  { key: 'sample', label: 'In the script', thClass: 'text-start', tdClass: 'text-start' },
  { key: 'prefix', label: 'Prefix', thClass: 'text-start', tdClass: 'text-start' },
  { key: 'description', label: 'Description', thClass: 'text-start', tdClass: 'text-start' },
  { key: 'count', label: 'Cues', thClass: 'text-center', tdClass: 'text-center' },
  ...(props.canChange ? [{ key: 'actions', label: '', tdClass: 'text-end' }] : []),
]);

function chipStyle(type: CueType) {
  const background = typeColour(type.id);
  return { background, color: contrastColor(background) };
}

function countText(type: CueType): string {
  // A type none of the cues use is 0, which is different from the cues not being loaded yet.
  if (!props.counts) return '–';
  return String(props.counts.get(type.id) ?? 0);
}

function rowClass(item: CueType | null): string {
  return item && item.id === props.editingId ? 'editing-row' : '';
}
</script>

<style scoped>
.chip {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  padding: 0 0.625rem;
  border-radius: 0.25rem;
  font-size: 0.875rem;
  font-weight: 700;
  white-space: nowrap;
}

.count {
  font-variant-numeric: tabular-nums;
}

.row-actions {
  display: inline-flex;
  gap: 0.375rem;
  white-space: nowrap;
}

.caption {
  text-align: left;
  margin-top: 0.5rem;
  color: var(--bs-gray-500);
  font-size: 0.8125rem;
}

:deep(.editing-row > td) {
  background: rgb(255 255 255 / 8%);
}
</style>
