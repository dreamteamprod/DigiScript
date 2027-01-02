/* eslint-disable vue/one-component-per-file -- small in-file stubs */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { defineComponent, h, nextTick } from 'vue';
import * as Y from 'yjs';
import CollabScriptEditor from './CollabScriptEditor.vue';
import { passthrough, SelectStub, AlertStub, ModalStub } from './testStubs';
import { mockCommonScriptStores, mockStatusLoad } from './scriptEditorTestMocks';
import { useScriptDraftStore } from '@/stores/scriptDraft';
import { useScriptConfigStore } from '@/stores/scriptConfig';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useWebSocketStore } from '@/stores/websocket';
import { useUserStore } from '@/stores/user';
import { LINE_TYPES } from '@/constants/lineTypes';
import { toast } from '@/js/toast';
import { useDraftWriter } from '@/composables/useDraftWriter';
import type { SnapshotLine } from '@/js/yjs/yjsSnapshot';
import type { ScriptLine } from '@/types/api/script';
import type { DraftScriptLine } from '@/js/yjs/draftAdapter';
import type { BulkEditPayload, CharacterAssignee } from '@/types/bulkEdit';
import { asLineUid } from '@/js/yjs/testUids';

const sendObj = vi.fn((_data: object) => true);
// These editors are mounted without a router
vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  onBeforeRouteLeave: vi.fn(),
}));
vi.mock('@/composables/useWebSocket', () => ({
  useWebSocket: () => ({ sendObj, connect: vi.fn() }),
}));
vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));
const confirmMock = vi.fn().mockResolvedValue(true);
vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: confirmMock }),
}));

// The viewer is stubbed to a bare row so a row's DOM identity can be tracked.
const ViewerStub = defineComponent({
  props: {
    line: { type: Object, required: true },
    lineIndex: { type: Number, default: 0 },
    remoteEditors: { type: Array, default: () => [] },
    selected: { type: Boolean, default: false },
    canEdit: { type: Boolean, default: false },
    previewed: { type: Boolean, default: false },
  },
  emits: ['edit-line', 'toggle-select', 'hover-checkbox', 'unhover-checkbox'],
  render() {
    return h('div', { class: 'row-stub' }, (this.line as { _uid?: string })._uid ?? 'rest');
  },
});
// The draft-aware line editor is stubbed too — its own behaviour (act/scene writes,
// add/remove part, validity) is covered by CollabScriptLineEditor.test.ts; here only
// which line has one open, and what it does when told it's done or deleted, matter.
const LineEditorStub = defineComponent({
  props: {
    line: { type: Object, required: true },
    remoteEditors: { type: Array, default: () => [] },
  },
  emits: [
    'doneEditing',
    'finishAndAddLine',
    'deleteLine',
    'navigateUp',
    'navigateDown',
    'retypeLine',
  ],
  render() {
    return h('div', { class: 'editor-stub' }, (this.line as { _uid?: string })._uid);
  },
});
const bootstrapStubs = {
  BContainer: passthrough('div'),
  BRow: passthrough('div'),
  BCol: passthrough('div'),
  BButton: passthrough('button'),
  BButtonGroup: passthrough('div'),
  BBadge: passthrough('span'),
  BSpinner: passthrough('span'),
  BModal: ModalStub,
  BForm: passthrough('form'),
  BFormGroup: passthrough('div'),
  BFormInput: passthrough('span'),
  BFormSelect: SelectStub,
  BDropdown: passthrough('div'),
  BDropdownItem: passthrough('button'),
  BDropdownForm: passthrough('div'),
  BProgress: passthrough('div'),
};

function snap(uid: string, id: number | null = null): SnapshotLine {
  return {
    _id: id === null ? uid : String(id),
    _uid: asLineUid(uid),
    id,
    act_id: 1,
    scene_id: 1,
    line_type: 1,
    stage_direction_style_id: null,
    parts: [],
  };
}

function restLine(id: number): ScriptLine {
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

const sentOps = (): string[] => sendObj.mock.calls.map((c) => (c[0] as { OP: string }).OP);
const buttons = (w: VueWrapper) => w.findAll('button');
const button = (w: VueWrapper, text: string) =>
  buttons(w).find((b) => b.text().trim() === text || b.text().includes(text));

describe('CollabScriptEditor', () => {
  let wrapper: VueWrapper | null = null;

  beforeEach(() => {
    setActivePinia(createPinia());
    localStorage.clear();
    mockCommonScriptStores();
    const ws = useWebSocketStore();
    ws.isConnected = true;
    ws.authenticated = true;
    useSystemStore().settings = { collaborative_script_editing: true } as never;
    useSystemStore().rbacRoles = [];
    sendObj.mockImplementation(grantCutLock);
  });

  /** Stands in for the server, which lists a client as a cutter once it grants the lock. */
  function grantCutLock(data: object): boolean {
    const { OP } = data as { OP: string };
    const config = useScriptConfigStore();
    if (OP === 'REQUEST_SCRIPT_CUTS') config.cutters = [{ internal_id: 'me', username: 'admin' }];
    if (OP === 'STOP_SCRIPT_EDIT') config.cutters = [];
    return true;
  }

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    wrapper?.unmount();
    wrapper = null;
    useScriptDraftStore()._teardown();
  });

  async function mountEditor(): Promise<VueWrapper> {
    wrapper = mount(CollabScriptEditor, {
      global: {
        components: bootstrapStubs,
        stubs: {
          ScriptLineViewer: ViewerStub,
          BAlert: AlertStub,
          CollabScriptLineEditor: LineEditorStub,
        },
      },
    });
    await flushPromises();
    return wrapper;
  }

  function becomeEditor(): void {
    useScriptConfigStore().editors = [{ internal_id: 'me', username: 'admin' }];
  }

  /**
   * becomeEditor() + the isScriptEditor spy (needed for the Save/Stop Editing/Bulk
   * Edit button group to render at all) + mount — the common starting point shared
   * by the save/stop/discard and bulk-edit describe blocks below.
   */
  async function mountAsEditor(): Promise<VueWrapper> {
    becomeEditor();
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    return mountEditor();
  }

  function syncDraft(pages: Record<string, SnapshotLine[]>): void {
    const draft = useScriptDraftStore();
    draft.status = 'synced';
    draft.pageSnapshots = pages;
  }

  /**
   * Gives the real joined draft doc an actual (empty) page array, so `useDraftWriter`
   * calls succeed against it — `syncDraft()` alone only overrides the rendered
   * `pageSnapshots` cache, not the underlying `Y.Doc` the writer reads and writes.
   */
  function seedRealPage(page: number): void {
    const doc = useScriptDraftStore().getDraftYdoc()!;
    doc.getMap('pages').set(String(page), new Y.Array<Y.Map<unknown>>());
  }

  const editorLine = (w: VueWrapper, uid: string) =>
    w.findAllComponents(LineEditorStub).find((c) => c.props('line')._uid === uid);

  /** Adds one more line to the page with no interest in its content beyond
   * having a valid act/scene — a spacing line is the cheapest type that
   * satisfies that, used by the great majority of tests that just need
   * "a line exists" and don't otherwise care what's on it. */
  function addSpacingLine(writer: ReturnType<typeof useDraftWriter>, page = 1) {
    return writer.addLine(page, { lineType: LINE_TYPES.SPACING, actId: 1, sceneId: 1 });
  }

  /** Same, for a test that specifically needs a part to assign a character to. */
  function addDialogueLine(writer: ReturnType<typeof useDraftWriter>, page = 1) {
    return writer.addLine(page, { lineType: LINE_TYPES.DIALOGUE, actId: 1, sceneId: 1 });
  }

  it('reads saved pages over REST while the viewer-join has not yet synced', async () => {
    useScriptStore().script = { '1': [restLine(1), restLine(2)] };
    useSystemStore().rbacRoles = [];
    const w = await mountEditor();

    expect(w.findAll('.row-stub')).toHaveLength(2);
    // Phase 4 Step A: a plain viewer also joins the room on mount (to see the live
    // draft once synced) — holding a room is no longer exclusive to editors. Nothing
    // in this test simulates the server's sync reply, so it stays on the REST
    // fallback meanwhile.
    expect(useScriptDraftStore().isDraftActive).toBe(true);
    expect(useScriptDraftStore().isDraftSynced).toBe(false);
  });

  it('says when the saved page it is showing cannot be loaded', async () => {
    vi.mocked(useScriptStore().loadScriptPage).mockResolvedValue(false);
    await mountEditor();

    expect(toast.error).toHaveBeenCalledWith('Unable to load page 1. Please try again.');
  });

  it('keeps saying so while the saved page it is showing is not held', async () => {
    const w = await mountEditor();

    useScriptStore().failedPages = [1];
    await flushPromises();

    expect(w.text()).toContain('Unable to load page 1.');
  });

  it('sends the collab flag when Edit is pressed', async () => {
    const system = useSystemStore();
    vi.spyOn(system, 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();

    await button(w, 'Edit')!.trigger('click');

    expect(sendObj).toHaveBeenCalledWith({ OP: 'REQUEST_SCRIPT_EDIT', DATA: { collab: true } });
  });

  it('joins the draft on mount when already an editor (a reload), showing a spinner until synced', async () => {
    becomeEditor();
    const w = await mountEditor();

    expect(sentOps()).toContain('JOIN_SCRIPT_ROOM');
    expect(useScriptDraftStore().status).toBe('joining');
    expect(w.find('.row-stub').exists()).toBe(false);
    expect(w.find('.alert-stub').exists()).toBe(false);
  });

  it('is already joined as a viewer before becoming an editor, and refreshes its role (not a fresh join) on every later isEditor transition', async () => {
    const w = await mountEditor();
    expect(useScriptDraftStore().isDraftActive).toBe(true); // joined as viewer on mount
    expect(sentOps().filter((op) => op === 'JOIN_SCRIPT_ROOM')).toHaveLength(1);
    const docBefore = useScriptDraftStore().getDraftYdoc();

    becomeEditor();
    await flushPromises();
    // refreshRoomRole() re-sends JOIN_SCRIPT_ROOM without tearing down the Y.Doc —
    // the server re-evaluates our role from is_editor, rather than a fresh join.
    expect(sentOps().filter((op) => op === 'JOIN_SCRIPT_ROOM')).toHaveLength(2);
    expect(useScriptDraftStore().getDraftYdoc()).toBe(docBefore);
    expect(useScriptDraftStore().isDraftActive).toBe(true);

    useScriptConfigStore().editors = [];
    await flushPromises();
    // Losing editor status downgrades to viewer and keeps watching live — Tim's
    // decision for Phase 4 Step A — it does not leave the room.
    expect(sentOps().filter((op) => op === 'JOIN_SCRIPT_ROOM')).toHaveLength(3);
    expect(useScriptDraftStore().getDraftYdoc()).toBe(docBefore);
    expect(useScriptDraftStore().isDraftActive).toBe(true);
    expect(w.exists()).toBe(true);
  });

  it('renders the synced draft from snapshots, keyed by _uid', async () => {
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a'), snap('b')], '2': [] });
    await flushPromises();

    expect(w.findAll('.row-stub').map((r) => r.text())).toEqual(['a', 'b']);
  });

  it('keeps a row mounted when a save rewrites its _id (identity is _uid)', async () => {
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a'), snap('b')], '2': [] });
    await flushPromises();
    const rowFor = (uid: string) => w.findAll('.row-stub').find((r) => r.text() === uid)!.element;
    const before = rowFor('a');

    // A save's id patch (same _uid, new DB id) while another editor inserted a line
    // above it: an index key would hand row `a` to the new line.
    useScriptDraftStore().pageSnapshots = {
      '1': [snap('new'), snap('a', 501), snap('b', 502)],
      '2': [],
    };
    await flushPromises();

    expect(rowFor('a')).toBe(before);
    expect(w.findAll('.row-stub').map((r) => r.text())).toEqual(['new', 'a', 'b']);
  });

  it('stops Next Page at the last page that exists (the server-made trailing page)', async () => {
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();

    const next = button(w, 'Next Page')!;
    expect(next.attributes('disabled')).toBeUndefined();
    await next.trigger('click');
    await flushPromises();
    expect(w.text()).toContain('Current Page: 2');
    expect(button(w, 'Next Page')!.attributes('disabled')).toBeDefined();

    // ...and grows with the doc when the server adds a page.
    useScriptDraftStore().pageSnapshots['3'] = [];
    await flushPromises();
    expect(button(w, 'Next Page')!.attributes('disabled')).toBeUndefined();
  });

  it('refuses Go to Page past the last page with a message, and does not navigate', async () => {
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();
    const vm = w.vm as unknown as { pageInputNo: number; goToPage: () => Promise<void> };

    vm.pageInputNo = 9;
    await vm.goToPage();
    await flushPromises();

    expect(w.find('[data-testid="page-error"]').text()).toContain('last page is 2');
    expect(w.text()).toContain('Current Page: 1');
  });

  it('clamps a remembered page that is past the end of the draft', async () => {
    localStorage.setItem('scriptEditPage', '40');
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();

    expect(w.text()).toContain('Current Page: 2');
  });

  it('offers Retry when an editor has no room, and Retry rejoins', async () => {
    becomeEditor();
    const w = await mountEditor();
    // A rejected join tears the room down: still an editor, but no room.
    useScriptDraftStore()._teardown();
    await flushPromises();

    expect(w.find('.alert-stub').exists()).toBe(true);
    sendObj.mockClear();
    await w.find('.alert-stub button').trigger('click');

    expect(sentOps()).toContain('JOIN_SCRIPT_ROOM');
    expect(useScriptDraftStore().status).toBe('joining');
  });

  it('a rejected join (COLLAB_ERROR while joining) shows the real server reason in the Retry alert', async () => {
    becomeEditor();
    const w = await mountEditor();
    expect(useScriptDraftStore().status).toBe('joining');

    useScriptDraftStore().collabError({ error: 'No show loaded' });
    await flushPromises();

    expect(w.find('.alert-stub').text()).toContain('No show loaded');
    expect(useScriptDraftStore().isDraftActive).toBe(false);
  });

  it('a failed initial sync unwinds to the Retry alert instead of hanging on the spinner', async () => {
    becomeEditor();
    const w = await mountEditor();
    expect(useScriptDraftStore().status).toBe('joining');

    useScriptDraftStore().yjsSync({ step: 0, payload: 'not-valid-base64!!' });
    await flushPromises();

    expect(w.find('.alert-stub').exists()).toBe(true);
    expect(useScriptDraftStore().isDraftActive).toBe(false);
  });

  it('a rejected initial load toasts, names the loader, and still renders and joins', async () => {
    const { toast } = await import('@/js/toast');
    vi.mocked(toast.error).mockClear();
    vi.spyOn(useShowStore(), 'getActList').mockRejectedValue(new Error('boom'));

    const w = await mountEditor();

    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('acts'));
    // Not stuck on the loading state: the editor rendered and still joined the room.
    expect(button(w, 'Go to Page')).toBeDefined();
    expect(sentOps()).toContain('JOIN_SCRIPT_ROOM');
  });

  it('ROOM_CLOSED after a successful sync also lands on Retry, not a stuck view', async () => {
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();

    vi.useFakeTimers();
    try {
      useScriptDraftStore().roomClosed();
      await flushPromises();

      // The brief post-ROOM_CLOSED grace window (see roomClosedGrace) suppresses the
      // alert at first, giving the GET_SCRIPT_CONFIG_STATUS broadcast a chance to land
      // — but nothing here ever drops us from `editors`, so once that window itself
      // expires this is a genuinely stuck room and must still land on Retry.
      expect(w.find('.alert-stub').exists()).toBe(false);
      await vi.advanceTimersByTimeAsync(3_000);
      expect(w.find('.alert-stub').exists()).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not flash the stuck-room alert while waiting for the editors refresh that follows a ROOM_CLOSED', async () => {
    // Mirrors another editor discarding the draft — see roomClosedGrace in
    // CollabScriptEditor.vue for why ROOM_CLOSED alone briefly looks like a failed join.
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();

    useScriptDraftStore().roomClosed();
    await flushPromises();
    expect(w.find('.alert-stub').exists()).toBe(false);

    // The broadcast lands: we were demoted along with everyone else in the closed room.
    useScriptConfigStore().editors = [];
    await flushPromises();

    expect(w.find('.alert-stub').exists()).toBe(false);
    expect(w.exists()).toBe(true);
  });

  it('clears the grace window as soon as isEditor resolves, without waiting out the timer', async () => {
    // Distinct from the test above: that one only proves the alert stays hidden
    // immediately after roomClosed(), which would hold even without the isEditor
    // watch's own clearRoomClosedGrace() call (isEditor already false is enough on
    // its own). Prove the early-clear itself by flipping isEditor false then true
    // again, both inside the 3s window, and expecting the alert to show right away
    // rather than staying suppressed for the rest of it.
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();

    useScriptDraftStore().roomClosed();
    await flushPromises();
    expect(w.find('.alert-stub').exists()).toBe(false);

    // Block the isEditor watch's own retryJoin() from actually starting a real
    // rejoin (which would move status off 'idle' and mask what we're testing).
    useWebSocketStore().isConnected = false;

    useScriptConfigStore().editors = [];
    await flushPromises();
    useScriptConfigStore().editors = [{ internal_id: 'me', username: 'admin' }];
    await flushPromises();

    expect(w.find('.alert-stub').exists()).toBe(true);
  });

  it('re-arms a fresh grace window if ROOM_CLOSED fires again before the first one expires', async () => {
    // Belt-and-suspenders, not a reachable real trigger: once ROOM_CLOSED has
    // landed, _teardown() stops the reconnect watch (its own condition requires
    // isDraftActive, already false by then), so _rejoinAfterReconnect() can't fire
    // a second close. In practice the only thing that resets roomClosedByServer to
    // false is joinScriptRoom(), called via the isEditor watch's own retryJoin() —
    // which clears the grace window in that same callback — so a second arm always
    // starts from an already-cleared window, never a still-open one. Covers
    // armRoomClosedGrace()'s clear-before-arm ordering regardless, in case that
    // ever stops being true.
    becomeEditor();
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();

    vi.useFakeTimers();
    try {
      useScriptDraftStore().roomClosed();
      await flushPromises();
      expect(w.find('.alert-stub').exists()).toBe(false);

      await vi.advanceTimersByTimeAsync(2_000);
      useScriptDraftStore().roomClosedByServer = false;
      await flushPromises();
      useScriptDraftStore().roomClosedByServer = true; // re-armed at the 2s mark
      await flushPromises();

      // 3.5s since the *first* arm — past its own deadline, so this would already
      // be showing if the second arm hadn't reset the timer to a fresh 3s of its own.
      await vi.advanceTimersByTimeAsync(1_500);
      expect(w.find('.alert-stub').exists()).toBe(false);

      // Past the second arm's own 3s (5s total).
      await vi.advanceTimersByTimeAsync(1_500);
      expect(w.find('.alert-stub').exists()).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('clears the pending grace timer on unmount', async () => {
    const w = await mountAsEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();

    vi.useFakeTimers();
    try {
      useScriptDraftStore().roomClosed();
      await flushPromises();

      w.unmount();

      // Checked immediately, before ever advancing time: a pending timer left
      // running past unmount is exactly what onBeforeUnmount's
      // clearRoomClosedGrace() call exists to prevent. The callback itself is
      // harmless to fire late (a bare ref write on an unmounted component), so
      // asserting that firing it doesn't throw would pass even with the cleanup
      // deleted — this doesn't.
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it('Stop Editing sends STOP only — never LEAVE first, which would make the server skip checkpoint/close', async () => {
    becomeEditor();
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();
    sendObj.mockClear();

    await button(w, 'Stop Editing')!.trigger('click');

    // LEAVE_SCRIPT_ROOM first would remove us from room.clients before STOP_SCRIPT_EDIT
    // arrives, so the server's get_room_for_client(self) would return None and skip
    // checkpoint/close entirely — the local draft must not be torn down client-side
    // either, until the server actually says so (ROOM_CLOSED, or editors no longer
    // listing us).
    expect(sentOps()).toEqual(['STOP_SCRIPT_EDIT']);
    expect(useScriptDraftStore().isDraftActive).toBe(true);
  });

  it('Stop Editing as the last editor: ROOM_CLOSED (from the server) tears the draft down', async () => {
    becomeEditor();
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();

    vi.useFakeTimers();
    try {
      await button(w, 'Stop Editing')!.trigger('click');
      useScriptDraftStore().roomClosed();
      await flushPromises();

      expect(useScriptDraftStore().isDraftActive).toBe(false);
      // Advance past the grace window (see roomClosedGrace in CollabScriptEditor.vue)
      // so this assertion is actually pinned on stopRequested, not on the window —
      // armed by the same ROOM_CLOSED — still being open regardless of it.
      await vi.advanceTimersByTimeAsync(3_000);
      // An unrelated ROOM_CLOSED (racing our own stop, see stopRequested) tears the
      // draft down to 'idle' while we are still an editor on paper — without
      // stopRequested suppressing it, that's exactly joinFailed's shape, and Retry
      // would rejoin the room we just asked to leave.
      expect(w.find('.alert-stub').exists()).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it('a fresh join clears a stopRequested flag stuck true by a STOP that never registered', async () => {
    // sendObj returning true only means the frame reached the socket, not that the
    // server processed it (a drop right after, or the #1427 reconnect grace window
    // keeping is_editor alive, would leave isEditor never flipping false) — in that
    // case the isEditor watcher's own reset never fires, and stopRequested would
    // stay stuck true, silently eating any later real join failure. Force exactly
    // that stuck state, then prove a fresh join (ours or a resumed one) clears it
    // regardless, since that earlier stop is moot once a new join starts.
    becomeEditor();
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();
    (w.vm as unknown as { stopRequested: boolean }).stopRequested = true;

    useScriptDraftStore().status = 'joining'; // a fresh join starts
    await flushPromises();
    expect((w.vm as unknown as { stopRequested: boolean }).stopRequested).toBe(false);

    useScriptDraftStore()._teardown(); // ...and this one is rejected
    await flushPromises();
    expect(w.find('.alert-stub').exists()).toBe(true);
  });

  it('clears stopRequested even when a same-tick reconnect nets to no status change', async () => {
    // _rejoinAfterReconnect() does _teardown() ('idle') then joinScriptRoom()
    // ('joining') synchronously in one tick. If status was already 'joining' when
    // that happens (Stop Editing clicked mid-join, the frame lost, a fast reconnect
    // before the join watchdog fires), the net change over the tick is
    // 'joining' -> 'joining' — a default pre-flush watcher never sees the
    // intermediate 'idle' and so never fires, leaving the flag stuck exactly as
    // before. The watch needs flush: 'sync' to see every assignment, not just the
    // net result.
    becomeEditor();
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    const draft = useScriptDraftStore();
    draft.status = 'joining';
    await flushPromises();
    (w.vm as unknown as { stopRequested: boolean }).stopRequested = true;

    draft.status = 'idle';
    draft.status = 'joining'; // same-tick rejoin, as _rejoinAfterReconnect does
    await flushPromises();

    expect((w.vm as unknown as { stopRequested: boolean }).stopRequested).toBe(false);
  });

  it('Stop Editing with another editor still present: losing editor status downgrades to viewer, keeping the draft active', async () => {
    becomeEditor();
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();
    const docBefore = useScriptDraftStore().getDraftYdoc();

    await button(w, 'Stop Editing')!.trigger('click');
    // The server's GET_SCRIPT_CONFIG_STATUS reply no longer lists us.
    useScriptConfigStore().editors = [];
    await flushPromises();

    // Phase 4 Step A (Tim's decision): downgrades to viewer and keeps watching
    // live, rather than leaving the room and falling back to stale REST.
    expect(useScriptDraftStore().isDraftActive).toBe(true);
    expect(useScriptDraftStore().isDraftSynced).toBe(true);
    expect(useScriptDraftStore().getDraftYdoc()).toBe(docBefore); // same doc, not torn down
    expect(w.findAll('.row-stub').map((r) => r.text())).toEqual(['a']); // still live, not REST
  });

  it('requestEdit tells the user when the frame could not be sent', async () => {
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    // Set up the failure after mount, not before — mounting as a plain viewer
    // already sends its own JOIN_SCRIPT_ROOM (Phase 4 Step A), which would
    // otherwise consume this mocked failure instead of the Edit click below.
    sendObj.mockReturnValueOnce(false);

    await button(w, 'Edit')!.trigger('click');

    const { toast } = await import('@/js/toast');
    expect(toast.error).toHaveBeenCalledWith('Cannot edit script: not connected to the server');
  });

  it('stopEditing tells the user when the frame could not be sent', async () => {
    becomeEditor();
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    await flushPromises();
    sendObj.mockReturnValueOnce(false);

    await button(w, 'Stop Editing')!.trigger('click');

    const { toast } = await import('@/js/toast');
    expect(toast.error).toHaveBeenCalledWith('Cannot stop editing: not connected to the server');
    // A mutant that sets stopRequested unconditionally (not just on a successful
    // send) would pass every other test in this file — nothing else exercises the
    // failed-send branch's effect on the flag.
    expect((w.vm as unknown as { stopRequested: boolean }).stopRequested).toBe(false);
  });

  it('leaves the room when the component unmounts', async () => {
    becomeEditor();
    await mountEditor();
    syncDraft({ '1': [snap('a')], '2': [] });
    sendObj.mockClear();

    wrapper!.unmount();
    wrapper = null;

    expect(sentOps()).toContain('LEAVE_SCRIPT_ROOM');
    expect(useScriptDraftStore().isDraftActive).toBe(false);
  });

  it.each([
    ['before the join', false],
    ['after an earlier join', true],
  ])('does not join the room once closed while loading, %s', async (_when, joinedEarly) => {
    let finishLoading = (): void => {};
    vi.mocked(useScriptStore().getCuts).mockReturnValue(
      new Promise((resolve) => {
        finishLoading = () => resolve(true);
      })
    );
    await mountEditor();
    // Becoming an editor joins without waiting for the load
    if (joinedEarly) {
      becomeEditor();
      await flushPromises();
      expect(sentOps()).toContain('JOIN_SCRIPT_ROOM');
    }

    wrapper!.unmount();
    wrapper = null;
    sendObj.mockClear();
    finishLoading();
    await flushPromises();

    expect(sentOps()).not.toContain('JOIN_SCRIPT_ROOM');
    expect(useScriptDraftStore().isDraftActive).toBe(false);
  });

  it('reports an editor status which could not be loaded from an unreachable server', async () => {
    const { toast } = await import('@/js/toast');
    vi.mocked(toast.error).mockClear();
    vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));

    await mountEditor();

    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('editor status'));
  });

  it('gives up the cut lock when the status refresh keeps failing', async () => {
    const { toast } = await import('@/js/toast');
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 500 })));
    // The server grants the lock, but this client cannot find that out
    sendObj.mockImplementation(() => true);
    sendObj.mockClear();
    vi.useFakeTimers();

    await w
      .findAll('button')
      .find((b) => b.text() === 'Cuts')!
      .trigger('click');
    // As the server's GET_SCRIPT_CONFIG_STATUS message does
    await useScriptConfigStore().getScriptConfigStatus();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('cutting has been stopped'));
    expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
    expect(useScriptConfigStore().cutMode).toBe(false);
  });

  it('can stop cutting again after the tab is reloaded while cutting (#1749)', async () => {
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
    const status = { editors: [], cutters: [{ internal_id: 'me', username: 'admin' }] };
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async () => new Response(JSON.stringify(status)))
    );

    const w = await mountEditor();

    expect(button(w, 'Stop Cutting')).toBeDefined();
    expect(useScriptStore().getCuts).toHaveBeenCalled();
    expect(sentOps()).not.toContain('STOP_SCRIPT_EDIT');
  });

  /** An editor whose Edit request the server grants, with status refreshes under test control. */
  async function pressEdit(...responses: Response[]) {
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 500 }));
    for (const response of responses) fetchMock.mockResolvedValueOnce(response);
    vi.stubGlobal('fetch', fetchMock);
    sendObj.mockImplementation(() => true);
    sendObj.mockClear();
    vi.useFakeTimers();
    await button(w, 'Edit')!.trigger('click');
    // As the server's GET_SCRIPT_CONFIG_STATUS message does
    await useScriptConfigStore().getScriptConfigStatus();
    await vi.advanceTimersByTimeAsync(10_000);
    return w;
  }

  const listsMeAsEditor = () =>
    new Response(JSON.stringify({ editors: [{ internal_id: 'me' }], cutters: [] }));

  it('retries a status refresh which fails after Edit (#1744)', async () => {
    const w = await pressEdit(new Response(null, { status: 500 }), listsMeAsEditor());

    expect(button(w, 'Stop Editing')).toBeDefined();
    expect(sentOps()).not.toContain('STOP_SCRIPT_EDIT');
  });

  it('gives up the edit lock, and says so, if the refresh keeps failing (#1744)', async () => {
    const { toast } = await import('@/js/toast');

    await pressEdit();

    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('editing has been stopped'));
    expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
    expect(useScriptConfigStore().editReleaseUnconfirmed).toBe(true);
  });

  it('releases an edit lock still held after giving up', async () => {
    await pressEdit();
    sendObj.mockClear();

    useScriptConfigStore().editors = [{ internal_id: 'me', username: 'admin' }];
    useScriptConfigStore().statusResult = { ok: true };
    await flushPromises();

    expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
  });

  it('keeps an edit lock asked for again after giving up', async () => {
    const w = await pressEdit();
    await button(w, 'Edit')!.trigger('click');
    sendObj.mockClear();

    useScriptConfigStore().editors = [{ internal_id: 'me', username: 'admin' }];
    useScriptConfigStore().statusResult = { ok: true };
    await flushPromises();

    expect(sentOps()).not.toContain('STOP_SCRIPT_EDIT');
  });

  it('still releases a cut lock given up earlier after Edit is pressed', async () => {
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    useScriptConfigStore().releaseUnconfirmed = true;
    // The frame is written, but the server never acts on it or the STOP before it
    sendObj.mockImplementation(() => true);
    await button(w, 'Edit')!.trigger('click');
    sendObj.mockClear();

    useScriptConfigStore().cutters = [{ internal_id: 'me', username: 'admin' }];
    useScriptConfigStore().statusResult = { ok: true };
    await flushPromises();

    expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
  });

  it('checks an edit request again on reconnecting, as its status may be lost', async () => {
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
    const fetchMock = vi.fn().mockImplementation(async () => listsMeAsEditor());
    vi.stubGlobal('fetch', fetchMock);
    sendObj.mockImplementation(() => true);
    await button(w, 'Edit')!.trigger('click');

    useWebSocketStore().authenticated = false;
    await flushPromises();
    useWebSocketStore().authenticated = true;
    await flushPromises();

    expect(button(w, 'Stop Editing')).toBeDefined();
  });

  it('leaves a granted edit lock alone when later refreshes fail', async () => {
    const w = await pressEdit(listsMeAsEditor());
    expect(button(w, 'Stop Editing')).toBeDefined();

    await useScriptConfigStore().getScriptConfigStatus();
    await vi.advanceTimersByTimeAsync(10_000);

    expect(sentOps()).not.toContain('STOP_SCRIPT_EDIT');
  });

  it('still chases an edit request after Cuts is pressed and refused', async () => {
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 500 })));
    sendObj.mockImplementation(() => true);
    vi.useFakeTimers();
    await button(w, 'Edit')!.trigger('click');
    // The server has granted the edit lock, so refuses the cut
    await button(w, 'Cuts')!.trigger('click');
    sendObj.mockClear();
    await useScriptConfigStore().requestEditFailure({ reason: 'Someone is editing' });
    await vi.advanceTimersByTimeAsync(10_000);

    expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
  });

  /** Press Edit then Cuts, with neither answered and every status refresh failing. */
  async function pressEditThenCuts(): Promise<VueWrapper> {
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 500 })));
    sendObj.mockImplementation(() => true);
    vi.useFakeTimers();
    await button(w, 'Edit')!.trigger('click');
    await button(w, 'Cuts')!.trigger('click');
    sendObj.mockClear();
    return w;
  }

  it('keeps a granted cut lock when an earlier Edit was never answered', async () => {
    await pressEditThenCuts();
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify({ editors: [], cutters: [{ internal_id: 'me' }] }))
    );
    await useScriptConfigStore().getScriptConfigStatus();
    await useScriptConfigStore().getScriptConfigStatus();
    await vi.advanceTimersByTimeAsync(10_000);

    expect(sentOps()).not.toContain('STOP_SCRIPT_EDIT');
    expect(useScriptConfigStore().cutMode).toBe(true);
  });

  it('releases an edit lock still held after giving up on Edit and Cuts together', async () => {
    await pressEditThenCuts();
    await useScriptConfigStore().getScriptConfigStatus();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
    sendObj.mockClear();

    useScriptConfigStore().editors = [{ internal_id: 'me', username: 'admin' }];
    useScriptConfigStore().statusResult = { ok: true };
    await flushPromises();

    expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
  });

  it('says so when an edit request is found not to have gone through', async () => {
    const { toast } = await import('@/js/toast');
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ editors: [], cutters: [] })))
    );
    sendObj.mockImplementation(() => true);
    await button(w, 'Edit')!.trigger('click');

    useWebSocketStore().authenticated = false;
    await flushPromises();
    useWebSocketStore().authenticated = true;
    await flushPromises();

    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('did not go through'));
    expect(useScriptConfigStore().editRequested).toBe(false);
  });

  it.each([
    ['nothing is pressed', null],
    ['Edit could not be sent', 'Edit'],
    ['Cuts could not be sent', 'Cuts'],
  ])('releases a cut lock still held after giving up, when %s', async (_, pressed) => {
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    const w = await mountEditor();
    useScriptConfigStore().releaseUnconfirmed = true;
    if (pressed) {
      sendObj.mockReturnValueOnce(false);
      await w
        .findAll('button')
        .find((b) => b.text() === pressed)!
        .trigger('click');
      await flushPromises();
    }
    sendObj.mockClear();
    sendObj.mockImplementation(() => true);

    useScriptConfigStore().cutters = [{ internal_id: 'me', username: 'admin' }];
    useScriptConfigStore().statusResult = { ok: true };
    await flushPromises();

    expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
  });

  it('is chosen by the server setting', () => {
    const system = useSystemStore();
    expect(system.isCollabScriptEditing).toBe(true);
    system.settings = {} as never;
    expect(system.isCollabScriptEditing).toBe(false);
    system.settings = { collaborative_script_editing: false } as never;
    expect(system.isCollabScriptEditing).toBe(false);
  });

  describe('viewer live-viewing (Phase 4 Step A)', () => {
    it('a plain viewer joins the room on mount and renders the live draft once synced, with no edit controls', async () => {
      const w = await mountEditor(); // never becomes an editor
      expect(useScriptDraftStore().isDraftActive).toBe(true);
      expect(w.findAll('.row-stub')).toHaveLength(0); // REST: no saved lines configured

      syncDraft({ '1': [snap('a'), snap('b')], '2': [] });
      await flushPromises();

      // Now rendered via the live Y.Doc branch, not REST.
      expect(w.findAll('.row-stub').map((r) => r.text())).toEqual(['a', 'b']);
      expect(w.findAllComponents(LineEditorStub)).toHaveLength(0); // read-only: canEditDraft is false
    });

    it('does not join on mount during a live session, since the server would only reject it with an error toast', async () => {
      useSystemStore().currentShow = { current_session_id: 5 } as never;
      await mountEditor();

      expect(sentOps()).not.toContain('JOIN_SCRIPT_ROOM');
      expect(useScriptDraftStore().isDraftActive).toBe(false);
    });

    it('becoming an editor while already viewing refreshes the room role instead of rejoining fresh', async () => {
      await mountEditor();
      const docBefore = useScriptDraftStore().getDraftYdoc();
      expect(sentOps().filter((op) => op === 'JOIN_SCRIPT_ROOM')).toHaveLength(1);

      becomeEditor();
      await flushPromises();

      expect(sentOps().filter((op) => op === 'JOIN_SCRIPT_ROOM')).toHaveLength(2);
      expect(useScriptDraftStore().getDraftYdoc()).toBe(docBefore);
      expect(useScriptDraftStore().isDraftActive).toBe(true);
    });

    it('losing editor status downgrades to viewer and keeps rendering the live draft, not REST', async () => {
      becomeEditor();
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      const w = await mountEditor();
      syncDraft({ '1': [snap('a')], '2': [] });
      await flushPromises();

      useScriptConfigStore().editors = [];
      await flushPromises();

      expect(useScriptDraftStore().isDraftActive).toBe(true);
      expect(w.findAll('.row-stub').map((r) => r.text())).toEqual(['a']); // still live, not REST
    });

    it('cut mode still renders via REST, and still reloads REST pages on navigation, even once the background viewer-join has synced', async () => {
      useScriptStore().script = { '1': [restLine(1)], '2': [restLine(2)] };
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      // The background viewer-join finishes syncing while we're cutting.
      syncDraft({ '1': [snap('a')], '2': [] });
      await flushPromises();

      // Still REST (can-edit = cutMode), not the live Y.Doc branch — usesLiveRender
      // must stay false while cutMode is true, regardless of draftReady.
      expect(w.findAll('.row-stub').map((r) => r.text())).toEqual(['rest']);

      await button(w, 'Next Page')!.trigger('click');
      await flushPromises();

      expect(useScriptStore().loadScriptPage).toHaveBeenCalledWith(2);
    });

    it('entering cut mode on a page never REST-fetched while live-viewing backfills it, instead of rendering blank', async () => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      const w = await mountEditor();
      syncDraft({ '1': [snap('a')], '2': [snap('b')] });
      await flushPromises();

      // Navigate to page 2 while live-viewing (not cutting) — usesLiveRender stays
      // true, so navigateTo() never backfills the REST cache for page 2.
      vi.mocked(useScriptStore().loadScriptPage).mockClear();
      await button(w, 'Next Page')!.trigger('click');
      await flushPromises();
      expect(useScriptStore().loadScriptPage).not.toHaveBeenCalled();

      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      // usesLiveRender flips to false (cutMode true) — the current page must be
      // backfilled now, or the cut-mode REST render would show an empty page.
      expect(useScriptStore().loadScriptPage).toHaveBeenCalledWith(2);
    });

    it('a plain viewer also leaves the room on unmount, same as an editor', async () => {
      const w = await mountEditor();
      expect(useScriptDraftStore().isDraftActive).toBe(true);
      sendObj.mockClear();

      w.unmount();

      expect(sentOps()).toContain('LEAVE_SCRIPT_ROOM');
      expect(useScriptDraftStore().isDraftActive).toBe(false);
    });

    it('recovers from a room close with no action of its own: backfills REST immediately, then retries the join on a backoff', async () => {
      const w = await mountEditor();
      syncDraft({ '1': [snap('a')], '2': [] });
      await flushPromises();
      vi.mocked(useScriptStore().loadScriptPage).mockClear();
      sendObj.mockClear();

      vi.useFakeTimers();
      try {
        // e.g. an editor elsewhere discarding the draft closes the room for
        // every viewer in it too, with no action of this viewer's own.
        useScriptDraftStore().roomClosed();
        await flushPromises();

        // Backfilled immediately, not just on the eventual retry — otherwise
        // this viewer would render a blank/stale page in the meantime.
        expect(useScriptStore().loadScriptPage).toHaveBeenCalledWith(1);
        expect(sentOps()).not.toContain('JOIN_SCRIPT_ROOM');

        await vi.advanceTimersByTimeAsync(3_000);
        expect(sentOps()).toContain('JOIN_SCRIPT_ROOM');
      } finally {
        vi.useRealTimers();
      }

      expect(w.exists()).toBe(true);
    });

    it('does not retry after a rejected join — collabError already handles that case on its own, without piling on duplicate toasts', async () => {
      const w = await mountEditor(); // sends JOIN_SCRIPT_ROOM on mount, status 'joining'
      sendObj.mockClear();

      vi.useFakeTimers();
      try {
        useScriptDraftStore().collabError({ error: 'No active revision' });
        await flushPromises();

        await vi.advanceTimersByTimeAsync(30_000); // past every backoff delay
        expect(sentOps()).not.toContain('JOIN_SCRIPT_ROOM');
      } finally {
        vi.useRealTimers();
      }

      expect(w.exists()).toBe(true);
    });

    it('skips the recovery retry during a live session, same as the mount-join guard', async () => {
      const w = await mountEditor();
      syncDraft({ '1': [snap('a')], '2': [] });
      await flushPromises();

      vi.useFakeTimers();
      try {
        useScriptDraftStore().roomClosed();
        await flushPromises();
        // A live session starts between the close and the scheduled retry firing.
        useSystemStore().currentShow = { current_session_id: 5 } as never;
        sendObj.mockClear();

        await vi.advanceTimersByTimeAsync(3_000);
        expect(sentOps()).not.toContain('JOIN_SCRIPT_ROOM');
      } finally {
        vi.useRealTimers();
      }

      expect(w.exists()).toBe(true);
    });

    it('backs off with increasing delays and gives up after exhausting the schedule, rather than retrying forever', async () => {
      // Mirrors the component's own VIEWER_RECOVERY_DELAYS_MS schedule.
      const delays = [3_000, 5_000, 10_000, 15_000, 30_000];
      const w = await mountEditor();
      syncDraft({ '1': [snap('a')], '2': [] });
      await flushPromises();

      vi.useFakeTimers();
      try {
        // Every retry attempt itself fails *immediately* (room never reopens) —
        // the worst case this backoff exists to guard against: without a cap,
        // this would retry in a tight loop forever. Rejecting it immediately
        // (rather than letting it hang) keeps each cycle's own timing exact,
        // instead of also waiting out the unrelated 15s join-stall watchdog.
        for (const delay of delays) {
          useScriptDraftStore().roomClosed();
          await flushPromises();
          sendObj.mockClear();
          await vi.advanceTimersByTimeAsync(delay);
          expect(sentOps()).toContain('JOIN_SCRIPT_ROOM');
        }

        // The schedule (5 entries) is now exhausted — the 6th failure gets no
        // further attempt scheduled at all.
        useScriptDraftStore().roomClosed();
        await flushPromises();
        sendObj.mockClear();
        await vi.advanceTimersByTimeAsync(60_000);
        expect(sentOps()).not.toContain('JOIN_SCRIPT_ROOM');

        // Succeeding afterwards resets the counter, so a *later* close starts
        // the schedule over from its shortest delay rather than staying capped.
        syncDraft({ '1': [snap('a')], '2': [] });
        await flushPromises();
        useScriptDraftStore().roomClosed();
        await flushPromises();
        sendObj.mockClear();
        await vi.advanceTimersByTimeAsync(delays[0]!);
        expect(sentOps()).toContain('JOIN_SCRIPT_ROOM');
      } finally {
        vi.useRealTimers();
      }

      expect(w.exists()).toBe(true);
    });

    it('does not attempt viewer recovery while an editor (joinFailed/Retry handles that case instead)', async () => {
      const w = await mountAsEditor();
      syncDraft({ '1': [snap('a')], '2': [] });
      await flushPromises();

      vi.useFakeTimers();
      try {
        useScriptDraftStore().roomClosed();
        await flushPromises();
        sendObj.mockClear();

        await vi.advanceTimersByTimeAsync(30_000);
        expect(sentOps()).not.toContain('JOIN_SCRIPT_ROOM');
      } finally {
        vi.useRealTimers();
      }

      expect(w.exists()).toBe(true);
    });
  });

  it('says a script needing repair once, with one thing to do', async () => {
    const w = await mountAsEditor();

    useScriptDraftStore().collabError({ error: 'broken', broken_script: true });
    await flushPromises();

    expect(w.find('[data-testid="script-broken"]').exists()).toBe(true);
    expect(w.text()).not.toContain('Could not open the script draft');
    expect(w.findAll('button').filter((b) => b.text() === 'Go to Revisions')).toHaveLength(1);
    expect(toast.error).not.toHaveBeenCalled();
  });

  describe('failing draft checkpoints (#1765)', () => {
    const WARNING = 'The server cannot back up this draft';

    it('warns an editor until checkpoints work again', async () => {
      const w = await mountAsEditor();
      syncDraft({ '1': [] });
      expect(w.text()).not.toContain(WARNING);

      useScriptDraftStore().checkpointFailing = true;
      await flushPromises();
      expect(w.text()).toContain(WARNING);

      useScriptDraftStore().checkpointFailing = false;
      await flushPromises();
      expect(w.text()).not.toContain(WARNING);
    });

    it('warns that a kept draft is not backed up', async () => {
      const w = await mountAsEditor();
      syncDraft({ '1': [] });
      const inModal = 'will be lost when the last person leaves the script or the server restarts';
      expect(w.text()).not.toContain(inModal);

      useScriptDraftStore().checkpointFailing = true;
      await flushPromises();

      expect(w.text()).toContain(inModal);
    });

    it('does not warn a viewer', async () => {
      const w = await mountEditor();
      syncDraft({ '1': [] });

      useScriptDraftStore().checkpointFailing = true;
      await flushPromises();

      expect(w.text()).not.toContain(WARNING);
    });
  });

  describe('presence popover (Phase 4 Step B, extended)', () => {
    const rows = (w: VueWrapper) => w.findAll('.presence-row-item');
    const rowFor = (w: VueWrapper, username: string) =>
      rows(w).find((r) => r.find('.presence-row-name').text().includes(username));

    it('renders everyone in ROOM_MEMBERS, marking self distinctly', async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [
        { user_id: 1, username: 'admin', role: 'viewer', client_id: 'me' },
        { user_id: 2, username: 'alex', role: 'editor', client_id: 'other' },
      ];
      await flushPromises();

      expect(rows(w)).toHaveLength(2);
      const self = rowFor(w, 'admin')!;
      expect(self.text()).toContain('You');
      expect(self.text()).toContain('viewer');
      const other = rowFor(w, 'alex')!;
      expect(other.text()).not.toContain('You');
      expect(other.text()).toContain('editor');
    });

    it('shows a background-viewer cutter as cutting, not merely viewing', async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [
        { user_id: 2, username: 'alex', role: 'viewer', client_id: 'other' },
      ];
      useScriptConfigStore().cutters = [{ internal_id: 'other', username: 'alex' }];
      await flushPromises();

      expect(rowFor(w, 'alex')!.text()).toContain('cutting');
    });

    it('shows an editor who is also cutting as editor, not cutting', async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [
        { user_id: 2, username: 'alex', role: 'editor', client_id: 'other' },
      ];
      useScriptConfigStore().cutters = [{ internal_id: 'other', username: 'alex' }];
      await flushPromises();

      const row = rowFor(w, 'alex')!;
      expect(row.text()).toContain('editor');
      expect(row.text()).not.toContain('cutting');
    });

    it('renders a member with no client_id without crashing or marking them self', async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [
        { user_id: 3, username: 'guest', role: 'viewer', client_id: null },
      ];
      await flushPromises();

      const row = rowFor(w, 'guest')!;
      expect(row.text()).toContain('viewer');
      expect(row.text()).not.toContain('You');
    });

    it('does not render the popover at all when the room is empty', async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [];
      await flushPromises();

      expect(rows(w)).toHaveLength(0);
    });

    it('updates live as ROOM_MEMBERS changes, without remounting', async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [
        { user_id: 1, username: 'admin', role: 'viewer', client_id: 'me' },
      ];
      await flushPromises();
      expect(rowFor(w, 'alex')).toBeUndefined();

      useScriptDraftStore().members = [
        { user_id: 1, username: 'admin', role: 'viewer', client_id: 'me' },
        { user_id: 2, username: 'alex', role: 'editor', client_id: 'other' },
      ];
      await flushPromises();
      expect(rowFor(w, 'alex')!.text()).toContain('editor');
    });

    it("shows self's own page and open-line count", async () => {
      const w = await mountAsEditor();
      useScriptDraftStore().members = [
        { user_id: 1, username: 'admin', role: 'editor', client_id: 'me' },
      ];
      syncDraft({ '1': [snap('a')], '2': [] });
      await flushPromises();
      await button(w, 'Next Page')!.trigger('click');
      await flushPromises();

      expect(rowFor(w, 'admin')!.text()).toContain('Page 2');
    });

    it("shows another member's page from their awareness broadcast, and offers Jump to", async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [
        { user_id: 2, username: 'alex', role: 'editor', client_id: 'other' },
      ];
      useScriptDraftStore().remoteAwareness = {
        other: { openLineUids: ['line-1'], currentPage: 3 },
      };
      await flushPromises();

      const row = rowFor(w, 'alex')!;
      expect(row.text()).toContain('Page 3');
      expect(row.text()).toContain('1 line open');
      expect(row.attributes('disabled')).toBeUndefined();
    });

    it('disables Jump to for a member with no known page yet', async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [
        { user_id: 2, username: 'alex', role: 'editor', client_id: 'other' },
      ];
      await flushPromises();

      expect(rowFor(w, 'alex')!.attributes('disabled')).toBeDefined();
    });

    it('jumping to a member on a different page navigates there', async () => {
      const w = await mountAsEditor();
      useScriptDraftStore().members = [
        { user_id: 2, username: 'alex', role: 'editor', client_id: 'other' },
      ];
      useScriptDraftStore().remoteAwareness = { other: { openLineUids: [], currentPage: 5 } };
      syncDraft({ '1': [snap('a')], '5': [snap('b')] });
      await flushPromises();

      await rowFor(w, 'alex')!.trigger('click');
      await flushPromises();

      expect(w.text()).toContain('Current Page: 5');
    });

    it('does not offer Jump to on the self row', async () => {
      const w = await mountEditor();
      useScriptDraftStore().members = [
        { user_id: 1, username: 'admin', role: 'viewer', client_id: 'me' },
      ];
      await flushPromises();

      expect(rowFor(w, 'admin')!.find('.presence-jump').exists()).toBe(false);
    });
  });

  describe('line-level open indicators (Phase 4 Step C)', () => {
    function decodeAwareness(): { clientId: string; openLineUids: string[] } {
      const call = sendObj.mock.calls.find((c) => (c[0] as { OP: string }).OP === 'YJS_AWARENESS');
      expect(call).toBeDefined();
      const payload = (call![0] as { DATA: { payload: string } }).DATA.payload;
      return JSON.parse(atob(payload));
    }

    /**
     * mountAsEditor() with an empty draft, then opens one fresh blank line via
     * Add Dialogue — the common starting point several tests below build on.
     */
    async function mountWithOneOpenLine(): Promise<VueWrapper> {
      const w = await mountAsEditor();
      syncDraft({ '1': [] });
      seedRealPage(1);
      await flushPromises();
      await button(w, 'Add Dialogue')!.trigger('click');
      await flushPromises();
      return w;
    }

    it('broadcasts YJS_AWARENESS with the open line uid when a line is opened via Add Dialogue', async () => {
      const w = await mountAsEditor();
      syncDraft({ '1': [] });
      seedRealPage(1);
      await flushPromises();
      sendObj.mockClear();

      await button(w, 'Add Dialogue')!.trigger('click');
      await flushPromises();

      const state = decodeAwareness();
      expect(state.clientId).toBe('me');
      expect(state.openLineUids).toHaveLength(1);
    });

    it('broadcasts the open line uid when an existing line is opened via Edit', async () => {
      const w = await mountAsEditor();
      syncDraft({ '1': [snap('line-1')] });
      await flushPromises();
      sendObj.mockClear();

      w.findComponent(ViewerStub).vm.$emit('edit-line');
      await flushPromises();

      const state = decodeAwareness();
      expect(state.openLineUids).toEqual(['line-1']);
    });

    it('broadcasts an empty open-line set when an open line is deleted', async () => {
      const w = await mountWithOneOpenLine();
      sendObj.mockClear();

      // Deleting the only open line leaves editingLines truly empty — there is no
      // auto-chain to another blank line any more (Enter's finishAndAddLine is the
      // only thing that opens a new line on its own now; see doneEditingLine).
      w.findComponent(LineEditorStub).vm.$emit('deleteLine');
      await flushPromises();

      const state = decodeAwareness();
      expect(state.openLineUids).toEqual([]);
    });

    it('broadcasts the newly inserted line uid on top of what was already open, when a line is inserted via the add-line menu', async () => {
      const w = await mountWithOneOpenLine();
      sendObj.mockClear();

      (w.vm as unknown as { insertLineAt: (index: number, lineType: number) => void }).insertLineAt(
        0,
        LINE_TYPES.DIALOGUE
      );
      await flushPromises();

      const state = decodeAwareness();
      // Two lines now open: the one from Add Dialogue, and the newly inserted one —
      // proves insertLineAt's own broadcastOpenLines call fires, on top of (not
      // instead of) what was already open.
      expect(state.openLineUids).toHaveLength(2);
    });

    it('broadcasts an empty open-line set when editor status is lost (Stop Editing confirmed)', async () => {
      const w = await mountAsEditor();
      syncDraft({ '1': [snap('line-1')] });
      await flushPromises();
      w.findComponent(ViewerStub).vm.$emit('edit-line');
      await flushPromises();
      sendObj.mockClear();

      useScriptConfigStore().editors = [];
      await flushPromises();

      const state = decodeAwareness();
      expect(state.openLineUids).toEqual([]);
    });

    it('broadcasts an empty open-line set once an existing (non-chaining) line is closed', async () => {
      const w = await mountAsEditor();
      syncDraft({ '1': [snap('line-1')] });
      await flushPromises();
      w.findComponent(ViewerStub).vm.$emit('edit-line');
      await flushPromises();
      sendObj.mockClear();

      w.findComponent(LineEditorStub).vm.$emit('doneEditing');
      await flushPromises();

      const state = decodeAwareness();
      expect(state.openLineUids).toEqual([]);
    });

    it('re-broadcasts open lines whenever room membership changes', async () => {
      const w = await mountWithOneOpenLine();
      sendObj.mockClear();

      useScriptDraftStore().members = [
        { user_id: 1, username: 'me', role: 'editor', client_id: 'me' },
        { user_id: 2, username: 'alex', role: 'viewer', client_id: 'other' },
      ];
      await flushPromises();

      const state = decodeAwareness();
      expect(state.openLineUids).toHaveLength(1);
    });

    it('includes the current page in every awareness broadcast, updated on navigation', async () => {
      const w = await mountAsEditor();
      syncDraft({ '1': [snap('a')], '2': [snap('b')] });
      await flushPromises();
      sendObj.mockClear();

      await button(w, 'Next Page')!.trigger('click');
      await flushPromises();

      const state = decodeAwareness() as { currentPage?: number };
      expect(state.currentPage).toBe(2);
    });

    it('passes remoteAwareness through to the matching line, by _uid', async () => {
      const w = await mountEditor();
      syncDraft({ '1': [snap('line-1'), snap('line-2')] });
      useScriptDraftStore().members = [
        { user_id: 2, username: 'alex', role: 'viewer', client_id: 'other' },
      ];
      useScriptDraftStore().remoteAwareness = { other: { openLineUids: ['line-1'] } };
      await flushPromises();

      const viewers = w.findAllComponents(ViewerStub);
      const line1 = viewers.find((c) => (c.props('line') as { _uid: string })._uid === 'line-1')!;
      const line2 = viewers.find((c) => (c.props('line') as { _uid: string })._uid === 'line-2')!;
      expect(line1.props('remoteEditors')).toEqual(['alex']);
      expect(line2.props('remoteEditors')).toEqual([]);
    });

    it('dedupes two different client_ids sharing the same username on the same line', async () => {
      // The e2e harness for this exact feature logs both browsers in as "admin", so
      // two sessions of the same user on one line is the normal setup, not a corner
      // case — without dedup this would push 'admin' twice, colliding on :key.
      const w = await mountEditor();
      syncDraft({ '1': [snap('line-1')] });
      useScriptDraftStore().members = [
        { user_id: 1, username: 'admin', role: 'viewer', client_id: 'tab-a' },
        { user_id: 1, username: 'admin', role: 'viewer', client_id: 'tab-b' },
      ];
      useScriptDraftStore().remoteAwareness = {
        'tab-a': { openLineUids: ['line-1'] },
        'tab-b': { openLineUids: ['line-1'] },
      };
      await flushPromises();

      const line1 = w
        .findAllComponents(ViewerStub)
        .find((c) => (c.props('line') as { _uid: string })._uid === 'line-1')!;
      expect(line1.props('remoteEditors')).toEqual(['admin']);
    });

    it('skips a remoteAwareness entry for a client_id not (yet) in members, rather than showing "unknown"', async () => {
      const w = await mountEditor();
      syncDraft({ '1': [snap('line-1')] });
      useScriptDraftStore().members = [];
      useScriptDraftStore().remoteAwareness = { 'not-a-member': { openLineUids: ['line-1'] } };
      await flushPromises();

      const line1 = w
        .findAllComponents(ViewerStub)
        .find((c) => (c.props('line') as { _uid: string })._uid === 'line-1')!;
      expect(line1.props('remoteEditors')).toEqual([]);
    });
  });

  describe('line editing (Step 3)', () => {
    async function mountSyncedEditor(): Promise<VueWrapper> {
      becomeEditor();
      const w = await mountEditor();
      seedRealPage(1);
      seedRealPage(2);
      useScriptDraftStore().status = 'synced';
      await flushPromises();
      return w;
    }

    it('Add Dialogue appends a line inheriting act/scene and character from the previous line, and opens its editor', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid } = writer.addLine(1, {
        lineType: LINE_TYPES.DIALOGUE,
        actId: 3,
        sceneId: 7,
      });
      const parts = useScriptDraftStore()
        .getPageSnapshot(1)
        .find((l) => l._uid === lineUid)!.parts;
      writer.setPartCharacter(1, lineUid, parts[0]!._uid, 9, null);
      await flushPromises();

      await button(w, 'Add Dialogue')!.trigger('click');
      await flushPromises();

      const editors = w.findAllComponents(LineEditorStub);
      expect(editors).toHaveLength(1);
      const newLine = editors[0]!.props('line') as DraftScriptLine;
      expect(newLine.act_id).toBe(3);
      expect(newLine.scene_id).toBe(7);
      expect(newLine.line_type).toBe(LINE_TYPES.DIALOGUE);
      // The classic editor keeps the same speaker selected by default when chaining
      // "Add Dialogue" repeatedly — a mutant dropping the seeded `part` on `addLine`
      // would leave this null (see PR #1479 review round 1).
      expect(newLine.line_parts[0]?.character_id).toBe(9);
    });

    it("retypeLine at index 0 of page 2 inherits act/scene/character from page 1's last line", async () => {
      // Regression: draftLines.value[index - 1] only sees the current page, so
      // at index 0 this was always undefined, giving the replacement line a
      // null act/scene with no selectors shown to fix it (previousLine comes
      // from draftPages.previousLineOf, which does cross pages). Retyping to
      // Dialogue also used to lose the inherited character, since no `part`
      // was passed to the replacement addLine the way addNewLine/insertLineAt
      // both do.
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      writer.addLine(1, { lineType: LINE_TYPES.DIALOGUE, actId: 3, sceneId: 7 });
      const page1Parts = useScriptDraftStore().getPageSnapshot(1)[0]!.parts;
      writer.setPartCharacter(
        1,
        useScriptDraftStore().getPageSnapshot(1)[0]!._uid,
        page1Parts[0]!._uid,
        9,
        null
      );
      await flushPromises();

      await button(w, 'Next Page')!.trigger('click');
      await flushPromises();
      const { lineUid } = writer.addLine(2, {
        lineType: LINE_TYPES.STAGE_DIRECTION,
        actId: null,
        sceneId: null,
      });
      await flushPromises();
      (w.vm as unknown as { beginEditingLine: (lineUid: string) => void }).beginEditingLine(
        lineUid
      );
      await flushPromises();

      editorLine(w, lineUid)!.vm.$emit('retypeLine', LINE_TYPES.DIALOGUE);
      await flushPromises();

      const replaced = w.findAllComponents(LineEditorStub)[0]!.props('line') as DraftScriptLine;
      expect(replaced.act_id).toBe(3);
      expect(replaced.scene_id).toBe(7);
      expect(replaced.line_parts[0]?.character_id).toBe(9);
    });

    it('plain Done on an auto-added line just closes it — no chaining any more', async () => {
      const w = await mountSyncedEditor();

      await button(w, 'Add Dialogue')!.trigger('click');
      await flushPromises();
      const firstUid = (w.findAllComponents(LineEditorStub)[0]!.props('line') as DraftScriptLine)
        ._uid;

      editorLine(w, firstUid)!.vm.$emit('doneEditing');
      await flushPromises();

      // The finished line is no longer open, and nothing new opened in its place —
      // chaining is now Enter's job (finishAndAddLine), not Done's (Design E).
      expect(editorLine(w, firstUid)).toBeUndefined();
      expect(w.findAllComponents(LineEditorStub)).toHaveLength(0);
    });

    it('Enter (finishAndAddLine) on any open line chains into a new blank one right after it', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid } = addDialogueLine(writer);
      await flushPromises();
      (w.vm as unknown as { beginEditingLine: (lineUid: string) => void }).beginEditingLine(
        lineUid
      );
      await flushPromises();

      editorLine(w, lineUid)!.vm.$emit('finishAndAddLine');
      await flushPromises();

      // The finished line is no longer open; exactly one new blank line is.
      expect(editorLine(w, lineUid)).toBeUndefined();
      expect(w.findAllComponents(LineEditorStub)).toHaveLength(1);
    });

    it('deleting an open line removes it and does not chain a new one', async () => {
      const w = await mountSyncedEditor();
      await button(w, 'Add Dialogue')!.trigger('click');
      await flushPromises();
      const uid = (w.findAllComponents(LineEditorStub)[0]!.props('line') as DraftScriptLine)._uid;

      editorLine(w, uid)!.vm.$emit('deleteLine');
      await flushPromises();

      expect(w.findAllComponents(LineEditorStub)).toHaveLength(0);
      expect(w.findAll('.row-stub')).toHaveLength(0);
    });

    it('insertLineAt adds a line after the clicked one, inheriting its act/scene', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      writer.addLine(1, { lineType: LINE_TYPES.SPACING, actId: 5, sceneId: 9 });
      writer.addLine(1, { lineType: LINE_TYPES.SPACING, actId: 5, sceneId: 9 });
      await flushPromises();
      expect(w.findAll('.row-stub')).toHaveLength(2);

      (w.vm as unknown as { insertLineAt: (index: number, lineType: number) => void }).insertLineAt(
        0,
        LINE_TYPES.STAGE_DIRECTION
      );
      await flushPromises();

      // A third line now exists and is open for editing (not a viewer row).
      expect(w.findAll('.row-stub')).toHaveLength(2);
      const editors = w.findAllComponents(LineEditorStub);
      expect(editors).toHaveLength(1);
      const inserted = editors[0]!.props('line') as DraftScriptLine;
      expect(inserted.act_id).toBe(5);
      expect(inserted.scene_id).toBe(9);
      expect(inserted.line_type).toBe(LINE_TYPES.STAGE_DIRECTION);
    });

    it("insertLineAt inherits the anchor dialogue line's character too", async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid } = addDialogueLine(writer);
      const parts = useScriptDraftStore()
        .getPageSnapshot(1)
        .find((l) => l._uid === lineUid)!.parts;
      writer.setPartCharacter(1, lineUid, parts[0]!._uid, 4, null);
      await flushPromises();

      (w.vm as unknown as { insertLineAt: (index: number, lineType: number) => void }).insertLineAt(
        0,
        LINE_TYPES.DIALOGUE
      );
      await flushPromises();

      const inserted = w.findAllComponents(LineEditorStub)[0]!.props('line') as DraftScriptLine;
      expect(inserted.line_parts[0]?.character_id).toBe(4);
    });

    it('does not show Add Dialogue before the draft is synced', async () => {
      becomeEditor();
      const w = await mountEditor();
      expect(button(w, 'Add Dialogue')).toBeUndefined();
    });

    it('clears open editors when editor status is lost', async () => {
      const w = await mountSyncedEditor();
      await button(w, 'Add Dialogue')!.trigger('click');
      await flushPromises();
      expect(w.findAllComponents(LineEditorStub)).toHaveLength(1);

      useScriptConfigStore().editors = [];
      await flushPromises();

      expect((w.vm as unknown as { editingLines: Set<string> }).editingLines.size).toBe(0);
    });
  });

  describe('save, stop & discard (Step 4)', () => {
    function vm(w: VueWrapper) {
      return w.vm as unknown as {
        editingLines: Set<string>;
        autosaveTick: () => void;
        setupAutoSave: () => void;
      };
    }

    /** mountAsEditor() plus a synced draft — the common starting point for most tests. */
    async function mountSyncedDraft(
      pages: Record<string, SnapshotLine[]> = { '1': [], '2': [] }
    ): Promise<VueWrapper> {
      const w = await mountAsEditor();
      syncDraft(pages);
      return w;
    }

    it('Save is disabled with nothing to save', async () => {
      const w = await mountSyncedDraft();
      await flushPromises();

      expect(button(w, 'Save')!.attributes('disabled')).toBeDefined();
    });

    it('Save enables once the draft is dirty', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();

      expect(button(w, 'Save')!.attributes('disabled')).toBeUndefined();
    });

    it('Save stays disabled while a line is open for editing, with a reason', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();
      vm(w).editingLines.add('open-line');
      await flushPromises();

      const save = button(w, 'Save')!;
      expect(save.attributes('disabled')).toBeDefined();
      expect(save.attributes('title')).toBe('Finish editing the open line(s) before saving');
      // A disabled <button>'s own title never shows as a tooltip — Chromium (and
      // most browsers) suppress hover events, including the ones a tooltip needs,
      // for a disabled form control entirely (confirmed live). The reason must
      // also be rendered as plain visible text, not just set as an attribute.
      expect(w.find('.save-disabled-reason').text()).toBe(
        'Finish editing the open line(s) before saving'
      );
    });

    it('Save stays disabled when the draft contains an invalid line, naming the page', async () => {
      // A dialogue line with no parts — invalid; see scriptDraftValidation.ts.
      const w = await mountSyncedDraft({ '1': [snap('bad')], '2': [] });
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();

      const save = button(w, 'Save')!;
      expect(save.attributes('disabled')).toBeDefined();
      expect(save.attributes('title')).toBe(
        'Page 1: Dialogue lines must have at least one line part'
      );
      expect(w.find('.save-disabled-reason').text()).toBe(
        'Page 1: Dialogue lines must have at least one line part'
      );
    });

    it('Save stays disabled with no reason shown while already saving', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      useScriptDraftStore().isDraftSaving = true;
      await flushPromises();

      const save = button(w, 'Save')!;
      expect(save.attributes('disabled')).toBeDefined();
      expect(save.attributes('title')).toBeUndefined();
    });

    it('clicking Save sends SAVE_SCRIPT_DRAFT and marks the draft as saving', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();

      await button(w, 'Save')!.trigger('click');

      expect(sentOps()).toContain('SAVE_SCRIPT_DRAFT');
      expect(useScriptDraftStore().isDraftSaving).toBe(true);
    });

    it('clicking Save while disconnected does not show the progress modal', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();
      // saveDraft() can fail synchronously (socket down) without ever setting
      // isDraftSaving — the modal must not open for a save that never started.
      const showSpy = vi.spyOn(
        (w.vm as unknown as { saveModal: { show: () => void } }).saveModal,
        'show'
      );
      sendObj.mockReturnValueOnce(false);

      await button(w, 'Save')!.trigger('click');

      expect(showSpy).not.toHaveBeenCalled();
      expect(useScriptDraftStore().isDraftSaving).toBe(false);
    });

    it('clicking Save while disabled does nothing', async () => {
      const w = await mountSyncedDraft(); // not dirty — Save is disabled
      await flushPromises();

      await button(w, 'Save')!.trigger('click');

      expect(sentOps()).not.toContain('SAVE_SCRIPT_DRAFT');
    });

    it('Stop Editing sends STOP immediately when the draft has nothing unsaved', async () => {
      const w = await mountSyncedDraft();
      await flushPromises();

      sendObj.mockClear(); // drop the mount's own JOIN_SCRIPT_ROOM
      await button(w, 'Stop Editing')!.trigger('click');

      expect(sentOps()).toEqual(['STOP_SCRIPT_EDIT']);
    });

    it('Stop Editing is disabled while a save is in flight', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftSaving = true;
      await flushPromises();

      expect(button(w, 'Stop Editing')!.attributes('disabled')).toBeDefined();
    });

    it('Stop Editing holds off STOP and offers Keep/Discard when the draft is dirty', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();

      sendObj.mockClear();
      await button(w, 'Stop Editing')!.trigger('click');

      expect(sentOps()).toEqual([]);
      expect(button(w, 'Keep Draft')).toBeDefined();
      expect(button(w, 'Discard')).toBeDefined();
    });

    it('Stop Editing also offers Keep/Discard for a resumed kept draft that is not locally dirty', async () => {
      const w = await mountSyncedDraft();
      useScriptConfigStore().hasDraft = true; // D8: a kept draft from an earlier session
      await flushPromises();

      sendObj.mockClear();
      await button(w, 'Stop Editing')!.trigger('click');

      expect(sentOps()).toEqual([]);
    });

    it('Keep Draft sends STOP, preserving the draft server-side', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();
      sendObj.mockClear();
      await button(w, 'Stop Editing')!.trigger('click');

      await button(w, 'Keep Draft')!.trigger('click');

      expect(sentOps()).toEqual(['STOP_SCRIPT_EDIT']);
      expect((w.vm as unknown as { stopRequested: boolean }).stopRequested).toBe(true);
    });

    it('Discard sends DISCARD_SCRIPT_DRAFT, not STOP', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();
      sendObj.mockClear();
      await button(w, 'Stop Editing')!.trigger('click');

      await button(w, 'Discard')!.trigger('click');

      expect(sentOps()).toEqual(['DISCARD_SCRIPT_DRAFT']);
      expect((w.vm as unknown as { stopRequested: boolean }).stopRequested).toBe(true);
    });

    it('Discard recovers from the idle/join-failed state, where discardDraft has no isDraftActive guard', async () => {
      const w = await mountAsEditor();
      // The join was rejected — status falls back to 'idle' (isDraftActive
      // false) — but the server still reports a kept draft, so we're still a
      // phantom "editor" with no room. Stop Editing must still offer Discard
      // as a way out, and Discard must still reach the server from here.
      useScriptDraftStore().collabError({ error: 'No show loaded' });
      useScriptConfigStore().hasDraft = true;
      await flushPromises();
      expect(useScriptDraftStore().isDraftActive).toBe(false);
      sendObj.mockClear();

      await button(w, 'Stop Editing')!.trigger('click');
      await button(w, 'Discard')!.trigger('click');

      expect(sentOps()).toEqual(['DISCARD_SCRIPT_DRAFT']);
      expect((w.vm as unknown as { stopRequested: boolean }).stopRequested).toBe(true);
    });

    it('Keep Editing sends nothing and leaves the draft open', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();
      sendObj.mockClear();
      await button(w, 'Stop Editing')!.trigger('click');

      await button(w, 'Keep Editing')!.trigger('click');

      expect(sentOps()).toEqual([]);
      expect(useScriptDraftStore().isDraftActive).toBe(true);
    });

    it('warns that other editors will lose their work too, only when they are present', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();
      expect(w.text()).not.toContain('also editing');

      useScriptConfigStore().editors = [
        { internal_id: 'me', username: 'admin' },
        { internal_id: 'other', username: 'bob' },
      ];
      await flushPromises();

      expect(w.text()).toContain('bob');
      expect(w.text()).toContain('also editing');
    });

    it('shows an Unsaved draft indicator exactly when the config status says there is one', async () => {
      const w = await mountEditor();
      expect(w.text()).not.toContain('Unsaved draft');

      useScriptConfigStore().hasDraft = true;
      await flushPromises();
      expect(w.text()).toContain('Unsaved draft');

      useScriptConfigStore().hasDraft = false;
      await flushPromises();
      expect(w.text()).not.toContain('Unsaved draft');
    });

    it('autosaveTick saves when nothing blocks it', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();

      vm(w).autosaveTick();

      expect(sentOps()).toContain('SAVE_SCRIPT_DRAFT');
    });

    it('autosaveTick skips silently while a line is open for editing', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();
      vm(w).editingLines.add('open-line');

      vm(w).autosaveTick();

      expect(sentOps()).not.toContain('SAVE_SCRIPT_DRAFT');
    });

    it('autosaveTick skips silently when the draft contains an invalid line', async () => {
      const w = await mountSyncedDraft({ '1': [snap('bad')], '2': [] });
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();

      vm(w).autosaveTick();

      expect(sentOps()).not.toContain('SAVE_SCRIPT_DRAFT');
    });

    it('autosaveTick does nothing when there is nothing to save', async () => {
      const w = await mountSyncedDraft(); // not dirty, no kept draft

      vm(w).autosaveTick();

      expect(sentOps()).not.toContain('SAVE_SCRIPT_DRAFT');
    });

    it('auto-save fires on the configured interval while enabled, and stops once disabled', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();

      vi.useFakeTimers();
      try {
        useUserStore().userSettings = {
          enable_script_auto_save: true,
          script_auto_save_interval: 1,
        };
        await nextTick(); // the userSettings watcher re-arms useAutoSave under fake timers

        vi.advanceTimersByTime(60_000);
        expect(sentOps()).toContain('SAVE_SCRIPT_DRAFT');

        sendObj.mockClear();
        // Only the switch changes, as in a real refetch
        useUserStore().userSettings = {
          enable_script_auto_save: false,
          script_auto_save_interval: 1,
        };
        await nextTick();
        vi.advanceTimersByTime(5 * 60_000);
        expect(sentOps()).not.toContain('SAVE_SCRIPT_DRAFT');
      } finally {
        vi.useRealTimers();
      }
    });

    it('does not restart the auto-save interval when an unrelated setting is saved', async () => {
      const w = await mountSyncedDraft();
      useScriptDraftStore().isDraftDirty = true;
      await flushPromises();

      vi.useFakeTimers();
      try {
        const settings = { enable_script_auto_save: true, script_auto_save_interval: 1 };
        useUserStore().userSettings = settings;
        await nextTick();
        vi.advanceTimersByTime(40_000);

        // A refetch replaces the whole object
        useUserStore().userSettings = { ...settings, table_page_sizes: { config_acts: 25 } };
        await nextTick();
        vi.advanceTimersByTime(20_000);

        expect(sentOps()).toContain('SAVE_SCRIPT_DRAFT');
      } finally {
        vi.useRealTimers();
      }
    });
  });

  describe('selection and bulk actions (Step 4, Design E)', () => {
    async function mountSyncedEditor(): Promise<VueWrapper> {
      const w = await mountAsEditor();
      seedRealPage(1);
      seedRealPage(2);
      useScriptDraftStore().status = 'synced';
      await flushPromises();
      return w;
    }

    function vm(w: VueWrapper) {
      return w.vm as unknown as {
        bulkEditStart: { page: number; lineUid: string } | null;
        bulkEditEnd: { page: number; lineUid: string } | null;
        selectionCount: number;
        selectionRangeLabel: string;
        onToggleSelect: (lineUid: string, index: number) => void;
        clearSelection: () => void;
        applyToSelection: (payload: BulkEditPayload) => void;
        onSetCharacterApply: (assignee: CharacterAssignee) => void;
        onMoveToSceneApply: (payload: { actId: number; sceneId: number }) => void;
        onDeleteSelection: () => void;
        navigateTo: (page: number) => Promise<void>;
      };
    }

    it('a click on an untouched line selects just that one line', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid } = addSpacingLine(writer);
      await flushPromises();

      vm(w).onToggleSelect(lineUid, 0);

      expect(vm(w).selectionCount).toBe(1);
    });

    it('a second click on the sole selected line deselects it instead of re-selecting it', async () => {
      // Regression: re-setting bulkEditStart/End to the exact {page, lineUid}
      // they already held was a no-op Vue never saw as a change, so the
      // checkbox's native checked state (already flipped by the browser on
      // click) never got reconciled back — it looked unchecked while the
      // selection bar still reported the line selected.
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid } = addSpacingLine(writer);
      await flushPromises();

      vm(w).onToggleSelect(lineUid, 0);
      expect(vm(w).selectionCount).toBe(1);
      vm(w).onToggleSelect(lineUid, 0);

      expect(vm(w).selectionCount).toBe(0);
    });

    it('a second click extends the range to cover both lines', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid: firstUid } = addSpacingLine(writer);
      const { lineUid: secondUid } = addSpacingLine(writer);
      await flushPromises();

      vm(w).onToggleSelect(firstUid, 0);
      vm(w).onToggleSelect(secondUid, 1);

      expect(vm(w).selectionCount).toBe(2);
      expect(vm(w).selectionRangeLabel).toBe('Lines 1 to 2');
    });

    it("a click on the range's own start line shrinks it, keeping the rest selected", async () => {
      // Regression: this used to collapse the whole range down to just the
      // clicked line, deselecting everything else — Tim found this
      // surprising when he wanted to drop just one end of a selection.
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid: firstUid } = addSpacingLine(writer);
      const { lineUid: secondUid } = addSpacingLine(writer);
      await flushPromises();

      vm(w).onToggleSelect(firstUid, 0);
      vm(w).onToggleSelect(secondUid, 1);
      vm(w).onToggleSelect(firstUid, 0);

      expect(vm(w).selectionCount).toBe(1);
      expect(vm(w).selectionRangeLabel).toBe('Line 2');
    });

    it('a click on a genuinely interior line still collapses the range to just that line', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid: firstUid } = addSpacingLine(writer);
      addSpacingLine(writer);
      const { lineUid: thirdUid } = addSpacingLine(writer);
      await flushPromises();

      vm(w).onToggleSelect(firstUid, 0);
      vm(w).onToggleSelect(thirdUid, 2);
      // Line 2 (index 1) is interior to the 0-2 range — neither boundary. The
      // uid passed here is never actually used: onToggleSelect re-derives it
      // from the index via draftLines.
      vm(w).onToggleSelect('unused', 1);

      expect(vm(w).selectionCount).toBe(1);
      expect(vm(w).selectionRangeLabel).toBe('Line 2');
    });

    it('hovering a checkbox previews which lines would change, through the real template wiring', async () => {
      // Goes through ScriptLineViewer's own hover-checkbox/unhover-checkbox
      // events and previewed prop (via ViewerStub, which now declares both),
      // not vm(w) directly — a typo in the template's event or prop name
      // would still pass a vm()-only test but fail this one.
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      for (let i = 0; i < 4; i++) {
        addSpacingLine(writer);
      }
      await flushPromises();

      const viewers = w.findAllComponents(ViewerStub);
      viewers[0]!.vm.$emit('toggle-select');
      viewers[1]!.vm.$emit('toggle-select');
      await flushPromises();
      expect(vm(w).selectionRangeLabel).toBe('Lines 1 to 2');

      // Hovering line 4 (outside the range) previews extending to cover it —
      // lines 3 and 4 would newly join the selection, lines 1-2 are unaffected.
      viewers[3]!.vm.$emit('hover-checkbox');
      await flushPromises();
      expect(viewers.map((v) => v.props('previewed'))).toEqual([false, false, true, true]);

      viewers[3]!.vm.$emit('unhover-checkbox');
      await flushPromises();
      expect(viewers.map((v) => v.props('previewed'))).toEqual([false, false, false, false]);

      // Hovering line 1 (the range's own start) previews shrinking it away —
      // only that one line would change.
      viewers[0]!.vm.$emit('hover-checkbox');
      await flushPromises();
      expect(viewers.map((v) => v.props('previewed'))).toEqual([true, false, false, false]);
    });

    it('clearSelection resets the range', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid } = addSpacingLine(writer);
      await flushPromises();
      vm(w).onToggleSelect(lineUid, 0);

      vm(w).clearSelection();

      expect(vm(w).selectionCount).toBe(0);
    });

    it('navigating to another page clears the active selection', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid } = addSpacingLine(writer);
      addSpacingLine(writer, 2);
      await flushPromises();
      vm(w).onToggleSelect(lineUid, 0);
      expect(vm(w).selectionCount).toBe(1);

      await vm(w).navigateTo(2);

      expect(vm(w).selectionCount).toBe(0);
    });

    it('applies act/scene to every line in the range, inclusive', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid: firstUid } = addSpacingLine(writer);
      const { lineUid: secondUid } = addSpacingLine(writer);
      addSpacingLine(writer);
      await flushPromises();
      vm(w).onToggleSelect(firstUid, 0);
      vm(w).onToggleSelect(secondUid, 1); // leaves line index 2 out of range

      vm(w).applyToSelection({ kind: 'actScene', actId: 9, sceneId: 8 });
      await flushPromises();

      const page1 = useScriptDraftStore().getPageSnapshot(1);
      expect(page1[0]!.act_id).toBe(9);
      expect(page1[0]!.scene_id).toBe(8);
      expect(page1[1]!.act_id).toBe(9);
      expect(page1[1]!.scene_id).toBe(8);
      // Out of range — untouched.
      expect(page1[2]!.act_id).toBe(1);
      expect(page1[2]!.scene_id).toBe(1);
    });

    it('assigns a character to the chosen part across the range', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid: firstUid } = addDialogueLine(writer);
      const { lineUid: secondUid } = addDialogueLine(writer);
      await flushPromises();
      vm(w).onToggleSelect(firstUid, 0);
      vm(w).onToggleSelect(secondUid, 1);

      vm(w).onSetCharacterApply({ partIndex: 1, characterId: 42, characterGroupId: null });
      await flushPromises();

      const page1 = useScriptDraftStore().getPageSnapshot(1);
      expect(page1[0]!.parts[0]?.character_id).toBe(42);
      expect(page1[1]!.parts[0]?.character_id).toBe(42);
      // Applying clears the selection, same as the old modal's auto-exit.
      expect(vm(w).selectionCount).toBe(0);
    });

    it('skips a line that has no part at the chosen index', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      // A spacing line has no parts at all — nothing for partIndex 1 to land on.
      const { lineUid: firstUid } = addSpacingLine(writer);
      const { lineUid: secondUid } = addDialogueLine(writer);
      await flushPromises();
      vm(w).onToggleSelect(firstUid, 0);
      vm(w).onToggleSelect(secondUid, 1);

      // Should not throw for the partless line, and still reach the dialogue line.
      vm(w).onSetCharacterApply({ partIndex: 1, characterId: 7, characterGroupId: null });
      await flushPromises();

      const page1 = useScriptDraftStore().getPageSnapshot(1);
      expect(page1[1]!.parts[0]?.character_id).toBe(7);
      // The partless line is reported rather than silently dropped.
      const { toast } = await import('@/js/toast');
      expect(toast.warning).toHaveBeenCalledWith(
        '1 selected line has no part 1, so it was skipped.'
      );
    });

    it('reports the plural count when several selected lines lack the chosen part', async () => {
      const { toast } = await import('@/js/toast');
      vi.mocked(toast.warning).mockClear();
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid: a } = addSpacingLine(writer);
      const { lineUid: b } = addSpacingLine(writer);
      const { lineUid: c } = addDialogueLine(writer);
      await flushPromises();
      vm(w).onToggleSelect(a, 0);
      vm(w).onToggleSelect(c, 2);
      expect(vm(w).selectionCount).toBe(3);
      void b;

      vm(w).onSetCharacterApply({ partIndex: 1, characterId: 7, characterGroupId: null });
      await flushPromises();

      expect(toast.warning).toHaveBeenCalledWith(
        '2 selected lines have no part 1, so they were skipped.'
      );
    });

    it('onMoveToSceneApply applies act/scene and clears the selection', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid } = addSpacingLine(writer);
      await flushPromises();
      vm(w).onToggleSelect(lineUid, 0);

      vm(w).onMoveToSceneApply({ actId: 5, sceneId: 6 });
      await flushPromises();

      expect(useScriptDraftStore().getPageSnapshot(1)[0]!.act_id).toBe(5);
      expect(vm(w).selectionCount).toBe(0);
    });

    it('applyToSelection is a no-op when nothing is selected', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      addSpacingLine(writer);
      await flushPromises();

      vm(w).applyToSelection({ kind: 'actScene', actId: 9, sceneId: 9 });
      await flushPromises();

      expect(useScriptDraftStore().getPageSnapshot(1)[0]!.act_id).toBe(1);
    });

    it('still applies to the boundary lines when a line inside the range (not a boundary) is deleted before applying', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid: startUid } = addSpacingLine(writer);
      const { lineUid: middleUid } = addSpacingLine(writer);
      const { lineUid: endUid } = addSpacingLine(writer);
      await flushPromises();
      vm(w).onToggleSelect(startUid, 0);
      vm(w).onToggleSelect(endUid, 2);

      writer.deleteLine(1, middleUid);
      await flushPromises();
      vm(w).applyToSelection({ kind: 'actScene', actId: 9, sceneId: 8 });
      await flushPromises();

      const page1 = useScriptDraftStore().getPageSnapshot(1);
      expect(page1).toHaveLength(2);
      const byUid = (uid: string) => page1.find((l) => l._uid === uid);
      expect(byUid(startUid)!.act_id).toBe(9);
      expect(byUid(startUid)!.scene_id).toBe(8);
      expect(byUid(endUid)!.act_id).toBe(9);
      expect(byUid(endUid)!.scene_id).toBe(8);
    });

    it('onDeleteSelection deletes every line in the range and clears the selection', async () => {
      const w = await mountSyncedEditor();
      const writer = useDraftWriter();
      const { lineUid: firstUid } = addSpacingLine(writer);
      const { lineUid: secondUid } = addSpacingLine(writer);
      await flushPromises();
      vm(w).onToggleSelect(firstUid, 0);
      vm(w).onToggleSelect(secondUid, 1);

      vm(w).onDeleteSelection();
      await flushPromises();

      const page1 = useScriptDraftStore().getPageSnapshot(1);
      expect(page1.find((l) => l._uid === firstUid)).toBeUndefined();
      expect(page1.find((l) => l._uid === secondUid)).toBeUndefined();
      expect(vm(w).selectionCount).toBe(0);
    });
  });

  describe('cut mode (Step 5)', () => {
    function vm(w: VueWrapper) {
      return w.vm as unknown as {
        cutLinePart: (linePartId: number) => void;
        saveCuts: () => Promise<void>;
        linePartCuts: number[];
      };
    }

    beforeEach(() => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    });

    it('disables Cuts when someone else is already cutting', async () => {
      useScriptConfigStore().cutters = [{ internal_id: 'other', username: 'alex' }];
      const w = await mountEditor();

      expect(button(w, 'Cuts')?.attributes('disabled')).toBeDefined();
      expect(button(w, 'Cuts')?.attributes('title')).toBe(
        'Someone else is already cutting the script'
      );
      // See the Save-reason tests' own comment: a disabled button's title never
      // shows as a tooltip, so the reason needs to be plain visible text too.
      expect(w.find('.save-disabled-reason').text()).toBe(
        'Someone else is already cutting the script'
      );
    });

    it('disables Cuts while an editor is present', async () => {
      useScriptConfigStore().editors = [{ internal_id: 'other', username: 'alex' }];
      const w = await mountEditor();

      expect(button(w, 'Cuts')?.attributes('disabled')).toBeDefined();
      expect(button(w, 'Cuts')?.attributes('title')).toBe('Script editing is in progress');
    });

    it('disables Cuts while an unsaved draft exists', async () => {
      useScriptConfigStore().hasDraft = true;
      const w = await mountEditor();

      expect(button(w, 'Cuts')?.attributes('disabled')).toBeDefined();
      expect(button(w, 'Cuts')?.attributes('title')).toBe(
        'Cuts are blocked while an unsaved draft exists'
      );
    });

    it('prioritises the cutter reason over editor/draft reasons when several apply at once', async () => {
      // Pins cutsDisabledReason's rejection order (cutter -> editor -> draft) — a
      // regression that reordered the checks would still disable the button but
      // silently swap which reason is shown.
      useScriptConfigStore().cutters = [{ internal_id: 'other', username: 'alex' }];
      useScriptConfigStore().editors = [{ internal_id: 'another', username: 'sam' }];
      useScriptConfigStore().hasDraft = true;
      const w = await mountEditor();

      expect(button(w, 'Cuts')?.attributes('title')).toBe(
        'Someone else is already cutting the script'
      );
    });

    it('enables Cuts when nothing is blocking it', async () => {
      const w = await mountEditor();

      expect(button(w, 'Cuts')?.attributes('disabled')).toBeUndefined();
      expect(button(w, 'Cuts')?.attributes('title')).toBeUndefined();
    });

    it('does not load or allow cutting until the lock is granted', async () => {
      useScriptStore().script = { '1': [restLine(1)] };
      sendObj.mockImplementation(() => true);
      const w = await mountEditor();
      vi.mocked(useScriptStore().getCuts).mockClear();
      const canEdit = () => w.findComponent(ViewerStub).props('canEdit');

      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      expect(useScriptStore().getCuts).not.toHaveBeenCalled();
      expect(canEdit()).toBe(false);

      grantCutLock({ OP: 'REQUEST_SCRIPT_CUTS' });
      await flushPromises();

      expect(useScriptStore().getCuts).toHaveBeenCalledTimes(1);
      expect(canEdit()).toBe(true);
    });

    it('leaves cut mode, saying the cuts were discarded, when the lock is lost', async () => {
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      confirmMock.mockClear();
      const { toast } = await import('@/js/toast');

      useScriptConfigStore().cutters = [];
      await flushPromises();

      expect(toast.error).toHaveBeenCalledWith(
        'Cutting was interrupted and your unsaved cuts were discarded.'
      );
      expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
      expect(useScriptConfigStore().cutMode).toBe(false);
      expect(confirmMock).not.toHaveBeenCalled();
    });

    it('warns before the tab is closed with unsaved cuts', async () => {
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      const leavingIsChallenged = () => {
        const event = new Event('beforeunload', { cancelable: true });
        window.dispatchEvent(event);
        return event.defaultPrevented;
      };
      expect(leavingIsChallenged()).toBe(false);

      vm(w).cutLinePart(42);

      expect(leavingIsChallenged()).toBe(true);
    });

    async function mountInCutMode(holdsLock: boolean, statusLoads = true) {
      useScriptConfigStore().setCutMode(true);
      if (holdsLock) grantCutLock({ OP: 'REQUEST_SCRIPT_CUTS' });
      mockStatusLoad(statusLoads);
      sendObj.mockClear();
      return mountEditor();
    }

    it('leaves a cut mode whose lock was lost while the editor was closed', async () => {
      const w = await mountInCutMode(false);
      const { toast } = await import('@/js/toast');

      expect(toast.error).toHaveBeenCalledWith('Cutting was interrupted.');
      expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
      expect(useScriptConfigStore().cutMode).toBe(false);
      expect(button(w, 'Cuts')).toBeDefined();
    });

    it.each([
      ['the lock is still held', true, true],
      ['the status cannot be loaded', false, false],
    ])('stays in cut mode on mount when %s', async (_, holdsLock, statusLoads) => {
      await mountInCutMode(holdsLock, statusLoads);

      expect(useScriptConfigStore().cutMode).toBe(true);
      expect(sentOps()).not.toContain('STOP_SCRIPT_EDIT');
    });

    it('releases the lock, without a confirm, when the cuts cannot be loaded', async () => {
      const w = await mountEditor();
      vi.mocked(useScriptStore().getCuts).mockResolvedValue(false);
      confirmMock.mockClear();

      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
      expect(useScriptConfigStore().cutMode).toBe(false);
      expect(confirmMock).not.toHaveBeenCalled();
    });

    it('clicking Cuts sends REQUEST_SCRIPT_CUTS and switches to the cutting controls', async () => {
      const w = await mountEditor();

      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      expect(sentOps()).toContain('REQUEST_SCRIPT_CUTS');
      expect(useScriptConfigStore().cutMode).toBe(true);
      expect(button(w, 'Stop Cutting')).toBeDefined();
      expect(button(w, 'Save Cuts')).toBeDefined();
      // Not a plain `button(w, 'Edit')` check: the (always-rendered) Stop Editing
      // modal's "Keep Editing" button text also contains "Edit" via that helper's
      // substring fallback.
      expect(buttons(w).some((b) => b.text().trim() === 'Edit')).toBe(false);
      expect(buttons(w).some((b) => b.text().trim() === 'Cuts')).toBe(false);
    });

    it('rolls cutMode back when the send fails (socket down)', async () => {
      const w = await mountEditor();
      // Set up the failure after mount, not before — mounting as a plain viewer
      // already sends its own JOIN_SCRIPT_ROOM (Phase 4 Step A), which would
      // otherwise consume this mocked failure instead of the Cuts click below.
      sendObj.mockReturnValueOnce(false);

      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      expect(useScriptConfigStore().cutMode).toBe(false);
      const { toast } = await import('@/js/toast');
      expect(toast.error).toHaveBeenCalledWith('Cannot cut script: not connected to the server');
    });

    it('rolls cutMode back, ignoring clicks made while waiting, when the server rejects REQUEST_SCRIPT_CUTS', async () => {
      // The other half of the optimistic set-then-roll-back contract: a *successful*
      // send that the server later rejects (another editor/cutter won a race) arrives
      // as requestEditFailure(), not a false return from sendObj.
      sendObj.mockImplementation(() => true);
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();
      expect(vm(w).linePartCuts).toEqual([]);
      expect(button(w, 'Save Cuts')?.attributes('disabled')).toBeDefined();

      await useScriptConfigStore().requestEditFailure({ reason: 'Another user is cutting' });
      await flushPromises();

      expect(useScriptConfigStore().cutMode).toBe(false);
      expect(button(w, 'Cuts')).toBeDefined();
    });

    it('Save Cuts is disabled until a line part is actually toggled', async () => {
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      expect(button(w, 'Save Cuts')?.attributes('disabled')).toBeDefined();

      vm(w).cutLinePart(42);
      await flushPromises();

      expect(button(w, 'Save Cuts')?.attributes('disabled')).toBeUndefined();
    });

    it('Save Cuts sends the toggled line part ids to the server', async () => {
      const scriptStore = useScriptStore();
      const saveCuts = vi.spyOn(scriptStore, 'saveCuts').mockResolvedValue(true);
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();

      await button(w, 'Save Cuts')!.trigger('click');
      await flushPromises();

      expect(saveCuts).toHaveBeenCalledWith([42]);
    });

    it('untoggling and retoggling an already-saved cut does not spuriously re-enable Save Cuts', async () => {
      // cutsChanged must compare as a set, not an ordered array: cutLinePart()
      // splice-then-pushes, so the same ids come back in a different order.
      useScriptStore().cuts = [42, 43];
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      vm(w).cutLinePart(42);
      vm(w).cutLinePart(42);
      await flushPromises();

      expect(button(w, 'Save Cuts')?.attributes('disabled')).toBeDefined();
    });

    it('re-enables Save Cuts if the save itself fails, rather than leaving it stuck disabled', async () => {
      const scriptStore = useScriptStore();
      // The store toasts its own failure and resolves false rather than rejecting.
      vi.spyOn(scriptStore, 'saveCuts').mockResolvedValue(false);
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();

      await button(w, 'Save Cuts')!.trigger('click');
      await flushPromises();

      expect(button(w, 'Save Cuts')?.attributes('disabled')).toBeUndefined();
    });

    it('keeps the pending cuts when the save fails, so the user can retry', async () => {
      const scriptStore = useScriptStore();
      scriptStore.cuts = [7]; // the saved state differs from the pending cut below
      const saveCuts = vi.spyOn(scriptStore, 'saveCuts').mockResolvedValue(false);
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();

      await button(w, 'Save Cuts')!.trigger('click');
      await flushPromises();

      expect(saveCuts).toHaveBeenCalled();
      // Not reset to the saved [7]: the unsaved cut survives the failed save.
      expect(vm(w).linePartCuts).toContain(42);
    });

    it('adopts the saved cuts when the save succeeds', async () => {
      const scriptStore = useScriptStore();
      scriptStore.cuts = [7];
      vi.spyOn(scriptStore, 'saveCuts').mockImplementation(async () => {
        scriptStore.cuts = [42];
        return true;
      });
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();

      await button(w, 'Save Cuts')!.trigger('click');
      await flushPromises();

      expect(vm(w).linePartCuts).toEqual([42]);
    });

    /** Starts a save of [42] which stays in flight until the returned `finish` is called. */
    async function startSlowCutSave() {
      const scriptStore = useScriptStore();
      scriptStore.cuts = [];
      let finishSave: () => void = () => {};
      const saveCuts = vi.spyOn(scriptStore, 'saveCuts').mockImplementation((cuts) => {
        const sent = [...cuts];
        return new Promise<boolean>((resolve) => {
          finishSave = () => {
            scriptStore.cuts = sent;
            resolve(true);
          };
        });
      });
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();
      await button(w, 'Save Cuts')!.trigger('click');
      return {
        w,
        saveCuts,
        finish: async () => {
          finishSave();
          await flushPromises();
        },
      };
    }

    it('keeps a cut added while the save is in flight as an unsaved change', async () => {
      const { w, saveCuts, finish } = await startSlowCutSave();
      vm(w).cutLinePart(43);
      await finish();

      expect(vm(w).linePartCuts).toEqual([42, 43]);
      await button(w, 'Save Cuts')!.trigger('click');
      expect(saveCuts).toHaveBeenLastCalledWith([42, 43]);
    });

    it('keeps a cut removed while the save is in flight as an unsaved change', async () => {
      const { w, finish } = await startSlowCutSave();
      vm(w).cutLinePart(42);
      await finish();

      expect(vm(w).linePartCuts).toEqual([]);
      expect(button(w, 'Save Cuts')?.attributes('disabled')).toBeUndefined();
    });

    it('shows the saved cuts if cut mode ends while the save is in flight', async () => {
      const { w, finish } = await startSlowCutSave();
      useScriptConfigStore().setCutMode(false);
      await flushPromises();
      await finish();

      expect(vm(w).linePartCuts).toEqual([42]);
    });

    it('disables Stop Cutting while a save is in flight, when the cuts still read as unsaved', async () => {
      let finishSave: (saved: boolean) => void = () => {};
      vi.spyOn(useScriptStore(), 'saveCuts').mockImplementation(
        () => new Promise<boolean>((resolve) => (finishSave = resolve))
      );
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();

      await button(w, 'Save Cuts')!.trigger('click');
      expect(button(w, 'Stop Cutting')?.attributes('disabled')).toBeDefined();

      finishSave(true);
      await flushPromises();
      expect(button(w, 'Stop Cutting')?.attributes('disabled')).toBeUndefined();
    });

    it('keeps the lock while an earlier editor is still saving cuts', async () => {
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      // A save from before a tab switch, which this editor's buttons know nothing of
      vi.spyOn(useScriptStore(), 'isCutSavePending').mockReturnValue(true);
      sendObj.mockClear();

      await button(w, 'Stop Cutting')!.trigger('click');
      await flushPromises();

      expect(sentOps()).not.toContain('STOP_SCRIPT_EDIT');
      expect(useScriptConfigStore().cutMode).toBe(true);
    });

    it('Stop Cutting stays in cut mode when the send fails, since the server still holds the slot', async () => {
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      sendObj.mockReturnValueOnce(false);

      await button(w, 'Stop Cutting')!.trigger('click');
      await flushPromises();

      expect(useScriptConfigStore().cutMode).toBe(true);
      const { toast } = await import('@/js/toast');
      expect(toast.error).toHaveBeenCalledWith('Cannot stop cutting: not connected to the server');
    });

    it('toggling the same line part twice cancels the cut', async () => {
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      vm(w).cutLinePart(42);
      vm(w).cutLinePart(42);
      await flushPromises();

      expect(button(w, 'Save Cuts')?.attributes('disabled')).toBeDefined();
    });

    it('Stop Cutting leaves cut mode and sends STOP_SCRIPT_EDIT, without confirming when nothing changed', async () => {
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();

      await button(w, 'Stop Cutting')!.trigger('click');
      await flushPromises();

      expect(confirmMock).not.toHaveBeenCalled();
      expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
      expect(useScriptConfigStore().cutMode).toBe(false);
      expect(button(w, 'Cuts')).toBeDefined();
    });

    it('Stop Cutting confirms before discarding unsaved cuts, matching the classic editor', async () => {
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();

      await button(w, 'Stop Cutting')!.trigger('click');
      await flushPromises();

      expect(confirmMock).toHaveBeenCalledWith(
        'Are you sure you want to stop cutting? This will discard your unsaved cuts.'
      );
      expect(sentOps()).toContain('STOP_SCRIPT_EDIT');
      expect(useScriptConfigStore().cutMode).toBe(false);
    });

    it('stays in cut mode if the user declines the confirm', async () => {
      confirmMock.mockResolvedValueOnce(false);
      const w = await mountEditor();
      await button(w, 'Cuts')!.trigger('click');
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();

      await button(w, 'Stop Cutting')!.trigger('click');
      await flushPromises();

      expect(sentOps()).not.toContain('STOP_SCRIPT_EDIT');
      expect(useScriptConfigStore().cutMode).toBe(true);
      expect(button(w, 'Save Cuts')?.attributes('disabled')).toBeUndefined();
    });
  });
});
