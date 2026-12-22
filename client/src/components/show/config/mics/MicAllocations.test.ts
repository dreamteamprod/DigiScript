import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, shallowMount } from '@vue/test-utils';
import MicAllocations from './MicAllocations.vue';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

interface Allocations {
  internalState: Record<string, Record<string, number | null>>;
  saveAllocations: () => Promise<void>;
}

describe('MicAllocations saving', () => {
  const fetchMock = vi.fn();
  const stored = () => new Response('{"allocations":{}}', { status: 200 });

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockImplementation(async () => stored());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetAllMocks();
  });

  async function saveAnEdit(save: () => Promise<Response>, reload: () => Promise<Response>) {
    const wrapper = shallowMount(MicAllocations);
    await flushPromises();
    const vm = wrapper.vm as unknown as Allocations;
    vm.internalState = { 1: { 10: 5 } };
    fetchMock.mockImplementationOnce(save).mockImplementationOnce(reload);
    await vm.saveAllocations();
    return vm;
  }

  const ok = async () => new Response('{}', { status: 200 });
  const failed = async () => new Response('{}', { status: 500 });

  it('keeps the edits when the save is rejected', async () => {
    const vm = await saveAnEdit(failed, ok);

    expect(vm.internalState).toEqual({ 1: { 10: 5 } });
  });

  it('keeps the edits, and warns once, when the saved allocations cannot be fetched', async () => {
    const vm = await saveAnEdit(ok, failed);

    expect(vm.internalState).toEqual({ 1: { 10: 5 } });
    expect(toast.success).toHaveBeenCalledOnce();
    expect(toast.warning).toHaveBeenCalledOnce();
  });

  it('rebuilds from the saved allocations once they are fetched', async () => {
    const vm = await saveAnEdit(ok, async () => stored());

    expect(vm.internalState).toEqual({});
    expect(toast.warning).not.toHaveBeenCalled();
  });
});
