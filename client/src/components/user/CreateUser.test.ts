import { describe, it, expect, vi, beforeEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, shallowMount } from '@vue/test-utils';
import CreateUser from './CreateUser.vue';
import { useUserStore } from '@/stores/user';

interface Form {
  state: { username: string; password: string; confirmPassword: string };
  createUser: () => Promise<void>;
}

describe('CreateUser', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  async function startCreating() {
    let reply: (created: boolean) => void = () => {};
    const create = vi
      .spyOn(useUserStore(), 'createUser')
      .mockReturnValue(new Promise((resolve) => (reply = resolve)));
    const wrapper = shallowMount(CreateUser);
    const vm = wrapper.vm as unknown as Form;
    Object.assign(vm.state, {
      username: 'someone',
      password: 'longpassword',
      confirmPassword: 'longpassword',
    });
    const creating = vm.createUser();
    await flushPromises();
    expect(create).toHaveBeenCalled();
    return { wrapper, creating, reply };
  }

  it('announces a user once created', async () => {
    const { wrapper, creating, reply } = await startCreating();

    reply(true);
    await creating;

    expect(wrapper.emitted('created_user')).toHaveLength(1);
  });

  // ConfigUsers relies on this: it replaces the form when its modal closes
  it('announces nothing for a reply which arrives after it was replaced', async () => {
    const { wrapper, creating, reply } = await startCreating();

    wrapper.unmount();
    reply(true);
    await creating;

    expect(wrapper.emitted('created_user')).toBeUndefined();
  });
});
