<template>
  <BApp id="app">
    <BNavbar toggleable="lg" variant="info" data-bs-theme="dark" class="sticky-top">
      <BNavbarBrand to="/" class="d-flex align-items-center gap-2">
        <img src="/favicon.svg" width="30" height="30" alt="" aria-hidden="true" />
        DigiScript
      </BNavbarBrand>
      <BNavbarToggle target="nav-collapse" />
      <BCollapse id="nav-collapse" is-nav>
        <BNavbarNav>
          <template v-if="currentShow != null">
            <BNavItem to="/live" :disabled="currentShowSession == null || !websocketHealthy">
              Live
            </BNavItem>
            <BNavItemDropdown
              v-if="systemStore.isShowExecutor || systemStore.isAdminUser"
              text="Live Config"
            >
              <BDropdownItemButton
                :disabled="
                  currentShowSession != null ||
                  !websocketHealthy ||
                  stoppingSession ||
                  startingSession
                "
                @click.stop.prevent="startShowSession"
              >
                Start Session
              </BDropdownItemButton>
              <BDropdownItemButton
                :disabled="
                  currentShowSession == null ||
                  !websocketHealthy ||
                  stoppingSession ||
                  startingSession
                "
                @click.stop.prevent="stopShowSession"
              >
                Stop Session
              </BDropdownItemButton>
              <BDropdownItemButton
                :disabled="
                  currentShowSession == null ||
                  !websocketHealthy ||
                  stoppingSession ||
                  startingSession
                "
                @click.stop.prevent="reloadClients"
              >
                Reload Clients
              </BDropdownItemButton>
              <BDropdownItem
                :disabled="
                  currentShowSession == null ||
                  !websocketHealthy ||
                  stoppingSession ||
                  startingSession
                "
                @click="goToPageModal?.show()"
              >
                Jump To Page
              </BDropdownItem>
              <BDropdownItemButton
                :disabled="
                  currentShowSession == null ||
                  !websocketHealthy ||
                  stoppingSession ||
                  startingSession
                "
                @click.stop.prevent="showStore.stageManagerMode = !showStore.stageManagerMode"
              >
                {{ showStore.stageManagerMode ? 'Disable' : 'Enable' }} Stage Manager
              </BDropdownItemButton>
            </BNavItemDropdown>
          </template>
          <BNavItem
            v-if="systemStore.isAdminUser"
            v-show="currentShowSession == null"
            to="/config"
            :disabled="!websocketHealthy"
          >
            System Config
          </BNavItem>
          <BNavItem
            v-if="currentShow != null && systemStore.isAllowedShowConfig"
            v-show="currentShowSession == null"
            to="/show-config"
            :disabled="!websocketHealthy"
          >
            Show Config
          </BNavItem>
        </BNavbarNav>
        <BNavbarNav class="ms-auto">
          <BNavItem to="/help"> Help </BNavItem>
          <BNavItem to="/about"> About </BNavItem>
          <BNavItem v-if="userStore.currentUser == null" to="/login"> Login </BNavItem>
          <BNavItemDropdown v-else>
            <template #button-content>
              <em>{{ userStore.currentUser.username }}</em>
            </template>
            <BDropdownItem to="/me"> Settings </BDropdownItem>
            <BDropdownItemButton @click.stop.prevent="handleLogout"> Sign Out </BDropdownItemButton>
          </BNavItemDropdown>
          <BNavText id="connection-status" :class="{ healthy: websocketHealthy }">
            <template v-if="websocketHealthy"> Connected </template>
            <template v-else> Disconnected </template>
          </BNavText>
        </BNavbarNav>
      </BCollapse>
    </BNavbar>

    <template v-if="!loaded">
      <div v-if="startupError" class="text-center center-spinner">
        <p class="text-danger">Failed to connect to the server. Please check your connection.</p>
        <BButton variant="primary" @click="retryStartup">Retry</BButton>
      </div>
      <div v-else class="text-center center-spinner">
        <BSpinner style="width: 10rem; height: 10rem" variant="info" />
      </div>
    </template>
    <template
      v-else-if="
        settings &&
        (settings as Record<string, unknown>).has_admin_user === false &&
        !route.path.startsWith('/help')
      "
    >
      <BContainer class="mx-0" fluid>
        <BRow>
          <BCol md="8" offset-md="2" lg="6" offset-lg="3">
            <h2>Welcome to DigiScript</h2>
            <b>To get started, please create an admin user!</b>
          </BCol>
        </BRow>
        <BRow class="mt-3">
          <BCol md="8" offset-md="2" lg="6" offset-lg="3">
            <CreateUser :is-first-admin="true" />
          </BCol>
        </BRow>
      </BContainer>
    </template>
    <RouterView v-else />

    <ConfirmDialog />

    <BModal
      ref="goToPageModal"
      title="Go to Page"
      size="sm"
      :no-header-close="changingPage"
      :no-footer="changingPage"
      :no-close-on-backdrop="changingPage"
      :no-close-on-esc="changingPage"
      @ok.prevent="goToLivePage"
    >
      <BForm @submit.stop.prevent="">
        <BFormGroup id="page-input-group" label="Page" label-for="page-input" label-cols="auto">
          <BFormInput
            id="page-input"
            v-model.number="pageInputNo"
            name="page-input"
            type="number"
            :min="1"
          />
        </BFormGroup>
      </BForm>
    </BModal>
  </BApp>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { storeToRefs } from 'pinia';
import type { BModal } from 'bootstrap-vue-next';
import log from 'loglevel';
import { toast } from '@/js/toast';
import { errorMessage } from '@/js/sendWrite';
import { useConfirm } from '@/composables/useConfirm';
import ConfirmDialog from '@/components/common/ConfirmDialog.vue';
import CreateUser from '@/components/user/CreateUser.vue';
import { useUserStore } from '@/stores/user';
import { useSystemStore } from '@/stores/system';
import { useShowStore } from '@/stores/show';
import { useWebSocketStore } from '@/stores/websocket';
import { useWebSocket } from '@/composables/useWebSocket';
import { makeURL } from '@/js/utils';

const router = useRouter();
const route = useRoute();
const userStore = useUserStore();
const systemStore = useSystemStore();
const showStore = useShowStore();
const wsStore = useWebSocketStore();

const { websocketHealthy } = storeToRefs(wsStore);
const { currentShow, settings } = storeToRefs(systemStore);

const { sendObj, connect } = useWebSocket();
const { confirm } = useConfirm();

// Local state
const loaded = ref(false);
const startupError = ref(false);
const stoppingSession = ref(false);
const startingSession = ref(false);
const changingPage = ref(false);
const goToPageModal = ref<InstanceType<typeof BModal>>();

const currentShowSession = computed(() => showStore.currentSession);

// Jump-to-page form
const pageInputNo = ref(1);

let loadTimer: ReturnType<typeof setTimeout> | null = null;

onMounted(async () => {
  try {
    if (userStore.authToken) {
      userStore.setupTokenRefresh(await userStore.refreshToken());
    }

    await loadSettings();
    connect();
    await awaitWSConnect();
  } catch (e) {
    log.error('Startup error:', e);
    startupError.value = true;
  }
});

onBeforeUnmount(() => {
  if (loadTimer) clearTimeout(loadTimer);
});

/**
 * The getters log a server error and resolve to false. Startup needs to stop and offer Retry,
 * except for user settings, which the app can run without.
 */
function requireAnswer(...answered: boolean[]): void {
  if (answered.includes(false)) throw new Error('The server failed to answer');
}

async function loadSettings(): Promise<void> {
  requireAnswer(await systemStore.getSettings());
}

async function loadInitialUserData(): Promise<void> {
  if (!userStore.authToken) return;
  requireAnswer(await userStore.getCurrentUser());
  const [rbacAnswered] = await Promise.all([
    userStore.getCurrentRbac(),
    userStore.getUserSettings(),
  ]);
  requireAnswer(rbacAnswered);
}

async function loadShowDataAndNavigate(): Promise<void> {
  if (systemStore.currentShow == null) return;
  await showStore.getShowSessionData();
  if (showStore.currentSession != null && router.currentRoute.value.path !== '/live') {
    await router.push('/live');
  }
}

async function awaitWSConnect(): Promise<void> {
  // Awaited rather than rescheduled, so that a failed load below reaches the caller's catch.
  // Unmounting clears the timer, which leaves this waiting for good.
  while (!websocketHealthy.value) {
    await new Promise<void>((resolve) => {
      loadTimer = setTimeout(resolve, 150);
    });
  }
  requireAnswer(await systemStore.getRbacRoles());
  await loadInitialUserData();
  await loadShowDataAndNavigate();
  loaded.value = true;
}

async function retryStartup(): Promise<void> {
  startupError.value = false;
  try {
    if (userStore.authToken) {
      userStore.setupTokenRefresh(await userStore.refreshToken());
    }
    await loadSettings();
    connect();
    await awaitWSConnect();
  } catch (e) {
    log.error('Retry startup error:', e);
    startupError.value = true;
  }
}

async function stopShowSession(): Promise<void> {
  stoppingSession.value = true;
  try {
    const confirmed = await confirm('Are you sure you want to stop the show?', {
      title: 'Stop Show',
      okVariant: 'danger',
      okTitle: 'Stop Show',
    });
    if (confirmed) {
      const response = await fetch(makeURL('/api/v1/show/sessions/stop'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      });
      if (response.ok) {
        toast.success('Stopped show session');
      } else {
        log.error('Unable to stop show session');
        toast.error('Unable to stop show session');
      }
    }
  } catch (error) {
    log.error('Unable to stop show session', error);
    toast.error('Unable to stop show session');
  } finally {
    stoppingSession.value = false;
  }
}

async function startShowSession(): Promise<void> {
  if (!wsStore.internalUUID) {
    toast.error('Unable to start new show session');
    return;
  }
  startingSession.value = true;
  try {
    const confirmed = await confirm('Are you sure you want to start a show?', {
      title: 'Start Show',
      okVariant: 'success',
      okTitle: 'Start Show',
    });
    if (confirmed) {
      const response = await fetch(makeURL('/api/v1/show/sessions/start'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: wsStore.internalUUID }),
      });
      if (response.ok) {
        toast.success('Started new show session');
      } else {
        toast.error(await errorMessage(response, 'Unable to start new show session'));
      }
    }
  } catch (error) {
    log.error('Unable to start new show session', error);
    toast.error('Unable to start new show session');
  } finally {
    startingSession.value = false;
  }
}

async function reloadClients(): Promise<void> {
  const confirmed = await confirm('Are you sure you want to reload all connected clients?', {
    title: 'Reload Clients',
    okVariant: 'warning',
    okTitle: 'Reload All',
  });
  if (confirmed) {
    sendObj({ OP: 'RELOAD_CLIENTS', DATA: {} });
  }
}

async function handleLogout(): Promise<void> {
  await userStore.logout();
}

function goToLivePage(): void {
  if (!pageInputNo.value || pageInputNo.value < 1) return;
  sendObj({ OP: 'LIVE_SHOW_JUMP_TO_PAGE', DATA: { page: pageInputNo.value } });
  goToPageModal.value?.hide();
}
</script>

<style scoped>
#connection-status {
  color: white;
  font-weight: bold;
  border-radius: 0.25rem;
  padding-left: 0.5rem;
  padding-right: 0.5rem;
  background-color: #a93226;
}

#connection-status.healthy {
  background-color: #007a5e;
}
</style>

<style>
#app {
  text-align: center;
}

@media (max-width: 991.98px) {
  .navbar-nav .nav-item {
    display: flex;
    justify-content: center;
  }

  .navbar-nav .nav-link {
    text-align: center;
  }
}

div.center-spinner {
  position: fixed;
  top: 50%;
  left: 50%;
  -webkit-transform: translate(-50%, -50%);
  transform: translate(-50%, -50%);
}
</style>
