import { flushPromises, shallowMount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ref } from 'vue';
import ShowConfigView from './ShowConfigView.vue';
import { useSystemStore } from '@/stores/system';

const forced = vi.hoisted(() => [] as boolean[]);
vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRouter: () => ({
    replace: vi.fn(async () => {
      const { isLeaveForced } = await import('@/js/forcedLeave');
      forced.push(isLeaveForced());
    }),
  }),
}));
vi.mock('@/js/toast', () => ({ toast: { warning: vi.fn() } }));

describe('ShowConfigView', () => {
  beforeEach(() => setActivePinia(createPinia()));

  it('does not let the user refuse to leave once their access is withdrawn', async () => {
    const allowed = ref(true);
    vi.spyOn(useSystemStore(), 'isShowEditor', 'get').mockImplementation(() => allowed.value);
    shallowMount(ShowConfigView);

    allowed.value = false;
    await flushPromises();

    expect(forced).toEqual([true]);
  });
});
