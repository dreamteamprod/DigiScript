/* eslint-disable vue/one-component-per-file -- small in-file stubs */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { defineComponent, h } from 'vue';
import ScriptEditor from './ScriptEditor.vue';
import { passthrough, SelectStub, AlertStub, ModalStub } from './testStubs';
import { mockCommonScriptStores, mockStatusLoad } from './scriptEditorTestMocks';
import { useScriptConfigStore } from '@/stores/scriptConfig';
import { useScriptStore } from '@/stores/script';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import { LINE_TYPES } from '@/constants/lineTypes';
import type { ScriptLine } from '@/types/api/script';

// These editors are mounted without a router
vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  onBeforeRouteLeave: vi.fn(),
}));
vi.mock('@/composables/useWebSocket', () => ({
  useWebSocket: () => ({ sendObj, connect: vi.fn() }),
}));
vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), warning: vi.fn(), error: vi.fn(), success: vi.fn() },
}));
const sendObj = vi.hoisted(() => vi.fn((_data: object) => true));
const confirmMock = vi.hoisted(() => vi.fn().mockResolvedValue(true));
vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: confirmMock }),
}));

import { toast } from '@/js/toast';

// Same technique as CollabScriptEditor.test.ts: a bare stub that still exposes
// enough of ScriptLineViewer's real surface (selected/previewed, toggle-select,
// hover events) for the selection/hover-preview tests below to go through it.
const ViewerStub = defineComponent({
  props: {
    line: { type: Object, required: true },
    lineIndex: { type: Number, default: 0 },
    selected: { type: Boolean, default: false },
    canEdit: { type: Boolean, default: false },
    previewed: { type: Boolean, default: false },
  },
  emits: ['edit-line', 'toggle-select', 'hover-checkbox', 'unhover-checkbox', 'cut-line-part'],
  render() {
    return h('div', { class: 'row-stub' }, String(this.lineIndex));
  },
});
const LineEditorStub = defineComponent({
  props: { modelValue: { type: Object, required: true } },
  emits: [
    'update:modelValue',
    'doneEditing',
    'finishAndAddLine',
    'deleteLine',
    'navigateUp',
    'navigateDown',
  ],
  render() {
    return h('div', { class: 'editor-stub' });
  },
});
const bootstrapStubs = {
  BContainer: passthrough('div'),
  BRow: passthrough('div'),
  BCol: passthrough('div'),
  BButton: passthrough('button'),
  BButtonGroup: passthrough('div'),
  BSpinner: passthrough('span'),
  BModal: ModalStub,
  BForm: passthrough('form'),
  BFormGroup: passthrough('div'),
  BFormInput: passthrough('span'),
  BFormSelect: SelectStub,
};

function makeLine(id: number | null, overrides: Partial<ScriptLine> = {}): ScriptLine {
  return {
    id,
    act_id: 1,
    scene_id: 1,
    page: 1,
    line_type: LINE_TYPES.SPACING,
    stage_direction_style_id: null,
    line_parts: [],
    ...overrides,
  };
}

describe('ScriptEditor', () => {
  let wrapper: VueWrapper | null = null;

  beforeEach(() => {
    setActivePinia(createPinia());
    localStorage.clear();
    mockCommonScriptStores();
    useScriptConfigStore().editStatus = { canRequestEdit: false, currentEditor: 'me' };
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    useSystemStore().currentShow = { id: 1, script_mode: 1 } as never;
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    wrapper?.unmount();
    wrapper = null;
  });

  /** Seeds scriptStore's own saved copy for a page — loadScriptPage is mocked to a
   * no-op above, so this is what getScriptPage (and so scriptConfigStore.addPage,
   * called from ScriptEditor's own loadPage) actually sees. */
  function seedSavedPage(page: number, lines: ScriptLine[]): void {
    useScriptStore().script[String(page)] = lines;
  }

  async function mountEditor(): Promise<VueWrapper> {
    wrapper = mount(ScriptEditor, {
      global: {
        components: bootstrapStubs,
        stubs: {
          ScriptLineViewer: ViewerStub,
          ScriptLineEditor: LineEditorStub,
          BAlert: AlertStub,
        },
      },
    });
    await flushPromises();
    return wrapper;
  }

  function vm(w: VueWrapper) {
    return w.vm as unknown as {
      editingLines: Set<string>;
      onToggleSelect: (index: number) => void;
      selectionCount: number;
      selectionRangeLabel: string;
      selectionPreviewLines: { label: string }[];
      navigateUp: (page: number, index: number) => void;
      navigateDown: (page: number, index: number) => void;
      deleteLine: (page: number, index: number) => void;
      insertLineAt: (page: number, index: number, type: number) => void;
      beginEditingLine: (page: number, index: number) => void;
      doneEditingLine: (page: number, index: number) => void;
      finishAndAddLine: (page: number, index: number) => void;
      onLineChange: (index: number, line: ScriptLine) => void;
      autosave: () => Promise<void>;
      firstInvalidLine: { page: string; error: string } | null;
      saveScript: () => Promise<boolean>;
      linePartCuts: number[];
      cutLinePart: (linePartId: number) => void;
      scriptChanges: boolean;
      savingInProgress: boolean;
      loadBoundaryLines: () => Promise<void>;
      previousLineOfStart: ScriptLine | null;
      nextLineOfEnd: ScriptLine | null;
    };
  }

  describe('selection remapping on delete/insert', () => {
    it('clears the selection when a line is deleted', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).onToggleSelect(0);
      vm(w).onToggleSelect(1);
      expect(vm(w).selectionCount).toBe(2);

      vm(w).deleteLine(1, 0);
      await flushPromises();

      expect(vm(w).selectionCount).toBe(0);
    });

    it('clears the selection when a line is inserted mid-range', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).onToggleSelect(0);
      vm(w).onToggleSelect(2);
      expect(vm(w).selectionCount).toBe(3);

      vm(w).insertLineAt(1, 0, LINE_TYPES.SPACING);

      expect(vm(w).selectionCount).toBe(0);
    });
  });

  describe('selection across a save', () => {
    async function mountWithDeletion(lines: ScriptLine[], deleted: number[]) {
      const store = useScriptStore();
      seedSavedPage(1, lines);
      const w = await mountEditor();
      for (const index of deleted) vm(w).deleteLine(1, index);
      vi.spyOn(store, 'getMaxPage').mockResolvedValue(true);
      vi.spyOn(store, 'saveChangedPage').mockResolvedValue({ ok: true });
      vi.mocked(store.loadScriptPage).mockImplementation(async () => {
        // The server drops deleted lines, and gives every changed line a new id
        store.script['1'] = lines
          .filter((_, i) => !deleted.includes(i))
          .map((line) => ({ ...line, id: line.id! + 100 }));
        return true;
      });
      return w;
    }

    const tickedLabels = (w: VueWrapper) => vm(w).selectionPreviewLines.map((l) => l.label);
    const fourLines = () => [makeLine(1), makeLine(2), makeLine(3), makeLine(4)];

    it.each(['saveScript', 'autosave'] as const)(
      'keeps the same line ticked when %s removes a line above it',
      async (save) => {
        const w = await mountWithDeletion(fourLines(), [0]);
        vm(w).onToggleSelect(2);

        await vm(w)[save]();

        expect(tickedLabels(w)).toEqual(['Line 2']);
      }
    );

    it('does not tick the next line when the selection ends on a deleted one', async () => {
      const w = await mountWithDeletion(fourLines(), [2]);
      vm(w).onToggleSelect(1);
      vm(w).onToggleSelect(3);
      // Unticking the last line leaves the range ending on the deleted line
      vm(w).onToggleSelect(3);
      expect(tickedLabels(w)).toEqual(['Line 2']);

      await vm(w).saveScript();

      expect(tickedLabels(w)).toEqual(['Line 2']);
    });

    it('clears a selection which covered only a deleted line', async () => {
      const w = await mountWithDeletion(fourLines(), [1]);
      vm(w).onToggleSelect(0);
      vm(w).onToggleSelect(2);
      // Unticking both ends leaves just the deleted line between them
      vm(w).onToggleSelect(0);
      vm(w).onToggleSelect(2);
      expect(tickedLabels(w)).toEqual([]);

      await vm(w).saveScript();
      vm(w).onToggleSelect(2);

      expect(tickedLabels(w)).toEqual(['Line 3']);
    });

    it('does not cancel Move to Scene when a save moves nothing', async () => {
      const w = await mountWithDeletion(fourLines(), [3]);
      const store = useScriptStore();
      const editor = w.vm as unknown as {
        openMoveToSceneDialog: () => Promise<void>;
        moveToSceneModal: { show: () => void };
      };
      const show = vi.spyOn(editor.moveToSceneModal, 'show');
      useScriptConfigStore().removePage(2);
      let loadNextPage: () => void = () => {};
      vi.mocked(store.loadScriptPage).mockImplementationOnce(
        () => new Promise<boolean>((resolve) => (loadNextPage = () => resolve(true)))
      );
      vm(w).onToggleSelect(0);

      const opening = editor.openMoveToSceneDialog();
      await vm(w).saveScript();
      loadNextPage();
      await opening;

      expect(show).toHaveBeenCalled();
    });

    it('leaves a selection on another page alone', async () => {
      const w = await mountWithDeletion(fourLines(), [0]);
      const store = useScriptStore();
      store.script['2'] = [makeLine(9, { page: 2 }), makeLine(10, { page: 2 })];
      useScriptConfigStore().addPage(2, store.getScriptPage(2));
      await (w.vm as unknown as { incrPage: () => Promise<void> }).incrPage();
      vm(w).onToggleSelect(1);

      await vm(w).saveScript();

      expect(tickedLabels(w)).toEqual(['Line 2']);
    });

    it('shrinks a range around the lines deleted within it', async () => {
      const w = await mountWithDeletion(fourLines(), [0, 2]);
      vm(w).onToggleSelect(1);
      vm(w).onToggleSelect(3);

      await vm(w).saveScript();

      expect(tickedLabels(w)).toEqual(['Line 1', 'Line 2']);
    });
  });

  describe('a save which outlives the editor', () => {
    /** Starts saving a change on page 1, then replaces the editor with a new one. */
    async function reopenDuringSave() {
      const store = useScriptStore();
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const first = await mountEditor();
      vm(first).onLineChange(0, makeLine(1, { act_id: 5 }));
      vi.spyOn(store, 'getMaxPage').mockResolvedValue(true);
      let finishSave: () => void = () => {};
      const save = vi
        .spyOn(store, 'saveChangedPage')
        .mockImplementation(
          () => new Promise((resolve) => (finishSave = () => resolve({ ok: true })))
        );
      const saving = vm(first).saveScript();
      await flushPromises();
      first.unmount();
      const second = await mountEditor();
      return {
        second,
        save,
        finish: async () => {
          finishSave();
          await saving;
          await flushPromises();
        },
      };
    }

    const button = (w: VueWrapper, text: string) =>
      w.findAll('button').find((b) => b.text() === text);

    it('blocks editing in a reopened editor until the save has finished', async () => {
      const { second, save, finish } = await reopenDuringSave();

      expect(second.text()).toContain('An earlier save is still running (page 1 of 2)');
      expect(button(second, 'Stop Editing')?.attributes('disabled')).toBeDefined();
      expect(button(second, 'Save')?.attributes('disabled')).toBeDefined();
      expect(button(second, 'Add Dialogue')).toBeUndefined();
      expect(second.findComponent(ViewerStub).props('canEdit')).toBe(false);
      await vm(second).autosave();
      await vm(second).saveScript();
      expect(save).toHaveBeenCalledTimes(1);

      await finish();

      expect(second.text()).not.toContain('An earlier save is still running');
      expect(button(second, 'Stop Editing')?.attributes('disabled')).toBeUndefined();
      expect(button(second, 'Add Dialogue')).toBeDefined();
      expect(useScriptConfigStore().pageSave).toBeNull();
    });

    it('fetches a page which the earlier save could not reload', async () => {
      const { second, finish } = await reopenDuringSave();
      vi.mocked(useScriptStore().loadScriptPage).mockResolvedValueOnce(false);

      await finish();

      expect(useScriptConfigStore().tmpScript['1']).toBeDefined();
      expect(second.text()).not.toContain('Unable to load page');
    });

    it('does not offer Edit or Cuts while the save is running', async () => {
      const { second, finish } = await reopenDuringSave();
      useScriptConfigStore().setEditStatus({ canRequestEdit: true, currentEditor: null });
      await flushPromises();

      expect(button(second, 'Edit')?.attributes('disabled')).toBeDefined();
      expect(button(second, 'Cuts')?.attributes('disabled')).toBeDefined();

      await finish();
      expect(button(second, 'Edit')?.attributes('disabled')).toBeUndefined();
    });
  });

  describe('damaged pages', () => {
    /** Mount on `start`, with page 2 refused as damaged. */
    async function mountBeside(start: number): Promise<VueWrapper> {
      localStorage.setItem('scriptEditPage', String(start));
      seedSavedPage(start, [makeLine(1)]);
      const scriptStore = useScriptStore();
      vi.mocked(scriptStore.loadScriptPage).mockImplementation(async (page) => {
        if (page !== 2) return true;
        scriptStore.damagedPages = [2];
        return false;
      });
      return mountEditor();
    }

    const press = async (w: VueWrapper, text: string) => {
      await w
        .findAll('button')
        .find((b) => b.text() === text)!
        .trigger('click');
      await flushPromises();
    };

    afterEach(() => localStorage.removeItem('scriptEditPage'));

    it.each([
      [1, 'Next Page'],
      [3, 'Prev Page'],
    ])('steps from page %i onto one with %s, saying it is damaged', async (start, text) => {
      const w = await mountBeside(start);

      await press(w, text);

      expect(w.text()).toContain('Current Page: 2');
      expect(w.text()).toContain("Page 2 can't be loaded");
    });

    it('shows a viewer the page once it has been fetched again', async () => {
      const w = await mountBeside(1);
      useScriptConfigStore().setEditStatus({ canRequestEdit: true, currentEditor: null });
      await flushPromises();
      await press(w, 'Next Page');

      seedSavedPage(2, [makeLine(5)]);
      await flushPromises();

      expect(w.text()).not.toContain("Page 2 can't be loaded");
      expect(useScriptConfigStore().tmpScript['2']).toEqual([makeLine(5)]);
    });
  });

  describe('finishAndAddLine', () => {
    it('closes the current line and opens a new dialogue line below it', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const w = await mountEditor();
      vm(w).beginEditingLine(1, 0);

      vm(w).finishAndAddLine(1, 0);

      expect(vm(w).editingLines.has('page_1_line_0')).toBe(false);
      expect(useScriptConfigStore().getTmpPage(1)).toHaveLength(3);
      expect(useScriptConfigStore().getTmpPage(1)[1].line_type).toBe(LINE_TYPES.DIALOGUE);
    });

    it('toasts instead of throwing when inserting the line fails', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const w = await mountEditor();
      vi.spyOn(useScriptConfigStore(), 'insertBlankLine').mockImplementation(() => {
        throw new Error('boom');
      });

      expect(() => vm(w).finishAndAddLine(1, 0)).not.toThrow();

      expect(toast.error).toHaveBeenCalledWith('Unable to add a new line. Please try again.');
    });
  });

  describe('editingLines only shifts when a line actually splices', () => {
    it('does not shift an open editor past a tombstoned (not spliced) line', async () => {
      // Regression: tombstoning a saved line doesn't move anything in the
      // array (see scriptConfig.ts's deleteLine), but editingLines used to
      // shift unconditionally — an editor open on the line after the one just
      // tombstoned would silently start pointing at the wrong index.
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).beginEditingLine(1, 2); // open an editor on the last line

      vm(w).deleteLine(1, 0); // tombstones the first (saved) line — no splice
      await flushPromises();

      expect(vm(w).editingLines.has('page_1_line_2')).toBe(true);
      expect(vm(w).editingLines.has('page_1_line_1')).toBe(false);
    });

    it('shifts an open editor down when deleting an unsaved line actually splices', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const w = await mountEditor();
      vm(w).insertLineAt(1, 0, LINE_TYPES.SPACING); // unsaved line inserted at index 1
      vm(w).beginEditingLine(1, 2); // open editor on what is now index 2

      vm(w).deleteLine(1, 1); // deletes the unsaved line at index 1 — a real splice
      await flushPromises();

      expect(vm(w).editingLines.has('page_1_line_1')).toBe(true); // shifted down from 2
      expect(vm(w).editingLines.has('page_1_line_2')).toBe(false);
    });

    it('does not shift editingLines when an insert reuses a tombstoned slot', async () => {
      // Regression: insertBlankLine reuses a tombstoned slot in place (a
      // same-length replace, not a splice) when the target index is already
      // deleted — editingLines used to shift up regardless, moving an editor
      // open past that slot to the wrong index for no reason.
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).deleteLine(1, 1); // tombstones index 1
      vm(w).beginEditingLine(1, 2);

      vm(w).insertLineAt(1, 0, LINE_TYPES.SPACING); // reuses the index-1 tombstone

      expect(vm(w).editingLines.has('page_1_line_2')).toBe(true);
    });
  });

  describe('rows are keyed by a stable identity, not their index', () => {
    const viewerFor = (w: VueWrapper, lineId: number) =>
      w.findAllComponents(ViewerStub).find((c) => c.props('line').id === lineId);

    it('keeps a row’s component instance when a line is inserted above it', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      const before = viewerFor(w, 2);
      expect(before).toBeDefined();

      await vm(w).insertLineAt(1, 0, LINE_TYPES.SPACING); // new line lands at index 1
      await flushPromises();

      // Index-keyed rows would hand line 2's old instance to the new line and give
      // line 2 a different one — a reused instance can briefly show another line.
      expect(viewerFor(w, 2)?.vm).toBe(before?.vm);
    });

    it('keeps a row’s component instance when an unsaved line above it is spliced out', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const w = await mountEditor();
      await vm(w).insertLineAt(1, 0, LINE_TYPES.SPACING); // unsaved line at index 1
      vm(w).doneEditingLine(1, 1);
      await flushPromises();
      const before = viewerFor(w, 2); // now at index 2

      vm(w).deleteLine(1, 1); // real splice: line 2 moves to index 1
      await flushPromises();

      expect(viewerFor(w, 2)?.vm).toBe(before?.vm);
    });
  });

  describe('bulk-edit boundary lines skip soft-deleted rows', () => {
    it('previousLineOfStart is the nearest live line, not a tombstone', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).deleteLine(1, 1); // tombstone index 1

      vm(w).onToggleSelect(2);
      await vm(w).loadBoundaryLines();

      expect(vm(w).previousLineOfStart?.id).toBe(1);
    });

    it('nextLineOfEnd is the nearest live line, not a tombstone', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).deleteLine(1, 1);

      vm(w).onToggleSelect(0);
      await vm(w).loadBoundaryLines();

      expect(vm(w).nextLineOfEnd?.id).toBe(3);
    });
  });

  describe('soft-deleted lines are excluded from selection/count/navigation', () => {
    it('selectionCount does not count a tombstoned line within the range', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).deleteLine(1, 1); // tombstones the saved middle line, doesn't splice

      vm(w).onToggleSelect(0);
      vm(w).onToggleSelect(2);

      // 3-line span, but the middle one is a hidden tombstone — only 2 are real.
      expect(vm(w).selectionCount).toBe(2);
    });

    it('selectionPreviewLines skips a tombstoned line within the range', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).deleteLine(1, 1);

      vm(w).onToggleSelect(0);
      vm(w).onToggleSelect(2);

      expect(vm(w).selectionPreviewLines).toHaveLength(2);
    });

    it('navigateUp steps over a tombstoned line to the next real one', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).deleteLine(1, 1); // index 1 is now a hidden tombstone

      vm(w).navigateUp(1, 2); // Up from line index 2 should skip 1, land on 0

      expect(vm(w).editingLines.has('page_1_line_0')).toBe(true);
      expect(vm(w).editingLines.has('page_1_line_1')).toBe(false);
    });

    it('navigateDown steps over a tombstoned line to the next real one', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2), makeLine(3)]);
      const w = await mountEditor();
      vm(w).deleteLine(1, 1);

      vm(w).navigateDown(1, 0); // Down from line index 0 should skip 1, land on 2

      expect(vm(w).editingLines.has('page_1_line_2')).toBe(true);
      expect(vm(w).editingLines.has('page_1_line_1')).toBe(false);
    });
  });

  describe('cut lock', () => {
    const cutLines = (w: VueWrapper) => w.findComponent(ViewerStub).props('canEdit');
    const STOP = { OP: 'STOP_SCRIPT_EDIT', DATA: {} };

    beforeEach(() => sendObj.mockClear());

    async function mountInCutMode(currentEditor: string | null, statusLoads = true) {
      seedSavedPage(1, [makeLine(1)]);
      useScriptConfigStore().editStatus = { canRequestEdit: true, currentEditor };
      useScriptConfigStore().setCutMode(true);
      mockStatusLoad(statusLoads);
      return mountEditor();
    }

    it('leaves a cut mode whose lock was lost while the editor was closed', async () => {
      await mountInCutMode(null);

      expect(toast.error).toHaveBeenCalledWith('Cutting was interrupted.');
      expect(sendObj).toHaveBeenCalledWith(STOP);
      expect(useScriptConfigStore().cutMode).toBe(false);
    });

    it.each([
      ['the lock is still held', 'me', true],
      ['the status cannot be loaded', null, false],
    ])('stays in cut mode on mount when %s', async (_, editor, statusLoads) => {
      await mountInCutMode(editor, statusLoads);

      expect(useScriptConfigStore().cutMode).toBe(true);
      expect(sendObj).not.toHaveBeenCalledWith(STOP);
      const notLoaded = 'Could not load editor status — try refreshing the page';
      expect(vi.mocked(toast.error).mock.calls.some(([m]) => m === notLoaded)).toBe(!statusLoads);
    });

    it('does not open cut mode from Edit after a failed status load', async () => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      const w = await mountInCutMode(null, false);

      await w
        .findAll('button')
        .find((b) => b.text() === 'Edit')!
        .trigger('click');

      expect(useScriptConfigStore().cutMode).toBe(false);
    });

    it('gives up the cut lock when the status refresh keeps failing', async () => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      seedSavedPage(1, [makeLine(1)]);
      useScriptConfigStore().editStatus = { canRequestEdit: true, currentEditor: null };
      const w = await mountEditor();
      vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 500 })));
      vi.useFakeTimers();

      await w
        .findAll('button')
        .find((b) => b.text() === 'Cuts')!
        .trigger('click');
      // As the server's GET_SCRIPT_CONFIG_STATUS message does
      await useScriptConfigStore().getScriptConfigStatus();
      await vi.advanceTimersByTimeAsync(10_000);
      expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('cutting has been stopped'));
      expect(sendObj).toHaveBeenCalledWith(STOP);
      expect(useScriptConfigStore().cutMode).toBe(false);
    });

    it('gives up the edit lock when the refresh after Edit keeps failing (#1744)', async () => {
      seedSavedPage(1, [makeLine(1)]);
      useScriptConfigStore().editStatus = { canRequestEdit: true, currentEditor: null };
      const w = await mountEditor();
      vi.mocked(useScriptConfigStore().getScriptConfigStatus).mockRestore();
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 500 })));
      vi.useFakeTimers();

      await w
        .findAll('button')
        .find((b) => b.text() === 'Edit')!
        .trigger('click');
      // As the server's GET_SCRIPT_CONFIG_STATUS message does
      await useScriptConfigStore().getScriptConfigStatus();
      await vi.advanceTimersByTimeAsync(10_000);

      expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('editing has been stopped'));
      expect(sendObj).toHaveBeenCalledWith(STOP);
    });

    it.each([
      ['releases a lock still held after giving up', null, true],
      ['leaves a lock requested again alone', true, false],
      ['releases it after a request which could not be sent', false, true],
    ])('%s', async (_, editSent, stopSent) => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      seedSavedPage(1, [makeLine(1)]);
      useScriptConfigStore().editStatus = { canRequestEdit: true, currentEditor: null };
      const w = await mountEditor();
      useScriptConfigStore().releaseUnconfirmed = true;
      useScriptConfigStore().editReleaseUnconfirmed = true;
      if (editSent !== null) {
        sendObj.mockReturnValueOnce(editSent);
        await w
          .findAll('button')
          .find((b) => b.text() === 'Edit')!
          .trigger('click');
      }
      sendObj.mockClear();

      useScriptConfigStore().editStatus = { canRequestEdit: false, currentEditor: 'me' };
      useScriptConfigStore().statusResult = { ok: true };
      await flushPromises();

      expect(sendObj.mock.calls.some(([m]) => (m as { OP: string }).OP === STOP.OP)).toBe(stopSent);
    });

    it('keeps the lock while an earlier editor is still saving cuts', async () => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      const w = await mountInCutMode('me');
      vi.spyOn(useScriptStore(), 'isCutSavePending').mockReturnValue(true);

      await w
        .findAll('button')
        .find((b) => b.text() === 'Stop Editing')!
        .trigger('click');
      await flushPromises();

      expect(sendObj).not.toHaveBeenCalledWith(STOP);
      expect(useScriptConfigStore().cutMode).toBe(true);
    });

    it('stays in cut mode, keeping the toggles, when the stop cannot be sent', async () => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      useScriptConfigStore().setCutMode(true);
      await flushPromises();
      vm(w).cutLinePart(42);
      await flushPromises();
      sendObj.mockReturnValueOnce(false);

      await w
        .findAll('button')
        .find((b) => b.text() === 'Stop Editing')!
        .trigger('click');
      await flushPromises();

      expect(toast.error).toHaveBeenCalledWith('Cannot stop cutting: not connected to the server');
      expect(useScriptConfigStore().cutMode).toBe(true);
      expect(useScriptConfigStore().editStatus.currentEditor).toBe('me');
      expect(vm(w).linePartCuts).toEqual([42]);
    });

    it('does not load or allow cutting until the lock is granted', async () => {
      seedSavedPage(1, [makeLine(1)]);
      useScriptConfigStore().editStatus = { canRequestEdit: true, currentEditor: null };
      const w = await mountEditor();
      vi.mocked(useScriptStore().getCuts).mockClear();

      useScriptConfigStore().setCutMode(true);
      await flushPromises();

      expect(useScriptStore().getCuts).not.toHaveBeenCalled();
      expect(cutLines(w)).toBe(false);

      useScriptConfigStore().editStatus = { canRequestEdit: false, currentEditor: 'me' };
      await flushPromises();

      expect(useScriptStore().getCuts).toHaveBeenCalledTimes(1);
      expect(cutLines(w)).toBe(true);
    });

    it('leaves cut mode, saying the cuts were discarded, when the lock is lost', async () => {
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      useScriptConfigStore().setCutMode(true);
      await flushPromises();
      vm(w).cutLinePart(42);
      confirmMock.mockClear();

      useScriptConfigStore().editStatus = { canRequestEdit: true, currentEditor: null };
      await flushPromises();

      expect(toast.error).toHaveBeenCalledWith(
        'Cutting was interrupted and your unsaved cuts were discarded.'
      );
      expect(useScriptConfigStore().cutMode).toBe(false);
      expect(confirmMock).not.toHaveBeenCalled();
      expect(vm(w).linePartCuts).toEqual([]);
    });
  });

  describe('saving cuts (cut mode)', () => {
    it('keeps the pending cuts and clears the in-progress flag when the save fails', async () => {
      const scriptStore = useScriptStore();
      scriptStore.cuts = [7];
      vi.spyOn(scriptStore, 'saveCuts').mockResolvedValue(false);
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      useScriptConfigStore().setCutMode(true);
      await flushPromises();
      vm(w).linePartCuts.push(42);

      await vm(w).saveScript();

      expect(vm(w).linePartCuts).toContain(42);
      expect(vm(w).savingInProgress).toBe(false);
    });

    it('adopts the saved cuts when the save succeeds', async () => {
      const scriptStore = useScriptStore();
      scriptStore.cuts = [7];
      vi.spyOn(scriptStore, 'saveCuts').mockImplementation(async () => {
        scriptStore.cuts = [42];
        return true;
      });
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      useScriptConfigStore().setCutMode(true);
      await flushPromises();

      await vm(w).saveScript();

      expect(vm(w).linePartCuts).toEqual([42]);
      expect(vm(w).savingInProgress).toBe(false);
    });

    /** Starts a save of [42] which stays in flight until the returned `finish` is called. */
    async function startSlowCutSave(save: 'saveScript' | 'autosave' = 'saveScript') {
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
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      useScriptConfigStore().setCutMode(true);
      await flushPromises();
      vm(w).cutLinePart(42);
      const saving = vm(w)[save]();
      return {
        w,
        saveCuts,
        finish: async () => {
          finishSave();
          await saving;
        },
      };
    }

    it('keeps a cut added while the save is in flight as an unsaved change', async () => {
      const { w, saveCuts, finish } = await startSlowCutSave();
      vm(w).cutLinePart(43);
      await finish();

      expect(vm(w).linePartCuts).toEqual([42, 43]);
      expect(vm(w).scriptChanges).toBe(true);
      void vm(w).saveScript();
      expect(saveCuts).toHaveBeenLastCalledWith([42, 43]);
    });

    it('keeps a cut removed while the save is in flight as an unsaved change', async () => {
      const { w, finish } = await startSlowCutSave();
      vm(w).cutLinePart(42);
      await finish();

      expect(vm(w).linePartCuts).toEqual([]);
      expect(vm(w).scriptChanges).toBe(true);
    });

    it('keeps a cut added while an autosave is in flight', async () => {
      const { w, finish } = await startSlowCutSave('autosave');
      vm(w).cutLinePart(43);
      await finish();

      expect(vm(w).linePartCuts).toEqual([42, 43]);
    });

    it.each(['saveScript', 'autosave'] as const)(
      'does not allow cuts to be re-entered while %s is in flight',
      async (save) => {
        vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
        const { w, finish } = await startSlowCutSave(save);
        // The state stopEditing() leaves behind
        useScriptConfigStore().setCutMode(false);
        useScriptConfigStore().setEditStatus({ canRequestEdit: true, currentEditor: null });
        await flushPromises();
        const cutsButton = () => w.findAll('button').find((b) => b.text() === 'Cuts');

        expect(cutsButton()?.attributes('disabled')).toBeDefined();

        await finish();
        expect(cutsButton()?.attributes('disabled')).toBeUndefined();
      }
    );

    const findButton = (w: VueWrapper, text: string) =>
      w.findAll('button').find((b) => b.text() === text);

    it('does not start a second save while one is in flight', async () => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      const { w, saveCuts, finish } = await startSlowCutSave();
      vm(w).cutLinePart(43);
      await flushPromises();

      expect(findButton(w, 'Save')?.attributes('disabled')).toBeDefined();
      await vm(w).autosave();
      expect(saveCuts).toHaveBeenCalledTimes(1);

      await finish();
      expect(findButton(w, 'Save')?.attributes('disabled')).toBeUndefined();
    });

    it('keeps Cuts disabled while an autosave is finishing after the page save', async () => {
      vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
      const scriptStore = useScriptStore();
      let release: () => void = () => {};
      vi.spyOn(scriptStore, 'getMaxPage')
        .mockResolvedValueOnce(true)
        .mockImplementationOnce(
          () => new Promise<boolean>((resolve) => (release = () => resolve(true)))
        );
      vi.spyOn(scriptStore, 'saveChangedPage').mockResolvedValue({ ok: true });
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const w = await mountEditor();
      vm(w).deleteLine(1, 0);
      const saving = vm(w).autosave();
      await flushPromises();
      useScriptConfigStore().setEditStatus({ canRequestEdit: true, currentEditor: null });
      await flushPromises();

      expect(findButton(w, 'Cuts')?.attributes('disabled')).toBeDefined();

      release();
      await saving;
      await flushPromises();
      expect(findButton(w, 'Cuts')?.attributes('disabled')).toBeUndefined();
    });

    it('does not autosave again once closed during a save', async () => {
      vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
      try {
        useUserStore().userSettings = {
          enable_script_auto_save: true,
          script_auto_save_interval: 1,
        };
        const { w, saveCuts, finish } = await startSlowCutSave();
        w.unmount();
        wrapper = null;
        await finish();
        // The closed editor cannot save cuts either way, so look for the timer itself
        expect(vi.getTimerCount()).toBe(0);
        vi.advanceTimersByTime(5 * 60_000);

        expect(saveCuts).toHaveBeenCalledTimes(1);
      } finally {
        vi.useRealTimers();
      }
    });

    it('shows the saved cuts if cut mode ends while the save is in flight', async () => {
      const { w, finish } = await startSlowCutSave();
      // What stopEditing() does, from a confirm opened before an autosave started
      vm(w).linePartCuts = [];
      useScriptConfigStore().setCutMode(false);
      await finish();

      expect(vm(w).linePartCuts).toEqual([42]);
    });

    /** Whether closing or reloading the tab would be challenged. */
    function leavingIsChallenged(): boolean {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    }

    it('warns before the tab is closed with unsaved cuts, or while they save', async () => {
      const { w, finish } = await startSlowCutSave();
      expect(leavingIsChallenged()).toBe(true);
      vm(w).cutLinePart(42);
      // Back to what is stored, but the save in flight will still cut the line
      expect(leavingIsChallenged()).toBe(true);
      vm(w).cutLinePart(42);
      await finish();

      expect(leavingIsChallenged()).toBe(false);
      vm(w).cutLinePart(43);
      expect(leavingIsChallenged()).toBe(true);
    });

    it('does not treat the same cuts in another order as a change', async () => {
      useScriptStore().cuts = [1, 2];
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      useScriptConfigStore().setCutMode(true);
      await flushPromises();

      vm(w).cutLinePart(1);
      vm(w).cutLinePart(1);

      expect(vm(w).scriptChanges).toBe(false);
    });
  });

  describe('autosave does not misreport success when it cannot actually save', () => {
    async function mountWithAChange(): Promise<VueWrapper> {
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      vm(w).insertLineAt(1, 0, LINE_TYPES.SPACING);
      vm(w).doneEditingLine(1, 1);
      await flushPromises();
      return w;
    }

    it('does not report success when the server cannot be reached', async () => {
      const w = await mountWithAChange();
      vi.spyOn(useScriptStore(), 'getMaxPage').mockRejectedValue(new TypeError('offline'));

      await vm(w).autosave();

      expect(toast.info).toHaveBeenCalled();
      expect(toast.error).toHaveBeenCalledWith('Unable to save script. Please try again.');
      expect(toast.success).not.toHaveBeenCalled();
      expect(vm(w).savingInProgress).toBe(false);
    });

    it('does not report success when a page is rejected', async () => {
      const w = await mountWithAChange();
      const store = useScriptStore();
      vi.spyOn(store, 'getMaxPage').mockResolvedValue(true);
      const save = vi
        .spyOn(store, 'saveChangedPage')
        .mockResolvedValue({ ok: false, status: 409, message: 'Nope' });

      await vm(w).autosave();

      expect(save).toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
    });

    it('reports success for a good save', async () => {
      const w = await mountWithAChange();
      const store = useScriptStore();
      vi.spyOn(store, 'getMaxPage').mockResolvedValue(true);
      vi.spyOn(store, 'saveChangedPage').mockResolvedValue({ ok: true });

      await vm(w).autosave();

      expect(toast.success).toHaveBeenCalledWith('Autosave successful');
      expect(toast.warning).not.toHaveBeenCalled();
    });

    it.each([
      ['a changed page', [makeLine(1)], 'saveChangedPage'],
      ['a new page', [], 'saveNewPage'],
    ] as const)(
      'offers a retry when %s is saved but cannot be reloaded',
      async (_, saved, method) => {
        seedSavedPage(1, [...saved]);
        const w = await mountEditor();
        useScriptConfigStore().addBlankLine(1, makeLine(null));
        await flushPromises();
        const store = useScriptStore();
        vi.spyOn(store, 'getMaxPage').mockResolvedValue(true);
        const save = vi.spyOn(store, method).mockResolvedValue({ ok: true });
        vi.mocked(store.loadScriptPage).mockResolvedValue(false);
        const dialogs = w.vm as unknown as {
          setCharDialog: { hide: () => void };
          moveToSceneModal: { hide: () => void };
        };
        const hideCharacter = vi.spyOn(dialogs.setCharDialog, 'hide');
        const hideScene = vi.spyOn(dialogs.moveToSceneModal, 'hide');

        expect(await vm(w).saveScript()).toBe(true);
        await flushPromises();

        expect(hideCharacter).toHaveBeenCalled();
        expect(hideScene).toHaveBeenCalled();

        expect(save).toHaveBeenCalledTimes(1);
        expect(toast.warning).toHaveBeenCalledWith('Page 1 was saved, but could not be reloaded.');
        expect(useScriptConfigStore().tmpScript['1']).toBeUndefined();
        expect(w.text()).toContain('Unable to load page 1.');
        expect(w.text()).not.toContain('Add Dialogue');
      }
    );

    it.each([
      ['rejected', false, 0],
      ['accepted', true, 1],
    ])('reports a cut mode autosave correctly when %s', async (_, saved, successes) => {
      const scriptStore = useScriptStore();
      scriptStore.cuts = [7];
      const save = vi.spyOn(scriptStore, 'saveCuts').mockResolvedValue(saved);
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      useScriptConfigStore().setCutMode(true);
      await flushPromises();
      vm(w).linePartCuts.push(42);
      await flushPromises();
      vi.mocked(toast.success).mockClear();

      await vm(w).autosave();

      expect(save).toHaveBeenCalled();
      expect(toast.success).toHaveBeenCalledTimes(successes);
    });

    it('stays silent while a line is open for editing', async () => {
      // Regression: autosave always showed "Performing autosave..." then
      // "Autosave successful" around saveScript(), even once saveScript()
      // itself started silently bailing on an open editor or invalid line —
      // every tick during an editing session falsely reported success.
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const w = await mountEditor();
      vm(w).beginEditingLine(1, 0);
      vm(w).onToggleSelect(1); // an unrelated change, so scriptChanges alone isn't the blocker
      await flushPromises();

      await vm(w).autosave();

      expect(toast.info).not.toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
    });

    it('stays silent when an invalid line would block Save, even with no editor open', async () => {
      seedSavedPage(1, []);
      const w = await mountEditor();
      vm(w).insertLineAt(1, -1, LINE_TYPES.DIALOGUE); // appends an invalid dialogue line
      vm(w).doneEditingLine(1, 0); // close it, isolating the invalid-line gate from the open-editor one
      await flushPromises();
      expect(vm(w).editingLines.size).toBe(0); // sanity-check the isolation
      expect(vm(w).firstInvalidLine).not.toBeNull(); // sanity-check the premise

      await vm(w).autosave();

      expect(toast.info).not.toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
    });
  });

  describe('a failed page save', () => {
    /** Three pages, each with a change to save. */
    async function mountWithThreeChangedPages() {
      const store = useScriptStore();
      for (const page of [1, 2, 3]) seedSavedPage(page, [makeLine(page, { page })]);
      const w = await mountEditor();
      const config = useScriptConfigStore();
      config.addPage(3, store.getScriptPage(3));
      for (const page of [1, 2, 3]) {
        config.setLine(page, 0, makeLine(page, { page, act_id: 5 }));
      }
      await flushPromises();
      vi.spyOn(store, 'getMaxPage').mockResolvedValue(true);
      const save = vi.spyOn(store, 'saveChangedPage').mockResolvedValue({ ok: true });
      return { w, save };
    }

    const rejected = { ok: false, status: 409, message: 'Page 2 already has lines.' } as const;
    const paused = '[data-testid="autosave-paused"]';

    function enableAutosave(): void {
      useUserStore().userSettings = { enable_script_auto_save: true };
    }

    it.each([
      ['an unrelated setting is saved', { table_page_sizes: { config_acts: 25 } }, true, true],
      ['the autosave interval changes', { script_auto_save_interval: 2 }, false, true],
      ['autosave is turned off', { enable_script_auto_save: false }, false, false],
    ])('times autosave correctly when %s', async (_, change, onOldTime, later) => {
      vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
      const settings = { enable_script_auto_save: true, script_auto_save_interval: 1 };
      useUserStore().userSettings = settings;
      const { save } = await mountWithThreeChangedPages();

      vi.advanceTimersByTime(40_000);
      // A refetch replaces the whole object
      useUserStore().userSettings = { ...settings, ...change };
      await flushPromises();
      vi.advanceTimersByTime(20_000);
      await flushPromises();
      expect(save.mock.calls.length > 0).toBe(onOldTime);

      vi.advanceTimersByTime(100_000);
      await flushPromises();
      expect(save.mock.calls.length > 0).toBe(later);
    });

    it('says why, which pages were saved and which were not', async () => {
      const { w, save } = await mountWithThreeChangedPages();
      save.mockResolvedValueOnce({ ok: true }).mockResolvedValueOnce(rejected);

      await vm(w).saveScript();

      expect(toast.error).toHaveBeenCalledWith(
        expect.stringMatching(
          /^Page 2 was not saved: Page 2 already has lines\. Page 1 was saved\. Page 3 still has unsaved changes\./
        )
      );
    });

    it('says the result is unknown if the server cannot be reached', async () => {
      const { w, save } = await mountWithThreeChangedPages();
      save.mockRejectedValueOnce(new TypeError('offline'));

      await vm(w).saveScript();

      expect(toast.error).toHaveBeenCalledWith(
        expect.stringContaining('page 1, so it may or may not have been saved')
      );
    });

    it('pauses autosave after a rejection, until a save succeeds', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      save.mockResolvedValueOnce(rejected);

      await vm(w).autosave();
      await vm(w).autosave();

      expect(save).toHaveBeenCalledTimes(1);
      expect(w.find(paused).exists()).toBe(true);

      await vm(w).saveScript();
      await flushPromises();
      expect(w.find(paused).exists()).toBe(false);
    });

    it('keeps autosaving after a server error', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      save.mockResolvedValue({ ok: false, status: 500, message: 'Broken' });

      await vm(w).autosave();
      await vm(w).autosave();

      expect(save).toHaveBeenCalledTimes(2);
      expect(w.find(paused).exists()).toBe(false);
    });

    it('pauses autosave when it cannot tell whether the page was saved', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      save.mockRejectedValue(new TypeError('offline'));

      await vm(w).autosave();
      await vm(w).autosave();

      expect(save).toHaveBeenCalledTimes(1);
      expect(w.find(paused).exists()).toBe(true);
      expect(toast.error).toHaveBeenCalledWith(
        expect.stringContaining('Check the saved script before saving again')
      );
    });

    it('resumes autosave after editing is stopped and started again', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      save.mockResolvedValueOnce(rejected);
      await vm(w).autosave();

      await (w.vm as unknown as { stopEditing: () => Promise<boolean> }).stopEditing();
      const config = useScriptConfigStore();
      config.setEditStatus({ canRequestEdit: false, currentEditor: 'me' });
      await flushPromises();
      vm(w).onLineChange(0, makeLine(1, { act_id: 7 }));
      await vm(w).autosave();

      expect(save).toHaveBeenCalledTimes(2);
    });

    it('does not stop editing if a save started while it was being confirmed', async () => {
      const { w, save } = await mountWithThreeChangedPages();
      let finishSave: () => void = () => {};
      save.mockImplementationOnce(
        () => new Promise((resolve) => (finishSave = () => resolve({ ok: true })))
      );
      let saving: Promise<boolean> = Promise.resolve(false);
      confirmMock.mockImplementationOnce(async () => {
        saving = vm(w).saveScript();
        await flushPromises();
        return true;
      });

      const stopped = await (
        w.vm as unknown as { stopEditing: () => Promise<boolean> }
      ).stopEditing();

      expect(stopped).toBe(false);
      expect(useScriptConfigStore().getTmpPage(1)[0].act_id).toBe(5);
      finishSave();
      await saving;
    });

    // The notice must not send the user towards the save which could duplicate lines
    it.each([
      ['rejected', 'until the script is saved successfully'],
      ['unknown', 'Check the saved script before saving again'],
    ])('explains an autosave pause after a %s save', async (kind, notice) => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      if (kind === 'unknown') save.mockRejectedValueOnce(new TypeError('offline'));
      else save.mockResolvedValueOnce(rejected);

      await vm(w).saveScript();
      await flushPromises();

      expect(w.find(paused).text()).toContain(notice);
    });

    it('keeps the duplicate-lines warning when a later save is rejected', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      save.mockRejectedValueOnce(new TypeError('offline')).mockResolvedValueOnce(rejected);

      await vm(w).saveScript();
      await vm(w).saveScript();
      await flushPromises();

      expect(w.find(paused).text()).toContain('Check the saved script before saving again');
    });

    it('does not let a page save pause hold back cut autosave', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      save.mockResolvedValueOnce(rejected);
      await vm(w).autosave();
      const saveCuts = vi.spyOn(useScriptStore(), 'saveCuts').mockResolvedValue(true);

      useScriptConfigStore().setCutMode(true);
      await flushPromises();
      vm(w).cutLinePart(42);
      await vm(w).autosave();

      expect(saveCuts).toHaveBeenCalledWith([42]);
      expect(w.find(paused).exists()).toBe(false);
    });

    it('stays paused if the lock drops and returns without editing being stopped', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      save.mockRejectedValueOnce(new TypeError('offline'));
      await vm(w).autosave();

      const config = useScriptConfigStore();
      config.setEditStatus({ canRequestEdit: true, currentEditor: null });
      await flushPromises();
      config.setEditStatus({ canRequestEdit: false, currentEditor: 'me' });
      await flushPromises();
      await vm(w).autosave();

      expect(save).toHaveBeenCalledTimes(1);
    });

    it('stays paused in an editor which is closed and reopened', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      save.mockRejectedValueOnce(new TypeError('offline'));
      await vm(w).autosave();
      w.unmount();

      const second = await mountEditor();
      await vm(second).autosave();

      expect(save).toHaveBeenCalledTimes(1);
      expect(second.find(paused).exists()).toBe(true);
    });

    it('leaves a reopened editor paused, with its edits, if the save fails after closing', async () => {
      enableAutosave();
      const { w, save } = await mountWithThreeChangedPages();
      let fail: () => void = () => {};
      save.mockImplementationOnce(
        () => new Promise((_, reject) => (fail = () => reject(new TypeError('offline'))))
      );
      const saving = vm(w).saveScript();
      await flushPromises();
      w.unmount();
      const second = await mountEditor();

      fail();
      await saving;
      await flushPromises();
      await vm(second).autosave();

      expect(save).toHaveBeenCalledTimes(1);
      expect(second.find(paused).exists()).toBe(true);
      expect(second.text()).not.toContain('An earlier save is still running');
      expect(useScriptConfigStore().getTmpPage(1)[0].act_id).toBe(5);
    });
  });

  describe("saveDisabledReason is shown somewhere visible, not just a disabled button's title", () => {
    // Regression: a disabled <button>'s own title attribute never shows a native
    // tooltip — Chromium (and most browsers) suppress hover events, including the
    // ones a tooltip needs, for a disabled form control entirely. Confirmed live:
    // hovering the disabled Save button for 2+ seconds showed nothing. The reason
    // must be rendered as plain visible text, not just set as an attribute.
    it('shows the open-editor reason as visible text', async () => {
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const w = await mountEditor();
      vm(w).beginEditingLine(1, 0);
      await flushPromises();

      expect(w.find('.save-disabled-reason').text()).toBe(
        'Finish editing the open line(s) before saving'
      );
    });

    it('shows the invalid-line reason as visible text', async () => {
      seedSavedPage(1, []);
      const w = await mountEditor();
      vm(w).insertLineAt(1, -1, LINE_TYPES.DIALOGUE);
      vm(w).doneEditingLine(1, 0);
      await flushPromises();

      expect(w.find('.save-disabled-reason').exists()).toBe(true);
      expect(w.find('.save-disabled-reason').text()).toContain('Page 1');
    });

    it('shows nothing when there is simply nothing to save yet', async () => {
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      await flushPromises();

      expect(w.find('.save-disabled-reason').exists()).toBe(false);
    });
  });

  describe('firstInvalidLine / canSave skip soft-deleted and untouched legacy lines', () => {
    it('does not block Save on a tombstoned line that would otherwise be invalid', async () => {
      // A saved dialogue line with empty text (invalid on its own) ...
      seedSavedPage(1, [
        makeLine(1, {
          line_type: LINE_TYPES.DIALOGUE,
          line_parts: [
            {
              id: 1,
              line_id: 1,
              part_index: 0,
              character_id: 1,
              character_group_id: null,
              line_text: '',
            },
          ],
        }),
        makeLine(2),
      ]);
      const w = await mountEditor();
      // ... but it's been deleted (tombstoned), so it must not block Save.
      vm(w).deleteLine(1, 0);
      await flushPromises();

      expect(vm(w).firstInvalidLine).toBeNull();
    });

    it('does not validate a pre-existing line nothing touched this session', async () => {
      // A legacy saved line with a null act/scene (the DB allows it, this
      // validator wouldn't) that nothing in this session edits.
      const line2 = makeLine(2);
      seedSavedPage(1, [makeLine(1, { act_id: null, scene_id: null }), line2]);
      const w = await mountEditor();
      // A real, valid change to the OTHER line (onToggleSelect alone mutates
      // no draft content, so it wouldn't have exercised computePageStatus's
      // diff at all) must not cause the untouched legacy line to suddenly
      // start blocking Save.
      vm(w).onLineChange(1, { ...line2, scene_id: 2 }); // a genuinely different value
      await flushPromises();

      expect(vm(w).firstInvalidLine).toBeNull();
    });

    it('does flag a brand-new invalid line', async () => {
      seedSavedPage(1, []);
      const w = await mountEditor();
      vm(w).insertLineAt(1, -1, LINE_TYPES.DIALOGUE); // appends to the empty page
      await flushPromises();

      expect(vm(w).firstInvalidLine).not.toBeNull();
    });

    it('does flag an invalid line inserted mid-page, not just appended', async () => {
      // Regression: computePageStatus splices an inserted line into its own
      // comparison copy at the same index before diffing, so it always diffs
      // equal to itself and lands in neither added nor updated — only in
      // status.inserted, which firstInvalidLine must also check.
      seedSavedPage(1, [makeLine(1), makeLine(2)]);
      const w = await mountEditor();
      vm(w).insertLineAt(1, 0, LINE_TYPES.DIALOGUE); // inserts between the two saved lines
      await flushPromises();

      expect(vm(w).firstInvalidLine).not.toBeNull();
    });
  });

  describe('page navigation', () => {
    type Navigation = {
      currentPage: number;
      pageInputNo: number | string;
      pageError: string | null;
      changingPage: boolean;
      goToPage: () => Promise<void>;
      incrPage: () => Promise<void>;
      decrPage: () => Promise<void>;
    };
    const nav = (w: VueWrapper) => w.vm as unknown as Navigation;

    /** Every page loads except the given ones. */
    function failPages(...pages: number[]): void {
      vi.mocked(useScriptStore().loadScriptPage).mockImplementation(
        async (page) => !pages.includes(Number(page))
      );
    }

    it.each([1.5, 0, -1, ''])('refuses to go to page %j', async (page) => {
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      const load = vi.mocked(useScriptStore().loadScriptPage);
      load.mockClear();

      nav(w).pageInputNo = page;
      await nav(w).goToPage();

      expect(load).not.toHaveBeenCalled();
      expect(nav(w).currentPage).toBe(1);
      expect(nav(w).pageError).toBe('Enter a whole page number of 1 or more.');
    });

    it('stays put, and says why, when the target page cannot be loaded', async () => {
      const w = await mountEditor();
      failPages(9);

      nav(w).pageInputNo = 9;
      await nav(w).goToPage();

      expect(nav(w).currentPage).toBe(1);
      expect(nav(w).pageError).toContain('Could not load that page');
      expect(nav(w).changingPage).toBe(false);
      expect(useScriptConfigStore().tmpScript['9']).toBeUndefined();
    });

    it('goes to the page when only its neighbours fail to load', async () => {
      const w = await mountEditor();
      failPages(8, 10);

      nav(w).pageInputNo = 9;
      await nav(w).goToPage();

      expect(nav(w).currentPage).toBe(9);
      expect(nav(w).pageError).toBeNull();
    });

    it('does not move to a next or previous page which cannot be loaded', async () => {
      localStorage.setItem('scriptEditPage', '3');
      failPages(2, 4);
      const w = await mountEditor();

      await nav(w).incrPage();
      await nav(w).decrPage();

      expect(nav(w).currentPage).toBe(3);
      expect(toast.error).toHaveBeenCalledWith('Unable to load page 4. Please try again.');
      expect(toast.error).toHaveBeenCalledWith('Unable to load page 2. Please try again.');
    });

    it('asks again for a page whose preload failed', async () => {
      failPages(2);
      const w = await mountEditor();
      failPages();

      await nav(w).incrPage();

      expect(nav(w).currentPage).toBe(2);
      expect(useScriptConfigStore().tmpScript['2']).toEqual([]);
    });

    it.each(['1.5', '0', 'nonsense'])('opens page 1 for a stored page of %s', async (stored) => {
      localStorage.setItem('scriptEditPage', stored);
      const w = await mountEditor();

      expect(nav(w).currentPage).toBe(1);
    });

    it('offers a retry, and no way to add lines, when the page fails to load', async () => {
      localStorage.setItem('scriptEditPage', '3');
      failPages(3);
      const w = await mountEditor();

      expect(nav(w).currentPage).toBe(3);
      expect(w.text()).toContain('Unable to load page 3.');
      expect(w.text()).not.toContain('Add Dialogue');

      failPages();
      await w
        .findAll('button')
        .find((b) => b.text() === 'Retry')!
        .trigger('click');
      await flushPromises();

      expect(w.text()).not.toContain('Unable to load page');
      expect(w.text()).toContain('Add Dialogue');
    });

    it.each([
      ['next', 1, 2],
      ['previous', 3, 2],
    ])(
      'does not open Move to Scene when the %s page cannot be loaded',
      async (_, current, failing) => {
        localStorage.setItem('scriptEditPage', String(current));
        seedSavedPage(current, [makeLine(1)]);
        failPages(failing);
        const w = await mountEditor();
        vm(w).onToggleSelect(0);
        const editor = w.vm as unknown as {
          openMoveToSceneDialog: () => Promise<void>;
          moveToSceneModal: { show: () => void };
        };
        const show = vi.spyOn(editor.moveToSceneModal, 'show');

        await editor.openMoveToSceneDialog();

        expect(show).not.toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalledWith(
          'Unable to load the surrounding pages. Please try again.'
        );
      }
    );

    /** Holds back every load of `page` until the returned function says how it ended. */
    function deferPage(page: number): (ok: boolean) => Promise<void> {
      const waiting: ((ok: boolean) => void)[] = [];
      vi.mocked(useScriptStore().loadScriptPage).mockImplementation((requested) =>
        Number(requested) === page
          ? new Promise<boolean>((resolve) => waiting.push(resolve))
          : Promise.resolve(true)
      );
      return async (ok) => {
        waiting.splice(0).forEach((resolve) => resolve(ok));
        await flushPromises();
      };
    }

    it.each([
      ['Next', 4, 'Prev', 2],
      ['Prev', 2, 'Next', 4],
    ])(
      'ignores a slow %s once the user has gone the other way',
      async (slow, slowPage, other, expected) => {
        localStorage.setItem('scriptEditPage', '3');
        const w = await mountEditor();
        useScriptConfigStore().removePage(slowPage);
        const finish = deferPage(slowPage);
        const press = { Next: () => nav(w).incrPage(), Prev: () => nav(w).decrPage() };

        const pending = press[slow as 'Next' | 'Prev']();
        await press[other as 'Next' | 'Prev']();
        await finish(true);
        await pending;

        expect(nav(w).currentPage).toBe(expected);
      }
    );

    it('does not replace a page which a second load finds already edited', async () => {
      const w = await mountEditor();
      useScriptConfigStore().removePage(2);
      const waiting: ((ok: boolean) => void)[] = [];
      vi.mocked(useScriptStore().loadScriptPage).mockImplementation(
        () => new Promise<boolean>((resolve) => waiting.push(resolve))
      );

      const presses = [nav(w).incrPage(), nav(w).incrPage()];
      waiting[0]!(true);
      await flushPromises();
      useScriptConfigStore().addBlankLine(2, makeLine(null, { page: 2 }));
      waiting[1]!(true);
      await flushPromises();
      waiting.forEach((resolve) => resolve(true));
      await Promise.all(presses);

      expect(useScriptConfigStore().getTmpPage(2)).toHaveLength(1);
    });

    it('does not pull the user back when they leave during a slow Retry', async () => {
      localStorage.setItem('scriptEditPage', '3');
      failPages(3);
      const w = await mountEditor();
      const finish = deferPage(3);

      const retry = (w.vm as unknown as { retryPageLoad: () => Promise<void> }).retryPageLoad();
      await nav(w).decrPage();
      await finish(true);
      await retry;

      expect(nav(w).currentPage).toBe(2);
    });

    it('does not open Move to Scene if the selection goes while its pages load', async () => {
      seedSavedPage(1, [makeLine(1)]);
      const w = await mountEditor();
      useScriptConfigStore().removePage(2);
      const finish = deferPage(2);
      vm(w).onToggleSelect(0);
      const editor = w.vm as unknown as {
        openMoveToSceneDialog: () => Promise<void>;
        moveToSceneModal: { show: () => void };
      };
      const show = vi.spyOn(editor.moveToSceneModal, 'show');

      const opening = editor.openMoveToSceneDialog();
      vm(w).onToggleSelect(0);
      await finish(true);
      await opening;

      expect(show).not.toHaveBeenCalled();
    });

    it.each([
      ['Next', 3],
      ['Prev', 1],
    ] as const)(
      'drops lines ticked while %s was loading, so bulk actions cannot hit the new page',
      async (direction, target) => {
        localStorage.setItem('scriptEditPage', '2');
        seedSavedPage(2, [makeLine(1)]);
        seedSavedPage(target, [makeLine(2)]);
        const w = await mountEditor();
        useScriptConfigStore().removePage(target);
        const finish = deferPage(target);
        const dialogs = w.vm as unknown as {
          setCharDialog: { hide: () => void };
          moveToSceneModal: { hide: () => void };
        };
        const hideCharacter = vi.spyOn(dialogs.setCharDialog, 'hide');
        const hideScene = vi.spyOn(dialogs.moveToSceneModal, 'hide');

        const pending = direction === 'Next' ? nav(w).incrPage() : nav(w).decrPage();
        vm(w).onToggleSelect(0);
        await finish(true);
        await pending;

        expect(nav(w).currentPage).toBe(target);
        expect(vm(w).selectionCount).toBe(0);
        expect(hideCharacter).toHaveBeenCalled();
        expect(hideScene).toHaveBeenCalled();
      }
    );

    it('does not let an older Move to Scene overwrite the lines around a newer selection', async () => {
      seedSavedPage(1, [makeLine(1, { scene_id: 1 }), makeLine(2, { scene_id: 2 }), makeLine(3)]);
      const w = await mountEditor();
      useScriptConfigStore().removePage(2);
      const finish = deferPage(2);
      vm(w).onToggleSelect(2);

      const older = vm(w).loadBoundaryLines();
      vm(w).onToggleSelect(2);
      vm(w).onToggleSelect(1);
      await finish(true);
      await older;

      expect(vm(w).previousLineOfStart).toBeNull();
    });

    it('offers a retry when the page cannot be reloaded after editing stops', async () => {
      const w = await mountEditor();
      failPages(1);

      await (w.vm as unknown as { stopEditing: () => Promise<unknown> }).stopEditing();
      await flushPromises();

      expect(w.text()).toContain('Unable to load page 1.');
    });
  });
});
