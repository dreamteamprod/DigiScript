<template>
  <BContainer v-if="!loading" class="mx-0" fluid>
    <BRow>
      <BCol cols="8">
        <BTable
          id="scene-table"
          :items="sceneTableItems"
          :fields="sceneFields"
          :per-page="perPage"
          :current-page="currentPage"
          show-empty
        >
          <template #head(btn)>
            <BButton v-if="systemStore.isShowEditor" v-b-modal.new-scene variant="outline-success">
              New Scene
            </BButton>
          </template>
          <template #cell(act)="data">
            {{ showStore.actById(data.item.act)?.name }}
          </template>
          <template #cell(next_scene)="data">
            <span v-if="data.item.next_scene">{{
              showStore.sceneById(data.item.next_scene)?.name
            }}</span>
            <span v-else>N/A</span>
          </template>
          <template #cell(previous_scene)="data">
            <span v-if="data.item.previous_scene">{{
              showStore.sceneById(data.item.previous_scene)?.name
            }}</span>
            <span v-else>N/A</span>
          </template>
          <template #cell(btn)="data">
            <BButtonGroup v-if="systemStore.isShowEditor">
              <BButton
                variant="warning"
                :disabled="submittingEditScene || deletingScene"
                @click="openEditForm(data.item)"
              >
                Edit
              </BButton>
              <BButton
                variant="danger"
                :disabled="submittingEditScene || deletingScene"
                @click="deleteScene(data.item)"
              >
                Delete
              </BButton>
            </BButtonGroup>
          </template>
        </BTable>
        <PaginationControls
          v-model:per-page="perPage"
          v-model:current-page="currentPage"
          :total-rows="sceneTableItems.length"
          aria-controls="scene-table"
        />
      </BCol>
      <BCol cols="4">
        <BTable
          id="first-scenes-table"
          :items="showStore.actList"
          :fields="firstSceneFields"
          show-empty
        >
          <template #cell(first_scene)="data">
            <span v-if="data.item.first_scene">{{
              showStore.sceneById(data.item.first_scene)?.name
            }}</span>
            <span v-else>N/A</span>
          </template>
          <template #cell(btn)="data">
            <BButtonGroup v-if="systemStore.isShowEditor">
              <BButton
                variant="success"
                :disabled="submittingFirstScene"
                @click="openFirstSceneEdit(data.item)"
              >
                Set
              </BButton>
            </BButtonGroup>
          </template>
        </BTable>
      </BCol>
    </BRow>

    <BModal
      id="new-scene"
      ref="newSceneModal"
      title="Add New Scene"
      :ok-disabled="newV$.newFormState.$invalid || submittingNewScene"
      @show="resetNewForm"
      @hide="resetNewForm"
      @ok.prevent="onSubmitNew"
    >
      <BForm @submit.stop.prevent="onSubmitNew">
        <fieldset :disabled="lockedNewScene">
          <BFormGroup label="Name" label-for="new-name-input" label-cols="4">
            <BFormInput
              id="new-name-input"
              v-model="newFormState.name"
              :state="newFieldState('name')"
            />
            <BFormInvalidFeedback>This is a required field.</BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Act" label-for="new-act-input" label-cols="4">
            <BFormSelect
              id="new-act-input"
              v-model="newFormState.act_id"
              :options="actOptions"
              :state="newFieldState('act_id')"
            />
            <BFormInvalidFeedback>This is a required field.</BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Previous Scene" label-for="new-previous-scene-input" label-cols="4">
            <BFormSelect
              id="new-previous-scene-input"
              v-model="newFormState.previous_scene_id"
              :options="previousSceneOptions[newFormState.act_id ?? 'null']"
            />
          </BFormGroup>
        </fieldset>
      </BForm>
    </BModal>

    <BModal
      id="edit-scene"
      ref="editSceneModal"
      title="Edit Scene"
      :ok-disabled="editV$.editFormState.$invalid || submittingEditScene"
      @hide="resetEditForm"
      @ok.prevent="onSubmitEdit"
    >
      <BForm @submit.stop.prevent="onSubmitEdit">
        <fieldset :disabled="lockedEditScene">
          <BFormGroup label="Name" label-for="edit-name-input" label-cols="4">
            <BFormInput
              id="edit-name-input"
              v-model="editFormState.name"
              :state="editFieldState('name')"
            />
            <BFormInvalidFeedback>This is a required field.</BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Act" label-for="edit-act-input" label-cols="4">
            <BFormSelect
              id="edit-act-input"
              v-model="editFormState.act_id"
              :options="actOptions"
              :state="editFieldState('act_id')"
              @update:model-value="editActChanged($event as number | null)"
            />
            <BFormInvalidFeedback>This is a required field.</BFormInvalidFeedback>
          </BFormGroup>
          <BFormGroup label="Previous Scene" label-for="edit-previous-scene-input" label-cols="4">
            <BFormSelect
              id="edit-previous-scene-input"
              v-model="editFormState.previous_scene_id"
              :options="editFormPrevScenes"
              :state="editFieldState('previous_scene_id')"
            />
            <BFormInvalidFeedback
              >This cannot form a circular dependency between scenes.</BFormInvalidFeedback
            >
          </BFormGroup>
        </fieldset>
      </BForm>
    </BModal>

    <BModal
      id="set-first-scene"
      ref="firstSceneModal"
      title="Set First Scene"
      :ok-disabled="submittingFirstScene"
      @hide="resetFirstSceneForm"
      @ok.prevent="onSubmitFirstScene"
    >
      <BForm @submit.stop.prevent="onSubmitFirstScene">
        <fieldset :disabled="lockedFirstScene">
          <BFormGroup :label="firstSceneModalLabel" label-for="first-scene-input" label-cols="4">
            <BFormSelect
              id="first-scene-input"
              v-model="firstSceneFormState.scene_id"
              :options="firstSceneOptions[firstSceneFormState.act_id ?? -1]"
            />
          </BFormGroup>
        </fieldset>
      </BForm>
    </BModal>
  </BContainer>
  <div v-else class="text-center py-5">
    <BSpinner label="Loading" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import { useVuelidate } from '@vuelidate/core';
import { required, helpers } from '@vuelidate/validators';
import { BModal, type BvTriggerableEvent } from 'bootstrap-vue-next';
import log from 'loglevel';
import { toast } from '@/js/toast';
import { isPreventedOk, useModalSave } from '@/composables/useModalSave';
import { useSystemStore } from '@/stores/system';
import { useShowStore } from '@/stores/show';
import { useConfirm } from '@/composables/useConfirm';
import { usePagination } from '@/composables/usePagination';
import type { Scene } from '@/types/api/show';

const systemStore = useSystemStore();
const showStore = useShowStore();
const { confirm } = useConfirm();

const loading = ref(true);
const { perPage, currentPage } = usePagination(15, 'config_scenes');
const {
  saving: submittingNewScene,
  locked: lockedNewScene,
  save: saveNewScene,
  dismiss: dismissNewScene,
} = useModalSave('new scene');
const {
  saving: submittingEditScene,
  locked: lockedEditScene,
  save: saveEditScene,
  dismiss: dismissEditScene,
} = useModalSave('scene changes');
const {
  saving: submittingFirstScene,
  locked: lockedFirstScene,
  save: saveFirstScene,
  dismiss: dismissFirstScene,
} = useModalSave('first scene setting');
const deletingScene = ref(false);
const editSceneOriginalId = ref<number | null>(null);

const newSceneModal = ref<InstanceType<typeof BModal>>();
const editSceneModal = ref<InstanceType<typeof BModal>>();
const firstSceneModal = ref<InstanceType<typeof BModal>>();

const sceneFields = [
  'name',
  'act',
  { key: 'previous_scene', label: 'Previous Scene' },
  { key: 'next_scene', label: 'Next Scene' },
  { key: 'btn', label: '' },
];
const firstSceneFields = [
  { key: 'name', label: 'Act' },
  { key: 'first_scene', label: 'First Scene' },
  { key: 'btn', label: '' },
];

interface NewSceneForm {
  name: string;
  act_id: number | null;
  previous_scene_id: number | null;
}

interface EditSceneForm {
  scene_id: number | null;
  name: string;
  act_id: number | null;
  previous_scene_id: number | null;
}

interface FirstSceneForm {
  act_id: number | null;
  scene_id: number | null;
}

const newFormState = ref<NewSceneForm>({ name: '', act_id: null, previous_scene_id: null });
const editFormState = ref<EditSceneForm>({
  scene_id: null,
  name: '',
  act_id: null,
  previous_scene_id: null,
});
const firstSceneFormState = ref<FirstSceneForm>({ act_id: null, scene_id: null });

const notNullAndGreaterThanZero = helpers.withMessage(
  'This is a required field',
  (val: number | null) => val != null && val > 0
);

const noSceneLoops = helpers.withMessage(
  'This cannot form a circular dependency between scenes',
  (value: number | null) => {
    if (value == null) return true;
    const visited = new Set<number>();
    visited.add(editFormState.value.scene_id ?? -1);
    let current = showStore.sceneById(value);
    while (current?.previous_scene != null) {
      if (visited.has(current.previous_scene)) return false;
      visited.add(current.previous_scene);
      current = showStore.sceneById(current.previous_scene);
    }
    return true;
  }
);

const newRules = {
  newFormState: {
    name: { required },
    act_id: { notNullAndGreaterThanZero },
  },
};
const editRules = {
  editFormState: {
    name: { required },
    act_id: { notNullAndGreaterThanZero },
    previous_scene_id: { noSceneLoops },
  },
};

const newV$ = useVuelidate(newRules, { newFormState });
const editV$ = useVuelidate(editRules, { editFormState });

function getActOrder(): number[] {
  const show = systemStore.currentShow;
  const actOrder: number[] = [];
  if (show?.first_act_id != null && showStore.actList.length > 0) {
    let act = showStore.actById(show.first_act_id);
    while (act != null) {
      actOrder.push(act.id);
      act = showStore.actById(act.next_act);
    }
  }
  for (const act of showStore.actList) {
    if (!actOrder.includes(act.id)) actOrder.push(act.id);
  }
  return actOrder;
}

/** The act's chain in order, followed by any of its scenes which are not part of the chain. */
function getScenesForAct(actId: number): Scene[] {
  // Keyed by scene, so each is listed once. A Set of them keeps the order they were added in.
  const scenes = new Set<Scene>();
  let scene = showStore.sceneById(showStore.actById(actId)?.first_scene ?? null);
  // Stopping at a scene already seen means a looped chain can't hang this walk.
  while (scene != null && !scenes.has(scene)) {
    scenes.add(scene);
    scene = showStore.sceneById(scene.next_scene);
  }
  for (const unlinked of showStore.sceneList.filter((s) => s.act === actId)) {
    scenes.add(unlinked);
  }
  return [...scenes];
}

// Deduplicated across acts too, in case a chain runs into another act's scenes.
const sceneTableItems = computed((): Scene[] => [
  ...new Set(getActOrder().flatMap(getScenesForAct)),
]);

const actOptions = computed(() => [
  { value: null, text: 'Please select an option', disabled: true },
  ...showStore.actList.map((act) => ({ value: act.id, text: act.name })),
]);

const previousSceneOptions = computed(
  (): Record<string | number, { value: number | null; text: string }[]> => {
    const ret: Record<string | number, { value: number | null; text: string }[]> = {
      null: [{ value: null, text: 'None' }],
    };
    for (const act of showStore.actList) {
      ret[act.id] = [
        { value: null, text: 'None' },
        ...showStore.sceneList
          .filter((scene) => scene.act === act.id && scene.next_scene == null)
          .map((scene) => ({
            value: scene.id,
            text: `${showStore.actById(scene.act)?.name ?? ''}: ${scene.name ?? ''}`,
          })),
      ];
    }
    return ret;
  }
);

const editFormPrevScenes = computed(() => {
  const actId = editFormState.value.act_id;
  const base = (
    previousSceneOptions.value[actId ?? 'null'] ?? [{ value: null, text: 'None' }]
  ).filter((opt) => opt.value !== editFormState.value.scene_id);
  if (
    editFormState.value.previous_scene_id != null &&
    !base.some((o) => o.value === editFormState.value.previous_scene_id)
  ) {
    const scene = showStore.sceneById(editFormState.value.previous_scene_id);
    if (scene) {
      base.push({
        value: scene.id,
        text: `${showStore.actById(scene.act)?.name ?? ''}: ${scene.name ?? ''}`,
      });
    }
  }
  return base;
});

const firstSceneOptions = computed((): Record<number, { value: number | null; text: string }[]> => {
  const ret: Record<number, { value: number | null; text: string }[]> = {};
  for (const act of showStore.actList) {
    ret[act.id] = [
      { value: null, text: 'None' },
      ...showStore.sceneList
        .filter((scene) => scene.act === act.id && scene.previous_scene == null)
        .map((scene) => ({
          value: scene.id,
          text: `${act.name ?? ''}: ${scene.name ?? ''}`,
        })),
    ];
  }
  return ret;
});

const firstSceneModalLabel = computed(() => {
  if (firstSceneFormState.value.act_id == null) return '';
  const act = showStore.actById(firstSceneFormState.value.act_id);
  return `${act?.name ?? ''} First Scene`;
});

function newFieldState(key: keyof NewSceneForm): boolean | null {
  const field = newV$.value.newFormState[key];
  if (!field) return null;
  return field.$dirty ? !field.$error : null;
}

function editFieldState(key: keyof EditSceneForm): boolean | null {
  const field = editV$.value.editFormState[key];
  if (!field) return null;
  return field.$dirty ? !field.$error : null;
}

function resetNewForm(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  newFormState.value = { name: '', act_id: null, previous_scene_id: null };
  dismissNewScene();
  newV$.value.$reset();
}

function resetEditForm(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  editSceneOriginalId.value = null;
  editFormState.value = { scene_id: null, name: '', act_id: null, previous_scene_id: null };
  dismissEditScene();
  deletingScene.value = false;
  editV$.value.$reset();
}

function resetFirstSceneForm(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  firstSceneFormState.value = { act_id: null, scene_id: null };
  dismissFirstScene();
}

function openEditForm(scene: Scene): void {
  editSceneOriginalId.value = scene.id;
  editFormState.value.scene_id = scene.id;
  editFormState.value.name = scene.name ?? '';
  editFormState.value.act_id = scene.act;
  editFormState.value.previous_scene_id = scene.previous_scene ?? null;
  editSceneModal.value?.show();
}

function openFirstSceneEdit(act: { id: number; first_scene: number | null }): void {
  firstSceneFormState.value.act_id = act.id;
  firstSceneFormState.value.scene_id = act.first_scene ?? null;
  firstSceneModal.value?.show();
}

function editActChanged(newActId: number | null): void {
  const originalScene =
    editSceneOriginalId.value == null ? null : showStore.sceneById(editSceneOriginalId.value);
  if (newActId === originalScene?.act) {
    editFormState.value.previous_scene_id = originalScene?.previous_scene ?? null;
  } else {
    editFormState.value.previous_scene_id = null;
  }
}

async function onSubmitNew(): Promise<void> {
  newV$.value.newFormState.$touch();
  const { act_id } = newFormState.value;
  if (newV$.value.newFormState.$invalid || act_id === null) return;
  await saveNewScene(
    () => showStore.addScene({ ...newFormState.value, act_id }),
    () => {
      newSceneModal.value?.hide();
      resetNewForm();
    }
  );
}

async function onSubmitEdit(): Promise<void> {
  editV$.value.editFormState.$touch();
  const { act_id } = editFormState.value;
  if (editV$.value.editFormState.$invalid || act_id === null) return;
  await saveEditScene(
    () => showStore.updateScene({ ...editFormState.value, act_id }),
    () => {
      editSceneModal.value?.hide();
      resetEditForm();
    }
  );
}

async function onSubmitFirstScene(): Promise<void> {
  const { act_id } = firstSceneFormState.value;
  if (act_id === null) {
    log.error('Unable to set the first scene with no act selected');
    return;
  }
  await saveFirstScene(
    () => showStore.setActFirstScene({ ...firstSceneFormState.value, act_id }),
    () => {
      firstSceneModal.value?.hide();
      resetFirstSceneForm();
    }
  );
}

async function deleteScene(scene: Scene): Promise<void> {
  if (deletingScene.value) return;
  const ok = await confirm(
    `Are you sure you want to delete ${scene.name}? A scene with script lines can't be deleted.`
  );
  if (ok) {
    deletingScene.value = true;
    try {
      await showStore.deleteScene(scene.id);
    } catch (error) {
      log.error('Error deleting scene:', error);
      toast.error('Unable to delete scene');
    } finally {
      deletingScene.value = false;
    }
  }
}

onMounted(async () => {
  await showStore.getSceneList();
  await showStore.getActList();
  loading.value = false;
});
</script>
