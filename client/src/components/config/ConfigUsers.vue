<template>
  <BContainer fluid class="mx-0">
    <BRow>
      <BCol>
        <BTable id="users-table" :items="users" :fields="userFields" show-empty>
          <template #head(btn)>
            <BButtonGroup>
              <BButton variant="outline-success" @click="newUserModal?.show()">New User</BButton>
              <BButton variant="outline-success" @click="newAdminModal?.show()">New Admin</BButton>
            </BButtonGroup>
          </template>
          <template #head(is_admin)>User Type</template>
          <template #cell(created_on)="data">
            {{ data.item.created_on ?? 'N/A' }}
          </template>
          <template #cell(last_login)="data">
            {{ data.item.last_login ?? 'Never' }}
          </template>
          <template #cell(last_seen)="data">
            {{ data.item.last_seen ?? 'Never' }}
          </template>
          <template #cell(is_admin)="data">
            <BBadge v-if="data.item.is_admin" variant="primary">Admin</BBadge>
            <BBadge v-else variant="secondary">User</BBadge>
          </template>
          <template #cell(btn)="data">
            <BButtonGroup>
              <BButton
                variant="warning"
                :disabled="!!data.item.is_admin"
                @click.stop="openRbac(data.item.id)"
              >
                RBAC
              </BButton>
              <BButton
                variant="secondary"
                :disabled="data.item.id === currentUser?.id"
                @click.stop="openEditUser(data.item)"
              >
                Edit
              </BButton>
              <BButton
                variant="info"
                :disabled="data.item.id === currentUser?.id"
                @click.stop="openResetPassword(data.item)"
              >
                Reset Password
              </BButton>
              <BButton
                variant="danger"
                :disabled="
                  (adminUsers.length === 1 && data.item.is_admin) ||
                  data.item.id === currentUser?.id
                "
                @click.stop="deleteUser(data.item)"
              >
                Delete
              </BButton>
            </BButtonGroup>
          </template>
        </BTable>
      </BCol>
    </BRow>

    <BModal ref="newUserModal" title="Add New User" no-footer @hidden="newUserOpening++">
      <CreateUser
        :key="newUserOpening"
        :is-first-admin="false"
        @created_user="handleUserCreated(newUserModal)"
      />
    </BModal>

    <BModal ref="newAdminModal" title="Add New Admin" no-footer @hidden="newAdminOpening++">
      <CreateUser
        :key="newAdminOpening"
        :is-first-admin="false"
        :is-admin="true"
        @created_user="handleUserCreated(newAdminModal)"
      />
    </BModal>

    <BModal ref="rbacModal" title="User RBAC Config" size="xl" no-footer>
      <ConfigRbac v-if="selectedUserId != null" :user-id="selectedUserId" />
    </BModal>

    <BModal
      ref="editUserModal"
      title="Edit User"
      size="sm"
      :ok-disabled="submittingEditUser"
      @ok.prevent="submitEditUser"
      @hide="clearEditUser"
    >
      <BForm v-if="editFormState">
        <fieldset :disabled="lockedEditUser">
          <BFormGroup label="User Type">
            <BFormCheckbox v-model="editFormState.is_admin" :unchecked-value="false" switch>
              {{ editFormState.is_admin ? 'Admin' : 'Standard User' }}
            </BFormCheckbox>
          </BFormGroup>
        </fieldset>
      </BForm>
    </BModal>

    <BModal ref="resetPasswordModal" title="Reset User Password" no-footer>
      <ResetPassword
        v-if="selectedUser"
        :user-id="selectedUser.id"
        :username="selectedUser.username ?? ''"
        @cancel="resetPasswordModal?.hide()"
        @password-reset="loadUsers"
        @done="resetPasswordModal?.hide()"
      />
    </BModal>
  </BContainer>
</template>

<script setup lang="ts">
import type { User } from '@/types/api/user';
import { ref, computed, onMounted, onBeforeUnmount } from 'vue';
import { storeToRefs } from 'pinia';
import { BModal, type BvTriggerableEvent } from 'bootstrap-vue-next';
import { isPreventedOk, useModalSave } from '@/composables/useModalSave';
import { useUserStore } from '@/stores/user';
import { toast } from '@/js/toast';
import log from 'loglevel';
import { useConfirm } from '@/composables/useConfirm';
import CreateUser from '@/components/user/CreateUser.vue';
import ConfigRbac from '@/components/user/ConfigRbac.vue';
import ResetPassword from '@/components/user/ResetPassword.vue';

const userStore = useUserStore();
const { confirm } = useConfirm();
const { users, currentUser } = storeToRefs(userStore);
const {
  saving: submittingEditUser,
  locked: lockedEditUser,
  save: saveEditUser,
  dismiss: dismissEditUser,
} = useModalSave('user changes');

const newUserModal = ref<InstanceType<typeof BModal>>();
const newAdminModal = ref<InstanceType<typeof BModal>>();
const rbacModal = ref<InstanceType<typeof BModal>>();
const editUserModal = ref<InstanceType<typeof BModal>>();
const resetPasswordModal = ref<InstanceType<typeof BModal>>();

// A new CreateUser per opening, so that a late reply to an earlier one can't close this one
const newUserOpening = ref(0);
const newAdminOpening = ref(0);

const selectedUserId = ref<number | null>(null);
const selectedUser = ref<User | null>(null);
const editFormState = ref<User | null>(null);

const userFields = [
  'username',
  'created_on',
  'last_login',
  'last_seen',
  { key: 'is_admin', label: 'User Type' },
  { key: 'btn', label: '' },
];

const adminUsers = computed(() => users.value.filter((u) => u.is_admin));

function handleUserCreated(modal: InstanceType<typeof BModal> | undefined): void {
  modal?.hide();
}

function openRbac(userId: number): void {
  selectedUserId.value = userId;
  rbacModal.value?.show();
}

function openResetPassword(user: User): void {
  selectedUser.value = user;
  resetPasswordModal.value?.show();
}

function openEditUser(user: User): void {
  editFormState.value = { ...user };
  editUserModal.value?.show();
}

function clearEditUser(event?: BvTriggerableEvent): void {
  if (isPreventedOk(event)) return;
  editFormState.value = null;
  dismissEditUser();
}

async function submitEditUser(): Promise<void> {
  const user = editFormState.value;
  if (!user) return;
  await saveEditUser(
    () => userStore.editUser({ ...user }),
    () => editUserModal.value?.hide()
  );
}

async function deleteUser(item: User): Promise<void> {
  const confirmed = await confirm(`Are you sure you want to delete ${item.username}?`, {
    title: 'Delete User',
    okVariant: 'danger',
    okTitle: 'Delete',
  });
  if (!confirmed) return;
  try {
    await userStore.deleteUser(item.id);
  } catch (error) {
    log.error('Error deleting user:', error);
    toast.error('Unable to delete user');
  }
}

let pollTimer: ReturnType<typeof setTimeout> | null = null;

// Requests can still be in flight when the tab is left
let unmounted = false;
let fetchFailing = false;

async function loadUsers(): Promise<void> {
  const loaded = await userStore.getUsers().catch((error) => {
    log.error('Unable to get users', error);
    return false;
  });
  // Once per outage, as the poll would otherwise repeat it every 5 seconds
  if (!loaded && !fetchFailing && !unmounted) toast.error('Unable to fetch users!');
  fetchFailing = !loaded;
}

function schedulePolling(): void {
  if (unmounted) return;
  pollTimer = setTimeout(async () => {
    await loadUsers();
    schedulePolling();
  }, 5000);
}

onMounted(async () => {
  await loadUsers();
  schedulePolling();
});

onBeforeUnmount(() => {
  unmounted = true;
  if (pollTimer) clearTimeout(pollTimer);
});
</script>
