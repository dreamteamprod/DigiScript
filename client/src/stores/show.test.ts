import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { toast } from '@/js/toast';
import type { CueType } from '@/types/api/cues';
import { useScriptStore } from './script';
import { useShowStore } from './show';
import { useSystemStore } from './system';
import { loopedActs, loopedScenes } from '@/js/chainTestUtils';

vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

type Store = ReturnType<typeof useShowStore>;

function cueType(id: number, prefix: string): CueType {
  return { id, show_id: 1, prefix, description: null, colour: '#ffd23f' };
}

const ok = (body: unknown = {}) => ({ ok: true, json: async () => body }) as Response;
const bad = () => ({ ok: false, json: async () => ({}) }) as Response;
const LIST = '/api/v1/show/cues/types';

const MUTATIONS: [string, (s: Store) => Promise<boolean>, string, string, unknown][] = [
  [
    'addCueType',
    (s) => s.addCueType({ prefix: 'LX', colour: '#fff' }),
    'POST',
    LIST,
    { prefix: 'LX', colour: '#fff' },
  ],
  [
    'updateCueType',
    (s) => s.updateCueType({ id: 1, prefix: 'LX' }),
    'PATCH',
    LIST,
    { id: 1, prefix: 'LX' },
  ],
  ['deleteCueType', (s) => s.deleteCueType(7), 'DELETE', `${LIST}?id=7`, undefined],
];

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

  describe.each(MUTATIONS)('%s', (_name, act, method, url, body) => {
    it(`sends a ${method} to ${url} with the right body, then refreshes and reports success`, async () => {
      const store = useShowStore();
      fetchMock
        .mockResolvedValueOnce(ok())
        .mockResolvedValueOnce(ok({ cue_types: [cueType(1, 'LX')] }));

      expect(await act(store)).toBe(true);

      const [sentUrl, init] = fetchMock.mock.calls[0];
      expect(sentUrl).toContain(url);
      expect(init.method).toBe(method);
      expect(init.body === undefined ? undefined : JSON.parse(init.body)).toEqual(body);
      expect(fetchMock.mock.calls[1][0]).toContain(LIST);
      expect(store.cueTypes).toEqual([cueType(1, 'LX')]);
      expect(toast.success).toHaveBeenCalledTimes(1);
      expect(toast.warning).not.toHaveBeenCalled();
    });

    it('reports a refused request as false, with an error toast and no refresh', async () => {
      fetchMock.mockResolvedValueOnce(bad());

      expect(await act(useShowStore())).toBe(false);

      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(toast.error).toHaveBeenCalledTimes(1);
      expect(toast.success).not.toHaveBeenCalled();
    });

    it('reports a request that could not be sent as false instead of rejecting', async () => {
      fetchMock.mockRejectedValueOnce(new Error('offline'));

      expect(await act(useShowStore())).toBe(false);

      expect(toast.error).toHaveBeenCalledTimes(1);
    });

    it.each([
      ['the refresh is refused', () => fetchMock.mockResolvedValueOnce(bad())],
      ['the refresh cannot be sent', () => fetchMock.mockRejectedValueOnce(new Error('offline'))],
    ])(
      'still reports success, with a warning, when the change saved but %s',
      async (_why, failRefresh) => {
        fetchMock.mockResolvedValueOnce(ok());
        failRefresh();

        expect(await act(useShowStore())).toBe(true);

        expect(toast.error).not.toHaveBeenCalled();
        expect(toast.success).toHaveBeenCalledTimes(1);
        expect(toast.warning).toHaveBeenCalledTimes(1);
      }
    );
  });

  it('addCueType can leave the toast and the refresh to its caller', async () => {
    const store = useShowStore();
    fetchMock.mockResolvedValueOnce(ok());

    expect(await store.addCueType({ prefix: 'LX' }, { quiet: true })).toBe(true);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('addCueType still toasts a failure when quiet', async () => {
    fetchMock.mockResolvedValueOnce(bad());

    expect(await useShowStore().addCueType({ prefix: 'LX' }, { quiet: true })).toBe(false);

    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  describe('getCueTypes', () => {
    it('reports whether it worked, and never rejects', async () => {
      const store = useShowStore();
      fetchMock.mockResolvedValueOnce(ok({ cue_types: [] }));
      expect(await store.getCueTypes()).toBe(true);

      fetchMock.mockResolvedValueOnce(bad());
      expect(await store.getCueTypes()).toBe(false);

      fetchMock.mockRejectedValueOnce(new Error('offline'));
      expect(await store.getCueTypes()).toBe(false);
    });

    it('notes that the cue types have arrived, even when there are none', async () => {
      const store = useShowStore();
      expect(store.cueTypesLoaded).toBe(false);
      fetchMock.mockResolvedValueOnce(bad());
      await store.getCueTypes();
      expect(store.cueTypesLoaded).toBe(false);

      fetchMock.mockResolvedValueOnce(ok({ cue_types: [] }));
      await store.getCueTypes();

      expect(store.cueTypesLoaded).toBe(true);
    });

    it.each([
      ['no list', {}],
      ['a list that is not an array', { cue_types: 'LX' }],
      ['no body', null],
    ])('treats a reply with %s as a failure and keeps what it had', async (_what, body) => {
      const store = useShowStore();
      store.cueTypes = [cueType(1, 'LX')];
      fetchMock.mockResolvedValueOnce(ok(body));

      expect(await store.getCueTypes()).toBe(false);

      expect(store.cueTypes).toEqual([cueType(1, 'LX')]);
      expect(store.cueTypesLoaded).toBe(false);
    });

    it('keeps the cue types it had when it fails', async () => {
      const store = useShowStore();
      store.cueTypes = [cueType(1, 'LX')];
      fetchMock.mockRejectedValueOnce(new Error('offline'));

      await store.getCueTypes();

      expect(store.cueTypes).toEqual([cueType(1, 'LX')]);
    });

    function withCues() {
      const store = useShowStore();
      const scriptStore = useScriptStore();
      store.cueTypes = [cueType(1, 'LX'), cueType(2, 'SND')];
      scriptStore.cuesLoaded = true;
      return { store, scriptStore };
    }

    it('reloads the cues when a cue type has gone, as its cues went with it', async () => {
      const { store, scriptStore } = withCues();
      const loadCues = vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
      fetchMock.mockResolvedValueOnce(ok({ cue_types: [cueType(1, 'LX')] }));

      await store.getCueTypes();

      expect(loadCues).toHaveBeenCalledTimes(1);
      expect(scriptStore.cuesLoaded).toBe(true);
      expect(toast.error).not.toHaveBeenCalled();
    });

    it('stops treating the cues as loaded, and says so, when they cannot be reloaded', async () => {
      const { store, scriptStore } = withCues();
      vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(false);
      fetchMock.mockResolvedValueOnce(ok({ cue_types: [cueType(1, 'LX')] }));

      expect(await store.getCueTypes()).toBe(true);

      expect(scriptStore.cuesLoaded).toBe(false);
      expect(toast.error).toHaveBeenCalledTimes(1);
      expect(store.cueTypes).toEqual([cueType(1, 'LX')]);
    });

    it('does not reload the cues when no cue type has gone', async () => {
      const { store, scriptStore } = withCues();
      const loadCues = vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
      fetchMock.mockResolvedValueOnce(
        ok({ cue_types: [cueType(1, 'LX'), cueType(2, 'SND'), cueType(3, 'FLY')] })
      );

      await store.getCueTypes();

      expect(loadCues).not.toHaveBeenCalled();
    });

    it('does not load cues that were never loaded', async () => {
      const { store, scriptStore } = withCues();
      scriptStore.cuesLoaded = false;
      const loadCues = vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
      fetchMock.mockResolvedValueOnce(ok({ cue_types: [] }));

      await store.getCueTypes();

      expect(loadCues).not.toHaveBeenCalled();
    });
  });
});

describe('show store: updateSessionTags', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('says so, and rejects, when the server cannot be reached', async () => {
    setActivePinia(createPinia());
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
    const error = vi.spyOn(toast, 'error').mockImplementation(() => ({ dismiss: () => {} }));

    await expect(useShowStore().updateSessionTags({ sessionId: 1, tagIds: [] })).rejects.toThrow(
      'offline'
    );

    expect(error).toHaveBeenCalledWith('Unable to update session tags');
    error.mockRestore();
  });
});

describe('show store: getShowSessionData', () => {
  const reply = (current_session: unknown) =>
    ok({ sessions: [], current_session, current_interval: null });

  beforeEach(() => setActivePinia(createPinia()));
  afterEach(() => vi.unstubAllGlobals());

  it('keeps the newer answer when an older one arrives after it', async () => {
    let answerFirst: (response: Response) => void = () => {};
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockImplementationOnce(() => new Promise<Response>((resolve) => (answerFirst = resolve)))
        .mockResolvedValueOnce(reply(null))
    );
    const store = useShowStore();

    const first = store.getShowSessionData();
    await store.getShowSessionData();
    answerFirst(reply({ id: 1 }));

    expect(await first).toBe(true);
    expect(store.currentSession).toBeNull();
  });

  it('takes "no show loaded" to mean that no session is running', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 400 }));
    const store = useShowStore();
    store.currentSession = { id: 1 } as never;

    expect(await store.getShowSessionData()).toBe(true);
    expect(store.currentSession).toBeNull();
  });
});

describe('show store revision change', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it.each([
    ['the revisions load', () => Promise.resolve(true)],
    ['the revisions cannot be fetched', () => Promise.reject(new TypeError('offline'))],
  ])('reloads what belongs to the old revision when %s', async (_name, fetched) => {
    const showStore = useShowStore();
    vi.spyOn(showStore, 'getScriptRevisions').mockImplementation(fetched);
    const reload = vi.spyOn(useScriptStore(), 'reloadRevisionData').mockResolvedValue();

    await showStore.scriptRevisionChanged();

    expect(reload).toHaveBeenCalled();
  });
});

describe('show store orderedScenes', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('lists each scene once when the act and scene chains loop', () => {
    const acts = loopedActs();
    acts[0].first_scene = 11;
    const store = useShowStore();
    useSystemStore().currentShow = { id: 1, first_act_id: 1 } as never;
    store.actList = acts;
    store.sceneList = loopedScenes();

    expect(store.orderedScenes.map((s) => s.id)).toEqual([11, 12, 13]);
  });
});
