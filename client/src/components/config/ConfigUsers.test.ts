import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, shallowMount, type VueWrapper } from '@vue/test-utils';
import { defineComponent, h } from 'vue';
import ConfigUsers from './ConfigUsers.vue';
import CreateUser from '@/components/user/CreateUser.vue';
import { useUserStore } from '@/stores/user';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

const confirmMock = vi.hoisted(() => vi.fn());
vi.mock('@/composables/useConfirm', () => ({ useConfirm: () => ({ confirm: confirmMock }) }));

const hide = vi.fn();
const ModalStub = defineComponent({
  emits: ['hidden'],
  methods: { show: vi.fn(), hide },
  render() {
    return h('div', this.$slots.default?.());
  },
});

describe('ConfigUsers', () => {
  let wrapper: VueWrapper | null = null;

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.useFakeTimers();
    vi.resetAllMocks();
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    vi.useRealTimers();
  });

  async function mountUsers() {
    wrapper = shallowMount(ConfigUsers, { global: { stubs: { BModal: ModalStub } } });
    await flushPromises();
    return wrapper;
  }

  const nextPoll = () => vi.advanceTimersByTimeAsync(5000);

  it('keeps polling through an outage, reporting each one once', async () => {
    const get = vi.spyOn(useUserStore(), 'getUsers').mockRejectedValue(new TypeError('offline'));
    await mountUsers();

    await nextPoll();
    await nextPoll();
    expect(get).toHaveBeenCalledTimes(3);
    expect(toast.error).toHaveBeenCalledOnce();

    get.mockResolvedValue(true);
    await nextPoll();
    get.mockResolvedValue(false);
    await nextPoll();
    expect(toast.error).toHaveBeenCalledTimes(2);
  });

  it('neither reports nor polls again once left, even with a request in flight', async () => {
    let reply: (loaded: boolean) => void = () => {};
    const get = vi
      .spyOn(useUserStore(), 'getUsers')
      .mockReturnValue(new Promise((resolve) => (reply = resolve)));
    const mounted = await mountUsers();

    mounted.unmount();
    wrapper = null;
    reply(false);
    await nextPoll();

    expect(get).toHaveBeenCalledOnce();
    expect(toast.error).not.toHaveBeenCalled();
  });

  // CreateUser.test.ts shows that a replaced form announces nothing when its reply arrives
  it('replaces the new user form when its modal closes', async () => {
    vi.spyOn(useUserStore(), 'getUsers').mockResolvedValue(true);
    const mounted = await mountUsers();
    const before = mounted.findComponent(CreateUser).vm;

    mounted.findAllComponents(ModalStub)[0].vm.$emit('hidden');
    await flushPromises();
    before.$emit('created_user');
    expect(hide).not.toHaveBeenCalled();

    mounted.findComponent(CreateUser).vm.$emit('created_user');
    expect(hide).toHaveBeenCalledOnce();
  });

  it('tells the user when a delete cannot reach the server', async () => {
    const userStore = useUserStore();
    vi.spyOn(userStore, 'getUsers').mockResolvedValue(true);
    vi.spyOn(userStore, 'deleteUser').mockRejectedValue(new TypeError('offline'));
    confirmMock.mockResolvedValue(true);
    const mounted = await mountUsers();
    const vm = mounted.vm as unknown as { deleteUser: (user: object) => Promise<void> };

    await expect(vm.deleteUser({ id: 2, username: 'sam' })).resolves.toBeUndefined();

    expect(toast.error).toHaveBeenCalledWith('Unable to delete user');
  });
});
