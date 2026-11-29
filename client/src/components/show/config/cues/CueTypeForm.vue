<template>
  <aside class="type-panel" :aria-label="title">
    <h5>{{ title }}</h5>
    <form novalidate @submit.prevent="save">
      <div class="field">
        <label :for="`${uid}-prefix`" class="field-label">Prefix (up to 5 characters)</label>
        <input
          :id="`${uid}-prefix`"
          ref="prefixInput"
          v-model="prefix"
          type="text"
          class="form-control prefix-input"
          :class="{ 'is-invalid': prefixInvalid }"
          maxlength="5"
          :disabled="submitting"
          :aria-invalid="prefixInvalid"
          :aria-describedby="prefixInvalid ? `${uid}-prefix-error` : undefined"
          @blur="touchedPrefix = true"
        />
        <div v-if="prefixInvalid" :id="`${uid}-prefix-error`" class="field-warn">
          Enter a prefix.
        </div>
      </div>

      <div class="field">
        <label :for="`${uid}-description`" class="field-label">
          Description{{ mode === 'new' ? ' (optional)' : '' }}
        </label>
        <input
          :id="`${uid}-description`"
          v-model="description"
          type="text"
          class="form-control"
          maxlength="100"
          :disabled="submitting"
        />
      </div>

      <fieldset class="field colour-field" aria-label="Colour" @focusout="onColourFocusOut">
        <span class="field-label" aria-hidden="true">Colour</span>
        <div class="swatches">
          <button
            v-for="preset in CUE_COLOUR_PRESETS"
            :key="preset.colour"
            type="button"
            class="swatch"
            :class="{ 'swatch-on': isChosen(preset.colour) }"
            :style="{ background: preset.colour }"
            :aria-label="preset.name"
            :aria-pressed="isChosen(preset.colour)"
            :disabled="submitting"
            @click="chooseColour(preset.colour)"
          />
        </div>
        <button
          type="button"
          class="btn btn-outline-light btn-sm other-colour"
          :class="{ 'other-colour-on': isCustom }"
          :aria-pressed="isCustom"
          :disabled="submitting"
          @click="colourPicker?.click()"
        >
          <span v-if="isCustom" class="swatch-dot" :style="{ background: colour ?? undefined }" />
          Other Colour
        </button>
        <input
          ref="colourPicker"
          type="color"
          class="colour-picker"
          tabindex="-1"
          aria-label="Other colour"
          :value="pickerValue"
          :disabled="submitting"
          @input="onPickerInput"
        />
        <div v-if="colourInvalid" class="field-warn">Choose a colour.</div>
      </fieldset>

      <div class="previews">
        <template v-if="prefixTrimmed && colour">
          <span class="field-label">Preview: cue editor</span>
          <span class="chip" :style="chipStyle">{{ prefixTrimmed }} 14</span>
          <span class="chip chip-group" :style="chipStyle">
            {{ prefixTrimmed }} 15 - {{ prefixTrimmed }} 26
          </span>
          <span class="field-label mt-3">Preview: compact live view</span>
          <b class="live-preview" :style="{ color: colour }">{{ prefixTrimmed }} &nbsp; 14</b>
        </template>
        <template v-else>
          <span class="field-label">Preview: cue editor</span>
          <span class="field-hint">Choose a prefix and colour to see a preview.</span>
        </template>
      </div>
      <div v-if="mode === 'edit'" class="field-hint mt-2">
        Each person can override this colour for themselves in User Settings.
      </div>

      <div v-if="error" class="type-error" role="alert">{{ error }}</div>
      <output v-if="locked" class="field-hint d-block mt-2">
        Cue types cannot be changed while a show is running.
      </output>

      <div class="actions">
        <button
          type="button"
          class="btn btn-secondary"
          :disabled="submitting"
          @click="emit('cancel')"
        >
          Cancel
        </button>
        <button type="submit" class="btn btn-success" :disabled="!canSave">Save Cue Type</button>
      </div>
    </form>
  </aside>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useId } from 'vue';
import log from 'loglevel';
import { useShowStore } from '@/stores/show';
import { contrastColor } from '@/js/utils';
import {
  CUE_COLOUR_PRESETS,
  sameColour,
  type SuggestedCueType,
} from '@/constants/cueTypeSuggestions';
import type { CueType } from '@/types/api/cues';

const props = withDefaults(
  defineProps<{
    mode: 'new' | 'edit';
    /** The type being edited. */
    cueType?: CueType | null;
    /** Values to start a new type from, such as a suggestion. */
    prefill?: SuggestedCueType | null;
    /** A show is running, so nothing can be saved. */
    locked?: boolean;
  }>(),
  { cueType: null, prefill: null, locked: false }
);

const emit = defineEmits<{
  /** Saved. */
  done: [];
  cancel: [];
}>();

const uid = useId();
const showStore = useShowStore();

const start = props.mode === 'edit' ? props.cueType : props.prefill;
const prefix = ref(start?.prefix ?? '');
const description = ref(start?.description ?? '');
// A new type has no colour until one is chosen, unless it starts from a suggestion.
const colour = ref<string | null>(start?.colour ?? null);
// The native colour input cannot be empty, so remember what it last held.
const customColour = ref(
  start?.colour && !CUE_COLOUR_PRESETS.some((p) => sameColour(p.colour, start.colour))
    ? start.colour
    : '#ffffff'
);

const touchedPrefix = ref(false);
const touchedColour = ref(false);
const submitting = ref(false);
const error = ref<string | null>(null);

const prefixInput = ref<HTMLInputElement | null>(null);
const colourPicker = ref<HTMLInputElement | null>(null);

const title = computed(() =>
  props.mode === 'edit' ? `Edit ${props.cueType?.prefix ?? 'Cue Type'}` : 'New Cue Type'
);
const prefixTrimmed = computed(() => prefix.value.trim());
const prefixInvalid = computed(() => touchedPrefix.value && !prefixTrimmed.value);
const colourInvalid = computed(() => touchedColour.value && !colour.value);
const canSave = computed(
  () => !!prefixTrimmed.value && !!colour.value && !submitting.value && !props.locked
);

const isCustom = computed(
  () => !!colour.value && !CUE_COLOUR_PRESETS.some((p) => sameColour(p.colour, colour.value))
);
const pickerValue = computed(() => (isCustom.value ? colour.value! : customColour.value));
const chipStyle = computed(() => ({
  background: colour.value ?? undefined,
  color: contrastColor(colour.value ?? '#ffffff'),
}));

function isChosen(value: string): boolean {
  return sameColour(colour.value, value);
}

function chooseColour(value: string): void {
  colour.value = value;
  touchedColour.value = true;
}

function onPickerInput(event: Event): void {
  const value = (event.target as HTMLInputElement).value;
  customColour.value = value;
  colour.value = value;
  touchedColour.value = true;
}

/** The colour error appears once focus has left the colour controls. */
function onColourFocusOut(event: FocusEvent): void {
  const next = event.relatedTarget as Node | null;
  if (!next || !(event.currentTarget as HTMLElement).contains(next)) touchedColour.value = true;
}

async function save(): Promise<void> {
  touchedPrefix.value = true;
  touchedColour.value = true;
  if (!canSave.value || !colour.value) return;
  // Editing needs a type to edit (it can go while the panel is open).
  if (props.mode === 'edit' && !props.cueType) return;
  submitting.value = true;
  error.value = null;
  const values = {
    prefix: prefixTrimmed.value,
    description: description.value.trim(),
    colour: colour.value,
  };
  let ok = false;
  try {
    ok =
      props.mode === 'edit'
        ? await showStore.updateCueType({ id: props.cueType?.id, ...values })
        : await showStore.addCueType(values);
  } catch (err) {
    log.error('Unable to save the cue type', err);
  } finally {
    submitting.value = false;
  }
  if (ok) emit('done');
  else error.value = 'The cue type could not be saved. Check your connection and try again.';
}

onMounted(async () => {
  await nextTick();
  prefixInput.value?.focus();
});
</script>

<style scoped>
.type-panel {
  padding: 1rem;
  background: var(--bs-body-bg, #222);
  border: 1px solid var(--bs-border-color, #444);
  border-radius: 0.25rem;
}

.field {
  margin-top: 0.75rem;
  padding: 0;
  border: 0;
}

.field-label {
  display: block;
  margin-bottom: 0.25rem;
  color: var(--bs-gray-500);
  font-size: 0.8125rem;
}

.field-hint {
  color: var(--bs-gray-500);
  font-size: 0.8125rem;
}

.field-warn {
  margin-top: 0.25rem;
  color: var(--bs-warning);
  font-size: 0.8125rem;
  font-weight: 700;
}

.prefix-input {
  width: 9rem;
  font-weight: 700;
}

.swatches {
  display: flex;
  flex-wrap: wrap;
  gap: 0.375rem;
}

.swatch {
  width: 34px;
  height: 34px;
  border: 1px solid var(--bs-gray-600);
  border-radius: 0.25rem;
  cursor: pointer;
}

.swatch-on {
  border: 3px solid #fff;
}

.swatch:focus-visible,
.other-colour:focus-visible {
  outline: 2px solid #fff;
  outline-offset: 2px;
}

.other-colour {
  margin-top: 0.5rem;
}

.other-colour-on {
  border-color: #fff;
  border-width: 2px;
}

.swatch-dot {
  display: inline-block;
  width: 12px;
  height: 12px;
  margin-right: 0.375rem;
  border: 1px solid #fff;
  border-radius: 3px;
  vertical-align: -1px;
}

/* Present for the browser's colour picker and for assistive technology, but not drawn. */
.colour-picker {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.previews {
  margin-top: 1rem;
  padding: 0.75rem;
  background: var(--bs-body-bg, #222);
  border: 1px solid var(--bs-border-color, #444);
  border-radius: 0.25rem;
}

.chip {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  margin-right: 0.375rem;
  padding: 0 0.625rem;
  border-radius: 0.25rem;
  font-size: 0.875rem;
  font-weight: 700;
  white-space: nowrap;
}

.chip-group {
  border: 2px dashed #fff;
}

.live-preview {
  display: block;
  font-size: 1.25rem;
}

.type-error {
  margin-top: 0.75rem;
  padding: 0.625rem 0.875rem;
  border: 2px solid var(--bs-danger);
  border-radius: 0.25rem;
  color: #fff;
  font-size: 0.875rem;
  font-weight: 700;
}

.actions {
  display: flex;
  justify-content: flex-end;
  gap: 0.625rem;
  margin-top: 1rem;
}
</style>
