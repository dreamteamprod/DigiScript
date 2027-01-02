import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import log from 'loglevel';
import type { ScriptLine } from '@/types/api/script';
import type { Cue } from '@/types/api/cues';
import { toast } from '@/js/toast';
import { useScriptStore } from './script';
import { useScriptConfigStore } from './scriptConfig';
import { useWebSocketStore } from './websocket';
import { getEventChannel, resetEventChannels } from '@/js/eventChannel';

vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));

function makeLine(id: number): ScriptLine {
  return {
    id,
    act_id: 1,
    scene_id: 1,
    page: 1,
    line_type: 1,
    stage_direction_style_id: null,
    line_parts: [],
  };
}

function makeCue(id: number, cueTypeId: number, linePosition: number | null = 0): Cue {
  return {
    id,
    cue_type_id: cueTypeId,
    ident: String(id),
    group_id: null,
    sort_order: null,
    line_position: linePosition,
  };
}

describe('script store cue tracking getters', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('builds a line order index across pages', () => {
    const store = useScriptStore();
    store.script = {
      '1': [makeLine(10), makeLine(11)],
      '2': [makeLine(20)],
    };

    const index = store.lineOrderIndex;

    expect(index.get(10)).toEqual({ page: 1, index: 0 });
    expect(index.get(11)).toEqual({ page: 1, index: 1 });
    expect(index.get(20)).toEqual({ page: 2, index: 0 });
  });

  it('returns the last cue per cue type at or before the given position', () => {
    const store = useScriptStore();
    store.script = {
      '1': [makeLine(10), makeLine(11)],
      '2': [makeLine(20), makeLine(21)],
    };
    store.cues = {
      '10': [makeCue(1, 100), makeCue(2, 200)],
      '11': [makeCue(3, 100)],
      '20': [makeCue(4, 200)],
      '21': [makeCue(5, 100)],
    };

    // Position at page 1, line index 1 (line 11): cue type 100 -> cue 3, type 200 -> cue 2
    const atLine11 = store.lastCuePerTypeAt(1, 1);
    expect(atLine11[100].id).toBe(3);
    expect(atLine11[200].id).toBe(2);

    // Position at page 2, line index 0 (line 20): type 100 still cue 3 (last passed), type 200 -> cue 4
    const atLine20 = store.lastCuePerTypeAt(2, 0);
    expect(atLine20[100].id).toBe(3);
    expect(atLine20[200].id).toBe(4);

    // Position at page 2, line index 1 (line 21): type 100 -> cue 5 (overtakes cue 3)
    const atLine21 = store.lastCuePerTypeAt(2, 1);
    expect(atLine21[100].id).toBe(5);
    expect(atLine21[200].id).toBe(4);
  });

  it('ignores cues on lines not yet in the line order index', () => {
    const store = useScriptStore();
    store.script = { '1': [makeLine(10)] };
    store.cues = { '999': [makeCue(1, 100)] };

    const result = store.lastCuePerTypeAt(1, 0);

    expect(result).toEqual({});
  });

  it('breaks ties on the same line using line_position', () => {
    const store = useScriptStore();
    store.script = { '1': [makeLine(10)] };
    store.cues = {
      '10': [makeCue(1, 100, 0), makeCue(2, 100, 5)],
    };

    const result = store.lastCuePerTypeAt(1, 0);

    expect(result[100].id).toBe(2);
  });
});

describe('script store saveCuts', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.mocked(toast.error).mockClear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('resolves false and toasts when the request is rejected', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));

    await expect(useScriptStore().saveCuts([1])).resolves.toBe(false);
    expect(toast.error).toHaveBeenCalledWith('Unable to save script cuts');
  });

  it('resolves false and toasts on a non-OK response', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));

    await expect(useScriptStore().saveCuts([1])).resolves.toBe(false);
    expect(toast.error).toHaveBeenCalledWith('Unable to save script cuts');
  });

  it.each([
    ['is rejected', () => Promise.resolve(false)],
    ['cannot reach the server', () => Promise.reject(new Error('refresh failed'))],
  ])('keeps the saved cuts, with a warning, when the refresh %s', async (_, refresh) => {
    const store = useScriptStore();
    store.cuts = [7];
    vi.mocked(toast.success).mockClear();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    vi.spyOn(store, 'getCuts').mockImplementation(refresh);

    await expect(store.saveCuts([1])).resolves.toBe(true);
    expect(store.cuts).toEqual([1]);
    expect(toast.warning).toHaveBeenCalledWith('Script cuts saved, but could not be refreshed');
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });

  // The editor passes the array it goes on changing while the save is in flight
  it('keeps only what was sent when the cuts change before the refresh fails', async () => {
    const store = useScriptStore();
    const editing = [1];
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchMock);
    vi.spyOn(store, 'getCuts').mockImplementation(async () => {
      editing.push(2);
      return false;
    });

    await store.saveCuts(editing);

    expect(fetchMock.mock.calls[0]![1].body).toBe('{"cuts":[1]}');
    expect(store.cuts).toEqual([1]);
  });

  it('stays pending when an earlier save finishes before a later one', async () => {
    const puts: ((response: { ok: boolean }) => void)[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise((resolve) => puts.push(resolve)))
    );
    const store = useScriptStore();
    vi.spyOn(store, 'getCuts').mockResolvedValue(true);
    const earlier = store.saveCuts([1]);
    const later = store.saveCuts([2]);

    puts[0]!({ ok: true });
    await earlier;
    expect(store.isCutSavePending()).toBe(true);

    puts[1]!({ ok: true });
    await later;
    expect(store.isCutSavePending()).toBe(false);
  });

  it('resolves true on success', async () => {
    const store = useScriptStore();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }));
    vi.spyOn(store, 'getCuts').mockResolvedValue(true);

    await expect(store.saveCuts([1])).resolves.toBe(true);
  });
});

describe('script store getCuts', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('ignores a slow response which arrives after a newer one', async () => {
    const responses: ((response: Response) => void)[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>((resolve) => responses.push(resolve)))
    );
    const store = useScriptStore();
    const reply = (cuts: number[]) => new Response(JSON.stringify({ cuts }), { status: 200 });
    const older = store.getCuts();
    const newer = store.getCuts();

    responses[1]!(reply([2]));
    await newer;
    responses[0]!(reply([1]));
    await older;

    expect(store.cuts).toEqual([2]);
  });

  it('keeps saved cuts which could not be reloaded over an earlier slow response', async () => {
    let finishOlder: (response: Response) => void = () => {};
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockImplementationOnce(() => new Promise<Response>((resolve) => (finishOlder = resolve)))
        .mockResolvedValueOnce(new Response(null, { status: 200 }))
        .mockResolvedValueOnce(new Response(null, { status: 500 }))
    );
    const store = useScriptStore();
    const older = store.getCuts();

    await store.saveCuts([2]);
    finishOlder(new Response(JSON.stringify({ cuts: [1] }), { status: 200 }));
    await older;

    expect(store.cuts).toEqual([2]);
  });

  it('applies responses which arrive in the order they were requested', async () => {
    const responses: ((response: Response) => void)[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>((resolve) => responses.push(resolve)))
    );
    const store = useScriptStore();
    const older = store.getCuts();
    const newer = store.getCuts();

    responses[0]!(new Response(JSON.stringify({ cuts: [1] }), { status: 200 }));
    await older;
    expect(store.cuts).toEqual([1]);

    responses[1]!(new Response(JSON.stringify({ cuts: [2] }), { status: 200 }));
    await newer;
    expect(store.cuts).toEqual([2]);
  });
});

describe('script store cue loading and results', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.mocked(toast.success).mockClear();
    vi.mocked(toast.error).mockClear();
    vi.mocked(toast.warning).mockClear();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function stubFetch(handler: (url: string, init?: RequestInit) => unknown) {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => handler(url, init));
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }
  const ok = (body: unknown) => ({ ok: true, json: async () => body });
  const failed = { ok: false, json: async () => ({}) };
  const cuesBody = { cues: {}, cue_groups: [], line_positions: {} };
  const isCuesRead = (url: string, init?: RequestInit) =>
    /\/show\/cues$/.test(url) && (init?.method ?? 'GET') === 'GET';

  it('loadCues keeps line_positions and reports success', async () => {
    stubFetch(() =>
      ok({
        cues: {},
        cue_groups: [],
        line_positions: { '5': { page: 2, index: 1, act_id: 1, scene_id: 1 } },
      })
    );
    const store = useScriptStore();

    expect(await store.loadCues()).toBe(true);
    expect(store.linePositions['5']).toEqual({ page: 2, index: 1, act_id: 1, scene_id: 1 });
  });

  it('loadCues copes with a server that sends no line_positions', async () => {
    stubFetch(() => ok({ cues: {}, cue_groups: [] }));
    const store = useScriptStore();
    store.linePositions = { '1': { page: 1, index: 0, act_id: 1, scene_id: 1 } };

    await store.loadCues();

    expect(store.linePositions).toEqual({});
  });

  it('loadCues reports failure and keeps what it had, for a bad status and for a rejected request', async () => {
    const store = useScriptStore();
    store.linePositions = { '1': { page: 1, index: 0, act_id: 1, scene_id: 1 } };

    stubFetch(() => failed);
    expect(await store.loadCues()).toBe(false);

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(store.loadCues()).resolves.toBe(false);

    expect(Object.keys(store.linePositions)).toEqual(['1']);
    expect(store.cuesLoaded).toBe(false);
  });

  it('an empty result still counts as loaded', async () => {
    stubFetch(() => ok({ cues: {}, cue_groups: [], line_positions: {} }));
    const store = useScriptStore();
    expect(store.cuesLoaded).toBe(false);

    await store.loadCues();

    expect(store.cuesLoaded).toBe(true);
  });

  it('loadScriptPage resolves true when loaded, false (never rejects) when not', async () => {
    const store = useScriptStore();
    stubFetch(() => ok({ page: 3, lines: [{ id: 1 }] }));
    await expect(store.loadScriptPage(3)).resolves.toBe(true);
    expect(store.script['3']).toEqual([{ id: 1 }]);

    stubFetch(() => failed);
    await expect(store.loadScriptPage(4)).resolves.toBe(false);

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(store.loadScriptPage(5)).resolves.toBe(false);
    expect(store.script['4']).toBeUndefined();
  });

  it('a partial load marks a damaged page, and a strict load then drops its lines', async () => {
    const store = useScriptStore();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ page: 2, lines: [{ id: 1 }], incomplete: true }),
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(store.loadScriptPage(2, { partial: true })).resolves.toBe(true);
    expect(fetchMock.mock.calls[0][0]).toContain('page=2&partial=true');
    expect(store.incompletePages).toEqual([2]);

    stubFetch(() => failed);
    await expect(store.loadScriptPage(2)).resolves.toBe(false);
    expect(store.script['2']).toBeUndefined();
    expect(store.incompletePages).toEqual([]);
  });

  it('a refused page is dropped, and listed as damaged only if its line order is why', async () => {
    const store = useScriptStore();
    stubFetch(() => ok({ page: 2, lines: [{ id: 1 }] }));
    await store.loadScriptPage(2);

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 400,
        json: async () => ({ message: 'broken', broken_page: 2 }),
      })
    );
    await expect(store.loadScriptPage(2)).resolves.toBe(false);
    expect(store.script['2']).toBeUndefined();
    expect(store.damagedPages).toEqual([2]);

    stubFetch(() => ok({ page: 2, lines: [{ id: 1 }] }));
    await store.loadScriptPage(2);
    expect(store.damagedPages).toEqual([]);
  });

  it('a revision change reloads the pages held, keeping nothing a reload cannot fetch', async () => {
    const store = useScriptStore();
    const config = useScriptConfigStore();
    store.script = { '1': [makeLine(1)], '2': [makeLine(2)] };
    config.addPage(2, [makeLine(2)]);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        url.includes('page=1')
          ? { ok: true, json: async () => ({ page: 1, lines: [{ id: 9 }] }) }
          : { ok: false, status: 500 }
      )
    );

    await store.reloadPages();

    expect(store.script).toEqual({ '1': [{ id: 9 }] });
    expect(config.tmpScript['2']).toBeUndefined();
  });

  const respond = (status: number, body: object = {}) =>
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: status === 200, status, json: async () => body })
    );
  const damaged = () => respond(400, { broken_page: 1 });
  const sound = (id: number) => respond(200, { page: 1, lines: [makeLine(id)] });

  it('a page damaged in one revision is fetched again from the next', async () => {
    const store = useScriptStore();
    sound(1);
    await store.loadScriptPage(1);

    damaged();
    await store.reloadPages();
    expect(store.failedPages).toEqual([1]);

    sound(2);
    await store.reloadPages();
    expect(store.script['1']).toEqual([makeLine(2)]);
    expect(store.failedPages).toEqual([]);
  });

  it('a revision change reloads the editor copy, but not under its own unsaved changes', async () => {
    const store = useScriptStore();
    const config = useScriptConfigStore();
    config.addPage(1, [makeLine(1)]);
    sound(2);

    await store.reloadPages();
    expect(config.tmpScript['1']).toEqual([makeLine(2)]);

    useWebSocketStore().internalUUID = 'me';
    config.setEditStatus({ canRequestEdit: false, currentEditor: 'me' });
    sound(3);
    await store.reloadPages();
    expect(config.tmpScript['1']).toEqual([makeLine(2)]);
  });

  it.each([
    ['a server error keeps the editor copy', () => respond(500), null, true],
    ['a damaged page drops a viewer copy', damaged, null, false],
    ['a damaged page keeps the copy being edited', damaged, 'me', true],
  ])('after another save, %s', async (_name, fail, currentEditor, kept) => {
    const store = useScriptStore();
    const config = useScriptConfigStore();
    useWebSocketStore().internalUUID = 'me';
    config.setEditStatus({ canRequestEdit: false, currentEditor });
    store.script = { '1': [makeLine(1)] };
    config.addPage(1, [makeLine(1)]);
    fail();

    await store.scriptPageChanged({ page: 1 });

    expect(config.tmpScript['1']).toEqual(kept ? [makeLine(1)] : undefined);
    // Only a refusal says the stored lines are out of date
    if (kept && currentEditor === null) expect(store.script['1']).toEqual([makeLine(1)]);
  });

  it('a revision change also refreshes cues, cuts and the page count', async () => {
    const store = useScriptStore();
    store.cuesLoaded = true;
    const cues = vi.spyOn(store, 'loadCues').mockRejectedValue(new TypeError('offline'));
    const cuts = vi.spyOn(store, 'getCuts').mockResolvedValue(true);
    const maxPage = vi.spyOn(store, 'getMaxPage').mockResolvedValue(true);

    await store.reloadRevisionData();

    expect(cues).toHaveBeenCalled();
    expect(cuts).toHaveBeenCalled();
    expect(maxPage).toHaveBeenCalled();
  });

  it('a page which fails offline is listed until a later load succeeds', async () => {
    const store = useScriptStore();
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
    await store.loadScriptPage(1);
    expect(store.failedPages).toEqual([1]);

    sound(1);
    await store.loadScriptPage(1);
    expect(store.failedPages).toEqual([]);
  });

  it('a save elsewhere fetches a failed page again', async () => {
    const store = useScriptStore();
    store.failedPages = [1];
    sound(4);

    await store.scriptPageChanged({ page: 1 });

    expect(store.script['1']).toEqual([makeLine(4)]);
  });

  it.each([
    ['refused', () => Promise.resolve(false), 1],
    ['unreachable', () => Promise.reject(new TypeError('offline')), 1],
    ['fetched', () => Promise.resolve(true), 0],
  ])('after a revision change, cuts which are %s toast %i times', async (_name, cuts, times) => {
    const store = useScriptStore();
    vi.mocked(toast.error).mockClear();
    vi.spyOn(store, 'getCuts').mockImplementation(cuts);
    vi.spyOn(store, 'getMaxPage').mockResolvedValue(true);

    await store.reloadRevisionData();

    expect(toast.error).toHaveBeenCalledTimes(times);
  });

  it('a failed strict load keeps the lines of a sound page', async () => {
    const store = useScriptStore();
    stubFetch(() => ok({ page: 2, lines: [{ id: 1 }] }));
    await store.loadScriptPage(2);

    stubFetch(() => failed);
    await store.loadScriptPage(2);

    expect(store.script['2']).toEqual([{ id: 1 }]);
  });

  // [action, payload, method, URL matcher, expected body (null for a DELETE)]
  it.each([
    ['addNewCue', { cueType: 1, ident: '1', lineId: 2 }, 'POST', /\/show\/cues$/, true],
    ['editCue', { cueId: 3, cueType: 1, ident: '1', lineId: 2 }, 'PATCH', /\/show\/cues$/, true],
    ['deleteCue', { cueId: 3, lineId: 2 }, 'DELETE', /\/show\/cues\?cueId=3&lineId=2$/, false],
    [
      'addCueGroup',
      { cueTypeId: 1, lineId: 2, cues: [{ ident: '1', sortOrder: 0 }] },
      'POST',
      /\/show\/cues\/groups$/,
      true,
    ],
    [
      'editCueGroup',
      { groupId: 4, lineId: 2, cues: [{ ident: '1', sortOrder: 0 }] },
      'PATCH',
      /\/show\/cues\/groups$/,
      true,
    ],
    [
      'deleteCueGroup',
      { groupId: 4, lineId: 2 },
      'DELETE',
      /\/show\/cues\/groups\?groupId=4&lineId=2$/,
      false,
    ],
  ] as const)(
    '%s sends the right request, reloads, and reports success',
    async (action, payload, method, urlPattern, hasBody) => {
      const store = useScriptStore();
      const call = (store as unknown as Record<string, (p: unknown) => Promise<boolean>>)[action];
      const fetchMock = stubFetch((url, init) => (isCuesRead(url, init) ? ok(cuesBody) : ok({})));

      await expect(call(payload)).resolves.toBe(true);

      const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      expect(url).toMatch(urlPattern);
      expect(init.method).toBe(method);
      if (hasBody) expect(JSON.parse(init.body as string)).toEqual(payload);
      // The cues are read again afterwards, and the person is told it worked.
      expect(fetchMock.mock.calls.some(([u, i]) => isCuesRead(String(u), i))).toBe(true);
      expect(toast.success).toHaveBeenCalledTimes(1);
      expect(toast.error).not.toHaveBeenCalled();
    }
  );

  it.each([
    ['addNewCue', { cueType: 1, ident: '1', lineId: 2 }],
    ['editCue', { cueId: 3, cueType: 1, ident: '1', lineId: 2 }],
    ['deleteCue', { cueId: 3, lineId: 2 }],
    ['addCueGroup', { cueTypeId: 1, lineId: 2, cues: [{ ident: '1', sortOrder: 0 }] }],
    ['editCueGroup', { groupId: 4, lineId: 2, cues: [{ ident: '1', sortOrder: 0 }] }],
    ['deleteCueGroup', { groupId: 4, lineId: 2 }],
  ] as const)(
    '%s reports failure, without reloading, when the server refuses or the request fails',
    async (action, payload) => {
      const store = useScriptStore();
      const call = (store as unknown as Record<string, (p: unknown) => Promise<boolean>>)[action];

      const fetchMock = stubFetch(() => failed);
      await expect(call(payload)).resolves.toBe(false);
      expect(fetchMock).toHaveBeenCalledTimes(1);

      vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
      await expect(call(payload)).resolves.toBe(false);

      expect(toast.error).toHaveBeenCalledTimes(2);
      expect(toast.success).not.toHaveBeenCalled();
    }
  );

  it.each([
    ['addNewCue', { cueType: 1, ident: '1', lineId: 2 }],
    ['editCue', { cueId: 3, cueType: 1, ident: '1', lineId: 2 }],
    ['deleteCue', { cueId: 3, lineId: 2 }],
    ['addCueGroup', { cueTypeId: 1, lineId: 2, cues: [{ ident: '1', sortOrder: 0 }] }],
    ['editCueGroup', { groupId: 4, lineId: 2, cues: [{ ident: '1', sortOrder: 0 }] }],
    ['deleteCueGroup', { groupId: 4, lineId: 2 }],
  ] as const)(
    '%s still reports success, with a warning, when the change is saved but the refresh fails',
    async (action, payload) => {
      const store = useScriptStore();
      const call = (store as unknown as Record<string, (p: unknown) => Promise<boolean>>)[action];
      // The write goes through; reading the cues back does not. Reporting this as a failure
      // would let the person retry, and a retried add creates a duplicate.
      stubFetch((url, init) => (isCuesRead(url, init) ? failed : ok({})));

      await expect(call(payload)).resolves.toBe(true);

      expect(toast.warning).toHaveBeenCalledTimes(1);
      expect(vi.mocked(toast.warning).mock.calls[0][0]).toContain('could not be refreshed');
      expect(toast.error).not.toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
    }
  );

  it('still reports success when the refresh request itself rejects', async () => {
    const store = useScriptStore();
    stubFetch((url, init) => {
      if (isCuesRead(url, init)) throw new TypeError('Failed to fetch');
      return ok({});
    });

    await expect(store.addNewCue({ cueType: 1, ident: '1', lineId: 2 })).resolves.toBe(true);
    expect(toast.warning).toHaveBeenCalledTimes(1);
  });

  it('records the replacements in a LOAD_CUES payload before the reload lands', async () => {
    const store = useScriptStore();
    let seenDuringFetch: number | null = null;
    stubFetch(() => {
      // The old ids are dropped by this reload, so the mapping must already be known.
      seenDuringFetch = store.replacementCueId(5);
      return ok(cuesBody);
    });

    await store.loadCues({ replaced_cues: { '5': 6 }, replaced_groups: { '9': 12 } });

    expect(seenDuringFetch).toBe(6);
    expect(store.replacementGroupId(9)).toBe(12);
  });

  it('treats a plain reload, and an empty LOAD_CUES payload, as replacing nothing', async () => {
    const store = useScriptStore();
    stubFetch(() => ok(cuesBody));

    await store.loadCues();
    await store.loadCues({});

    expect(store.replacementCueId(5)).toBe(5);
    expect(store.replacementGroupId(9)).toBe(9);
  });

  it('follows a record through successive replacements', () => {
    const store = useScriptStore();
    store.recordCueReplacements({ replaced_cues: { '5': 6 } });
    store.recordCueReplacements({ replaced_cues: { '6': 7 } });

    expect(store.replacementCueId(5)).toBe(7);
    expect(store.replacementCueId(6)).toBe(7);
    expect(store.replacementCueId(7)).toBe(7);
  });

  it('ignores malformed replacements, and says so', () => {
    const warn = vi.spyOn(log, 'warn').mockImplementation(() => {});
    const store = useScriptStore();

    store.recordCueReplacements({
      replaced_cues: {
        five: 6, // key is not an id
        '7': 'eight', // value is not an id
        '8': null,
        '9': '10', // a numeric string is not an id
        '11': 12.5, // nor is a float
      },
    });
    store.recordCueReplacements({ replaced_cues: [5, 6] }); // an array, not a map
    store.recordCueReplacements({ replaced_groups: 'nonsense' });

    for (const id of [7, 8, 9, 11, 0, 1]) expect(store.replacementCueId(id)).toBe(id);
    expect(store.replacementGroupId(5)).toBe(5);
    expect(store.replacedCueIds).toEqual({});
    expect(store.replacedGroupIds).toEqual({});
    expect(warn).toHaveBeenCalledTimes(7);
    warn.mockRestore();
  });

  it('records nothing, and does not complain, when the payload has no replacements', () => {
    const warn = vi.spyOn(log, 'warn').mockImplementation(() => {});
    const store = useScriptStore();

    for (const payload of [null, undefined, {}, { replaced_cues: {}, replaced_groups: {} }]) {
      store.recordCueReplacements(payload);
    }

    expect(store.replacedCueIds).toEqual({});
    expect(warn).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it('cannot loop on a cycle in the replacements', () => {
    const store = useScriptStore();
    store.recordCueReplacements({ replaced_cues: { '1': 2, '2': 1 } });

    expect(store.replacementCueId(1)).toBe(1);
    expect(store.replacementCueId(2)).toBe(2);
  });

  it('forgets every recorded replacement when cleared', () => {
    const store = useScriptStore();
    store.recordCueReplacements({ replaced_cues: { '5': 6 }, replaced_groups: { '9': 12 } });

    store.clearCueReplacements();

    expect(store.replacementCueId(5)).toBe(5);
    expect(store.replacementGroupId(9)).toBe(9);
  });

  it.each([
    [
      'editCue',
      (store: ReturnType<typeof useScriptStore>) =>
        store.editCue({ cueId: 5, cueType: 1, ident: '2', lineId: 3 }),
      { cue_id: 6, replaced_cues: { '5': 6 }, replaced_groups: {} },
      [6, 9],
    ],
    [
      'editCueGroup',
      (store: ReturnType<typeof useScriptStore>) =>
        store.editCueGroup({ groupId: 9, lineId: 3, cues: [{ id: 5, ident: '2', sortOrder: 0 }] }),
      { group_id: 12, replaced_cues: { '5': 6 }, replaced_groups: { '9': 12 } },
      [6, 12],
    ],
  ])(
    '%s records what the server replaced from the response, before reloading',
    async (_name, call, body, expected) => {
      const store = useScriptStore();
      let seenDuringFetch: number | null = null;
      stubFetch((url, init) => {
        if (isCuesRead(url, init)) {
          seenDuringFetch = store.replacementCueId(5);
          return ok(cuesBody);
        }
        return ok(body);
      });

      await expect(call(store)).resolves.toBe(true);

      const [cueId, groupId] = expected;
      expect(seenDuringFetch).toBe(6);
      expect(store.replacementCueId(5)).toBe(cueId);
      expect(store.replacementGroupId(9)).toBe(groupId);
    }
  );

  it('still succeeds when a change response has no readable body, and logs it', async () => {
    const warn = vi.spyOn(log, 'warn').mockImplementation(() => {});
    const store = useScriptStore();
    stubFetch((url, init) =>
      isCuesRead(url, init)
        ? ok(cuesBody)
        : {
            ok: true,
            json: async () => {
              throw new SyntaxError('Unexpected end of JSON input');
            },
          }
    );

    await expect(store.editCue({ cueId: 5, cueType: 1, ident: '2', lineId: 3 })).resolves.toBe(
      true
    );
    expect(store.replacementCueId(5)).toBe(5);
    expect(warn).toHaveBeenCalledWith(
      'Could not read cue replacements from response',
      expect.any(SyntaxError)
    );
    warn.mockRestore();
  });

  it('reloads cue positions when a script page changes, once cues have been loaded', async () => {
    const fetchMock = stubFetch((url) =>
      url.includes('/show/script?') ? ok({ page: 1, lines: [] }) : ok(cuesBody)
    );
    const store = useScriptStore();

    await store.scriptPageChanged({ page: 1 });
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith('/show/cues'))).toBe(false);

    // Loaded, even though no line has a cue: an empty result must not look like "not loaded".
    await store.loadCues();
    fetchMock.mockClear();
    await store.scriptPageChanged({ page: 1 });
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith('/show/cues'))).toBe(true);
  });
});

describe('script store page saving', () => {
  beforeEach(() => setActivePinia(createPinia()));
  afterEach(() => vi.unstubAllGlobals());

  const respond = (response: Response) =>
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => response)
    );

  it('passes on why the server rejected a page', async () => {
    respond(new Response(JSON.stringify({ message: 'Page 1 already has lines' }), { status: 409 }));

    await expect(useScriptStore().saveNewPage(1, [])).resolves.toEqual({
      ok: false,
      status: 409,
      message: 'Page 1 already has lines',
    });
  });

  it('explains a rejection which carries no message', async () => {
    respond(new Response('<html>Forbidden</html>', { status: 403 }));

    await expect(
      useScriptStore().saveChangedPage(1, { page: [], status: {} })
    ).resolves.toMatchObject({ message: 'You do not have permission to edit the script' });
  });

  describe('when the page changes on the server', () => {
    /** Page 1 loaded into the editor, with the server now holding line 2 instead of 1. */
    function loadEditorPage(currentEditor: string | null) {
      const store = useScriptStore();
      const config = useScriptConfigStore();
      useWebSocketStore().internalUUID = 'me';
      config.editStatus = { canRequestEdit: false, currentEditor };
      store.script['1'] = [makeLine(1)];
      config.addPage(1, store.getScriptPage(1));
      respond(new Response(JSON.stringify({ page: 1, lines: [makeLine(2)] })));
      return { store, config };
    }

    it('keeps the editor’s unsaved changes', async () => {
      const { store, config } = loadEditorPage('me');
      config.setLine(1, 0, { ...makeLine(1), act_id: 9 });

      await store.scriptPageChanged({ page: 1 });

      expect(config.getTmpPage(1)[0].act_id).toBe(9);
    });

    it('keeps a deletion the editor has not saved', async () => {
      const { store, config } = loadEditorPage('me');
      config.deleteLine(1, 0);

      await store.scriptPageChanged({ page: 1 });

      expect(config.getTmpPage(1)[0].id).toBe(1);
      expect(config.getDeletedLines(1)).toEqual([0]);
    });

    it.each([
      ['the editor has no changes', 'me'],
      ['this client is not the editor', 'someone-else'],
    ])('takes the new page when %s', async (_, currentEditor) => {
      const { store, config } = loadEditorPage(currentEditor);
      if (currentEditor !== 'me') config.setLine(1, 0, { ...makeLine(1), act_id: 9 });

      await store.scriptPageChanged({ page: 1 });

      expect(config.getTmpPage(1)[0].id).toBe(2);
    });
  });
});

describe('script store cue event channel', () => {
  const EPOCH = 'epoch-a';
  const snapshot = (version: number, revision = 1) => ({
    cues: {},
    cue_groups: [],
    line_positions: {},
    channel: 'cues',
    epoch: EPOCH,
    version,
    revision_id: revision,
  });
  const ok = (body: unknown) => ({ ok: true, json: async () => body });

  beforeEach(() => {
    setActivePinia(createPinia());
    resetEventChannels();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('adopts the snapshot position from a cue load, scoped to the revision', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ok(snapshot(3, 7)))
    );
    const store = useScriptStore();

    await store.loadCues();

    expect(store.cueSyncState).toBe('settled');
    expect(getEventChannel('cues').scope).toBe('7');
  });

  it('reports waiting when the snapshot is ahead of the events received', async () => {
    const bodies = [snapshot(1), snapshot(2)];
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ok(bodies.shift()))
    );
    const store = useScriptStore();

    await store.loadCues();
    await store.loadCues();

    expect(store.cueSyncState).toBe('waiting');
  });

  it('records replacements from an event, and drops those for another revision', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ok(snapshot(1, 1)))
    );
    const store = useScriptStore();
    await store.loadCues();
    const channel = getEventChannel('cues');

    const event = (version: number, scope: string, id: number) => ({
      epoch: EPOCH,
      version,
      action: 'LOAD_CUES',
      data: { replaced_cues: { [String(id)]: id + 1 } },
      scope,
    });
    channel.ingest(event(2, '1', 5));
    channel.ingest(event(3, '2', 8));

    expect(store.replacementCueId(5)).toBe(6);
    expect(store.replacementCueId(8)).toBe(8);
  });

  it('ignores events of other actions', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ok(snapshot(1)))
    );
    const store = useScriptStore();
    await store.loadCues();

    getEventChannel('cues').ingest({
      epoch: EPOCH,
      version: 2,
      action: 'SOMETHING_ELSE',
      data: { replaced_cues: { '5': 6 } },
      scope: '1',
    });

    expect(store.replacedCueIds).toEqual({});
  });

  it('ingests the event position from a change response, ahead of the reload', async () => {
    const reads = [snapshot(1), snapshot(2)];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) =>
        init?.method === 'PATCH'
          ? ok({
              cue_id: 6,
              replaced_cues: { '5': 6 },
              channel: 'cues',
              epoch: EPOCH,
              version: 2,
              scope: '1',
            })
          : ok(reads.shift())
      )
    );
    const store = useScriptStore();
    await store.loadCues();
    const scopes: unknown[] = [];
    getEventChannel('cues').onEvent((e) => scopes.push(e.scope));

    await store.editCue({ cueId: 5, cueType: 1, ident: '2', lineId: 3 });

    expect(scopes).toEqual(['1']);

    // Version 2 was heard from the response itself, so the reload to 2 leaves nothing missing.
    expect(store.cueSyncState).toBe('settled');
    expect(store.replacementCueId(5)).toBe(6);
  });

  it('does not put an older snapshot over a newer one when responses cross', async () => {
    const newer = { ...snapshot(3), cues: { '1': [{ id: 6 }] } };
    const older = { ...snapshot(2), cues: { '1': [{ id: 5 }] } };
    const bodies = [newer, older];
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ok(bodies.shift()))
    );
    const store = useScriptStore();

    await store.loadCues();
    await expect(store.loadCues()).resolves.toBe(true);

    expect(store.cues['1'][0].id).toBe(6);
  });

  it('keeps the later-issued load when two at the same version cross', async () => {
    let resolveFirst!: (value: unknown) => void;
    const first = new Promise((resolve) => {
      resolveFirst = resolve;
    });
    const before = { ...snapshot(2, 1), cues: { '1': [{ id: 5 }] } };
    const after = { ...snapshot(2, 2), cues: { '1': [{ id: 9 }] } };
    const fetches = [first, Promise.resolve(ok(after))];
    vi.stubGlobal(
      'fetch',
      vi.fn(() => fetches.shift())
    );
    const store = useScriptStore();

    const older = store.loadCues();
    await store.loadCues();
    resolveFirst(ok(before));
    await older;

    expect(store.cues['1'][0].id).toBe(9);
    expect(getEventChannel('cues').scope).toBe('2');
  });

  it('takes a higher version even from a request issued earlier', async () => {
    let resolveFirst!: (value: unknown) => void;
    const first = new Promise((resolve) => {
      resolveFirst = resolve;
    });
    const fetches = [
      Promise.resolve(ok(snapshot(1))),
      first,
      Promise.resolve(ok({ ...snapshot(1), cues: { '1': [{ id: 5 }] } })),
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn(() => fetches.shift())
    );
    const store = useScriptStore();
    await store.loadCues();

    const earlier = store.loadCues();
    await store.loadCues();
    resolveFirst(ok({ ...snapshot(3), cues: { '1': [{ id: 7 }] } }));
    await earlier;

    expect(store.cues['1'][0].id).toBe(7);
    // The v2-v3 gap is noticed rather than hidden behind a stale v1.
    expect(store.cueSyncState).toBe('waiting');
  });

  it('after a higher version wins out of order, a later-issued tie still wins', async () => {
    const pending: ((value: unknown) => void)[] = [];
    const later = () =>
      new Promise((resolve) => {
        pending.push(resolve);
      });
    const fetches = [
      Promise.resolve(ok(snapshot(1))),
      later(),
      later(),
      Promise.resolve(ok({ ...snapshot(1), cues: { '1': [{ id: 4 }] } })),
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn(() => fetches.shift())
    );
    const store = useScriptStore();
    await store.loadCues();

    const second = store.loadCues();
    const third = store.loadCues();
    await store.loadCues();
    pending[0](ok({ ...snapshot(3, 1), cues: { '1': [{ id: 2 }] } }));
    await second;
    pending[1](ok({ ...snapshot(3, 2), cues: { '1': [{ id: 3 }] } }));
    await third;

    expect(store.cues['1'][0].id).toBe(3);
    expect(getEventChannel('cues').scope).toBe('2');
  });

  it('across epochs, the later-issued load wins whatever its version', async () => {
    let resolveFirst!: (value: unknown) => void;
    const first = new Promise((resolve) => {
      resolveFirst = resolve;
    });
    const fetches = [
      Promise.resolve(ok(snapshot(3))),
      first,
      Promise.resolve(ok({ ...snapshot(0), epoch: 'epoch-b', cues: { '1': [{ id: 8 }] } })),
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn(() => fetches.shift())
    );
    const store = useScriptStore();
    await store.loadCues();

    const earlier = store.loadCues();
    await store.loadCues();
    resolveFirst(ok({ ...snapshot(5), epoch: 'epoch-a', cues: { '1': [{ id: 6 }] } }));
    await earlier;

    expect(store.cues['1'][0].id).toBe(8);
    expect(store.cuesPosition?.epoch).toBe('epoch-b');
  });

  it('takes a reload at the same version after a revision switch', async () => {
    const bodies = [
      { ...snapshot(2, 1), cues: { '1': [{ id: 5 }] } },
      { ...snapshot(2, 2), cues: { '1': [{ id: 9 }] } },
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ok(bodies.shift()))
    );
    const store = useScriptStore();

    await store.loadCues();
    await store.loadCues();

    expect(store.cues['1'][0].id).toBe(9);
    expect(getEventChannel('cues').scope).toBe('2');
  });

  it('a later load that fails does not block an earlier one that succeeds', async () => {
    let resolveFirst!: (value: unknown) => void;
    const first = new Promise((resolve) => {
      resolveFirst = resolve;
    });
    const fetches = [first, Promise.resolve({ ok: false, json: async () => ({}) })];
    vi.stubGlobal(
      'fetch',
      vi.fn(() => fetches.shift())
    );
    const store = useScriptStore();

    const earlier = store.loadCues();
    await store.loadCues();
    resolveFirst(ok({ ...snapshot(1), cues: { '1': [{ id: 5 }] } }));
    await earlier;

    expect(store.cues['1'][0].id).toBe(5);
  });

  it('takes a lower version from a restarted server', async () => {
    const restarted = { ...snapshot(0), epoch: 'epoch-b', cues: { '1': [{ id: 5 }] } };
    const bodies = [snapshot(3), restarted];
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ok(bodies.shift()))
    );
    const store = useScriptStore();

    await store.loadCues();
    await store.loadCues();

    expect(store.cues['1'][0].id).toBe(5);
  });

  it('clearing the replacements does not reset the event cursor', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ok(snapshot(4)))
    );
    const store = useScriptStore();
    await store.loadCues();
    const channel = getEventChannel('cues');
    const seen: number[] = [];
    channel.onEvent((e) => seen.push(e.version));

    store.clearCueReplacements();
    // A duplicate of something already reflected is still a duplicate, and the next event is
    // still the next event: nothing was parked or replayed because of the clear.
    channel.ingest({ epoch: EPOCH, version: 4, action: 'LOAD_CUES', data: {}, scope: '1' });
    channel.ingest({ epoch: EPOCH, version: 5, action: 'LOAD_CUES', data: {}, scope: '1' });

    expect(seen).toEqual([5]);
    expect(store.cueSyncState).toBe('settled');
  });
});

describe('script store addStageDirectionStyle', () => {
  const payload = {
    description: 'x',
    bold: false,
    italic: false,
    underline: false,
    textFormat: 'default',
    textColour: '#FFFFFF',
    enableBackgroundColour: false,
    backgroundColour: '#000000',
  };

  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('returns true and refreshes styles when the POST succeeds', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ styles: [] }) });
    vi.stubGlobal('fetch', fetchMock);
    const store = useScriptStore();

    expect(await store.addStageDirectionStyle(payload)).toBe(true);
    // The POST, then the list refresh.
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(toast.success).toHaveBeenCalled();
  });

  it('returns false and shows only an error toast when the POST fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 500 })));
    const store = useScriptStore();

    expect(await store.addStageDirectionStyle(payload)).toBe(false);
    expect(toast.error).toHaveBeenCalledWith('Unable to add new stage direction style');
    expect(toast.success).not.toHaveBeenCalled();
  });
});

describe('script store updateStageDirectionStyle', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it.each([true, false])('returns whether the PATCH succeeded (%s)', async (ok) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok, json: async () => ({ styles: [] }) }));
    const store = useScriptStore();

    const result = await store.updateStageDirectionStyle({
      id: 1,
      description: 'x',
      bold: false,
      italic: false,
      underline: false,
      textFormat: 'default',
      textColour: '#FFFFFF',
      enableBackgroundColour: false,
      backgroundColour: '#000000',
    });

    expect(result).toBe(ok);
  });
});

describe('script store stage direction styles: the list cannot be reloaded after a save', () => {
  const warning = 'Your change was saved, but the list could not be refreshed';

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  type Store = ReturnType<typeof useScriptStore>;
  const saves: [string, (store: Store) => Promise<unknown>, string][] = [
    [
      'addStageDirectionStyle',
      (s) => s.addStageDirectionStyle({} as never),
      'Added new stage direction style!',
    ],
    [
      'updateStageDirectionStyle',
      (s) => s.updateStageDirectionStyle({ id: 1 } as never),
      'Updated stage direction style!',
    ],
    [
      'deleteStageDirectionStyle',
      (s) => s.deleteStageDirectionStyle(1),
      'Deleted stage direction style!',
    ],
  ];
  const reloadFailures: [string, () => Promise<unknown>][] = [
    ['rejects', () => Promise.reject(new TypeError('Failed to fetch'))],
    ['answers with an error', async () => ({ ok: false, status: 500 })],
  ];

  describe.each(reloadFailures)('when the reload %s', (_, failure) => {
    it.each(saves)(
      '%s still succeeds, and warns that the list is stale',
      async (_n, save, success) => {
        vi.stubGlobal(
          'fetch',
          vi.fn().mockResolvedValueOnce({ ok: true }).mockImplementationOnce(failure)
        );

        await save(useScriptStore());

        expect(toast.success).toHaveBeenCalledWith(success);
        expect(toast.warning).toHaveBeenCalledWith(warning);
      }
    );
  });
});

describe('script store compiled scripts', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(toast.success).mockClear();
    vi.mocked(toast.warning).mockClear();
    vi.mocked(toast.error).mockClear();
  });

  it.each(['generateCompiledScript', 'deleteCompiledScript'] as const)(
    '%s reports success when only the reload fails',
    async (action) => {
      setActivePinia(createPinia());
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(new Response('{}'))
        .mockRejectedValueOnce(new TypeError('offline'));
      vi.stubGlobal('fetch', fetchMock);

      await expect(useScriptStore()[action](1)).resolves.toBe(true);

      expect(toast.success).toHaveBeenCalled();
      expect(toast.warning).toHaveBeenCalled();
      expect(toast.error).not.toHaveBeenCalled();
    }
  );
});
