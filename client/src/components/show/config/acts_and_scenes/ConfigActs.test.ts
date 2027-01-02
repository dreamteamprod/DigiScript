import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { BTable } from 'bootstrap-vue-next';
import ConfigActs from './ConfigActs.vue';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import type { Act } from '@/types/api/show';
import { loopedActs } from '@/js/chainTestUtils';

enableAutoUnmount(afterEach);

const act = (id: number): Act => ({
  id,
  show_id: 1,
  name: `Act ${id}`,
  interval_after: false,
  first_scene: null,
  next_act: null,
  previous_act: null,
});

describe('ConfigActs previous act validator', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('accepts a chain which does not loop', async () => {
    const showStore = useShowStore();
    showStore.actList = [act(11), { ...act(12), previous_act: 11 }, act(13)];
    vi.spyOn(showStore, 'getActList').mockResolvedValue(true);
    const wrapper = mount(ConfigActs);
    await flushPromises();
    const vm = wrapper.vm as unknown as {
      editFormState: { id: number; previous_act_id: number };
      editV$: { editFormState: { previous_act_id: { $invalid: boolean } } };
    };

    vm.editFormState.id = 13;
    vm.editFormState.previous_act_id = 12;

    expect(vm.editV$.editFormState.previous_act_id.$invalid).toBe(false);
  });

  it('rejects a chain which loops without reaching the edited act', async () => {
    const showStore = useShowStore();
    let reads = 0;
    const looped = [act(11), act(12)];
    looped.forEach((entry, index) =>
      // A walk which never stops is synchronous, so Vitest's timeout couldn't interrupt it.
      Object.defineProperty(entry, 'previous_act', {
        get: () => {
          if (++reads > 100) throw new Error('the act chain walk did not stop');
          return looped[1 - index].id;
        },
      })
    );
    showStore.actList = [...looped, act(13)];
    vi.spyOn(showStore, 'getActList').mockResolvedValue(true);
    const wrapper = mount(ConfigActs);
    await flushPromises();
    const vm = wrapper.vm as unknown as {
      editFormState: { id: number; previous_act_id: number };
      editV$: { editFormState: { previous_act_id: { $invalid: boolean } } };
    };

    vm.editFormState.id = 13;
    vm.editFormState.previous_act_id = 11;

    expect(vm.editV$.editFormState.previous_act_id.$invalid).toBe(true);
  });
});

describe('ConfigActs act table', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('lists each act once when the chain loops', async () => {
    const showStore = useShowStore();
    useSystemStore().currentShow = { id: 1, first_act_id: 1 } as never;
    showStore.actList = loopedActs();
    vi.spyOn(showStore, 'getActList').mockResolvedValue(true);

    const wrapper = mount(ConfigActs, { global: { components: { BTable } } });
    await flushPromises();

    const names = wrapper.findAll('#acts-table tbody tr').map((row) => row.find('td').text());
    expect(names).toEqual(['Act 1', 'Act 2', 'Act 3']);
  });
});
