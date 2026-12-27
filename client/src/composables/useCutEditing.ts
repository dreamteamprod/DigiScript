import { computed, onScopeDispose, ref, watch } from 'vue';
import log from 'loglevel';
import { sameCuts } from '@/js/scriptUtils';
import { toast } from '@/js/toast';
import { useScriptStore } from '@/stores/script';
import { useScriptConfigStore } from '@/stores/scriptConfig';
import { useWebSocket } from '@/composables/useWebSocket';

/**
 * The working list of cuts, shared by both script editors.
 *
 * Saving replaces every cut on the server, so the list may only be edited or saved once it
 * has been loaded while this client holds the lock (the edit lock in the classic editor).
 * That stops other editors cutting through the UI; the server does not enforce it on PUT.
 *
 * :param lockHeld: true while in cut mode and the server has granted this client the lock.
 * :param leaveCutMode: gives up a held lock and leaves cut mode. Resolves to false if it
 *     could not.
 */
export function useCutEditing(lockHeld: () => boolean, leaveCutMode: () => Promise<boolean>) {
  const scriptStore = useScriptStore();
  const scriptConfigStore = useScriptConfigStore();
  const { sendObj } = useWebSocket();

  const linePartCuts = ref<number[]>([]);
  const cutsReady = ref(false);
  const saving = ref(false);
  // Bumped whenever the lock changes hands, so a slow load cannot apply to a later session
  let generation = 0;
  let disposed = false;
  // True while still in a cut mode which began before this editor was mounted
  let mountedInCutMode = scriptConfigStore.cutMode;

  const cutsChanged = computed(
    () => cutsReady.value && !sameCuts(linePartCuts.value, scriptStore.cuts)
  );

  /** What leaving the editor now would lose, or null if nothing. */
  function unsavedCutsWarning(): string | null {
    if (saving.value) {
      return 'Your script cuts are still saving. If the save fails after you leave, they will be lost.';
    }
    if (scriptConfigStore.cutMode && cutsChanged.value) {
      return 'You have unsaved script cuts. If you leave, they will be lost.';
    }
    return null;
  }

  async function fetchCuts(): Promise<boolean> {
    // A save started by an earlier editor instance may still be running
    await scriptStore.waitForCutSave();
    try {
      return await scriptStore.getCuts();
    } catch (error) {
      log.error('Unable to load script cuts', error);
      return false;
    }
  }

  async function loadForEditing(): Promise<void> {
    const started = generation;
    if (scriptStore.isCutSavePending()) {
      toast.info('Waiting for an earlier cuts save to finish…');
    }
    const loaded = await fetchCuts();
    if (started !== generation) return;
    if (!loaded) {
      if (await leaveCutMode()) {
        toast.error('Could not load cuts, so cutting has been stopped. Please try again.');
      } else {
        toast.error('Could not load cuts. Stop cutting and try again once reconnected.');
      }
      return;
    }
    linePartCuts.value = [...scriptStore.cuts];
    cutsReady.value = true;
  }

  function showStoredCuts(): void {
    if (!cutsReady.value) linePartCuts.value = [...scriptStore.cuts];
  }

  async function refreshForDisplay(): Promise<void> {
    const loaded = await fetchCuts();
    if (disposed) return;
    // With the lock held, its own load reports the failure
    if (!loaded && !lockHeld()) {
      toast.error('Could not load cuts — try refreshing the page');
    }
    showStoredCuts();
  }

  /**
   * The load made when an editor mounts, to show the cuts. It does not allow editing them.
   * While a save is still running it returns at once, so that the script can be shown, and
   * updates the cuts after the save.
   */
  async function loadForDisplay(): Promise<void> {
    if (scriptStore.isCutSavePending()) {
      showStoredCuts();
      void refreshForDisplay();
      return;
    }
    await refreshForDisplay();
  }

  function cutLinePart(linePartId: number): void {
    if (!cutsReady.value) return;
    const idx = linePartCuts.value.indexOf(linePartId);
    if (idx === -1) linePartCuts.value.push(linePartId);
    else linePartCuts.value.splice(idx, 1);
  }

  /** Discard unsaved toggles. */
  function resetCuts(): void {
    linePartCuts.value = [...scriptStore.cuts];
  }

  /** The store toasts its own failures, so on failure the pending cuts are simply kept. */
  async function saveCuts(): Promise<boolean> {
    if (!cutsReady.value) return false;
    const sent = [...linePartCuts.value];
    saving.value = true;
    let saved: boolean;
    try {
      saved = await scriptStore.saveCuts(sent);
    } finally {
      saving.value = false;
    }
    // Cuts toggled mid-save are kept, unless cut mode ended and reset the list
    if (saved && (!scriptConfigStore.cutMode || sameCuts(linePartCuts.value, sent))) {
      resetCuts();
    }
    return saved;
  }

  /** Leave cut mode without the lock, whether or not the server can be told. */
  function abandonCutMode(message: string): void {
    toast.error(message);
    // In case a request or the lock is still there; harmless if not
    sendObj({ OP: 'STOP_SCRIPT_EDIT', DATA: {} });
    resetCuts();
    scriptConfigStore.setCutMode(false);
  }

  /** The server took the lock away, so the pending cuts can no longer be saved. */
  function lockLost(unsaved: boolean): void {
    if (scriptStore.isCutSavePending()) {
      abandonCutMode(
        'Cutting was interrupted while your cuts were saving. Any later changes were discarded.'
      );
    } else if (unsaved) {
      abandonCutMode('Cutting was interrupted and your unsaved cuts were discarded.');
    } else {
      abandonCutMode('Cutting was interrupted.');
    }
  }

  /**
   * Call once the lock status has been loaded on mount. The lock may have been lost while
   * no editor was mounted to notice.
   */
  function checkLockOnMount(): void {
    if (!disposed && mountedInCutMode && !lockHeld()) lockLost(false);
  }

  watch(
    lockHeld,
    (held, wasHeld) => {
      // Leaving cut mode clears cutMode first, so still being in it means the lock was taken
      const lost = wasHeld && !held && scriptConfigStore.cutMode;
      // Read before cutsReady is cleared, which makes cutsChanged false
      const unsaved = cutsChanged.value;
      generation += 1;
      cutsReady.value = false;
      if (held) void loadForEditing();
      if (lost) lockLost(unsaved);
    },
    // cutMode lives in a store, so an editor can mount with the lock already held
    { immediate: true }
  );

  watch(
    () => scriptConfigStore.cutMode,
    (cutMode) => {
      if (!cutMode) mountedInCutMode = false;
    },
    { flush: 'sync' }
  );

  onScopeDispose(() => {
    disposed = true;
    generation += 1;
    // A save timer left running on a closed editor must not write its old list
    cutsReady.value = false;
  });

  return {
    linePartCuts,
    cutsReady,
    cutsChanged,
    cutLinePart,
    resetCuts,
    saveCuts,
    unsavedCutsWarning,
    loadForDisplay,
    checkLockOnMount,
  };
}
