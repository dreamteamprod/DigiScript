import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, shallowMount } from '@vue/test-utils';
import ApiToken from './ApiToken.vue';
import { useUserStore } from '@/stores/user';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

describe('ApiToken', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  type Vm = {
    statusUnknown: boolean;
    hasToken: boolean;
    checkTokenStatus: () => Promise<void>;
    generateToken: () => Promise<void>;
    revokeToken: () => Promise<void>;
  };

  async function mountToken(): Promise<Vm> {
    const wrapper = shallowMount(ApiToken);
    await flushPromises();
    return wrapper.vm as unknown as Vm;
  }

  it.each([
    ['is rejected', () => Promise.reject(new TypeError('offline'))],
    ['is refused', () => Promise.resolve(null)],
  ])('does not claim there is no token when the check %s', async (_, failure) => {
    const get = vi.spyOn(useUserStore(), 'getApiToken').mockImplementationOnce(failure);
    const vm = await mountToken();

    expect(vm.statusUnknown).toBe(true);

    get.mockResolvedValue({ has_token: true });
    await vm.checkTokenStatus();

    expect(vm.statusUnknown).toBe(false);
    expect(vm.hasToken).toBe(true);
  });

  it.each([
    ['generateToken', 'generateApiToken', 'generated'],
    ['revokeToken', 'revokeApiToken', 'revoked'],
  ] as const)('says the outcome of %s is unconfirmed', async (handler, action, outcome) => {
    const userStore = useUserStore();
    vi.spyOn(userStore, 'getApiToken').mockResolvedValue({ has_token: false });
    vi.spyOn(userStore, action).mockRejectedValue(new TypeError('offline'));
    const vm = await mountToken();

    await vm[handler]();

    expect(toast.error).toHaveBeenCalledWith(
      expect.stringContaining(`Couldn't confirm whether the token was ${outcome}`)
    );
    expect(vm.statusUnknown).toBe(true);
  });
});
