<template>
  <BContainer class="mx-0" fluid>
    <BRow>
      <BCol>
        <BTable
          :items="showStore.microphones"
          :fields="fields"
          :per-page="perPage"
          :current-page="currentPage"
          show-empty
        >
          <template #head(btn)>
            <BButton
              v-if="systemStore.isShowEditor"
              variant="outline-success"
              @click="newModal?.show()"
            >
              New Microphone
            </BButton>
          </template>
          <template #cell(btn)="data">
            <BButtonGroup v-if="systemStore.isShowEditor">
              <BButton variant="warning" :disabled="isSubmitting" @click="openEdit(data.item)">
                Edit
              </BButton>
              <BButton
                variant="danger"
                :disabled="isSubmitting"
                @click="confirmDelete(data.item.id)"
              >
                Delete
              </BButton>
            </BButtonGroup>
          </template>
        </BTable>
        <PaginationControls
          v-model:per-page="perPage"
          v-model:current-page="currentPage"
          :total-rows="showStore.microphones.length"
        />
      </BCol>
    </BRow>

    <!-- New microphone modal -->
    <BModal
      ref="newModal"
      title="Add Microphone"
      :ok-disabled="savingNew"
      @hide="resetNew"
      @ok.prevent="submitNew"
    >
      <BForm>
        <fieldset :disabled="lockedNew">
          <BFormGroup label="Name" label-for="new-name">
            <BFormInput id="new-name" v-model="newForm.name" :state="validationState(vNew$.name)" />
            <BFormInvalidFeedback>{{ vNew$.name.$errors[0]?.$message }}</BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Description" label-for="new-desc">
            <BFormInput id="new-desc" v-model="newForm.description" />
          </BFormGroup>
        </fieldset>
      </BForm>
    </BModal>

    <!-- Edit microphone modal -->
    <BModal
      ref="editModal"
      title="Edit Microphone"
      :ok-disabled="savingEdit"
      @hide="resetEdit"
      @ok.prevent="submitEdit"
    >
      <BForm>
        <fieldset :disabled="lockedEdit">
          <BFormGroup label="Name" label-for="edit-name">
            <BFormInput
              id="edit-name"
              v-model="editForm.name"
              :state="validationState(vEdit$.name)"
            />
            <BFormInvalidFeedback>{{ vEdit$.name.$errors[0]?.$message }}</BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Description" label-for="edit-desc">
            <BFormInput id="edit-desc" v-model="editForm.description" />
          </BFormGroup>
        </fieldset>
      </BForm>
    </BModal>
  </BContainer>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue';
import type { BModal, BvTriggerableEvent } from 'bootstrap-vue-next';
import { isPreventedOk, useModalSave } from '@/composables/useModalSave';
import { useVuelidate } from '@vuelidate/core';
import { required, helpers } from '@vuelidate/validators';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useConfirm } from '@/composables/useConfirm';
import { usePagination } from '@/composables/usePagination';
import { useFormValidation } from '@/composables/useFormValidation';
import type { Microphone } from '@/types/api/microphones';
import log from 'loglevel';
import { toast } from '@/js/toast';

const showStore = useShowStore();
const systemStore = useSystemStore();
const { confirm } = useConfirm();
const { validationState } = useFormValidation();

const { perPage, currentPage } = usePagination(15, 'config_mics');
const {
  saving: savingNew,
  locked: lockedNew,
  save: saveNew,
  dismiss: dismissNew,
} = useModalSave('new microphone');
const {
  saving: savingEdit,
  locked: lockedEdit,
  save: saveEdit,
  dismiss: dismissEdit,
} = useModalSave('microphone changes');
const isSubmitting = computed(() => savingNew.value || savingEdit.value);

const newModal = ref<InstanceType<typeof BModal>>();
const editModal = ref<InstanceType<typeof BModal>>();

const newForm = ref({ name: '', description: '' });
const editForm = ref({ id: null as number | null, name: '', description: '' });

const uniqueNewName = helpers.withMessage(
  'A microphone with this name already exists',
  (value: string) =>
    !showStore.microphones.some((m) => m.name?.toLowerCase() === value.toLowerCase())
);
const uniqueEditName = helpers.withMessage(
  'A microphone with this name already exists',
  (value: string) =>
    !showStore.microphones.some(
      (m) => m.name?.toLowerCase() === value.toLowerCase() && m.id !== editForm.value.id
    )
);

const vNew$ = useVuelidate({ name: { required, uniqueNewName } }, newForm);
const vEdit$ = useVuelidate({ name: { required, uniqueEditName } }, editForm);

const fields = [
  { key: 'name', label: 'Name' },
  { key: 'description', label: 'Description' },
  { key: 'btn', label: '' },
];

function openEdit(mic: Microphone): void {
  editForm.value = { id: mic.id, name: mic.name ?? '', description: mic.description ?? '' };
  editModal.value?.show();
}

function resetNew(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  newForm.value = { name: '', description: '' };
  dismissNew();
  vNew$.value.$reset();
}

function resetEdit(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  editForm.value = { id: null, name: '', description: '' };
  dismissEdit();
  vEdit$.value.$reset();
}

async function submitNew(): Promise<void> {
  const valid = await vNew$.value.$validate();
  if (!valid) return;
  await saveNew(
    () =>
      showStore.addMicrophone({
        name: newForm.value.name,
        description: newForm.value.description,
      }),
    () => newModal.value?.hide()
  );
}

async function submitEdit(): Promise<void> {
  const valid = await vEdit$.value.$validate();
  if (!valid) return;
  await saveEdit(
    () =>
      showStore.updateMicrophone({
        id: editForm.value.id ?? undefined,
        name: editForm.value.name,
        description: editForm.value.description,
      }),
    () => editModal.value?.hide()
  );
}

async function confirmDelete(id: number): Promise<void> {
  const ok = await confirm('Are you sure you want to delete this microphone?', {
    title: 'Delete Microphone',
    okVariant: 'danger',
    okTitle: 'Delete',
  });
  if (!ok) return;
  try {
    await showStore.deleteMicrophone(id);
  } catch (e) {
    log.error('Error deleting microphone:', e);
    toast.error('Unable to delete microphone');
  }
}
</script>
