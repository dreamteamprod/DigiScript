import { computed, ref, watch } from 'vue';
import { useUserStore } from '@/stores/user';
import type { UserSettings } from '@/types/api/user';

export const PER_PAGE_OPTIONS: ReadonlyArray<{ value: number; text: string }> = [
  { value: 10, text: '10' },
  { value: 15, text: '15' },
  { value: 25, text: '25' },
  { value: 50, text: '50' },
  { value: 0, text: 'All' },
];

/** How long after a save the reply to it may still be on its way. */
const REPLY_WAIT_MS = 30_000;

export function usePagination(defaultPerPage = 15, tableKey?: string) {
  const userStore = useUserStore();

  const storedSize = (): number | undefined =>
    tableKey ? (userStore.userSettings as UserSettings).table_page_sizes?.[tableKey] : undefined;

  const size = ref(storedSize() ?? defaultPerPage);
  const currentPage = ref(1);

  watch(size, () => {
    currentPage.value = 1;
  });

  /** The user's own choices here which may still be on their way back from the server. */
  const ownPicks = new Set<number>();

  // The settings can load after the table is set up, or be changed in another tab or device
  watch(storedSize, (stored) => {
    // A late reply to an earlier choice, which must not undo the newer one
    if (stored !== undefined && stored !== size.value && ownPicks.has(stored)) return;
    ownPicks.clear();
    size.value = stored ?? defaultPerPage;
  });

  // A reply can match without the stored size changing, such as after a save which failed
  watch(
    () => userStore.userSettings,
    () => {
      if (storedSize() === size.value) ownPicks.clear();
    }
  );

  /** Setting this is the user's own choice, so it is saved as well. */
  const perPage = computed({
    get: () => size.value,
    set: (value: number) => {
      if (value === size.value) return;
      size.value = value;
      if (tableKey) {
        ownPicks.add(value);
        void userStore.updateTablePageSize(tableKey, value).then((saved) => {
          // No reply will carry a choice which was not saved. One which was may never get a
          // reply either, such as while the WebSocket is down, so only wait so long.
          if (!saved) ownPicks.delete(value);
          else setTimeout(() => ownPicks.delete(value), REPLY_WAIT_MS);
        });
      }
    },
  });

  return { perPage, currentPage };
}
