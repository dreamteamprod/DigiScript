import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import router from './index';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import type { User } from '@/types/api/user';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

describe('router: the user cannot be loaded', () => {
  beforeEach(async () => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  it('lets the navigation happen, and loads the user on the next one', async () => {
    const systemStore = useSystemStore();
    const userStore = useUserStore();
    vi.spyOn(systemStore, 'getRbacRoles').mockImplementation(async () => {
      systemStore.rbacRoles = [{ key: 'READ', value: 1 }];
    });
    vi.spyOn(systemStore, 'getSettings').mockResolvedValue();
    const getCurrentUser = vi
      .spyOn(userStore, 'getCurrentUser')
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockImplementation(async () => {
        userStore.currentUser = { id: 1 } as User;
      });
    vi.spyOn(userStore, 'getCurrentRbac').mockResolvedValue();

    await router.push('/me');

    expect(router.currentRoute.value.path).toBe('/me');
    expect(toast.error).not.toHaveBeenCalled();

    await router.push('/about');

    expect(getCurrentUser).toHaveBeenCalledTimes(2);
    expect(userStore.currentUser).toEqual({ id: 1 });
  });
});
