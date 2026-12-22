import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import type { User } from '@/types/api/user';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

describe('router: the user cannot be loaded', () => {
  beforeEach(() => {
    // The router remembers a failed load, so each test needs its own
    vi.resetModules();
    vi.clearAllMocks();
    window.history.replaceState({}, '', '/');
  });

  async function setUp() {
    const { setActivePinia: activate, createPinia: create } = await import('pinia');
    activate(create());
    const { useSystemStore } = await import('@/stores/system');
    const { useUserStore } = await import('@/stores/user');
    const { default: router } = await import('./index');
    const systemStore = useSystemStore();
    const userStore = useUserStore();
    userStore.authToken = 'a-token';
    vi.spyOn(systemStore, 'getRbacRoles').mockImplementation(async () => {
      systemStore.rbacRoles = [{ key: 'READ', value: 1 }];
      return true;
    });
    vi.spyOn(systemStore, 'getSettings').mockResolvedValue(true);
    const loadUser = async () => {
      userStore.currentUser = { id: 1 } as User;
      return true;
    };
    const getCurrentUser = vi.spyOn(userStore, 'getCurrentUser').mockImplementation(loadUser);
    vi.spyOn(userStore, 'getCurrentRbac').mockResolvedValue(true);
    return { router, userStore, getCurrentUser };
  }

  it.each([
    ['the request is rejected', () => Promise.reject(new TypeError('Failed to fetch'))],
    ['the server answers with an error', () => Promise.resolve(false)],
  ])('lets the navigation happen when %s, and retries on the next', async (_, failure) => {
    const { router, userStore, getCurrentUser } = await setUp();
    getCurrentUser.mockImplementationOnce(failure);

    await router.push('/me');

    expect(router.currentRoute.value.path).toBe('/me');
    expect(toast.error).not.toHaveBeenCalled();

    await router.push('/about');
    expect(userStore.currentUser).toEqual({ id: 1 });

    // Once loaded, it is left alone
    await router.push('/me');
    expect(getCurrentUser).toHaveBeenCalledTimes(2);
  });

  it('sends a visitor with no token to the login page', async () => {
    const { router, userStore, getCurrentUser } = await setUp();
    userStore.authToken = null;
    getCurrentUser.mockResolvedValue(false);

    await router.push('/me');

    expect(router.currentRoute.value.path).toBe('/login');
    expect(toast.error).toHaveBeenCalledWith("Couldn't reach the server");
  });

  it.each(['getRbacRoles', 'getSettings', 'getCurrentRbac'] as const)(
    'tries again when %s gets no answer',
    async (getter) => {
      const { router, getCurrentUser } = await setUp();
      const { useSystemStore } = await import('@/stores/system');
      const { useUserStore } = await import('@/stores/user');
      const spy =
        getter === 'getCurrentRbac'
          ? vi.mocked(useUserStore().getCurrentRbac)
          : vi.mocked(useSystemStore()[getter]);
      spy.mockImplementationOnce(async () => {
        // Roles which did load must not be what hides the failure
        useSystemStore().rbacRoles = [{ key: 'READ', value: 1 }];
        return false;
      });

      await router.push('/me');
      await router.push('/about');

      expect(getCurrentUser).toHaveBeenCalledTimes(2);
    }
  );

  it('still enforces a forced password change on a user who did load', async () => {
    const { router, userStore, getCurrentUser } = await setUp();
    getCurrentUser.mockImplementation(async () => {
      userStore.currentUser = { id: 1, requires_password_change: true } as User;
      return true;
    });
    vi.mocked(userStore.getCurrentRbac).mockResolvedValue(false);

    await router.push('/me');

    expect(router.currentRoute.value.path).toBe('/force-password-change');
  });

  it('does not open the live view', async () => {
    const { router, getCurrentUser } = await setUp();
    getCurrentUser.mockResolvedValueOnce(false);

    await router.push('/live');

    expect(router.currentRoute.value.path).toBe('/');
    expect(toast.error).toHaveBeenCalledWith("Couldn't reach the server");
  });
});
