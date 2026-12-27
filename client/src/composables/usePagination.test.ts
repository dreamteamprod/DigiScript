import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises } from '@vue/test-utils';
import { useUserStore } from '@/stores/user';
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

  describe('page sizes which load or change after the table is set up', () => {
    function stubSave() {
      const fetchMock = vi.fn().mockResolvedValue({ ok: true });
      vi.stubGlobal('fetch', fetchMock);
      return fetchMock;
    }

    async function receiveSettings(table_page_sizes: Record<string, number>): Promise<void> {
      useUserStore().userSettings = { table_page_sizes };
      await flushPromises();
    }

    it('takes a size which loads late, without saving it again', async () => {
      const fetchMock = stubSave();
      const { perPage } = usePagination(15, 'config_acts');

      await receiveSettings({ config_acts: 50 });

      expect(perPage.value).toBe(50);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it('takes a size changed elsewhere, including All, and goes back to page 1', async () => {
      const fetchMock = stubSave();
      await receiveSettings({ config_acts: 25 });
      const { perPage, currentPage } = usePagination(15, 'config_acts');
      currentPage.value = 3;

      await receiveSettings({ config_acts: 0 });

      expect(perPage.value).toBe(0);
      expect(currentPage.value).toBe(1);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it('stays on the same page when its own change comes back', async () => {
      const fetchMock = stubSave();
      const { perPage, currentPage } = usePagination(15, 'config_acts');
      perPage.value = 25;
      await flushPromises();
      currentPage.value = 2;

      await receiveSettings({ config_acts: 25 });

      expect(currentPage.value).toBe(2);
      expect(fetchMock).toHaveBeenCalledOnce();
    });

    it('ignores the late reply to an earlier pick when the newer one cannot be saved', async () => {
      stubSave().mockResolvedValueOnce({ ok: true }).mockRejectedValue(new TypeError('offline'));
      const { perPage, currentPage } = usePagination(15, 'config_acts');
      perPage.value = 25;
      perPage.value = 50;
      await flushPromises();
      currentPage.value = 2;

      await receiveSettings({ config_acts: 25 });

      expect(perPage.value).toBe(50);
      expect(currentPage.value).toBe(2);
    });

    it('does not step back through earlier picks as their replies arrive', async () => {
      stubSave();
      await receiveSettings({ config_acts: 15 });
      const { perPage } = usePagination(15, 'config_acts');
      perPage.value = 25;
      perPage.value = 15;

      await receiveSettings({ config_acts: 25 });
      expect(perPage.value).toBe(15);
      await receiveSettings({ config_acts: 15 });
      expect(perPage.value).toBe(15);
    });

    it('takes an earlier pick made elsewhere once the newer one is confirmed', async () => {
      stubSave();
      const { perPage } = usePagination(15, 'config_acts');
      perPage.value = 25;
      perPage.value = 50;
      await receiveSettings({ config_acts: 50 });

      await receiveSettings({ config_acts: 25 });

      expect(perPage.value).toBe(25);
    });

    it('forgets earlier picks once a reply matches, even if the stored size never changed', async () => {
      stubSave();
      await receiveSettings({ config_acts: 15 });
      const { perPage } = usePagination(15, 'config_acts');
      perPage.value = 10;
      perPage.value = 15;
      await receiveSettings({ config_acts: 15 });

      await receiveSettings({ config_acts: 10 });

      expect(perPage.value).toBe(10);
    });

    it('takes a size chosen elsewhere which could not be saved here', async () => {
      vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
      await receiveSettings({ config_acts: 15 });
      const { perPage } = usePagination(15, 'config_acts');
      perPage.value = 25;
      perPage.value = 50;
      await flushPromises();

      await receiveSettings({ config_acts: 25 });

      expect(perPage.value).toBe(25);
    });

    it('ignores each late reply while the newest pick is still on its way', async () => {
      stubSave();
      const { perPage } = usePagination(15, 'config_acts');
      perPage.value = 25;
      perPage.value = 50;
      perPage.value = 10;

      await receiveSettings({ config_acts: 25 });
      expect(perPage.value).toBe(10);
      await receiveSettings({ config_acts: 50 });
      expect(perPage.value).toBe(10);
    });

    it('stops waiting for the reply to a saved pick after a while', async () => {
      vi.useFakeTimers();
      try {
        stubSave();
        const { perPage } = usePagination(15, 'config_acts');
        perPage.value = 25;
        perPage.value = 50;
        await vi.advanceTimersByTimeAsync(30_000);

        // No reply came, so this is a change made elsewhere
        useUserStore().userSettings = { table_page_sizes: { config_acts: 25 } };
        await vi.advanceTimersByTimeAsync(0);

        expect(perPage.value).toBe(25);
      } finally {
        vi.useRealTimers();
      }
    });

    it('goes back to the default, without saving, when the stored size goes', async () => {
      const fetchMock = stubSave();
      await receiveSettings({ config_acts: 50 });
      const { perPage } = usePagination(25, 'config_acts');

      await receiveSettings({});

      expect(perPage.value).toBe(25);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it('does nothing when set to the size already shown', () => {
      const fetchMock = stubSave();
      const { perPage, currentPage } = usePagination(15, 'config_acts');
      currentPage.value = 3;

      perPage.value = 15;

      expect(currentPage.value).toBe(3);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it('saves nothing for a table without a key', async () => {
      const fetchMock = stubSave();
      const { perPage } = usePagination();

      perPage.value = 25;
      await flushPromises();

      expect(perPage.value).toBe(25);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it('keeps an unsaved size when other settings change', async () => {
      vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
      await receiveSettings({ config_acts: 10 });
      const { perPage } = usePagination(15, 'config_acts');
      perPage.value = 50;
      await flushPromises();

      await receiveSettings({ config_acts: 10, config_cast: 25 });

      expect(perPage.value).toBe(50);
    });
  });
});
