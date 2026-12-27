<template>
  <BContainer id="show-config" class="mx-0" fluid>
    <BRow>
      <BCol cols="12" class="text-end">
        <span v-if="systemStore.isShowEditor && liveSession" class="me-2 text-muted">
          Show details cannot be edited during a live session.
        </span>
        <BButton
          v-if="systemStore.isShowEditor"
          variant="warning"
          :disabled="submittingEditShow || liveSession"
          @click="openEditForm"
        >
          Edit Show
        </BButton>
      </BCol>
    </BRow>
    <BRow>
      <BCol>
        <BTableSimple class="w-100">
          <BTbody>
            <BTr v-for="key in orderedKeys" :key="key">
              <BTh>{{ key }}</BTh>
              <BTd>{{ tableData[key] != null ? tableData[key] : 'N/A' }}</BTd>
            </BTr>
          </BTbody>
        </BTableSimple>
      </BCol>
    </BRow>

    <BModal
      ref="editShowModal"
      title="Edit Show"
      :ok-disabled="v$.editFormState.$invalid || submittingEditShow"
      @hide="resetEditForm"
      @ok.prevent="onSubmitEdit"
    >
      <BForm @submit.stop.prevent="onSubmitEdit">
        <fieldset :disabled="lockedEditShow">
          <BFormGroup label="Name" label-for="name-input" label-cols="4">
            <BFormInput id="name-input" v-model="editFormState.name" :state="fieldState('name')" />
            <BFormInvalidFeedback>
              This is a required field and must be less than 100 characters.
            </BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Start Date" label-for="start-input" label-cols="4">
            <BFormInput
              id="start-input"
              v-model="editFormState.start_date"
              type="date"
              :state="fieldState('start_date')"
            />
            <BFormInvalidFeedback>
              This is a required field and must be before or the same as the end date.
            </BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="End Date" label-for="end-input" label-cols="4">
            <BFormInput
              id="end-input"
              v-model="editFormState.end_date"
              type="date"
              :state="fieldState('end_date')"
            />
            <BFormInvalidFeedback>
              This is a required field and must be after or the same as the start date.
            </BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Act" label-for="act-input" label-cols="4">
            <BFormSelect
              id="act-input"
              v-model="editFormState.first_act_id"
              :options="actOptions"
            />
          </BFormGroup>
        </fieldset>
      </BForm>
    </BModal>
  </BContainer>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import { useVuelidate } from '@vuelidate/core';
import { required, maxLength, helpers } from '@vuelidate/validators';
import { BModal, type BvTriggerableEvent } from 'bootstrap-vue-next';
import { isPreventedOk, useModalSave } from '@/composables/useModalSave';
import { titleCase } from '@/js/utils';
import { useSystemStore } from '@/stores/system';
import { useShowStore } from '@/stores/show';

const systemStore = useSystemStore();
const showStore = useShowStore();

// Refreshed on every client when a session starts or stops
const liveSession = computed(() => showStore.currentSession != null);

const {
  saving: submittingEditShow,
  locked: lockedEditShow,
  save: saveEditShow,
  dismiss: dismissEditShow,
} = useModalSave('show changes');
const editShowModal = ref<InstanceType<typeof BModal>>();

interface EditShowForm {
  name: string | null;
  start_date: string | null;
  end_date: string | null;
  first_act_id: number | null;
}

const editFormState = ref<EditShowForm>({
  name: null,
  start_date: null,
  end_date: null,
  first_act_id: null,
});

const beforeEnd = helpers.withMessage(
  'Start date must be before or the same as end date',
  () =>
    !editFormState.value.start_date ||
    !editFormState.value.end_date ||
    new Date(editFormState.value.start_date) <= new Date(editFormState.value.end_date)
);

const afterStart = helpers.withMessage(
  'End date must be after or the same as start date',
  () =>
    !editFormState.value.start_date ||
    !editFormState.value.end_date ||
    new Date(editFormState.value.end_date) >= new Date(editFormState.value.start_date)
);

const rules = {
  editFormState: {
    name: { required, maxLength: maxLength(100) },
    start_date: { required, beforeEnd },
    end_date: { required, afterStart },
    first_act_id: {},
  },
};

const v$ = useVuelidate(rules, { editFormState });

const tableData = computed((): Record<string, unknown> => {
  const show = systemStore.currentShow;
  if (!show) return {};
  const data: Record<string, unknown> = {};
  for (const key of Object.keys(show)) {
    data[titleCase(key, '_')] = (show as Record<string, unknown>)[key];
  }
  return data;
});

const orderedKeys = computed(() => Object.keys(tableData.value).sort((a, b) => a.localeCompare(b)));

const actOptions = computed(() => [
  { value: null, text: 'N/A', disabled: false },
  ...showStore.actList.map((act) => ({ value: act.id, text: act.name })),
]);

function fieldState(key: keyof EditShowForm): boolean | null {
  const field = v$.value.editFormState[key];
  if (!field) return null;
  return field.$dirty ? !field.$error : null;
}

function resetEditForm(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  editFormState.value = { name: null, start_date: null, end_date: null, first_act_id: null };
  dismissEditShow();
  v$.value.$reset();
}

function openEditForm(): void {
  const show = systemStore.currentShow;
  if (show) {
    editFormState.value.name = show.name;
    editFormState.value.start_date = show.start_date;
    editFormState.value.end_date = show.end_date;
    editFormState.value.first_act_id = show.first_act_id;
  }
  editShowModal.value?.show();
}

async function onSubmitEdit(): Promise<void> {
  v$.value.editFormState.$touch();
  if (v$.value.editFormState.$invalid) return;
  await saveEditShow(
    () => systemStore.updateShow(editFormState.value),
    () => {
      editShowModal.value?.hide();
      resetEditForm();
    }
  );
}

onMounted(async () => {
  await systemStore.getShowDetails();
  await showStore.getActList();
});
</script>

<style scoped>
.row {
  margin-top: 0.5em;
  margin-bottom: 0.5em;
}
</style>
