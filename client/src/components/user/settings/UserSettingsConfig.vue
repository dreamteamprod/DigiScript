<template>
  <BContainer fluid class="mx-0">
    <BRow>
      <BCol>
        <template v-if="loaded">
          <BForm @submit.prevent="handleSubmit" @reset.prevent="discardChanges">
            <BFormGroup
              label-cols="4"
              label="Enable Script Autosave"
              label-for="enable-autosave-input"
            >
              <BFormCheckbox
                id="enable-autosave-input"
                v-model="state.enable_script_auto_save"
                name="enable-autosave-input"
                :unchecked-value="false"
                switch
              />
            </BFormGroup>

            <BFormGroup
              label-cols="4"
              label="Script Autosave Interval"
              label-for="autosave-interval-input"
            >
              <BFormInput
                id="autosave-interval-input"
                v-model.number="state.script_auto_save_interval"
                name="autosave-interval-input"
                type="number"
                :state="validationState(v$.script_auto_save_interval)"
              />
              <BFormInvalidFeedback>
                This is a required field and must be greater than 0.
              </BFormInvalidFeedback>
            </BFormGroup>

            <BFormGroup
              label-cols="4"
              label="Display cues on right side"
              label-for="cue-position-input"
            >
              <BFormCheckbox
                id="cue-position-input"
                v-model="state.cue_position_right"
                name="cue-position-input"
                :unchecked-value="false"
                switch
              />
            </BFormGroup>

            <BFormGroup
              label-cols="4"
              label="Script Text Alignment"
              label-for="text-alignment-input"
            >
              <BFormSelect
                id="text-alignment-input"
                v-model.number="state.script_text_alignment"
                name="text-alignment-input"
                :options="textAlignmentOptions"
                :state="validationState(v$.script_text_alignment)"
              />
            </BFormGroup>

            <BFormGroup label-cols="4" label-for="console-log-level-input">
              <template #label>
                Browser Console Log Level
                <IMdiHelpCircle
                  v-b-tooltip.hover.top="
                    'Controls which log messages appear in your browser\'s developer console.'
                  "
                  class="text-muted ms-1"
                  style="cursor: help"
                />
              </template>
              <BFormSelect
                id="console-log-level-input"
                v-model="state.console_log_level"
                name="console-log-level-input"
                :options="consoleLogLevelOptions"
                :state="validationState(v$.console_log_level)"
              />
            </BFormGroup>

            <BFormGroup
              label-cols="4"
              label="Sort characters by most recently used"
              label-for="character-mru-sort-input"
            >
              <BFormCheckbox
                id="character-mru-sort-input"
                v-model="state.character_mru_sort"
                name="character-mru-sort-input"
                :unchecked-value="false"
                switch
              />
            </BFormGroup>

            <BFormGroup
              label-cols="4"
              label="Use combined character/group dropdown"
              label-for="character-combined-dropdown-input"
            >
              <BFormCheckbox
                id="character-combined-dropdown-input"
                v-model="state.character_combined_dropdown"
                name="character-combined-dropdown-input"
                :unchecked-value="false"
                switch
              />
            </BFormGroup>

            <BFormGroup
              label-cols="4"
              label="Show current cue footer in Live view"
              label-for="show-current-cue-footer-input"
            >
              <BFormCheckbox
                id="show-current-cue-footer-input"
                v-model="state.show_current_cue_footer"
                name="show-current-cue-footer-input"
                :unchecked-value="false"
                switch
              />
            </BFormGroup>

            <BButtonGroup style="float: right">
              <BButton type="reset" variant="danger" :disabled="!formDirty">Reset</BButton>
              <BButton type="submit" variant="primary" :disabled="!formDirty || v$.$anyError">
                Submit
              </BButton>
            </BButtonGroup>
          </BForm>
        </template>
        <div v-else class="text-center">
          <BAlert variant="danger" :model-value="true">
            Your settings could not be loaded, so they cannot be edited.
          </BAlert>
          <BButton variant="primary" :disabled="retrying" @click="retryLoad">
            <BSpinner v-if="retrying" small class="me-1" />
            Retry
          </BButton>
        </div>
      </BCol>
    </BRow>
  </BContainer>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue';

import { useVuelidate } from '@vuelidate/core';
import { required, integer, minValue } from '@vuelidate/validators';
import log from 'loglevel';
import { isEmpty, pickBy } from 'lodash';
import { makeURL } from '@/js/utils';
import { useUserStore } from '@/stores/user';
import { useFormValidation } from '@/composables/useFormValidation';
import { notNull, notNullAndGreaterThanZero } from '@/js/customValidators';
import { TEXT_ALIGNMENT } from '@/constants/textAlignment';
import type { UserSettings } from '@/types/api/user';
import { toast } from '@/js/toast';

const userStore = useUserStore();
const { validationState } = useFormValidation();

// The form is only offered once the settings have arrived, as otherwise it would show, and
// could save, its own defaults
const loaded = computed(() => !isEmpty(userStore.userSettings));
const retrying = ref(false);

// The settings this form edits; the rest of UserSettings is managed elsewhere
type FormSettings = Omit<
  UserSettings,
  'table_page_sizes' | 'default_sd_text_colour' | 'default_sd_background_colour'
>;

const defaultState = (): FormSettings => ({
  enable_script_auto_save: true,
  script_auto_save_interval: 10,
  cue_position_right: false,
  script_text_alignment: TEXT_ALIGNMENT.CENTER,
  console_log_level: 'WARN',
  character_mru_sort: false,
  character_combined_dropdown: false,
  show_current_cue_footer: true,
});

/** The fields this form edits, taken from the stored settings. */
function formSettings(): FormSettings {
  const settings = { ...defaultState(), ...(userStore.userSettings as Partial<FormSettings>) };
  const keys = Object.keys(defaultState()) as Array<keyof FormSettings>;
  return Object.fromEntries(keys.map((key) => [key, settings[key]])) as FormSettings;
}

const state = ref<FormSettings>(defaultState());

const textAlignmentOptions: Array<{ value: number; text: string }> = [
  { value: TEXT_ALIGNMENT.LEFT, text: 'Left' },
  { value: TEXT_ALIGNMENT.CENTER, text: 'Center' },
  { value: TEXT_ALIGNMENT.RIGHT, text: 'Right' },
];

const consoleLogLevelOptions = [
  { value: 'TRACE', text: 'TRACE' },
  { value: 'DEBUG', text: 'DEBUG' },
  { value: 'INFO', text: 'INFO' },
  { value: 'WARN', text: 'WARN' },
  { value: 'ERROR', text: 'ERROR' },
  { value: 'SILENT', text: 'SILENT' },
];

const rules = computed(() => ({
  enable_script_auto_save: {},
  script_auto_save_interval: {
    required,
    integer,
    notNull,
    notNullAndGreaterThanZero,
    minValue: minValue(1),
  },
  cue_position_right: {},
  script_text_alignment: { required, integer },
  console_log_level: { required },
  character_mru_sort: {},
  character_combined_dropdown: {},
  show_current_cue_footer: {},
}));

const v$ = useVuelidate(rules, state);
const savedSettings = ref<FormSettings>(defaultState());
const formDirty = computed(
  () => JSON.stringify(state.value) !== JSON.stringify(savedSettings.value)
);

function resetForm(): void {
  savedSettings.value = formSettings();
  state.value = formSettings();
  v$.value.$reset();
}

// Not from the store, which is behind a save whose reload failed
function discardChanges(): void {
  state.value = { ...savedSettings.value };
  v$.value.$reset();
}

watch(() => userStore.userSettings, resetForm, { deep: true });

onMounted(resetForm);

async function retryLoad(): Promise<void> {
  retrying.value = true;
  try {
    if (!(await userStore.getUserSettings())) toast.error('Unable to load your settings');
  } catch (error) {
    log.error('Unable to load user settings:', error);
    toast.error('Unable to load your settings');
  } finally {
    retrying.value = false;
  }
}

/** Sending only these means that out of date values in the form cannot overwrite newer ones. */
function changedSettings(): Partial<FormSettings> {
  return pickBy(
    state.value,
    (value, key) => value !== savedSettings.value[key as keyof FormSettings]
  );
}

async function handleSubmit(): Promise<void> {
  const valid = await v$.value.$validate();
  if (!valid) return;

  const changes = changedSettings();
  let response: Response;
  try {
    response = await fetch(makeURL('/api/v1/user/settings'), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(changes),
    });
  } catch (error) {
    log.error('Unable to save settings', error);
    toast.error('Unable to save settings');
    return;
  }

  if (response.ok) {
    toast.success('Saved settings');
    // Should the reload below fail, a later change back to the old value must still be sent
    savedSettings.value = { ...savedSettings.value, ...changes };
    try {
      await userStore.getUserSettings();
    } catch (error) {
      log.error('Unable to reload user settings:', error);
    }
    v$.value.$reset();
  } else {
    log.error('Unable to save settings');
    toast.error('Unable to save settings');
  }
}
</script>
