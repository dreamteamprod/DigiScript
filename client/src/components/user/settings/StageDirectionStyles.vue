<template>
  <div>
    <!-- Default stage direction style section -->
    <BCard class="mb-3">
      <template #header>
        <strong>Default Stage Direction Style</strong>
      </template>
      <p class="text-muted small mb-2">
        Applied to stage direction lines that have no specific style assigned.
      </p>
      <div v-if="userStore.userSettingsLoaded" class="d-flex align-items-center gap-3 flex-wrap">
        <i class="example-stage-direction" :style="defaultExampleCss">
          {{ exampleText }}
        </i>
        <BButton variant="outline-primary" @click="defaultModal?.show()">Customise</BButton>
        <BButton
          variant="outline-secondary"
          :disabled="!hasDefaultOverride || isSubmittingDefault"
          @click="resetDefaultStyle"
        >
          Reset to Default
        </BButton>
      </div>
      <SettingsNotLoaded v-else />
    </BCard>

    <!-- Default style edit modal -->
    <BModal
      ref="defaultModal"
      title="Customise Default Stage Direction Style"
      size="lg"
      :ok-disabled="isSubmittingDefault"
      @show="openDefaultModal"
      @ok.prevent="onSubmitDefaultStyle"
    >
      <div class="mb-3">
        <h4>Preview</h4>
        <i class="example-stage-direction" :style="defaultFormExampleCss">
          {{ exampleText }}
        </i>
      </div>
      <BFormGroup label="Background Colour" label-for="default-bg-colour-input">
        <BFormInput
          id="default-bg-colour-input"
          v-model="defaultFormState.backgroundColour"
          type="color"
        />
      </BFormGroup>
      <BFormGroup label="Text Colour" label-for="default-text-colour-input">
        <BFormCheckbox
          v-model="defaultFormState.enableTextColour"
          :unchecked-value="false"
          switch
          class="mb-1"
        >
          Override text colour
        </BFormCheckbox>
        <BFormInput
          v-if="defaultFormState.enableTextColour"
          id="default-text-colour-input"
          v-model="defaultFormState.textColour"
          type="color"
        />
      </BFormGroup>
    </BModal>

    <template v-if="systemStore.currentShow != null">
      <BTable
        id="stage-directions-table"
        :items="tableData"
        :fields="columns"
        :per-page="perPage"
        :current-page="currentPage"
        show-empty
      >
        <template #head(btn)>
          <BButton
            variant="outline-success"
            :disabled="overrideChoices.length <= 1"
            @click="selectModal?.show()"
          >
            New Override
          </BButton>
        </template>

        <template #cell(description)="data">
          {{ stageDirectionStyles.find((s) => s.id === data.item.settings.id)?.description }}
        </template>

        <template #cell(example)="data">
          <i class="example-stage-direction" :style="exampleCss(data.item.settings)">
            <template v-if="data.item.settings.text_format === 'upper'">
              {{ exampleText.toUpperCase() }}
            </template>
            <template v-else-if="data.item.settings.text_format === 'lower'">
              {{ exampleText.toLowerCase() }}
            </template>
            <template v-else>{{ exampleText }}</template>
          </i>
        </template>

        <template #cell(btn)="data">
          <BButtonGroup>
            <BButton
              variant="warning"
              :disabled="isSubmittingEdit || isDeleting"
              @click="openEditStyleForm(data)"
            >
              Edit
            </BButton>
            <BButton
              variant="danger"
              :disabled="isSubmittingEdit || isDeleting"
              @click="openDeleteConfirm(data.item.id)"
            >
              Delete
            </BButton>
          </BButtonGroup>
        </template>
      </BTable>
      <PaginationControls
        v-model:per-page="perPage"
        v-model:current-page="currentPage"
        :total-rows="tableData.length"
        aria-controls="stage-directions-table"
      />
    </template>
    <BAlert v-else :model-value="true" variant="danger">No show loaded.</BAlert>

    <!-- Select style modal -->
    <BModal
      ref="selectModal"
      title="Add New Override"
      :ok-disabled="newStyleFormState.styleId == null || isSubmittingNew"
      @show="newStyleFormState.styleId = null"
      @ok="openNewOverrideModal"
    >
      <BForm>
        <BFormSelect v-model="newStyleFormState.styleId" :options="overrideChoices" />
      </BForm>
    </BModal>

    <!-- New override config modal -->
    <BModal
      ref="newModal"
      title="Add New Override"
      size="lg"
      :ok-disabled="isSubmittingNew"
      @hidden="resetNewFormState"
      @ok.prevent="onSubmitNewOverride"
    >
      <div>
        <h4>Example Stage Direction</h4>
        <i class="example-stage-direction" :style="newFormExampleCss">
          <template v-if="newStyleFormState.textFormat === 'upper'">
            {{ exampleText.toUpperCase() }}
          </template>
          <template v-else-if="newStyleFormState.textFormat === 'lower'">
            {{ exampleText.toLowerCase() }}
          </template>
          <template v-else>{{ exampleText }}</template>
        </i>
      </div>
      <div>
        <h4>Configuration Options</h4>
        <BFormGroup label="Default Styles">
          <BButtonGroup>
            <BButton
              v-for="(btn, idx) in newStyleFormState.styleOptions"
              :key="idx"
              v-model:pressed="btn.state"
              variant="primary"
            >
              {{ btn.caption }}
            </BButton>
          </BButtonGroup>
        </BFormGroup>

        <BFormGroup label="Default Text Format" label-for="new-text-format-input">
          <BFormSelect id="new-text-format-input" v-model="newStyleFormState.textFormat">
            <BFormSelectOption value="default">Default</BFormSelectOption>
            <BFormSelectOption value="upper">Uppercase</BFormSelectOption>
            <BFormSelectOption value="lower">Lowercase</BFormSelectOption>
          </BFormSelect>
        </BFormGroup>

        <BFormGroup label="Text Colour" label-for="new-text-colour-input">
          <BFormInput
            id="new-text-colour-input"
            v-model="newStyleFormState.textColour"
            type="color"
            :state="validationState(vNew$.textColour)"
            aria-describedby="new-colour-feedback"
          />
          <BFormInvalidFeedback id="new-colour-feedback">
            This is a required field.
          </BFormInvalidFeedback>
        </BFormGroup>

        <BFormGroup label="Background Colour" label-for="new-background-colour-enable">
          <BFormCheckbox
            id="new-background-colour-enable"
            v-model="newStyleFormState.enableBackgroundColour"
            :unchecked-value="false"
            switch
          />
        </BFormGroup>

        <BFormGroup v-if="newStyleFormState.enableBackgroundColour">
          <BFormInput
            id="new-background-colour-picker"
            v-model="newStyleFormState.backgroundColour"
            type="color"
          />
        </BFormGroup>
      </div>
    </BModal>

    <!-- Edit override config modal -->
    <BModal
      ref="editModal"
      title="Edit Override"
      size="lg"
      :ok-disabled="isSubmittingEdit"
      @hidden="resetEditFormState"
      @ok.prevent="onSubmitEditOverride"
    >
      <div>
        <h4>Example Stage Direction</h4>
        <i class="example-stage-direction" :style="editFormExampleCss">
          <template v-if="editStyleFormState.textFormat === 'upper'">
            {{ exampleText.toUpperCase() }}
          </template>
          <template v-else-if="editStyleFormState.textFormat === 'lower'">
            {{ exampleText.toLowerCase() }}
          </template>
          <template v-else>{{ exampleText }}</template>
        </i>
      </div>
      <div>
        <h4>Configuration Options</h4>
        <BFormGroup label="Default Styles">
          <BButtonGroup>
            <BButton
              v-for="(btn, idx) in editStyleFormState.styleOptions"
              :key="idx"
              v-model:pressed="btn.state"
              variant="primary"
            >
              {{ btn.caption }}
            </BButton>
          </BButtonGroup>
        </BFormGroup>

        <BFormGroup label="Default Text Format" label-for="edit-text-format-input">
          <BFormSelect id="edit-text-format-input" v-model="editStyleFormState.textFormat">
            <BFormSelectOption value="default">Default</BFormSelectOption>
            <BFormSelectOption value="upper">Uppercase</BFormSelectOption>
            <BFormSelectOption value="lower">Lowercase</BFormSelectOption>
          </BFormSelect>
        </BFormGroup>

        <BFormGroup label="Text Colour" label-for="edit-text-colour-input">
          <BFormInput
            id="edit-text-colour-input"
            v-model="editStyleFormState.textColour"
            type="color"
            :state="validationState(vEdit$.textColour)"
            aria-describedby="edit-colour-feedback"
          />
          <BFormInvalidFeedback id="edit-colour-feedback">
            This is a required field.
          </BFormInvalidFeedback>
        </BFormGroup>

        <BFormGroup label="Background Colour" label-for="edit-background-colour-enable">
          <BFormCheckbox
            id="edit-background-colour-enable"
            v-model="editStyleFormState.enableBackgroundColour"
            :unchecked-value="false"
            switch
          />
        </BFormGroup>

        <BFormGroup v-if="editStyleFormState.enableBackgroundColour">
          <BFormInput
            id="edit-background-colour-picker"
            v-model="editStyleFormState.backgroundColour"
            type="color"
          />
        </BFormGroup>
      </div>
    </BModal>

    <!-- Delete confirmation modal -->
    <BModal
      ref="deleteModal"
      title="Delete Override"
      ok-variant="danger"
      ok-title="Delete"
      @ok="confirmDelete"
    >
      <p>Are you sure you want to delete this override?</p>
    </BModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import type { BModal } from 'bootstrap-vue-next';
import { useVuelidate } from '@vuelidate/core';
import { required } from '@vuelidate/validators';
import log from 'loglevel';
import { isEmpty, pickBy } from 'lodash';
import { toast } from '@/js/toast';
import { makeURL } from '@/js/utils';
import { useUserStore } from '@/stores/user';
import { useSystemStore } from '@/stores/system';
import { useFormValidation } from '@/composables/useFormValidation';
import { usePagination } from '@/composables/usePagination';
import SettingsNotLoaded from '@/components/user/settings/SettingsNotLoaded.vue';
import type { StageDirectionStyle } from '@/types/api/script';
import type {
  StageDirectionStyleOverride,
  StageDirectionOverrideSettings,
  UserSettings,
} from '@/types/api/user';

interface StyleOption {
  caption: string;
  state: boolean;
}

const defaultStyleOptions = (): StyleOption[] => [
  { caption: 'Bold', state: false },
  { caption: 'Italic', state: false },
  { caption: 'Underline', state: false },
];

const userStore = useUserStore();
const systemStore = useSystemStore();
const { validationState } = useFormValidation();

const exampleText = 'Your stage direction will look like this when formatted in the script!';
const columns = [
  'description',
  { key: 'example', label: 'Example Stage Direction' },
  { key: 'btn', label: '' },
];
const { perPage, currentPage } = usePagination(15, 'user_stage_direction_styles');

const stageDirectionStyles = ref<StageDirectionStyle[]>([]);
const isSubmittingNew = ref(false);
const isSubmittingEdit = ref(false);
const isSubmittingDefault = ref(false);
const isDeleting = ref(false);
const pendingDeleteId = ref<number | null>(null);

const defaultModal = ref<InstanceType<typeof BModal>>();
const selectModal = ref<InstanceType<typeof BModal>>();
const newModal = ref<InstanceType<typeof BModal>>();
const editModal = ref<InstanceType<typeof BModal>>();
const deleteModal = ref<InstanceType<typeof BModal>>();

const defaultFormState = ref({
  backgroundColour: '#483d8b',
  enableTextColour: false,
  textColour: '#FFFFFF',
});

const settings = computed(() => userStore.userSettings as UserSettings);

const hasDefaultOverride = computed(
  () =>
    settings.value.default_sd_background_colour != null ||
    settings.value.default_sd_text_colour != null
);

const defaultExampleCss = computed((): Record<string, string> => {
  const result: Record<string, string> = {
    'background-color': settings.value.default_sd_background_colour ?? 'darkslateblue',
    'font-style': 'italic',
  };
  if (settings.value.default_sd_text_colour) {
    result['color'] = settings.value.default_sd_text_colour;
  }
  return result;
});

const defaultFormExampleCss = computed((): Record<string, string> => {
  const result: Record<string, string> = {
    'background-color': defaultFormState.value.backgroundColour,
    'font-style': 'italic',
  };
  if (defaultFormState.value.enableTextColour) {
    result['color'] = defaultFormState.value.textColour;
  }
  return result;
});

const newStyleFormState = ref({
  styleId: null as number | null,
  styleOptions: defaultStyleOptions(),
  textFormat: 'default',
  textColour: '#FFFFFF',
  enableBackgroundColour: false,
  backgroundColour: '#000000',
});

const editStyleFormState = ref({
  id: null as number | null,
  styleId: null as number | null,
  styleOptions: defaultStyleOptions(),
  textFormat: 'default',
  textColour: '#FFFFFF',
  enableBackgroundColour: false,
  backgroundColour: '#000000',
});

const vNewRules = { textColour: { required }, textFormat: { required } };
const vEditRules = { textColour: { required }, textFormat: { required } };
const vNew$ = useVuelidate(vNewRules, newStyleFormState);
const vEdit$ = useVuelidate(vEditRules, editStyleFormState);

const tableData = computed(() =>
  userStore.stageDirectionStyleOverrides.filter((item) =>
    stageDirectionStyles.value.map((s) => s.id).includes(item.settings.id)
  )
);

const overrideChoices = computed(() => [
  { value: null, text: 'Please select an option', disabled: true },
  ...stageDirectionStyles.value
    .filter((s) => !userStore.stageDirectionStyleOverrides.map((o) => o.settings.id).includes(s.id))
    .map((s) => ({ value: s.id, text: s.description })),
]);

function exampleCss(settings: StageDirectionOverrideSettings): Record<string, string> {
  const style: Record<string, string> = {
    'font-weight': settings.bold ? 'bold' : 'normal',
    'font-style': settings.italic ? 'italic' : 'normal',
    'text-decoration-line': settings.underline ? 'underline' : 'none',
    color: settings.text_colour,
  };
  if (settings.enable_background_colour) {
    style['background-color'] = settings.background_colour;
  }
  return style;
}

const newFormExampleCss = computed((): Record<string, string> => {
  const f = newStyleFormState.value;
  const style: Record<string, string> = {
    'font-weight': f.styleOptions.find((o) => o.caption === 'Bold')!.state ? 'bold' : 'normal',
    'font-style': f.styleOptions.find((o) => o.caption === 'Italic')!.state ? 'italic' : 'normal',
    'text-decoration-line': f.styleOptions.find((o) => o.caption === 'Underline')!.state
      ? 'underline'
      : 'none',
    color: f.textColour,
  };
  if (f.enableBackgroundColour) style['background-color'] = f.backgroundColour;
  return style;
});

const editFormExampleCss = computed((): Record<string, string> => {
  const f = editStyleFormState.value;
  const style: Record<string, string> = {
    'font-weight': f.styleOptions.find((o) => o.caption === 'Bold')!.state ? 'bold' : 'normal',
    'font-style': f.styleOptions.find((o) => o.caption === 'Italic')!.state ? 'italic' : 'normal',
    'text-decoration-line': f.styleOptions.find((o) => o.caption === 'Underline')!.state
      ? 'underline'
      : 'none',
    color: f.textColour,
  };
  if (f.enableBackgroundColour) style['background-color'] = f.backgroundColour;
  return style;
});

function formColours() {
  const { backgroundColour, enableTextColour, textColour } = defaultFormState.value;
  return {
    default_sd_background_colour: backgroundColour,
    default_sd_text_colour: enableTextColour ? textColour : null,
  };
}

/** What the modal held when it was opened, or null if it had no settings to show. */
let openedColours: ReturnType<typeof formColours> | null = null;

function openDefaultModal(): void {
  const s = settings.value;
  defaultFormState.value.backgroundColour = s.default_sd_background_colour ?? '#483d8b';
  defaultFormState.value.enableTextColour = s.default_sd_text_colour != null;
  defaultFormState.value.textColour = s.default_sd_text_colour ?? '#FFFFFF';
  openedColours = userStore.userSettingsLoaded ? formColours() : null;
}

async function onSubmitDefaultStyle(): Promise<void> {
  if (isSubmittingDefault.value || !openedColours) return;
  // Only what was changed, so that an untouched colour is not overwritten
  const opened = openedColours;
  const changes = pickBy(
    formColours(),
    (value, key) => value !== opened[key as keyof typeof opened]
  );
  if (isEmpty(changes)) {
    defaultModal.value?.hide();
    return;
  }
  isSubmittingDefault.value = true;
  try {
    const saved = await userStore.updateDefaultStageDirectionStyle(changes);
    if (saved) defaultModal.value?.hide();
  } catch (e) {
    log.error('Error updating default stage direction style:', e);
    toast.error('Unable to update default stage direction style');
  } finally {
    isSubmittingDefault.value = false;
  }
}

async function resetDefaultStyle(): Promise<void> {
  if (isSubmittingDefault.value) return;
  isSubmittingDefault.value = true;
  try {
    await userStore.updateDefaultStageDirectionStyle({
      default_sd_background_colour: null,
      default_sd_text_colour: null,
    });
  } catch (e) {
    log.error('Error resetting default stage direction style:', e);
    toast.error('Unable to reset default stage direction style');
  } finally {
    isSubmittingDefault.value = false;
  }
}

onMounted(async () => {
  if (systemStore.currentShow) {
    try {
      const response = await fetch(makeURL('/api/v1/show/script/stage_direction_styles'));
      if (response.ok) {
        stageDirectionStyles.value =
          ((await response.json()).styles as StageDirectionStyle[]) ?? [];
      }
    } catch (e) {
      log.error('Failed to load stage direction styles:', e);
    }
    await userStore.getStageDirectionStyleOverrides();
  }
});

function openNewOverrideModal(): void {
  const style = stageDirectionStyles.value.find((s) => s.id === newStyleFormState.value.styleId);
  if (!style) {
    log.error('Could not find style to override!');
    return;
  }
  // Most style columns are nullable, but the override endpoint requires a value for each
  newStyleFormState.value.styleOptions = [
    { caption: 'Bold', state: style.bold ?? false },
    { caption: 'Italic', state: style.italic ?? false },
    { caption: 'Underline', state: style.underline ?? false },
  ];
  newStyleFormState.value.textFormat = style.text_format ?? 'default';
  newStyleFormState.value.textColour = style.text_colour ?? '#FFFFFF';
  newStyleFormState.value.enableBackgroundColour = style.enable_background_colour ?? false;
  newStyleFormState.value.backgroundColour = style.background_colour || '#000000';
  selectModal.value?.hide();
  newModal.value?.show();
}

function resetNewFormState(): void {
  newStyleFormState.value = {
    styleId: null,
    styleOptions: defaultStyleOptions(),
    textFormat: 'default',
    textColour: '#FFFFFF',
    enableBackgroundColour: false,
    backgroundColour: '#000000',
  };
  isSubmittingNew.value = false;
  vNew$.value.$reset();
}

function resetEditFormState(): void {
  editStyleFormState.value = {
    id: null,
    styleId: null,
    styleOptions: defaultStyleOptions(),
    textFormat: 'default',
    textColour: '#FFFFFF',
    enableBackgroundColour: false,
    backgroundColour: '#000000',
  };
  isSubmittingEdit.value = false;
  vEdit$.value.$reset();
}

async function onSubmitNewOverride(): Promise<void> {
  const valid = await vNew$.value.$validate();
  const { styleId } = newStyleFormState.value;
  if (!valid || isSubmittingNew.value) return;
  if (styleId === null) {
    log.error('Unable to add an override with no style selected');
    return;
  }

  isSubmittingNew.value = true;
  try {
    const saved = await userStore.addStageDirectionStyleOverride({
      styleId,
      bold: newStyleFormState.value.styleOptions.find((o) => o.caption === 'Bold')!.state,
      italic: newStyleFormState.value.styleOptions.find((o) => o.caption === 'Italic')!.state,
      underline: newStyleFormState.value.styleOptions.find((o) => o.caption === 'Underline')!.state,
      textFormat: newStyleFormState.value.textFormat,
      textColour: newStyleFormState.value.textColour,
      enableBackgroundColour: newStyleFormState.value.enableBackgroundColour,
      backgroundColour: newStyleFormState.value.backgroundColour,
    });
    if (saved) {
      newModal.value?.hide();
      resetNewFormState();
    }
  } catch (e) {
    log.error('Error adding stage direction style override:', e);
    toast.error('Unable to add new stage direction style override');
  } finally {
    isSubmittingNew.value = false;
  }
}

async function onSubmitEditOverride(): Promise<void> {
  const valid = await vEdit$.value.$validate();
  const { id } = editStyleFormState.value;
  if (!valid || isSubmittingEdit.value) return;
  if (id === null) {
    log.error('Unable to edit an override with no id');
    return;
  }

  isSubmittingEdit.value = true;
  try {
    const saved = await userStore.updateStageDirectionStyleOverride({
      id,
      bold: editStyleFormState.value.styleOptions.find((o) => o.caption === 'Bold')!.state,
      italic: editStyleFormState.value.styleOptions.find((o) => o.caption === 'Italic')!.state,
      underline: editStyleFormState.value.styleOptions.find((o) => o.caption === 'Underline')!
        .state,
      text_format: editStyleFormState.value.textFormat,
      text_colour: editStyleFormState.value.textColour,
      enable_background_colour: editStyleFormState.value.enableBackgroundColour,
      background_colour: editStyleFormState.value.backgroundColour,
    });
    if (saved) {
      editModal.value?.hide();
      resetEditFormState();
    }
  } catch (e) {
    log.error('Error updating stage direction style override:', e);
    toast.error('Unable to edit stage direction style override');
  } finally {
    isSubmittingEdit.value = false;
  }
}

function openEditStyleForm(data: { item: StageDirectionStyleOverride }): void {
  const { settings, id } = data.item;
  editStyleFormState.value = {
    id,
    styleId: settings.id,
    styleOptions: [
      { caption: 'Bold', state: settings.bold },
      { caption: 'Italic', state: settings.italic },
      { caption: 'Underline', state: settings.underline },
    ],
    textFormat: settings.text_format,
    textColour: settings.text_colour,
    enableBackgroundColour: settings.enable_background_colour,
    backgroundColour: settings.background_colour,
  };
  editModal.value?.show();
}

function openDeleteConfirm(id: number): void {
  pendingDeleteId.value = id;
  deleteModal.value?.show();
}

async function confirmDelete(): Promise<void> {
  if (pendingDeleteId.value == null || isDeleting.value) return;
  isDeleting.value = true;
  try {
    await userStore.deleteStageDirectionStyleOverride(pendingDeleteId.value);
  } catch (e) {
    log.error('Error deleting stage direction style override:', e);
    toast.error('Unable to delete stage direction style override');
  } finally {
    isDeleting.value = false;
    pendingDeleteId.value = null;
  }
}
</script>

<style scoped>
.example-stage-direction {
  font-size: 14px;
}
</style>
