import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { toast } from '@/js/toast';
import type { CueType } from '@/types/api/cues';
import { useScriptStore } from './script';
import { useShowStore } from './show';

vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

function cueType(id: number, prefix: string): CueType {
  return { id, show_id: 1, prefix, description: null, colour: '#ffd23f' };
}

const ok = (body: unknown = {}) => ({ ok: true, json: async () => body }) as Response;
const bad = () => ({ ok: false, json: async () => ({}) }) as Response;

describe('show store cue types', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each([
    ['addCueType', (s: ReturnType<typeof useShowStore>) => s.addCueType({ prefix: 'LX' }), 'POST'],
    [
      'updateCueType',
      (s: ReturnType<typeof useShowStore>) => s.updateCueType({ id: 1, prefix: 'LX' }),
      'PATCH',
    ],
    ['deleteCueType', (s: ReturnType<typeof useShowStore>) => s.deleteCueType(1), 'DELETE'],
  ])('%s sends a %s request and reports success', async (_name, act, method) => {
    const store = useShowStore();
    fetchMock
      .mockResolvedValueOnce(ok())
      .mockResolvedValueOnce(ok({ cue_types: [cueType(1, 'LX')] }));

    expect(await act(store)).toBe(true);

    expect(fetchMock.mock.calls[0][1].method).toBe(method);
    expect(store.cueTypes).toEqual([cueType(1, 'LX')]);
    expect(toast.success).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['addCueType', (s: ReturnType<typeof useShowStore>) => s.addCueType({ prefix: 'LX' })],
    ['updateCueType', (s: ReturnType<typeof useShowStore>) => s.updateCueType({ id: 1 })],
    ['deleteCueType', (s: ReturnType<typeof useShowStore>) => s.deleteCueType(1)],
  ])('%s reports a refused request as false, with an error toast', async (_name, act) => {
    fetchMock.mockResolvedValueOnce(bad());

    expect(await act(useShowStore())).toBe(false);

    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.success).not.toHaveBeenCalled();
  });

  it.each([
    ['addCueType', (s: ReturnType<typeof useShowStore>) => s.addCueType({ prefix: 'LX' })],
    ['updateCueType', (s: ReturnType<typeof useShowStore>) => s.updateCueType({ id: 1 })],
    ['deleteCueType', (s: ReturnType<typeof useShowStore>) => s.deleteCueType(1)],
  ])(
    '%s reports a request that could not be sent as false instead of rejecting',
    async (_n, act) => {
      fetchMock.mockRejectedValueOnce(new Error('offline'));

      expect(await act(useShowStore())).toBe(false);
      expect(toast.error).toHaveBeenCalledTimes(1);
    }
  );

  it('addCueType can skip its success toast, for callers that report once', async () => {
    const store = useShowStore();
    fetchMock.mockResolvedValueOnce(ok()).mockResolvedValueOnce(ok({ cue_types: [] }));

    expect(await store.addCueType({ prefix: 'LX' }, { quiet: true })).toBe(true);

    expect(toast.success).not.toHaveBeenCalled();
  });

  it('addCueType still toasts a failure when quiet', async () => {
    fetchMock.mockResolvedValueOnce(bad());

    expect(await useShowStore().addCueType({ prefix: 'LX' }, { quiet: true })).toBe(false);

    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it('reloads the cues when a cue type has gone, as its cues went with it', async () => {
    const store = useShowStore();
    const scriptStore = useScriptStore();
    store.cueTypes = [cueType(1, 'LX'), cueType(2, 'SND')];
    scriptStore.cuesLoaded = true;
    const loadCues = vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
    fetchMock.mockResolvedValueOnce(ok({ cue_types: [cueType(1, 'LX')] }));

    await store.getCueTypes();

    expect(loadCues).toHaveBeenCalledTimes(1);
  });

  it('does not reload the cues when no cue type has gone', async () => {
    const store = useShowStore();
    const scriptStore = useScriptStore();
    store.cueTypes = [cueType(1, 'LX')];
    scriptStore.cuesLoaded = true;
    const loadCues = vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
    fetchMock.mockResolvedValueOnce(ok({ cue_types: [cueType(1, 'LX'), cueType(2, 'SND')] }));

    await store.getCueTypes();

    expect(loadCues).not.toHaveBeenCalled();
  });

  it('does not load cues that were never loaded', async () => {
    const store = useShowStore();
    const scriptStore = useScriptStore();
    store.cueTypes = [cueType(1, 'LX')];
    const loadCues = vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
    fetchMock.mockResolvedValueOnce(ok({ cue_types: [] }));

    await store.getCueTypes();

    expect(loadCues).not.toHaveBeenCalled();
  });
});
