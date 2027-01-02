import log from 'loglevel';
import { createRouter, createWebHistory } from 'vue-router';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import { useShowStore } from '@/stores/show';
import { useWebSocketStore } from '@/stores/websocket';
import { toast } from '@/js/toast';
import HomeView from '@/views/HomeView.vue';
import NotFoundView from '@/views/NotFoundView.vue';

const router = createRouter({
  history: createWebHistory('/'),
  routes: [
    {
      path: '/',
      name: 'home',
      component: HomeView,
      meta: { requiresAuth: false },
    },
    {
      path: '/about',
      name: 'about',
      component: () => import('@/views/AboutView.vue'),
      meta: { requiresAuth: false },
    },
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/user/LoginView.vue'),
      meta: { requiresAuth: false },
    },
    {
      path: '/config',
      name: 'config',
      component: () => import('@/views/config/ConfigView.vue'),
      meta: { requiresAuth: true, requiresAdmin: true },
    },
    {
      path: '/show-config',
      component: () => import('@/views/show/ShowConfigView.vue'),
      meta: { requiresAuth: true, requiresShowAccess: true },
      children: [
        {
          name: 'show-config',
          path: '',
          component: () => import('@/views/show/config/ConfigShow.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-cast',
          path: 'cast',
          component: () => import('@/views/show/config/ConfigCast.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-stage',
          path: 'stage',
          component: () => import('@/views/show/config/ConfigStage.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-characters',
          path: 'characters',
          component: () => import('@/views/show/config/ConfigCharacters.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-acts-scenes',
          path: 'acts',
          component: () => import('@/views/show/config/ConfigActsAndScenes.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-cues',
          path: 'cues',
          component: () => import('@/views/show/config/ConfigCues.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-mics',
          path: 'mics',
          component: () => import('@/views/show/config/ConfigMics.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-script',
          path: 'script',
          component: () => import('@/views/show/config/ConfigScript.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-script-revisions',
          path: 'script-revisions',
          component: () => import('@/views/show/config/ConfigScriptRevisions.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-config-script-repair',
          path: 'script-repair/:revisionId',
          component: () => import('@/views/show/config/ConfigScriptRepair.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
        {
          name: 'show-sessions',
          path: 'sessions',
          component: () => import('@/views/show/config/ConfigSessions.vue'),
          meta: { requiresAuth: true, requiresShowAccess: true },
        },
      ],
    },
    {
      path: '/live',
      name: 'live',
      component: () => import('@/views/show/ShowLiveView.vue'),
      meta: { requiresAuth: false },
    },
    {
      path: '/me',
      name: 'user-settings',
      component: () => import('@/views/user/SettingsView.vue'),
      meta: { requiresAuth: true },
    },
    {
      path: '/force-password-change',
      name: 'force-password-change',
      component: () => import('@/views/user/ForcePasswordChangeView.vue'),
      meta: { requiresAuth: true, requiresPasswordChange: true },
    },
    {
      path: '/help',
      component: () => import('@/views/HelpView.vue'),
      meta: { requiresAuth: false },
      children: [
        { path: '', redirect: '/help/getting-started' },
        {
          name: 'help-doc',
          path: ':slug(.*)',
          component: () => import('@/views/help/HelpDocView.vue'),
          meta: { requiresAuth: false },
        },
      ],
    },
    {
      path: '/404',
      name: '404',
      component: NotFoundView,
      meta: { requiresAuth: false },
    },
    {
      path: '/:pathMatch(.*)*',
      component: NotFoundView,
    },
  ],
});

import type { RouteLocationNormalized } from 'vue-router';

type ToastFn = {
  warning: (m: string) => void;
  error: (m: string) => void;
  info: (m: string) => void;
};

type SystemStore = Awaited<ReturnType<typeof import('@/stores/system').useSystemStore>>;
type UserStore = Awaited<ReturnType<typeof import('@/stores/user').useUserStore>>;

/** Before the first admin exists, only the create-admin screen (and /help) is reachable. */
function checkPreSetupGuard(to: RouteLocationNormalized, toast: ToastFn): string | undefined {
  // /help is reachable pre-setup too, so the first-run screen's "See what's collected"
  // link (opened in a new tab, where has_admin_user is just as false) actually works —
  // without this, that tab would just show the create-admin screen again.
  const allowedPreSetup = to.path === '/' || to.path.startsWith('/help');
  if (!allowedPreSetup) toast.error('Please create an admin user before continuing');
  return allowedPreSetup ? undefined : '/';
}

function checkAuthGuard(
  to: RouteLocationNormalized,
  from: RouteLocationNormalized,
  userStore: UserStore,
  toast: ToastFn
): string | undefined {
  const isAuthenticated = userStore.currentUser !== null;
  if (to.path === '/login' && isAuthenticated) {
    toast.info('You are already logged in');
    return from.fullPath === '/login' ? '/' : from.fullPath;
  }
  if (!isAuthenticated && to.matched.some((r) => r.meta.requiresAuth)) {
    toast.error('Please log in to access this page');
    return '/login';
  }
  return undefined;
}

function checkPasswordChangeGuard(
  to: RouteLocationNormalized,
  userStore: UserStore,
  toast: ToastFn
): string | undefined {
  const requiresPasswordChange = userStore.currentUser?.requires_password_change === true;
  const isPasswordChangePage = to.path === '/force-password-change';
  if (userStore.currentUser !== null && requiresPasswordChange && !isPasswordChangePage) {
    toast.warning('You must change your password before continuing');
    return '/force-password-change';
  }
  if (isPasswordChangePage && !requiresPasswordChange) return '/';
  return undefined;
}

function checkAdminGuard(
  to: RouteLocationNormalized,
  systemStore: SystemStore,
  toast: ToastFn
): string | undefined {
  if (to.matched.some((r) => r.meta.requiresAdmin) && !systemStore.isAdminUser) {
    toast.error('Admin access required');
    return '/';
  }
  return undefined;
}

function checkShowAccessGuard(
  to: RouteLocationNormalized,
  systemStore: SystemStore,
  toast: ToastFn
): string | undefined {
  if (!to.matched.some((r) => r.meta.requiresShowAccess)) return undefined;
  if (!systemStore.currentShow) {
    toast.error('No show is currently selected');
    return '/';
  }
  if (!systemStore.hasShowAccess) {
    toast.error('You do not have permission to access show configuration');
    return '/';
  }
  return undefined;
}

/** Runs the guards in order; the first one to return a redirect wins. */
function checkPermissionGuards(
  to: RouteLocationNormalized,
  from: RouteLocationNormalized,
  systemStore: SystemStore,
  userStore: UserStore,
  toast: ToastFn
): string | undefined {
  const settings = systemStore.settings as Record<string, unknown> | null;
  if (settings?.has_admin_user === false) return checkPreSetupGuard(to, toast);

  return (
    checkAuthGuard(to, from, userStore, toast) ??
    checkPasswordChangeGuard(to, userStore, toast) ??
    checkAdminGuard(to, systemStore, toast) ??
    checkShowAccessGuard(to, systemStore, toast)
  );
}

async function checkLiveGuard(toast: ToastFn): Promise<string | undefined> {
  const showStore = useShowStore();
  const wsStore = useWebSocketStore();
  await showStore.getShowSessionData();
  if (!showStore.currentSession || !wsStore.websocketHealthy) {
    toast.error('No active show session or connection issue');
    return '/';
  }
  return undefined;
}

/**
 * Used when the user could not be loaded. The other guards would turn a signed in user away, so
 * the page is mostly left to load, and the server to enforce permissions.
 */
function checkUnloadedGuard(
  to: RouteLocationNormalized,
  userStore: UserStore,
  toast: ToastFn
): string | undefined {
  // A forced password change still applies if the user themselves did load
  if (userStore.currentUser) {
    const redirect = checkPasswordChangeGuard(to, userStore, toast);
    if (redirect !== undefined) return redirect;
  }
  // With nobody signed in there is no session to protect
  if (!userStore.authToken && to.matched.some((r) => r.meta.requiresAuth)) {
    toast.error("Couldn't reach the server");
    return '/login';
  }
  // The live view needs its own checks
  if (to.path === '/live') {
    toast.error("Couldn't reach the server");
    return '/';
  }
  return undefined;
}

/** Set when the user could not be loaded, so that the next navigation tries again. */
let userLoadFailed = false;

/** Resolves to false if the server could not be reached or failed to answer. */
async function loadUser(systemStore: SystemStore, userStore: UserStore): Promise<boolean> {
  try {
    const answered = [
      await systemStore.getRbacRoles(),
      await systemStore.getSettings(),
      await userStore.getCurrentUser(),
    ];
    if (userStore.currentUser) answered.push(await userStore.getCurrentRbac());
    return !answered.includes(false);
  } catch (error) {
    log.error('Unable to load the current user:', error);
    return false;
  }
}

router.beforeEach(async (to, from) => {
  const systemStore = useSystemStore();
  const userStore = useUserStore();

  if (systemStore.rbacRoles.length === 0 || userLoadFailed) {
    userLoadFailed = !(await loadUser(systemStore, userStore));
    if (userLoadFailed) {
      return checkUnloadedGuard(to, userStore, toast);
    }
  }

  const permResult = checkPermissionGuards(to, from, systemStore, userStore, toast);
  if (permResult !== undefined) return permResult;

  if (to.path === '/live') return checkLiveGuard(toast);

  return undefined;
});

export default router;
