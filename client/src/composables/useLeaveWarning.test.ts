import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, h } from 'vue';
import { createMemoryHistory, createRouter, RouterView } from 'vue-router';
import { useLeaveWarning } from './useLeaveWarning';
import { forceLeave } from '@/js/forcedLeave';
import { useUserStore } from '@/stores/user';

const confirm = vi.hoisted(() => vi.fn(async (_message: string) => false));
const dismiss = vi.hoisted(() => vi.fn());
vi.mock('@/composables/useConfirm', () => ({ useConfirm: () => ({ confirm, dismiss }) }));

describe('useLeaveWarning', () => {
  let warning: string | null;
  let wrapper: VueWrapper;

  beforeEach(() => {
    setActivePinia(createPinia());
    useUserStore().authToken = 'token';
    confirm.mockClear();
    // Drops any one-off behaviour which a failed case never used up
    dismiss.mockReset();
    warning = 'You will lose things';
  });

  afterEach(() => wrapper.unmount());

  async function setup() {
    const Guarded = defineComponent({
      setup() {
        useLeaveWarning(() => warning);
        return () => h('div');
      },
    });
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Guarded },
        { path: '/away', component: { render: () => h('div') } },
      ],
    });
    void router.push('/');
    await router.isReady();
    wrapper = mount({ render: () => h(RouterView) }, { global: { plugins: [router] } });
    await flushPromises();
    return router;
  }

  function closeTab(): boolean {
    const event = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  }

  it.each([
    [false, '/'],
    [true, '/away'],
  ])('navigates only if the user agrees (%s)', async (agrees, path) => {
    confirm.mockResolvedValueOnce(agrees);
    const router = await setup();

    await router.push('/away');

    expect(confirm).toHaveBeenCalledWith('You will lose things', expect.anything());
    expect(router.currentRoute.value.path).toBe(path);
  });

  it('does not ask when nothing would be lost', async () => {
    warning = null;
    const router = await setup();

    await router.push('/away');

    expect(confirm).not.toHaveBeenCalled();
    expect(closeTab()).toBe(false);
  });

  it('does not hold back the redirect made by logging out', async () => {
    const router = await setup();
    useUserStore().authToken = null;

    await router.push('/away');

    expect(router.currentRoute.value.path).toBe('/away');
  });

  it('lets the app navigate without asking, then asks the user again', async () => {
    const router = await setup();

    await forceLeave(() => router.push('/away'));

    expect(confirm).not.toHaveBeenCalled();
    expect(router.currentRoute.value.path).toBe('/away');
    await router.push('/');
    await router.push('/away');
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it('closes its open dialog if the app navigates meanwhile', async () => {
    let answer: (agrees: boolean) => void = () => {};
    confirm.mockImplementationOnce(() => new Promise<boolean>((resolve) => (answer = resolve)));
    dismiss.mockImplementationOnce(() => answer(false));
    const router = await setup();
    const userPush = router.push('/away');
    await flushPromises();

    await forceLeave(() => router.push('/away'));
    await userPush;

    expect(dismiss).toHaveBeenCalled();
    expect(router.currentRoute.value.path).toBe('/away');
  });

  it.each([
    ['the user has been logged out', () => (useUserStore().authToken = null)],
    ['there is no longer anything to lose', () => (warning = null)],
  ])('closes its open dialog when navigation happens after %s', async (_, change) => {
    let answer: (agrees: boolean) => void = () => {};
    confirm.mockImplementationOnce(() => new Promise<boolean>((resolve) => (answer = resolve)));
    dismiss.mockImplementationOnce(() => answer(false));
    const router = await setup();
    const userPush = router.push('/away');
    await flushPromises();

    change();
    await router.push('/away');
    await userPush;

    expect(dismiss).toHaveBeenCalled();
    expect(router.currentRoute.value.path).toBe('/away');
  });

  it('challenges a closed tab only while mounted', async () => {
    await setup();
    expect(closeTab()).toBe(true);

    wrapper.unmount();

    expect(closeTab()).toBe(false);
  });
});
