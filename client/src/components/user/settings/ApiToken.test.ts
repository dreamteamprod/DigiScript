import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount } from '@vue/test-utils';
import ApiToken from './ApiToken.vue';
import { useUserStore } from '@/stores/user';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

describe('ApiToken', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  type Vm = { regenerateToken: () => Promise<void>; revokeToken: () => Promise<void> };

  // BVN components aren't resolved in unit tests, so buttons render as <bbutton> elements
  async function mountToken() {
    const wrapper = mount(ApiToken);
    await flushPromises();
    const button = (label: string) => wrapper.findAll('bbutton').find((b) => b.text() === label);
    const click = async (label: string) => {
      await button(label)!.trigger('click');
      await flushPromises();
    };
    return { wrapper, vm: wrapper.vm as unknown as Vm, button, click };
  }

  it.each([
    ['is rejected', () => Promise.reject(new TypeError('offline'))],
    ['is refused', () => Promise.resolve(null)],
  ])('offers Retry rather than Generate when the check %s', async (_, failure) => {
    const get = vi.spyOn(useUserStore(), 'getApiToken').mockImplementationOnce(failure);
    const { button, click } = await mountToken();

    expect(button('Generate API Token')).toBeUndefined();

    get.mockResolvedValue({ has_token: true });
    await click('Retry');

    expect(button('Retry')).toBeUndefined();
    expect(button('Regenerate Token')).toBeDefined();
  });

  it.each([
    ['regenerateToken', 'generateApiToken', 'generated'],
    ['revokeToken', 'revokeApiToken', 'revoked'],
  ] as const)('drops the old token when %s is unconfirmed', async (handler, action, outcome) => {
    const userStore = useUserStore();
    vi.spyOn(userStore, 'getApiToken').mockResolvedValue({ has_token: false });
    vi.spyOn(userStore, 'generateApiToken').mockResolvedValueOnce({ api_token: 'first-token' });
    const { wrapper, vm, button, click } = await mountToken();
    await click('Generate API Token');
    expect(wrapper.html()).toContain('first-token');

    vi.spyOn(userStore, action).mockRejectedValueOnce(new TypeError('offline'));
    await vm[handler]();
    await flushPromises();

    expect(toast.error).toHaveBeenCalledWith(
      expect.stringContaining(`Couldn't confirm whether the token was ${outcome}`)
    );
    expect(button('Regenerate Token')).toBeUndefined();

    vi.mocked(userStore.getApiToken).mockResolvedValue({ has_token: true });
    await click('Retry');

    expect(button('Regenerate Token')).toBeDefined();
    expect(wrapper.html()).not.toContain('first-token');
  });

  it('does not offer Generate again after an unconfirmed generate', async () => {
    const userStore = useUserStore();
    vi.spyOn(userStore, 'getApiToken').mockResolvedValue({ has_token: false });
    vi.spyOn(userStore, 'generateApiToken').mockRejectedValue(new TypeError('offline'));
    const { button, click } = await mountToken();

    await click('Generate API Token');

    expect(button('Generate API Token')).toBeUndefined();
    expect(button('Retry')).toBeDefined();
  });
});
