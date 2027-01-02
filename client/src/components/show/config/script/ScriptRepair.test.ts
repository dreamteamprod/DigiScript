import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { defineComponent, h } from 'vue';
import ScriptRepair from './ScriptRepair.vue';
import { passthrough, AlertStub } from './testStubs';
import { useScriptConfigStore } from '@/stores/scriptConfig';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useWebSocketStore } from '@/stores/websocket';
import { LINE_TYPES } from '@/constants/lineTypes';
import type { RepairPage, RepairSummary, ScriptLine } from '@/types/api/script';

const sendObj = vi.hoisted(() => vi.fn((_data: object) => true));
const confirmMock = vi.hoisted(() => vi.fn());
const leaveGuard = vi.hoisted(() => ({ run: null as null | (() => Promise<boolean>) }));
vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  onBeforeRouteLeave: vi.fn((guard) => {
    leaveGuard.run = guard;
  }),
}));
vi.mock('@/composables/useWebSocket', () => ({
  useWebSocket: () => ({ sendObj, connect: vi.fn() }),
}));
vi.mock('@/js/toast', () => ({
  toast: { info: vi.fn(), warning: vi.fn(), error: vi.fn(), success: vi.fn() },
}));
vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: confirmMock, dismiss: vi.fn() }),
}));

const EditorStub = defineComponent({
  props: {
    modelValue: { type: Object, required: true },
    previousLine: { type: Object, default: null },
    nextLine: { type: Object, default: null },
    noAddLine: Boolean,
  },
  emits: ['update:modelValue', 'doneEditing', 'deleteLine'],
  render() {
    return h('div', { class: 'editor-stub' });
  },
});
function makeLine(id: number | null, text: string): ScriptLine {
  return {
    id,
    act_id: 1,
    scene_id: 1,
    page: 2,
    line_type: LINE_TYPES.DIALOGUE,
    stage_direction_style_id: null,
    line_parts: [
      {
        id,
        line_id: id,
        part_index: 0,
        character_id: 1,
        character_group_id: null,
        line_text: text,
      },
    ],
  };
}

const problem = {
  pages: [2],
  message: 'Page 2 is out of order',
  advice: 'Put the lines in order.',
  fixable: true,
};
const unready: RepairSummary = { revision_id: 4, problems: [problem], pages: [2], fixable: true };
const ready: RepairSummary = { revision_id: 4, problems: [], pages: [], fixable: true };

describe('ScriptRepair', () => {
  let wrapper: VueWrapper | null = null;
  let summary: RepairSummary;
  let repairPage: RepairPage;
  let saveResponse: () => Promise<Response>;
  let saved: { url: string; body: Record<string, unknown> }[];
  let pageRequests: number;

  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

  beforeEach(() => {
    setActivePinia(createPinia());
    sendObj.mockClear();
    confirmMock.mockReset().mockResolvedValue(true);
    summary = unready;
    repairPage = {
      page: 2,
      lines: [makeLine(10, 'first'), makeLine(11, 'second'), makeLine(12, 'third')],
      breaks: [1],
      unnumbered: [],
      previous_line: { ...makeLine(9, 'before'), page: 1 },
      next_line: { ...makeLine(13, 'after'), page: 3 },
    };
    saveResponse = async () => json(ready);
    saved = [];
    pageRequests = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string, options?: RequestInit) => {
        if (options?.method === 'PATCH') {
          saved.push({ url: input, body: JSON.parse(options.body as string) });
          return saveResponse();
        }
        if (input.includes('page=')) {
          pageRequests += 1;
          return json(repairPage);
        }
        return json(summary);
      })
    );

    const ws = useWebSocketStore();
    ws.internalUUID = 'me';
    ws.authenticated = true;
    vi.spyOn(useSystemStore(), 'isScriptEditor', 'get').mockReturnValue(true);
    for (const method of [
      'getActList',
      'getSceneList',
      'getCharacterList',
      'getCharacterGroupList',
      'getScriptRevisions',
    ] as const) {
      vi.spyOn(useShowStore(), method).mockResolvedValue(true);
    }
    vi.spyOn(useScriptStore(), 'getStageDirectionStyles').mockResolvedValue(true);
    vi.spyOn(useScriptConfigStore(), 'getScriptConfigStatus').mockResolvedValue(true);
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  async function mountRepair(): Promise<VueWrapper> {
    wrapper = mount(ScriptRepair, {
      props: { revisionId: 4 },
      global: {
        stubs: {
          BContainer: passthrough('div'),
          BRow: passthrough('div'),
          BCol: passthrough('div'),
          BButton: passthrough('button'),
          BButtonGroup: passthrough('div'),
          BSpinner: passthrough('span'),
          BAlert: AlertStub,
          ScriptLineEditor: EditorStub,
          IMdiChevronUp: true,
          IMdiChevronDown: true,
          IMdiTrashCan: true,
        },
      },
    });
    await flushPromises();
    return wrapper;
  }

  /** What a status refresh shows once the server has granted the lock. */
  async function grantLock(): Promise<void> {
    const config = useScriptConfigStore();
    config.editStatus = { canRequestEdit: false, currentEditor: 'me' };
    config.statusResult = { ok: true };
    await flushPromises();
  }

  async function mountLocked(): Promise<VueWrapper> {
    const w = await mountRepair();
    await grantLock();
    return w;
  }

  const sent = (op: string) =>
    sendObj.mock.calls.filter(([message]) => (message as { OP: string }).OP === op);
  const texts = (w: VueWrapper) =>
    w
      .findAll('[data-testid="repair-line"] .viewable-line')
      .map((line) => line.text())
      // The act and scene labels, empty here as no acts are loaded
      .filter((text) => text !== '');
  const save = (w: VueWrapper) => w.find('[data-testid="repair-save"]');

  it('takes the repair lock, and shows the lines only once it is held', async () => {
    const w = await mountRepair();

    expect(sendObj).toHaveBeenCalledWith({ OP: 'REQUEST_SCRIPT_EDIT', DATA: { repair: true } });
    expect(w.find('[data-testid="repair-count"]').text()).toBe('1 page left to save');
    expect(pageRequests).toBe(0);

    await grantLock();

    expect(texts(w)).toEqual(['first', 'second', 'third']);
    expect(w.find('[data-testid="repair-break"]').text()).toBe(
      'Order unknown here. Does the next line follow on?'
    );
    expect(w.find('input[type="checkbox"]').exists()).toBe(false);
  });

  it('saves a page which has not been edited, and shows the revision is ready', async () => {
    const w = await mountLocked();

    await save(w).trigger('click');
    await flushPromises();

    expect(saved[0].url).toContain('revision_id=4&page=2');
    expect(saved[0].body).toEqual({ lines: repairPage.lines, updated: [], deleted: [] });
    expect(w.find('[data-testid="repair-ready"]').exists()).toBe(true);
    // A page of a ready revision is refused, so is not asked for
    expect(pageRequests).toBe(1);
    expect(sent('STOP_SCRIPT_EDIT')).toHaveLength(1);
  });

  it('sends moved and deleted lines', async () => {
    const w = await mountLocked();

    await w.findAll('[data-testid="repair-move-up"]')[2].trigger('click');
    expect(texts(w)).toEqual(['first', 'third', 'second']);
    await w.findAll('[data-testid="repair-delete"]')[2].trigger('click');
    await flushPromises();
    expect(confirmMock.mock.calls[0][0]).toContain('cues');

    await save(w).trigger('click');
    await flushPromises();

    const { lines, updated, deleted } = saved[0].body as {
      lines: ScriptLine[];
      updated: number[];
      deleted: number[];
    };
    expect(lines.map((line) => line.id)).toEqual([10, 12]);
    expect(updated).toEqual([]);
    expect(deleted).toEqual([11]);
  });

  it('shows the lines either side of the page, and what to do about it', async () => {
    const w = await mountLocked();

    const before = w.find('[data-testid="repair-context-before"]');
    const after = w.find('[data-testid="repair-context-after"]');
    expect(before.text()).toContain('Last line of page 1');
    expect(before.text()).toContain(repairPage.previous_line!.line_parts[0].line_text);
    expect(after.text()).toContain('First line of page 3');
    expect(w.find('[data-testid="repair-problems"]').text()).toContain('Page 2 is out of order');
    expect(w.find('[data-testid="repair-what-to-do"]').text()).toContain(
      'Already right? Just save.'
    );
  });

  it.each([
    [[1], 'Check the order, especially at each dashed orange line.'],
    [[], 'Check the line order, including the first and last lines.'],
  ])('with breaks at %j says what to check', async (breaks, instruction) => {
    repairPage = { ...repairPage, breaks };

    const w = await mountLocked();

    expect(w.find('[data-testid="repair-what-to-do"]').text()).toContain(instruction);
  });

  it('marks the line which has no page number', async () => {
    repairPage = { ...repairPage, unnumbered: [11] };

    const w = await mountLocked();

    const marked = w.findAll('[data-testid="repair-line"]').map((row) => row.classes());
    expect(marked.map((classes) => classes.includes('repair-unnumbered'))).toEqual([
      false,
      true,
      false,
    ]);
    expect(w.text()).toContain('This line has no page number');
  });

  it('moves on to the next page after a save, not back to the first', async () => {
    summary = { ...unready, pages: [1, 2, 5] };
    saveResponse = async () => json({ ...unready, pages: [1, 5] });
    const w = await mountLocked();
    // The first page listed is shown, so step on to the middle one
    await w.find('[data-testid="repair-page-next"]').trigger('click');
    await flushPromises();
    repairPage = { ...repairPage, page: 2 };

    await save(w).trigger('click');
    await flushPromises();

    expect(vi.mocked(fetch).mock.calls.at(-1)![0]).toContain('page=5');
  });

  it('offers no way to add a line', async () => {
    const w = await mountLocked();

    const labels = w.findAll('button').map((button) => button.text());
    expect(labels.filter((label) => label.includes('Add'))).toEqual([]);
    await w.find('[data-testid="repair-line"] .line-edit-trigger').trigger('click');
    expect(w.findComponent(EditorStub).props('noAddLine')).toBe(true);
  });

  it('lists an edited line as updated', async () => {
    const w = await mountLocked();

    await w.find('[data-testid="repair-line"] .line-edit-trigger').trigger('click');
    const editor = w.findComponent(EditorStub);
    expect(editor.props('previousLine')).toMatchObject({ id: 9 });
    expect(editor.props('nextLine')).toMatchObject({ id: 11 });
    editor.vm.$emit('update:modelValue', makeLine(10, 'changed'));
    editor.vm.$emit('doneEditing');
    await flushPromises();
    await save(w).trigger('click');
    await flushPromises();

    expect(saved[0].body.updated).toEqual([10]);
  });

  it('drops the break once the lines either side are moved apart', async () => {
    const w = await mountLocked();

    await w.findAll('[data-testid="repair-move-down"]')[1].trigger('click');

    expect(w.find('[data-testid="repair-break"]').exists()).toBe(false);
  });

  it('keeps the break when a line beside it is deleted', async () => {
    const w = await mountLocked();

    await w.findAll('[data-testid="repair-delete"]')[1].trigger('click');
    await flushPromises();

    expect(w.find('[data-testid="repair-break"]').exists()).toBe(true);
  });

  it("keeps the changes and shows the server's message when a save is refused", async () => {
    saveResponse = async () => json({ message: 'A live session is running' }, 409);
    const w = await mountLocked();
    await w.findAll('[data-testid="repair-move-up"]')[2].trigger('click');

    await save(w).trigger('click');
    await flushPromises();

    expect(w.find('[data-testid="repair-save-error"]').text()).toContain(
      'A live session is running'
    );
    expect(texts(w)).toEqual(['first', 'third', 'second']);
  });

  it('asks before leaving with unsaved changes, and not otherwise', async () => {
    const w = await mountLocked();
    const userStore = (await import('@/stores/user')).useUserStore();
    userStore.authToken = 'token';

    await expect(leaveGuard.run!()).resolves.toBe(true);
    expect(confirmMock).not.toHaveBeenCalled();

    await w.findAll('[data-testid="repair-move-up"]')[1].trigger('click');
    confirmMock.mockResolvedValue(false);
    await expect(leaveGuard.run!()).resolves.toBe(false);
  });

  it('gives the lock up on leaving', async () => {
    const w = await mountLocked();

    w.unmount();
    wrapper = null;

    expect(sent('STOP_SCRIPT_EDIT')).toHaveLength(1);
  });

  it('gives up nothing after being refused, as the tab may hold another lock', async () => {
    const w = await mountRepair();
    useScriptConfigStore().editStatus = { canRequestEdit: false, currentEditor: 'me' };

    await useScriptConfigStore().requestEditFailure({ reason: 'You are already editing' });
    await flushPromises();

    expect(w.find('[data-testid="repair-lock-status"]').text()).toContain(
      'You are already editing'
    );
    expect(save(w).exists()).toBe(false);
    w.unmount();
    wrapper = null;
    expect(sent('STOP_SCRIPT_EDIT')).toHaveLength(0);
  });

  it('asks for the lock again after reconnecting, keeping unsaved changes', async () => {
    const w = await mountLocked();
    await w.findAll('[data-testid="repair-move-up"]')[2].trigger('click');

    useWebSocketStore().authenticated = false;
    await flushPromises();
    expect(save(w).attributes('disabled')).toBeDefined();
    useWebSocketStore().authenticated = true;
    await flushPromises();
    await grantLock();

    expect(sent('REQUEST_SCRIPT_EDIT')).toHaveLength(2);
    expect(texts(w)).toEqual(['first', 'third', 'second']);
    expect(save(w).attributes('disabled')).toBeUndefined();
  });

  it('gives the lock back, offering to try again, if it cannot be checked', async () => {
    const w = await mountRepair();

    useScriptConfigStore().statusResult = { ok: false };
    await flushPromises();

    expect(sent('STOP_SCRIPT_EDIT')).toHaveLength(1);
    expect(w.find('[data-testid="repair-lock-status"]').text()).toContain('Try again');
  });

  it('cannot be edited while the page is being loaded again', async () => {
    const w = await mountLocked();
    useWebSocketStore().authenticated = false;
    await flushPromises();
    useWebSocketStore().authenticated = true;
    await flushPromises();
    let arrive: (response: Response) => void = () => {};
    vi.mocked(fetch).mockImplementation(
      () => new Promise<Response>((resolve) => (arrive = resolve))
    );

    await grantLock();

    expect(w.find('[data-testid="repair-line"] .line-edit-trigger').exists()).toBe(false);
    expect(save(w).attributes('disabled')).toBeDefined();
    arrive(json(summary));
  });

  it('remembers to release a lock left behind while offline', async () => {
    const w = await mountLocked();
    useWebSocketStore().authenticated = false;
    await flushPromises();

    w.unmount();
    wrapper = null;

    expect(useScriptConfigStore().editReleaseUnconfirmed).toBe(true);
    expect(sent('STOP_SCRIPT_EDIT')).toHaveLength(0);
  });

  it('does not ask for the lock while the tab is cutting', async () => {
    useScriptConfigStore().cutMode = true;
    const w = await mountRepair();

    expect(sent('REQUEST_SCRIPT_EDIT')).toHaveLength(0);
    expect(w.find('[data-testid="repair-lock-status"]').text()).toContain('Stop cutting');
  });

  it('does not ask for the lock if the problems cannot be fixed here', async () => {
    summary = { ...unready, problems: [{ ...problem, fixable: false }], fixable: false };
    const w = await mountRepair();

    expect(sent('REQUEST_SCRIPT_EDIT')).toHaveLength(0);
    expect(w.find('[data-testid="repair-unfixable"]').exists()).toBe(true);
  });
});
