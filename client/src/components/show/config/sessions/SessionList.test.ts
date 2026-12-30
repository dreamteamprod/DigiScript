import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, shallowMount } from '@vue/test-utils';
import SessionList from './SessionList.vue';
import { useWebSocketStore } from '@/stores/websocket';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

describe('SessionList', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  it("shows the server's reason when it refuses to start a session", async () => {
    const message = "Revision 2 isn't ready for a live show. Fix it on the Revisions tab.";
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response(JSON.stringify({ message }), { status: 409 }))
    );
    useWebSocketStore().internalUUID = 'a-client';
    const wrapper = shallowMount(SessionList);
    await flushPromises();
    const vm = wrapper.vm as unknown as { startSession: () => Promise<void> };

    await vm.startSession();

    expect(toast.error).toHaveBeenCalledWith(message);
  });

  it('says so when a session cannot be started', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
    useWebSocketStore().internalUUID = 'a-client';
    const wrapper = shallowMount(SessionList);
    await flushPromises();
    const vm = wrapper.vm as unknown as { startSession: () => Promise<void> };

    await expect(vm.startSession()).resolves.toBeUndefined();

    expect(toast.error).toHaveBeenCalledWith('Unable to start new show session');
  });
});
