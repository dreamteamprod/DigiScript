<template>
  <BContainer class="mx-0" fluid>
    <BRow>
      <BCol>
        <BTabs content-class="mt-3">
          <BTab title="Characters" active>
            <BTable
              id="character-table"
              :items="showStore.characterList"
              :fields="characterFields"
              :per-page="perPage"
              :current-page="currentPage"
              show-empty
            >
              <template #head(btn)>
                <BButton
                  v-if="systemStore.isShowEditor"
                  v-b-modal.new-character
                  variant="outline-success"
                >
                  New Character
                </BButton>
              </template>
              <template #cell(cast_member)="data">
                <template v-if="data.item.cast_member">
                  {{ data.item.cast_member.first_name }} {{ data.item.cast_member.last_name }}
                </template>
                <template v-else-if="systemStore.isShowEditor">
                  <BButton variant="link" class="p-0" @click="openEditForm(data.item)">
                    Set Cast Member
                  </BButton>
                </template>
              </template>
              <template #cell(btn)="data">
                <BButtonGroup v-if="systemStore.isShowEditor">
                  <BButton
                    variant="warning"
                    :disabled="submittingEditCharacter || deletingCharacter || mergingCharacter"
                    @click="openEditForm(data.item)"
                  >
                    Edit
                  </BButton>
                  <BButton
                    variant="info"
                    :disabled="submittingEditCharacter || deletingCharacter || mergingCharacter"
                    @click="openMergeForm(data.item)"
                  >
                    Merge
                  </BButton>
                  <BButton
                    variant="danger"
                    :disabled="submittingEditCharacter || deletingCharacter || mergingCharacter"
                    @click="deleteCharacter(data.item)"
                  >
                    Delete
                  </BButton>
                </BButtonGroup>
              </template>
            </BTable>
            <PaginationControls
              v-model:per-page="perPage"
              v-model:current-page="currentPage"
              :total-rows="showStore.characterList.length"
              aria-controls="character-table"
            />
          </BTab>
          <BTab title="Character Groups">
            <CharacterGroups />
          </BTab>
          <BTab title="Line Counts">
            <CharacterLineStats />
          </BTab>
          <BTab title="Timeline">
            <CharacterTimeline />
          </BTab>
        </BTabs>
      </BCol>
    </BRow>

    <BModal
      id="new-character"
      ref="newCharacterModal"
      title="Add New Character"
      :ok-disabled="newV$.newFormState.$invalid || submittingNewCharacter"
      @show="resetNewForm"
      @hide="resetNewForm"
      @ok.prevent="onSubmitNew"
    >
      <BForm @submit.stop.prevent="onSubmitNew">
        <fieldset :disabled="lockedNewCharacter">
          <BFormGroup label="Name" label-for="new-name-input" label-cols="4">
            <BFormInput
              id="new-name-input"
              v-model="newFormState.name"
              :state="newFieldState('name')"
            />
            <BFormInvalidFeedback>This is a required field.</BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Description" label-for="new-description-input" label-cols="4">
            <BFormInput id="new-description-input" v-model="newFormState.description" />
          </BFormGroup>
          <BFormGroup label="Played By" label-for="new-played-by-input" label-cols="4">
            <BFormSelect
              id="new-played-by-input"
              v-model="newFormState.played_by"
              :options="castOptions"
            />
          </BFormGroup>
        </fieldset>
      </BForm>
    </BModal>

    <BModal
      id="merge-character"
      ref="mergeCharacterModal"
      :title="`Merge ${mergeSourceCharacter?.name ?? 'Character'}`"
      :ok-disabled="!mergeDestinationObject || mergingCharacter"
      @hide="resetMergeForm"
      @ok.prevent="onSubmitMerge"
    >
      <p>
        Select a destination character. All script lines and group memberships from
        <strong>{{ mergeSourceCharacter?.name }}</strong> will be transferred to the selected
        character, and <strong>{{ mergeSourceCharacter?.name }}</strong> will be deleted.
      </p>
      <BFormGroup label="Merge into" label-for="merge-destination-input" label-cols="4">
        <VueMultiselect
          id="merge-destination-input"
          v-model="mergeDestinationObject"
          :disabled="lockedMerge"
          :multiple="false"
          :options="mergeDestinationOptions"
          track-by="id"
          label="name"
          placeholder="Select destination character"
        />
      </BFormGroup>
    </BModal>

    <BModal
      id="edit-character"
      ref="editCharacterModal"
      title="Edit Character"
      :ok-disabled="editV$.editFormState.$invalid || submittingEditCharacter"
      @hide="resetEditForm"
      @ok.prevent="onSubmitEdit"
    >
      <BForm @submit.stop.prevent="onSubmitEdit">
        <fieldset :disabled="lockedEditCharacter">
          <BFormGroup label="Name" label-for="edit-name-input" label-cols="4">
            <BFormInput
              id="edit-name-input"
              v-model="editFormState.name"
              :state="editFieldState('name')"
            />
            <BFormInvalidFeedback>This is a required field.</BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Description" label-for="edit-description-input" label-cols="4">
            <BFormInput id="edit-description-input" v-model="editFormState.description" />
          </BFormGroup>
          <BFormGroup label="Played By" label-for="edit-played-by-input" label-cols="4">
            <BFormSelect
              id="edit-played-by-input"
              v-model="editFormState.played_by"
              :options="castOptions"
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
import { required } from '@vuelidate/validators';
import { BModal, type BvTriggerableEvent } from 'bootstrap-vue-next';
import log from 'loglevel';
import { toast } from '@/js/toast';
import VueMultiselect from 'vue-multiselect';
import 'vue-multiselect/dist/vue-multiselect.css';
import { isPreventedOk, useModalSave } from '@/composables/useModalSave';
import { useSystemStore } from '@/stores/system';
import { useShowStore } from '@/stores/show';
import { useConfirm } from '@/composables/useConfirm';
import { usePagination } from '@/composables/usePagination';
import CharacterGroups from '@/components/show/config/characters/CharacterGroups.vue';
import CharacterLineStats from '@/components/show/config/characters/CharacterLineStats.vue';
import type { Character } from '@/types/api/show';

const systemStore = useSystemStore();
const showStore = useShowStore();
const { confirm } = useConfirm();

const { perPage, currentPage } = usePagination(15, 'config_characters');
const {
  saving: submittingNewCharacter,
  locked: lockedNewCharacter,
  save: saveNewCharacter,
  dismiss: dismissNewCharacter,
} = useModalSave('new character');
const {
  saving: submittingEditCharacter,
  locked: lockedEditCharacter,
  save: saveEditCharacter,
  dismiss: dismissEditCharacter,
} = useModalSave('character changes');
const deletingCharacter = ref(false);

const newCharacterModal = ref<InstanceType<typeof BModal>>();
const editCharacterModal = ref<InstanceType<typeof BModal>>();
const mergeCharacterModal = ref<InstanceType<typeof BModal>>();

const {
  saving: mergingCharacter,
  locked: lockedMerge,
  save: saveMerge,
  dismiss: dismissMerge,
} = useModalSave('character merge');
const mergeSourceCharacter = ref<Character | null>(null);
const mergeDestinationObject = ref<Character | null>(null);

const characterFields = [
  'name',
  'description',
  { key: 'cast_member', label: 'Played By' },
  { key: 'btn', label: '' },
];

interface NewCharacterForm {
  name: string;
  description: string;
  played_by: number | null;
}

interface EditCharacterForm {
  id: number | null;
  showID: number | null;
  name: string;
  description: string;
  played_by: number | null;
}

const newFormState = ref<NewCharacterForm>({ name: '', description: '', played_by: null });
const editFormState = ref<EditCharacterForm>({
  id: null,
  showID: null,
  name: '',
  description: '',
  played_by: null,
});

const newRules = { newFormState: { name: { required } } };
const editRules = { editFormState: { name: { required } } };

const newV$ = useVuelidate(newRules, { newFormState });
const editV$ = useVuelidate(editRules, { editFormState });

const mergeDestinationOptions = computed(() =>
  showStore.characterList.filter(
    (c) => mergeSourceCharacter.value === null || c.id !== mergeSourceCharacter.value.id
  )
);

const castOptions = computed(() => [
  { value: null, text: 'Please select an option', disabled: true },
  ...showStore.castList.map((c) => ({
    value: c.id,
    text: `${c.first_name} ${c.last_name}`,
  })),
]);

function newFieldState(key: keyof NewCharacterForm): boolean | null {
  const field = newV$.value.newFormState[key];
  if (!field) return null;
  return field.$dirty ? !field.$error : null;
}

function editFieldState(key: keyof EditCharacterForm): boolean | null {
  const field = editV$.value.editFormState[key];
  if (!field) return null;
  return field.$dirty ? !field.$error : null;
}

function resetNewForm(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  newFormState.value = { name: '', description: '', played_by: null };
  dismissNewCharacter();
  newV$.value.$reset();
}

function resetEditForm(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  editFormState.value = { id: null, showID: null, name: '', description: '', played_by: null };
  dismissEditCharacter();
  deletingCharacter.value = false;
  editV$.value.$reset();
}

function openEditForm(character: Character): void {
  editFormState.value.id = character.id;
  editFormState.value.showID = character.show_id;
  editFormState.value.name = character.name ?? '';
  editFormState.value.description = character.description ?? '';
  editFormState.value.played_by = character.played_by;
  editCharacterModal.value?.show();
}

async function onSubmitNew(): Promise<void> {
  newV$.value.newFormState.$touch();
  if (newV$.value.newFormState.$invalid) return;
  await saveNewCharacter(
    () => showStore.addCharacter(newFormState.value),
    () => {
      newCharacterModal.value?.hide();
      resetNewForm();
    }
  );
}

async function onSubmitEdit(): Promise<void> {
  editV$.value.editFormState.$touch();
  if (editV$.value.editFormState.$invalid) return;
  await saveEditCharacter(
    () => showStore.updateCharacter(editFormState.value),
    () => {
      editCharacterModal.value?.hide();
      resetEditForm();
    }
  );
}

function openMergeForm(character: Character): void {
  mergeSourceCharacter.value = character;
  mergeDestinationObject.value = null;
  mergeCharacterModal.value?.show();
}

function resetMergeForm(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  mergeSourceCharacter.value = null;
  mergeDestinationObject.value = null;
  dismissMerge();
}

async function onSubmitMerge(): Promise<void> {
  const destination = mergeDestinationObject.value;
  if (!destination) return;
  await saveMerge(
    () => showStore.mergeCharacter(mergeSourceCharacter.value!.id, destination.id),
    () => {
      mergeCharacterModal.value?.hide();
      resetMergeForm();
    }
  );
}

async function deleteCharacter(character: Character): Promise<void> {
  if (deletingCharacter.value) return;
  const ok = await confirm(`Are you sure you want to delete ${character.name}?`);
  if (ok) {
    deletingCharacter.value = true;
    try {
      await showStore.deleteCharacter(character.id);
    } catch (error) {
      log.error('Error deleting character:', error);
      toast.error('Unable to delete character');
    } finally {
      deletingCharacter.value = false;
    }
  }
}

onMounted(async () => {
  await Promise.all([showStore.getCharacterList(), showStore.getCastList()]);
});
</script>
