import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises } from '@vue/test-utils';
import { usePagination } from './usePagination';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock('@/js/toast', () => ({ toast }));

describe('usePagination', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('keeps the new page size when it cannot be saved', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    const { perPage, currentPage } = usePagination(15, 'config_acts');
    currentPage.value = 3;

    perPage.value = 25;
    await flushPromises();

    expect(perPage.value).toBe(25);
    expect(currentPage.value).toBe(1);
    expect(toast.warning).toHaveBeenCalledOnce();
  });
});
