import { flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { effectScope, nextTick, ref, type EffectScope } from 'vue';
import { useCutEditing } from './useCutEditing';
import { toast } from '@/js/toast';
import { useScriptStore } from '@/stores/script';
import { useScriptConfigStore } from '@/stores/scriptConfig';
import { useWebSocketStore } from '@/stores/websocket';

vi.mock('@/js/toast', () => ({
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

const sendObj = vi.hoisted(() => vi.fn((_data: object) => true));
vi.mock('@/composables/useWebSocket', () => ({
  useWebSocket: () => ({ sendObj }),
}));

describe('useCutEditing', () => {
  let scope: EffectScope;
  /** The cuts the server currently holds. */
  let serverCuts: number[];
  const lockHeld = ref(false);
  const leaveCutMode = vi.fn(async () => true);
  /** Settles a PUT a test is still holding, so that no save outlives its test. */
  let releasePut: (() => void) | null = null;

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    lockHeld.value = false;
    serverCuts = [1];
    vi.spyOn(useScriptStore(), 'getCuts').mockImplementation(async () => {
      useScriptStore().cuts = [...serverCuts];
      return true;
    });
    useScriptConfigStore().setCutMode(true);
  });

  afterEach(async () => {
    scope.stop();
    releasePut?.();
    releasePut = null;
    await flushPromises();
    vi.unstubAllGlobals();
  });

  /** Holds the next PUT until the returned function is called. */
  function holdPut() {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            releasePut = () => resolve(new Response(null, { status: 200 }));
          })
      )
    );
    return () => releasePut!();
  }

  function setup() {
    scope = effectScope();
    return scope.run(() => useCutEditing(() => lockHeld.value, leaveCutMode))!;
  }

  async function grantLock() {
    lockHeld.value = true;
    await flushPromises();
  }

  /** A getCuts which stays pending until the returned function is called. */
  function holdNextLoad() {
    let finish: (cuts: number[]) => void = () => {};
    vi.mocked(useScriptStore().getCuts).mockImplementationOnce(
      () =>
        new Promise<boolean>((resolve) => {
          finish = (cuts) => {
            useScriptStore().cuts = cuts;
            resolve(true);
          };
        })
    );
    return async (cuts: number[]) => {
      finish(cuts);
      await flushPromises();
    };
  }

  it('does not allow editing or saving before the lock is granted', async () => {
    const save = vi.spyOn(useScriptStore(), 'saveCuts');
    const cuts = setup();
    await flushPromises();

    cuts.cutLinePart(5);

    expect(useScriptStore().getCuts).not.toHaveBeenCalled();
    expect(cuts.linePartCuts.value).toEqual([]);
    expect(cuts.cutsChanged.value).toBe(false);
    expect(await cuts.saveCuts()).toBe(false);
    expect(save).not.toHaveBeenCalled();
  });

  it('shows cuts fetched elsewhere, such as after a revision change', async () => {
    const cuts = setup();
    await cuts.loadForDisplay();

    useScriptStore().cuts = [7];
    await flushPromises();

    expect(cuts.linePartCuts.value).toEqual([7]);
  });

  it('keeps cuts another user saved after this editor mounted', async () => {
    const save = vi.spyOn(useScriptStore(), 'saveCuts').mockResolvedValue(true);
    const cuts = setup();
    await cuts.loadForDisplay();
    serverCuts = [1, 2];

    await grantLock();
    cuts.cutLinePart(3);
    await cuts.saveCuts();

    expect(save).toHaveBeenCalledWith([1, 2, 3]);
  });

  it.each([
    ['a failed response', () => Promise.resolve(false)],
    ['a network error', () => Promise.reject(new Error('offline'))],
  ])('tells the user and leaves cut mode after %s', async (_, load) => {
    const save = vi.spyOn(useScriptStore(), 'saveCuts');
    useScriptStore().cuts = [9];
    vi.mocked(useScriptStore().getCuts).mockImplementation(load);
    const cuts = setup();

    await grantLock();
    cuts.cutLinePart(5);

    expect(toast.error).toHaveBeenCalledWith(
      'Could not load cuts, so cutting has been stopped. Please try again.'
    );
    expect(leaveCutMode).toHaveBeenCalledTimes(1);
    expect(cuts.cutsReady.value).toBe(false);
    expect(await cuts.saveCuts()).toBe(false);
    expect(save).not.toHaveBeenCalled();
  });

  it('ignores a load left over from an earlier cut session', async () => {
    const cuts = setup();
    const finishFirst = holdNextLoad();
    await grantLock();
    lockHeld.value = false;
    await nextTick();
    const finishSecond = holdNextLoad();
    // Losing the lock left cut mode, so cuts are asked for again
    useScriptConfigStore().setCutMode(true);
    await grantLock();

    await finishFirst([7]);
    expect(cuts.cutsReady.value).toBe(false);

    await finishSecond([8]);
    expect(cuts.linePartCuts.value).toEqual([8]);
  });

  it('does nothing with a load which finishes after the editor has gone', async () => {
    const cuts = setup();
    vi.mocked(useScriptStore().getCuts).mockResolvedValue(false);
    lockHeld.value = true;
    await nextTick();
    scope.stop();
    await flushPromises();

    expect(leaveCutMode).not.toHaveBeenCalled();
    expect(cuts.cutsReady.value).toBe(false);
  });

  it('neither loads cuts nor leaves cut mode while the lock is for editing', async () => {
    useScriptConfigStore().setCutMode(false);
    setup();

    await grantLock();

    expect(useScriptStore().getCuts).not.toHaveBeenCalled();
    expect(leaveCutMode).not.toHaveBeenCalled();
  });

  it('reloads when the lock is lost and granted again', async () => {
    const cuts = setup();
    await grantLock();
    lockHeld.value = false;
    await nextTick();
    expect(cuts.cutsReady.value).toBe(false);
    serverCuts = [1, 2];

    // Losing the lock left cut mode, so cuts are asked for again
    useScriptConfigStore().setCutMode(true);
    await grantLock();

    expect(cuts.linePartCuts.value).toEqual([1, 2]);
  });

  const STOP = { OP: 'STOP_SCRIPT_EDIT', DATA: {} };

  it.each([
    ['with', [5], 'Cutting was interrupted and your unsaved cuts were discarded.'],
    ['without', [], 'Cutting was interrupted.'],
  ])('leaves cut mode when the lock is lost %s unsaved cuts', async (_, toggles, message) => {
    const cuts = setup();
    await grantLock();
    toggles.forEach((id) => cuts.cutLinePart(id));

    lockHeld.value = false;
    await flushPromises();

    expect(toast.error).toHaveBeenCalledWith(message);
    expect(sendObj).toHaveBeenCalledWith(STOP);
    expect(useScriptConfigStore().cutMode).toBe(false);
    expect(cuts.linePartCuts.value).toEqual([1]);
  });

  it('leaves cut mode after losing the lock even if the server cannot be told', async () => {
    const cuts = setup();
    await grantLock();
    cuts.cutLinePart(5);
    sendObj.mockReturnValueOnce(false);

    lockHeld.value = false;
    await flushPromises();

    expect(useScriptConfigStore().cutMode).toBe(false);
    expect(cuts.linePartCuts.value).toEqual([1]);
  });

  it('does not say the cuts were discarded when the lock is lost during a save', async () => {
    const finishPut = holdPut();
    const cuts = setup();
    await grantLock();
    cuts.cutLinePart(5);
    const save = cuts.saveCuts();

    lockHeld.value = false;
    await flushPromises();

    expect(toast.error).toHaveBeenCalledWith(
      'Cutting was interrupted while your cuts were saving. Any later changes were discarded.'
    );
    finishPut();
    await save;
  });

  /** Records the outcome of a status refresh, as the store does. */
  async function statusRefreshed(ok = true) {
    useScriptConfigStore().statusResult = { ok };
    await nextTick();
  }

  it('leaves a cut mode it mounted in without the lock', async () => {
    setup();

    await statusRefreshed();

    expect(toast.error).toHaveBeenCalledWith('Cutting was interrupted.');
    expect(sendObj).toHaveBeenCalledWith(STOP);
    expect(useScriptConfigStore().cutMode).toBe(false);
  });

  it('keeps a cut mode it mounted in with the lock', async () => {
    lockHeld.value = true;
    setup();
    await flushPromises();

    await statusRefreshed();

    expect(useScriptConfigStore().cutMode).toBe(true);
    expect(sendObj).not.toHaveBeenCalled();
  });

  it('leaves alone a cut mode requested after it mounted', async () => {
    setup();
    useScriptConfigStore().setCutMode(false);
    useScriptConfigStore().setCutMode(true);

    await statusRefreshed();

    expect(useScriptConfigStore().cutMode).toBe(true);
    expect(sendObj).not.toHaveBeenCalled();
  });

  describe('when the status refresh fails', () => {
    const GAVE_UP =
      'Could not check that you are cutting, so cutting has been stopped. Please try again.';
    let refresh: ReturnType<typeof vi.fn<() => Promise<boolean>>>;

    /** A cut mode just requested, with every retried refresh failing too. */
    function requestCuts() {
      useScriptConfigStore().setCutMode(false);
      setup();
      useScriptConfigStore().setCutMode(true);
    }

    beforeEach(() => {
      vi.useFakeTimers();
      refresh = vi.fn(async () => {
        useScriptConfigStore().statusResult = { ok: false };
        return false;
      });
      vi.spyOn(useScriptConfigStore(), 'getScriptConfigStatus').mockImplementation(refresh);
    });

    afterEach(() => {
      vi.useRealTimers();
    });

    it('retries, then gives up the lock and says so', async () => {
      requestCuts();

      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(6_999);
      expect(refresh).toHaveBeenCalledTimes(2);
      expect(useScriptConfigStore().cutMode).toBe(true);

      await vi.advanceTimersByTimeAsync(1);

      expect(refresh).toHaveBeenCalledTimes(3);
      expect(toast.error).toHaveBeenCalledWith(GAVE_UP);
      expect(sendObj).toHaveBeenCalledWith(STOP);
      expect(useScriptConfigStore().cutMode).toBe(false);
    });

    it('stops retrying once a refresh shows the lock is held', async () => {
      requestCuts();
      refresh.mockImplementationOnce(async () => {
        lockHeld.value = true;
        useScriptConfigStore().statusResult = { ok: true };
        return true;
      });

      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(60_000);

      expect(refresh).toHaveBeenCalledTimes(1);
      expect(useScriptConfigStore().cutMode).toBe(true);
      expect(toast.error).not.toHaveBeenCalled();
    });

    it('carries on cutting when the lock is already known to be held', async () => {
      requestCuts();
      await grantLock();

      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(60_000);

      expect(refresh).not.toHaveBeenCalled();
      expect(useScriptConfigStore().cutMode).toBe(true);
    });

    it('notices a lock lost while closed once a later refresh succeeds', async () => {
      setup();
      await statusRefreshed(false);
      refresh.mockImplementationOnce(async () => {
        useScriptConfigStore().statusResult = { ok: true };
        return true;
      });

      await vi.advanceTimersByTimeAsync(1_000);

      expect(toast.error).toHaveBeenCalledWith('Cutting was interrupted.');
      expect(useScriptConfigStore().cutMode).toBe(false);
    });

    describe('and STOP cannot be sent', () => {
      const KEPT =
        'Could not check that you are cutting. DigiScript will check again once reconnected.';

      async function giveUpOffline() {
        requestCuts();
        sendObj.mockReturnValue(false);
        await statusRefreshed(false);
        await vi.advanceTimersByTimeAsync(7_000);
        refresh.mockClear();
        sendObj.mockReturnValue(true);
      }

      async function reconnect(listedAsCutter: boolean) {
        refresh.mockImplementationOnce(async () => {
          lockHeld.value = listedAsCutter;
          useScriptConfigStore().statusResult = { ok: true };
          return true;
        });
        useWebSocketStore().authenticated = true;
        await vi.advanceTimersByTimeAsync(0);
      }

      afterEach(() => {
        sendObj.mockReturnValue(true);
      });

      it('stays in cut mode, as the server may still hold the lock', async () => {
        await giveUpOffline();

        expect(useScriptConfigStore().cutMode).toBe(true);
        expect(toast.error).toHaveBeenCalledWith(KEPT);
        expect(toast.error).not.toHaveBeenCalledWith(GAVE_UP);
      });

      it('carries on cutting if the lock turns out to be held on reconnecting', async () => {
        await giveUpOffline();

        await reconnect(true);

        expect(refresh).toHaveBeenCalledTimes(1);
        expect(useScriptConfigStore().cutMode).toBe(true);
      });

      it('leaves cut mode if it turns out not to be held', async () => {
        await giveUpOffline();

        await reconnect(false);

        expect(useScriptConfigStore().cutMode).toBe(false);
        expect(toast.error).toHaveBeenCalledWith('Cutting was interrupted.');
      });
    });

    describe('after giving up by sending STOP', () => {
      /** Gives up, with the STOP lost along with the socket. */
      async function giveUp() {
        requestCuts();
        await statusRefreshed(false);
        await vi.advanceTimersByTimeAsync(7_000);
        sendObj.mockClear();
        refresh.mockClear();
      }

      async function listed(held: boolean) {
        lockHeld.value = held;
        await statusRefreshed();
      }

      it('sends STOP again while the server still lists this client, and no longer', async () => {
        await giveUp();

        await listed(true);
        expect(sendObj).toHaveBeenCalledWith(STOP);

        // The resend can be lost too
        sendObj.mockClear();
        await listed(true);
        expect(sendObj).toHaveBeenCalledWith(STOP);

        await listed(false);
        sendObj.mockClear();
        await listed(true);
        expect(sendObj).not.toHaveBeenCalled();
      });

      it('leaves a lock requested again alone', async () => {
        await giveUp();

        useScriptConfigStore().setCutMode(true);
        await listed(true);

        expect(sendObj).not.toHaveBeenCalled();
        expect(useScriptConfigStore().cutMode).toBe(true);
      });

      it('releases it after cut mode is entered and left without the lock', async () => {
        await giveUp();

        // What the collaborative editor does when its request fails to send
        useScriptConfigStore().setCutMode(true);
        useScriptConfigStore().setCutMode(false);
        await listed(true);

        expect(sendObj).toHaveBeenCalledWith(STOP);
      });

      it('gives a new request for cuts all its retries', async () => {
        await giveUp();
        await statusRefreshed(false);
        await vi.advanceTimersByTimeAsync(3_000);
        useScriptConfigStore().setCutMode(true);
        refresh.mockClear();

        await statusRefreshed(false);
        await vi.advanceTimersByTimeAsync(7_000);

        expect(refresh).toHaveBeenCalledTimes(3);
      });

      it('refreshes on reconnecting, retrying until it gets an answer', async () => {
        await giveUp();

        useWebSocketStore().authenticated = true;
        await vi.advanceTimersByTimeAsync(0);
        expect(refresh).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(7_000);

        expect(refresh).toHaveBeenCalledTimes(4);
        expect(sendObj).not.toHaveBeenCalled();
      });
    });

    it('keeps the lock and pending cuts when the lock is already known to be held', async () => {
      lockHeld.value = true;
      const cuts = setup();
      await vi.advanceTimersByTimeAsync(0);
      cuts.cutLinePart(2);

      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(60_000);

      expect(refresh).toHaveBeenCalledTimes(3);
      expect(useScriptConfigStore().cutMode).toBe(true);
      expect(sendObj).not.toHaveBeenCalled();
      expect(cuts.linePartCuts.value).toEqual([1, 2]);
    });

    it('gives the next failure all its retries after a give-up', async () => {
      requestCuts();
      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(7_000);
      useScriptConfigStore().setCutMode(true);
      refresh.mockClear();

      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(7_000);

      expect(refresh).toHaveBeenCalledTimes(3);
    });

    it('gives the next failure all its retries after a success', async () => {
      requestCuts();
      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(1_000);
      await statusRefreshed(true);
      refresh.mockClear();

      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(7_000);

      expect(refresh).toHaveBeenCalledTimes(3);
    });

    it('uses one retry for failures which arrive before it is made', async () => {
      requestCuts();

      await statusRefreshed(false);
      await statusRefreshed(false);
      await vi.advanceTimersByTimeAsync(1_000);

      expect(refresh).toHaveBeenCalledTimes(1);
      // The second failure used no retry, so the last is still to come
      await vi.advanceTimersByTimeAsync(5_999);
      expect(useScriptConfigStore().cutMode).toBe(true);
      expect(toast.error).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      expect(refresh).toHaveBeenCalledTimes(3);
    });

    it.each([
      ['cut mode ends', () => useScriptConfigStore().setCutMode(false)],
      ['the editor closes', () => scope.stop()],
    ])('stops retrying when %s', async (_, end) => {
      requestCuts();
      await statusRefreshed(false);

      end();
      await vi.advanceTimersByTimeAsync(60_000);

      expect(refresh).not.toHaveBeenCalled();
      expect(sendObj).not.toHaveBeenCalled();
    });
  });

  it('reports a failed display load when cut mode is left over without the lock', async () => {
    vi.mocked(useScriptStore().getCuts).mockResolvedValue(false);
    const cuts = setup();

    await cuts.loadForDisplay();

    expect(toast.error).toHaveBeenCalledWith('Could not load cuts — try refreshing the page');
  });

  it('says nothing when the user leaves cut mode themselves', async () => {
    const cuts = setup();
    await grantLock();
    cuts.cutLinePart(5);

    useScriptConfigStore().setCutMode(false);
    lockHeld.value = false;
    await flushPromises();

    expect(toast.error).not.toHaveBeenCalled();
    expect(leaveCutMode).not.toHaveBeenCalled();
  });

  it('does not claim to have stopped cutting when it could not', async () => {
    vi.mocked(useScriptStore().getCuts).mockResolvedValue(false);
    leaveCutMode.mockResolvedValueOnce(false);
    setup();

    await grantLock();

    expect(toast.error).toHaveBeenCalledWith(
      'Could not load cuts. Stop cutting and try again once reconnected.'
    );
  });

  it('does not save from an editor which has gone', async () => {
    const save = vi.spyOn(useScriptStore(), 'saveCuts');
    const cuts = setup();
    await grantLock();
    cuts.cutLinePart(5);

    scope.stop();

    expect(await cuts.saveCuts()).toBe(false);
    expect(save).not.toHaveBeenCalled();
  });

  it('waits for a save started by an earlier editor before loading', async () => {
    const finishPut = holdPut();
    const earlierSave = useScriptStore().saveCuts([1, 2]);
    lockHeld.value = true;
    const cuts = setup();
    await flushPromises();

    expect(useScriptStore().getCuts).not.toHaveBeenCalled();
    expect(cuts.cutsReady.value).toBe(false);
    expect(toast.info).toHaveBeenCalledWith('Waiting for an earlier cuts save to finish…');

    serverCuts = [1, 2];
    finishPut();
    await earlierSave;
    await flushPromises();

    expect(cuts.linePartCuts.value).toEqual([1, 2]);
    expect(cuts.cutsChanged.value).toBe(false);
  });

  it('does not hold up the display while a save is running, and updates afterwards', async () => {
    useScriptConfigStore().setCutMode(false);
    const finishPut = holdPut();
    useScriptStore().cuts = [1];
    const save = useScriptStore().saveCuts([1, 2]);
    const cuts = setup();

    await cuts.loadForDisplay();
    expect(cuts.linePartCuts.value).toEqual([1]);

    serverCuts = [1, 2];
    finishPut();
    await save;
    await flushPromises();

    expect(cuts.linePartCuts.value).toEqual([1, 2]);
    expect(useScriptStore().isCutSavePending()).toBe(false);
  });

  it('tells the user when the cuts cannot be loaded for display', async () => {
    useScriptConfigStore().setCutMode(false);
    vi.mocked(useScriptStore().getCuts).mockResolvedValue(false);
    const cuts = setup();

    await cuts.loadForDisplay();

    expect(toast.error).toHaveBeenCalledWith('Could not load cuts — try refreshing the page');
    expect(cuts.cutsReady.value).toBe(false);
  });

  it('warns about unsaved cuts, but not once they are discarded', async () => {
    const editing = setup();
    await grantLock();
    expect(editing.unsavedCutsWarning()).toBeNull();

    editing.cutLinePart(2);
    expect(editing.unsavedCutsWarning()).toContain('unsaved script cuts');

    editing.resetCuts();
    expect(editing.unsavedCutsWarning()).toBeNull();
  });

  it('warns while a save is running, even once nothing differs from the stored cuts', async () => {
    const editing = setup();
    await grantLock();
    const finishPut = holdPut();
    editing.cutLinePart(2);
    const saving = editing.saveCuts();
    editing.cutLinePart(2);

    expect(editing.unsavedCutsWarning()).toContain('still saving');

    finishPut();
    await saving;
  });
});
