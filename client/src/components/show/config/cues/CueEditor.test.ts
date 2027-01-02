/* eslint-disable vue/one-component-per-file -- small inline stubs */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { defineComponent, h } from 'vue';
import CueEditor from './CueEditor.vue';
import CueEmptyState from './CueEmptyState.vue';
import CueToolbar from './CueToolbar.vue';
import ScriptLineCueEditor from './ScriptLineCueEditor.vue';
import { passthrough, AlertStub } from '@/components/show/config/script/testStubs';
import { LINE_TYPES } from '@/constants/lineTypes';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useSystemStore } from '@/stores/system';
import { useUserStore } from '@/stores/user';
import type { FindMatch } from '@/js/cueFind';
import type { ScriptLine } from '@/types/api/script';

enableAutoUnmount(afterEach);

const confirmMock = vi.fn();
vi.mock('@/composables/useConfirm', () => ({ useConfirm: () => ({ confirm: confirmMock }) }));
const toastSuccess = vi.fn();
const toastError = vi.fn();
vi.mock('@/js/toast', () => ({
  toast: { success: (m: string) => toastSuccess(m), error: (m: string) => toastError(m) },
}));

/** Stands in for the page-number box and the Go to Page dialog. */
const PageInputStub = defineComponent({
  props: { modelValue: { type: [Number, String], default: '' } },
  emits: ['update:modelValue'],
  setup(props, { emit }) {
    return () =>
      h('input', {
        'data-test': 'page-input',
        value: props.modelValue,
        onInput: (e: Event) =>
          emit('update:modelValue', Number((e.target as HTMLInputElement).value)),
      });
  },
});
const modalHide = vi.fn();
const ModalStub = defineComponent({
  emits: ['ok'],
  setup(_, { expose, slots }) {
    expose({ show: vi.fn(), hide: modalHide });
    return () => h('div', { 'data-test': 'modal' }, slots.default?.());
  },
});

const LX = { id: 1, show_id: 1, prefix: 'LX', description: 'Lighting', colour: '#ffd23f' };
const SND = { id: 2, show_id: 1, prefix: 'SND', description: 'Sound', colour: '#2563c9' };

function line(id: number, page: number): ScriptLine {
  return {
    id,
    act_id: 1,
    scene_id: 1,
    page,
    line_type: LINE_TYPES.DIALOGUE,
    stage_direction_style_id: null,
    line_parts: [],
  } as unknown as ScriptLine;
}

function setup(options: { cueTypes?: unknown[]; admin?: boolean; live?: boolean } = {}) {
  const { cueTypes = [LX, SND], admin = true, live = false } = options;
  const showStore = useShowStore();
  const scriptStore = useScriptStore();
  const userStore = useUserStore();
  const systemStore = useSystemStore();

  // The page loads a lot on mount; none of that is under test here.
  const quiet = (store: object, names: string[]) =>
    names.forEach((n) =>
      vi.spyOn(store as Record<string, () => Promise<unknown>>, n).mockResolvedValue(undefined)
    );
  quiet(userStore, ['getCurrentUser', 'getStageDirectionStyleOverrides', 'getCueColourOverrides']);
  quiet(showStore, [
    'getActList',
    'getSceneList',
    'getCharacterList',
    'getCharacterGroupList',
    'getShowSessionData',
  ]);
  vi.spyOn(showStore, 'getCueTypes').mockResolvedValue(true);
  quiet(scriptStore, ['getCuts', 'getStageDirectionStyles']);
  vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(true);
  vi.spyOn(scriptStore, 'getMaxPage').mockImplementation(async () => {
    scriptStore.maxPage = 3;
    return true;
  });
  const loadPage = vi.spyOn(scriptStore, 'loadScriptPage').mockResolvedValue(true);

  showStore.cueTypes = cueTypes as never;
  showStore.currentSession = live ? ({ id: 1 } as never) : null;
  userStore.currentUser = { id: 1, is_admin: admin } as never;
  if (!admin) userStore.currentRbac = { cuetypes: [] } as never;
  systemStore.rbacRoles = [{ key: 'WRITE', value: 2 }];
  scriptStore.script = { '1': [line(1, 1), line(2, 1)], '2': [line(3, 2)] };
  scriptStore.cues = {};
  return { showStore, scriptStore, loadPage };
}

async function mountEditor() {
  const w = mount(CueEditor, {
    global: {
      stubs: {
        BContainer: passthrough('div'),
        BAlert: AlertStub,
        BButton: passthrough('button'),
        BRow: passthrough('div'),
        BCol: passthrough('div'),
        BSpinner: true,
        BModal: ModalStub,
        BForm: passthrough('div'),
        BFormGroup: passthrough('div'),
        BFormInput: PageInputStub,
        CueToolbar: true,
        ScriptLineCueEditor: true,
      },
    },
  });
  await flushPromises();
  return w;
}

const toolbar = (w: Awaited<ReturnType<typeof mountEditor>>) => w.findComponent(CueToolbar);
const firstLine = (w: Awaited<ReturnType<typeof mountEditor>>) =>
  w.findAllComponents(ScriptLineCueEditor)[0];

describe('CueEditor', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    confirmMock.mockReset();
    toastSuccess.mockReset();
    toastError.mockReset();
    modalHide.mockReset();
    localStorage.clear();
  });

  it('forgets recorded cue replacements when it opens, and when the revision changes', async () => {
    const { scriptStore, showStore } = setup();
    scriptStore.recordCueReplacements({ replaced_cues: { '5': 6 } });

    await mountEditor();
    expect(scriptStore.replacementCueId(5)).toBe(5);

    // The revision becoming known (or being reset and reloaded) is not a switch.
    scriptStore.recordCueReplacements({ replaced_cues: { '5': 6 } });
    showStore.currentRevision = 1;
    await flushPromises();
    showStore.currentRevision = null;
    await flushPromises();
    showStore.currentRevision = 1;
    await flushPromises();
    expect(scriptStore.replacementCueId(5)).toBe(6);

    // Moving to a different revision is.
    showStore.currentRevision = 2;
    await flushPromises();
    expect(scriptStore.replacementCueId(5)).toBe(5);
  });

  it('shows an empty state, not the script, when there are no cue types', async () => {
    setup({ cueTypes: [] });
    const w = await mountEditor();

    expect(w.findComponent(CueEmptyState).exists()).toBe(true);
    expect(toolbar(w).exists()).toBe(false);
  });

  it('passes the empty state’s choices on to the page', async () => {
    setup({ cueTypes: [] });
    const w = await mountEditor();
    const empty = w.findComponent(CueEmptyState);

    empty.vm.$emit('new-type', { prefix: 'LX', description: 'Lighting', colour: '#ffd23f' });
    empty.vm.$emit('import');

    expect(w.emitted('new-type')?.[0]).toEqual([
      { prefix: 'LX', description: 'Lighting', colour: '#ffd23f' },
    ]);
    expect(w.emitted('import')).toHaveLength(1);
  });

  it('offers editing the cue types to someone who can edit the show, and not to others', async () => {
    setup({ cueTypes: [] });
    const admin = await mountEditor();
    expect(admin.findComponent(CueEmptyState).props('canEditShow')).toBe(true);

    setActivePinia(createPinia());
    setup({ cueTypes: [], admin: false });
    const other = await mountEditor();
    expect(other.findComponent(CueEmptyState).props('canEditShow')).toBe(false);
  });

  it('shows the live-session banner, and the view-only banner when nothing can be written', async () => {
    setup({ live: true, admin: false });
    const w = await mountEditor();

    expect(w.text()).toContain('A show is running. You can add cues');
    expect(w.text()).toContain('View only. You can look at cues but you do not have permission');
  });

  it('shows neither banner for an admin with no live session', async () => {
    setup();
    const w = await mountEditor();

    expect(w.text()).not.toContain('A show is running');
    expect(w.text()).not.toContain('View only');
  });

  it('remembers the filter, and ignores a remembered type that no longer exists', async () => {
    localStorage.setItem('cueEditFilter', '2');
    setup();
    const w = await mountEditor();
    expect(toolbar(w).props('filterTypeId')).toBe(2);

    toolbar(w).vm.$emit('update:filterTypeId', 1);
    await flushPromises();
    expect(localStorage.getItem('cueEditFilter')).toBe('1');
    expect(firstLine(w).props('filterTypeId')).toBe(1);

    setActivePinia(createPinia());
    localStorage.setItem('cueEditFilter', '99');
    setup();
    const stale = await mountEditor();
    expect(toolbar(stale).props('filterTypeId')).toBeNull();
  });

  it('returns the filter to All when a cue of a hidden type is added', async () => {
    setup();
    localStorage.setItem('cueEditFilter', '1');
    const w = await mountEditor();
    expect(toolbar(w).props('filterTypeId')).toBe(1);

    firstLine(w).vm.$emit('added', 2, false);
    await flushPromises();

    expect(toolbar(w).props('filterTypeId')).toBeNull();
  });

  it('keeps the filter when the added cue is of the filtered type', async () => {
    setup();
    localStorage.setItem('cueEditFilter', '1');
    const w = await mountEditor();

    firstLine(w).vm.$emit('added', 1, true);
    await flushPromises();

    expect(toolbar(w).props('filterTypeId')).toBe(1);
  });

  it('opens one card at a time, and a card is only passed to its own line', async () => {
    setup();
    const w = await mountEditor();
    const lines = w.findAllComponents(ScriptLineCueEditor);

    lines[0].vm.$emit('open', { lineId: 1, kind: 'add' }, null);
    await flushPromises();
    expect(lines[0].props('activeCard')).toEqual({ lineId: 1, kind: 'add' });

    lines[1].vm.$emit('open', { lineId: 2, kind: 'add' }, null);
    await flushPromises();
    // The first card closed without asking, as nothing in it was a changed group.
    expect(confirmMock).not.toHaveBeenCalled();
    expect(lines[0].props('activeCard')).toEqual({ lineId: 2, kind: 'add' });
  });

  it('asks before leaving a changed group card for another page, and stays if declined', async () => {
    const { loadPage } = setup();
    const w = await mountEditor();
    firstLine(w).vm.$emit('open', { lineId: 1, kind: 'add' }, null);
    await flushPromises();
    firstLine(w).vm.$emit('dirty', true);
    await flushPromises();
    loadPage.mockClear();
    confirmMock.mockResolvedValue(false);

    toolbar(w).vm.$emit('next');
    await flushPromises();

    expect(confirmMock).toHaveBeenCalledWith(
      expect.stringContaining('Discard'),
      expect.objectContaining({ okTitle: 'Discard Changes' })
    );
    expect(toolbar(w).props('currentPage')).toBe(1);
    expect(firstLine(w).props('activeCard')).toEqual({ lineId: 1, kind: 'add' });
    expect(loadPage).not.toHaveBeenCalled();
  });

  it('changes page and closes the changed group card when the discard is confirmed', async () => {
    setup();
    const w = await mountEditor();
    firstLine(w).vm.$emit('open', { lineId: 1, kind: 'add' }, null);
    await flushPromises();
    firstLine(w).vm.$emit('dirty', true);
    await flushPromises();
    confirmMock.mockResolvedValue(true);

    toolbar(w).vm.$emit('next');
    await flushPromises();

    expect(confirmMock).toHaveBeenCalledTimes(1);
    expect(toolbar(w).props('currentPage')).toBe(2);
    expect(firstLine(w).props('activeCard')).toBeNull();
  });

  it('changes page without asking when nothing in the card would be lost', async () => {
    setup();
    const w = await mountEditor();
    firstLine(w).vm.$emit('open', { lineId: 1, kind: 'add' }, null);
    await flushPromises();

    toolbar(w).vm.$emit('next');
    await flushPromises();

    expect(confirmMock).not.toHaveBeenCalled();
    expect(toolbar(w).props('currentPage')).toBe(2);
    expect(firstLine(w).props('activeCard')).toBeNull();
  });

  it('asks before opening another card over a changed group card, and keeps it if declined', async () => {
    setup();
    const w = await mountEditor();
    const lines = w.findAllComponents(ScriptLineCueEditor);
    lines[0].vm.$emit('open', { lineId: 1, kind: 'add' }, null);
    await flushPromises();
    lines[0].vm.$emit('dirty', true);
    await flushPromises();
    confirmMock.mockResolvedValue(false);

    lines[1].vm.$emit('open', { lineId: 2, kind: 'add' }, null);
    await flushPromises();

    expect(confirmMock).toHaveBeenCalledTimes(1);
    expect(lines[0].props('activeCard')).toEqual({ lineId: 1, kind: 'add' });
  });

  it('clicking the cue the card moved to closes the card, without asking or reopening it', async () => {
    setup();
    const w = await mountEditor();
    const line = w.findAllComponents(ScriptLineCueEditor)[0];
    line.vm.$emit('open', { lineId: 1, kind: 'edit-group', groupId: 9, cueId: 7 }, null);
    await flushPromises();
    line.vm.$emit('dirty', true);
    // Someone else's edit gave the group a new id, and the card followed it.
    line.vm.$emit('follow', { groupId: 12 });
    await flushPromises();

    // The re-click carries a different sample cue, as a forked group's cues are all new.
    line.vm.$emit('open', { lineId: 1, kind: 'edit-group', groupId: 12, cueId: 20 }, null);
    await flushPromises();

    expect(confirmMock).not.toHaveBeenCalled();
    expect(line.props('activeCard')).toBeNull();
  });

  it('forgets the ids a card followed once another card is opened', async () => {
    setup();
    const w = await mountEditor();
    const lines = w.findAllComponents(ScriptLineCueEditor);
    lines[0].vm.$emit('open', { lineId: 1, kind: 'edit-group', groupId: 9, cueId: 7 }, null);
    await flushPromises();
    lines[0].vm.$emit('follow', { groupId: 12 });
    await flushPromises();
    const other = { lineId: 2, kind: 'edit-group', groupId: 5, cueId: 1 };
    lines[1].vm.$emit('open', other, null);
    await flushPromises();
    expect(lines[1].props('activeCard')).toEqual(other);

    // Clicking that second card again closes it, as the first card's followed id is gone.
    lines[1].vm.$emit('open', other, null);
    await flushPromises();

    expect(lines[1].props('activeCard')).toBeNull();
  });

  it('names a followed cue as it is now if it later goes away', async () => {
    const { scriptStore } = setup();
    const cueOn = (id: number, ident: string) => ({
      id,
      cue_type_id: 1,
      ident,
      group_id: null,
      sort_order: null,
      line_position: 1,
    });
    scriptStore.cues = { '1': [cueOn(5, '14')] };
    const w = await mountEditor();
    firstLine(w).vm.$emit('open', { lineId: 1, kind: 'edit-cue', cueId: 5 }, null);
    await flushPromises();
    // Someone else renumbers it, which gives it a new id, and the card follows.
    scriptStore.cues = { '1': [cueOn(6, '15')] };
    firstLine(w).vm.$emit('follow', { cueId: 6 });
    await flushPromises();

    firstLine(w).vm.$emit('target-gone');
    await flushPromises();

    expect(w.text()).toContain('LX 15 was changed or removed by someone else');
  });

  it('asks before cancelling a changed group card, but not an unchanged one', async () => {
    setup();
    const w = await mountEditor();
    firstLine(w).vm.$emit('open', { lineId: 1, kind: 'add' }, null);
    await flushPromises();

    firstLine(w).vm.$emit('cancel-card');
    await flushPromises();
    expect(confirmMock).not.toHaveBeenCalled();
    expect(firstLine(w).props('activeCard')).toBeNull();

    firstLine(w).vm.$emit('open', { lineId: 1, kind: 'add' }, null);
    await flushPromises();
    firstLine(w).vm.$emit('dirty', true);
    await flushPromises();
    confirmMock.mockResolvedValue(true);
    firstLine(w).vm.$emit('cancel-card');
    await flushPromises();
    expect(confirmMock).toHaveBeenCalledTimes(1);
    expect(firstLine(w).props('activeCard')).toBeNull();
  });

  it('closes the card and says so when the cue being edited was removed elsewhere', async () => {
    const { scriptStore } = setup();
    scriptStore.cues = {
      '1': [
        { id: 5, cue_type_id: 1, ident: '14', group_id: null, sort_order: null, line_position: 1 },
      ],
    };
    const w = await mountEditor();
    firstLine(w).vm.$emit('open', { lineId: 1, kind: 'edit-cue', cueId: 5 }, null);
    await flushPromises();

    firstLine(w).vm.$emit('target-gone');
    await flushPromises();

    expect(firstLine(w).props('activeCard')).toBeNull();
    expect(w.text()).toContain(
      'LX 14 was changed or removed by someone else, so the card was closed.'
    );
  });

  it('opens a found cue’s page, marks its line and says where it went', async () => {
    const { loadPage } = setup();
    localStorage.setItem('cueEditFilter', '2');
    const w = await mountEditor();
    loadPage.mockClear();
    const match: FindMatch = {
      cue: { id: 5, ident: '14', cue_type_id: 1 },
      cue_type: LX,
      location: { page: 2, line_id: 3, act_id: 1, scene_id: 1 },
    };

    toolbar(w).vm.$emit('jump', match);
    await flushPromises();

    expect(toolbar(w).props('currentPage')).toBe(2);
    expect(loadPage).toHaveBeenCalledWith(2);
    // The filter would have hidden the cue we jumped to.
    expect(toolbar(w).props('filterTypeId')).toBeNull();
    expect(firstLine(w).props('highlightLineId')).toBe(3);
    expect(toastSuccess).toHaveBeenCalledWith('Jumped to LX 14 on page 2');
  });

  describe('showCue, for the Cue Counts tab', () => {
    const match: FindMatch = {
      cue: { id: 5, ident: '14', cue_type_id: 1 },
      cue_type: LX,
      location: { page: 2, line_id: 3, act_id: 1, scene_id: 1 },
    };
    const showCue = (
      w: Awaited<ReturnType<typeof mountEditor>>,
      options?: { setFilter?: boolean }
    ) =>
      (
        w.vm as unknown as {
          showCue: (m: FindMatch, o?: { setFilter?: boolean }) => Promise<void>;
        }
      ).showCue(match, options);

    it('opens the cue’s page and marks its line, like Find', async () => {
      const { loadPage } = setup();
      const w = await mountEditor();
      loadPage.mockClear();

      await showCue(w);
      await flushPromises();

      expect(toolbar(w).props('currentPage')).toBe(2);
      expect(firstLine(w).props('highlightLineId')).toBe(3);
      expect(toastSuccess).toHaveBeenCalledWith('Jumped to LX 14 on page 2');
    });

    it('filters the script to the cue’s type when asked, whatever the filter was', async () => {
      setup();
      localStorage.setItem('cueEditFilter', '2');
      const w = await mountEditor();
      expect(toolbar(w).props('filterTypeId')).toBe(2);

      await showCue(w, { setFilter: true });
      await flushPromises();

      expect(toolbar(w).props('filterTypeId')).toBe(1);
      expect(localStorage.getItem('cueEditFilter')).toBe('1');
    });

    it('filters to the type when there was no filter', async () => {
      setup();
      const w = await mountEditor();
      expect(toolbar(w).props('filterTypeId')).toBeNull();

      await showCue(w, { setFilter: true });
      await flushPromises();

      expect(toolbar(w).props('filterTypeId')).toBe(1);
    });

    it('leaves the filter alone when it is for the same type, and not asked to change it', async () => {
      setup();
      localStorage.setItem('cueEditFilter', '1');
      const w = await mountEditor();

      await showCue(w);
      await flushPromises();

      expect(toolbar(w).props('filterTypeId')).toBe(1);
    });

    it('still clears a filter for another type when not asked to set one, as the cue would be hidden', async () => {
      setup();
      localStorage.setItem('cueEditFilter', '2');
      const w = await mountEditor();

      await showCue(w);
      await flushPromises();

      expect(toolbar(w).props('filterTypeId')).toBeNull();
    });

    it('asks before leaving a changed group card, and changes nothing if declined', async () => {
      const { loadPage } = setup();
      localStorage.setItem('cueEditFilter', '2');
      const w = await mountEditor();
      firstLine(w).vm.$emit('open', { lineId: 1, kind: 'add' }, null);
      await flushPromises();
      firstLine(w).vm.$emit('dirty', true);
      await flushPromises();
      loadPage.mockClear();
      confirmMock.mockResolvedValue(false);

      await showCue(w, { setFilter: true });
      await flushPromises();

      expect(confirmMock).toHaveBeenCalledTimes(1);
      expect(loadPage).not.toHaveBeenCalled();
      expect(toolbar(w).props('currentPage')).toBe(1);
      expect(toolbar(w).props('filterTypeId')).toBe(2);
      expect(firstLine(w).props('activeCard')).not.toBeNull();
    });

    it('closes a changed group card and carries on when that is confirmed', async () => {
      setup();
      const w = await mountEditor();
      firstLine(w).vm.$emit('open', { lineId: 1, kind: 'add' }, null);
      await flushPromises();
      firstLine(w).vm.$emit('dirty', true);
      await flushPromises();
      confirmMock.mockResolvedValue(true);

      await showCue(w, { setFilter: true });
      await flushPromises();

      expect(toolbar(w).props('currentPage')).toBe(2);
      expect(toolbar(w).props('filterTypeId')).toBe(1);
      expect(firstLine(w).props('activeCard')).toBeNull();
    });

    it('leaves the filter and the page alone, and says so, when the page will not load', async () => {
      const { loadPage } = setup();
      localStorage.setItem('cueEditFilter', '2');
      const w = await mountEditor();
      loadPage.mockResolvedValue(false);

      await showCue(w, { setFilter: true });
      await flushPromises();

      expect(toastError).toHaveBeenCalledWith('Could not load page 2.');
      expect(toolbar(w).props('filterTypeId')).toBe(2);
      expect(toolbar(w).props('currentPage')).toBe(1);
    });

    it('also leaves a filter for another type alone when the page will not load and none was asked for', async () => {
      const { loadPage } = setup();
      localStorage.setItem('cueEditFilter', '2');
      const w = await mountEditor();
      loadPage.mockResolvedValue(false);
      toastSuccess.mockClear();

      await showCue(w);
      await flushPromises();

      expect(toolbar(w).props('filterTypeId')).toBe(2);
      expect(toastSuccess).not.toHaveBeenCalled();
    });

    it('says so, rather than jumping, while the script is still loading', async () => {
      const { scriptStore } = setup();
      vi.spyOn(scriptStore, 'getMaxPage').mockReturnValue(new Promise(() => {}));
      const w = await mountEditor();

      await showCue(w, { setFilter: true });
      await flushPromises();

      expect(toastError).toHaveBeenCalledWith(
        'The script is not ready yet. Try again in a moment.'
      );
      expect(toastSuccess).not.toHaveBeenCalled();
    });

    it('says so, rather than jumping, when the script could not be loaded', async () => {
      const { scriptStore } = setup();
      vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(false);
      const w = await mountEditor();
      expect(w.find('[role="alert"]').exists()).toBe(true);

      await showCue(w, { setFilter: true });
      await flushPromises();

      expect(toastError).toHaveBeenCalledWith(
        'The script is not ready yet. Try again in a moment.'
      );
      expect(toastSuccess).not.toHaveBeenCalled();
    });

    it('says so, and stays where it was, for a cue on no page', async () => {
      setup();
      const w = await mountEditor();
      const noPage: FindMatch = { ...match, location: { ...match.location, page: null } };

      await (w.vm as unknown as { showCue: (m: FindMatch) => Promise<void> }).showCue(noPage);
      await flushPromises();

      expect(toastError).toHaveBeenCalledWith('That cue is not on a page that can be shown.');
      expect(toolbar(w).props('currentPage')).toBe(1);
    });
  });

  it('remembers the page', async () => {
    setup();
    const w = await mountEditor();

    toolbar(w).vm.$emit('next');
    await flushPromises();

    expect(localStorage.getItem('cueEditPage')).toBe('2');
  });

  it('does not go past the last page or before the first', async () => {
    setup();
    const w = await mountEditor();

    toolbar(w).vm.$emit('prev');
    await flushPromises();
    expect(toolbar(w).props('currentPage')).toBe(1);

    toolbar(w).vm.$emit('next');
    toolbar(w).vm.$emit('next');
    await flushPromises();
    toolbar(w).vm.$emit('next');
    await flushPromises();
    expect(toolbar(w).props('currentPage')).toBe(3);
  });
});

type Editor = Awaited<ReturnType<typeof mountEditor>>;
const lineProps = (w: Editor) =>
  w.findAllComponents(ScriptLineCueEditor).map((c) => ({
    id: (c.props('line') as ScriptLine).id,
    uid: c.vm.$.uid,
  }));

describe('CueEditor paging, loading and vanished lines', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    confirmMock.mockReset();
    toastSuccess.mockReset();
    toastError.mockReset();
    modalHide.mockReset();
    localStorage.clear();
  });

  it('restores the remembered page', async () => {
    localStorage.setItem('cueEditPage', '2');
    setup();
    const w = await mountEditor();

    expect(toolbar(w).props('currentPage')).toBe(2);
  });

  it('clamps a remembered page that is past the end of the script', async () => {
    localStorage.setItem('cueEditPage', '99');
    const { loadPage } = setup();
    const w = await mountEditor();

    expect(toolbar(w).props('currentPage')).toBe(3);
    expect(loadPage).toHaveBeenCalledWith(3);
    expect(loadPage).not.toHaveBeenCalledWith(99);
  });

  it.each(['0', '-4', 'abc', ''])('treats a remembered page of %j as page 1', async (stored) => {
    localStorage.setItem('cueEditPage', stored);
    setup();
    const w = await mountEditor();

    expect(toolbar(w).props('currentPage')).toBe(1);
  });

  it('Go to Page clamps a number past the end, and closes the dialog once it has loaded', async () => {
    const { loadPage } = setup();
    const w = await mountEditor();
    await w.find('[data-test="page-input"]').setValue('99');
    loadPage.mockClear();

    w.findComponent(ModalStub).vm.$emit('ok', { preventDefault: vi.fn() });
    await flushPromises();

    expect(toolbar(w).props('currentPage')).toBe(3);
    expect(loadPage).toHaveBeenCalledWith(3);
    expect(loadPage).not.toHaveBeenCalledWith(99);
    expect(modalHide).toHaveBeenCalledTimes(1);
  });

  it('Go to Page keeps the dialog open and says so when the page cannot be loaded', async () => {
    const { loadPage } = setup();
    const w = await mountEditor();
    await w.find('[data-test="page-input"]').setValue('2');
    loadPage.mockImplementation(async (page) => page !== 2);

    w.findComponent(ModalStub).vm.$emit('ok', { preventDefault: vi.fn() });
    await flushPromises();

    expect(toolbar(w).props('currentPage')).toBe(1);
    expect(toolbar(w).props('busy')).toBe(false);
    expect(modalHide).not.toHaveBeenCalled();
    expect(toastError).toHaveBeenCalledWith('Could not load page 2.');
  });

  it('Next stays on the page, says so, and is not left busy when the next page cannot be loaded', async () => {
    const { scriptStore, loadPage } = setup();
    const w = await mountEditor();
    scriptStore.script = { '1': [line(1, 1), line(2, 1)] };
    loadPage.mockResolvedValue(false);

    toolbar(w).vm.$emit('next');
    await flushPromises();

    expect(toolbar(w).props('currentPage')).toBe(1);
    expect(toolbar(w).props('busy')).toBe(false);
    expect(toastError).toHaveBeenCalledWith('Could not load page 2.');
  });

  it('a jump to a page that will not load says so instead of claiming success', async () => {
    const { loadPage } = setup();
    const w = await mountEditor();
    loadPage.mockImplementation(async (page) => page !== 2);

    toolbar(w).vm.$emit('jump', {
      cue: { id: 5, ident: '14', cue_type_id: 1 },
      cue_type: LX,
      location: { page: 2, line_id: 3, act_id: 1, scene_id: 1 },
    } as FindMatch);
    await flushPromises();

    expect(toastError).toHaveBeenCalledWith('Could not load page 2.');
    expect(toastSuccess).not.toHaveBeenCalled();
    expect(toolbar(w).props('busy')).toBe(false);
    expect(toolbar(w).props('currentPage')).toBe(1);
  });

  it('a jump to a cue that has no page says so', async () => {
    setup();
    const w = await mountEditor();

    toolbar(w).vm.$emit('jump', {
      cue: { id: 5, ident: '14', cue_type_id: 1 },
      cue_type: LX,
      location: { page: null, line_id: 3, act_id: 1, scene_id: 1 },
    } as FindMatch);
    await flushPromises();

    expect(toastError).toHaveBeenCalledWith('That cue is not on a page that can be shown.');
    expect(toastSuccess).not.toHaveBeenCalled();
  });

  it('stops marking the jumped-to line after two seconds', async () => {
    setup();
    const w = await mountEditor();
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      toolbar(w).vm.$emit('jump', {
        cue: { id: 5, ident: '14', cue_type_id: 1 },
        cue_type: LX,
        location: { page: 2, line_id: 3, act_id: 1, scene_id: 1 },
      } as FindMatch);
      await flushPromises();
      expect(firstLine(w).props('highlightLineId')).toBe(3);

      vi.advanceTimersByTime(1900);
      await flushPromises();
      expect(firstLine(w).props('highlightLineId')).toBe(3);

      vi.advanceTimersByTime(200);
      await flushPromises();
      expect(firstLine(w).props('highlightLineId')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('says the cues could not be loaded, with Try Again, instead of showing an empty script', async () => {
    const { scriptStore } = setup();
    const loadCues = vi.spyOn(scriptStore, 'loadCues').mockResolvedValue(false);
    const w = await mountEditor();

    expect(w.find('[role="alert"]').text()).toContain('could not be loaded');
    expect(toolbar(w).exists()).toBe(false);
    expect(w.findComponent(CueEmptyState).exists()).toBe(false);

    loadCues.mockResolvedValue(true);
    await w.find('[role="alert"] button').trigger('click');
    await flushPromises();

    expect(w.find('[role="alert"]').exists()).toBe(false);
    expect(toolbar(w).exists()).toBe(true);
  });

  it('keeps the editor usable when the page it starts on cannot be loaded', async () => {
    const { loadPage, scriptStore } = setup();
    loadPage.mockImplementation(async (page) => {
      scriptStore.failedPages = page === 1 ? [1] : [];
      return page !== 1;
    });
    const w = await mountEditor();

    expect(toolbar(w).exists()).toBe(true);
    expect(w.find('[role="alert"]').text()).toContain('Unable to load page 1');

    loadPage.mockImplementation(async () => {
      scriptStore.failedPages = [];
      return true;
    });
    await w.find('[role="alert"] button').trigger('click');
    await flushPromises();

    expect(w.find('[role="alert"]').exists()).toBe(false);
  });

  it('blocks other navigation while Retry is loading the page', async () => {
    const { loadPage, scriptStore } = setup();
    scriptStore.failedPages = [1];
    loadPage.mockResolvedValue(false);
    const w = await mountEditor();
    let finish: (loaded: boolean) => void = () => {};
    loadPage.mockImplementation(() => new Promise((resolve) => (finish = resolve)));

    await w.find('[role="alert"] button').trigger('click');

    expect(toolbar(w).props('busy')).toBe(true);
    expect(w.find('[role="alert"] button').attributes('disabled')).toBeDefined();
    finish(false);
    await flushPromises();
    expect(toolbar(w).props('busy')).toBe(false);
  });

  it('says so when a page it is showing fails to reload', async () => {
    const { scriptStore } = setup();
    const w = await mountEditor();

    scriptStore.failedPages = [1];
    await flushPromises();

    expect(w.find('[role="alert"]').text()).toContain('Unable to load page 1');
  });

  it('moves back to the last page when the script gets shorter', async () => {
    const { loadPage, scriptStore } = setup();
    const w = await mountEditor();
    toolbar(w).vm.$emit('next');
    await flushPromises();
    loadPage.mockClear();

    scriptStore.maxPage = 1;
    await flushPromises();

    expect(toolbar(w).props('maxPage')).toBe(1);
    expect(toolbar(w).props('currentPage')).toBe(1);
  });

  it('moves to the new last page even if it cannot be loaded', async () => {
    const { loadPage, scriptStore } = setup();
    const w = await mountEditor();
    toolbar(w).vm.$emit('next');
    await flushPromises();
    loadPage.mockImplementation(async () => {
      scriptStore.failedPages = [1];
      return false;
    });

    scriptStore.maxPage = 1;
    await flushPromises();

    expect(toolbar(w).props('currentPage')).toBe(1);
    expect(toolbar(w).props('busy')).toBe(false);
    expect(w.find('[role="alert"]').text()).toContain('Unable to load page 1');
  });

  it('steps onto a damaged page, so that the pages beyond it can be reached', async () => {
    const { loadPage, scriptStore } = setup();
    scriptStore.script = { '1': [line(1, 1)] };
    loadPage.mockImplementation(async (page) => {
      if (page !== 2) return true;
      scriptStore.damagedPages = [2];
      scriptStore.failedPages = [2];
      return false;
    });
    const w = await mountEditor();

    toolbar(w).vm.$emit('next');
    await flushPromises();
    expect(w.find('[role="alert"]').text()).toContain("Page 2 can't be loaded");

    toolbar(w).vm.$emit('next');
    await flushPromises();
    expect(w.find('[role="alert"]').exists()).toBe(false);
  });

  it('says the cue types could not be loaded, rather than telling someone to add some', async () => {
    const { showStore } = setup({ cueTypes: [] });
    const getCueTypes = vi.spyOn(showStore, 'getCueTypes').mockResolvedValue(false);
    const w = await mountEditor();

    expect(w.find('[role="alert"]').text()).toContain('could not be loaded');
    expect(w.findComponent(CueEmptyState).exists()).toBe(false);

    getCueTypes.mockResolvedValue(true);
    await w.find('[role="alert"] button').trigger('click');
    await flushPromises();

    expect(w.find('[role="alert"]').exists()).toBe(false);
    expect(w.findComponent(CueEmptyState).exists()).toBe(true);
  });

  it('closes the card and says so when someone else’s edit replaces its line', async () => {
    const { scriptStore } = setup();
    const w = await mountEditor();
    firstLine(w).vm.$emit('open', { lineId: 2, kind: 'add' }, null);
    await flushPromises();
    firstLine(w).vm.$emit('dirty', true);
    await flushPromises();

    // The line was edited elsewhere, so it now has a new id.
    scriptStore.script = { ...scriptStore.script, '1': [line(1, 1), line(7, 1)] };
    await flushPromises();

    expect(firstLine(w).props('activeCard')).toBeNull();
    expect(w.text()).toContain(
      'The line you were working on was changed or removed by someone else, so the card was closed.'
    );
    // The unsaved-group flag went with it: leaving the page does not ask.
    toolbar(w).vm.$emit('next');
    await flushPromises();
    expect(confirmMock).not.toHaveBeenCalled();
    expect(toolbar(w).props('currentPage')).toBe(2);
  });

  it('leaves the card alone while its line is still on the page, and while the page is reloading', async () => {
    const { scriptStore } = setup();
    const w = await mountEditor();
    firstLine(w).vm.$emit('open', { lineId: 2, kind: 'add' }, null);
    await flushPromises();

    scriptStore.script = { ...scriptStore.script, '1': [line(1, 1), line(2, 1), line(8, 1)] };
    await flushPromises();
    expect(firstLine(w).props('activeCard')).toEqual({ lineId: 2, kind: 'add' });

    // A page that is momentarily empty (mid-reload) must not be read as "the line is gone":
    // once the lines are back, the card is still open on its line.
    scriptStore.script = { ...scriptStore.script, '1': [] };
    await flushPromises();
    scriptStore.script = { ...scriptStore.script, '1': [line(1, 1), line(2, 1)] };
    await flushPromises();
    expect(firstLine(w).props('activeCard')).toEqual({ lineId: 2, kind: 'add' });
  });

  it('tells each line the one before it, and the first line of a page none, so the act and scene row shows at the top of every page', async () => {
    const { scriptStore, loadPage } = setup();
    const w = await mountEditor();
    const lines = scriptStore.getScriptPage(1);
    expect(lines.length).toBeGreaterThan(1);

    const rendered = w.findAllComponents(ScriptLineCueEditor);
    expect(rendered[0].props('previousLine')).toBeNull();
    expect(rendered[1].props('previousLine')).toEqual(lines[0]);

    // On the next page the first line again has none, whatever ended the page before.
    loadPage.mockClear();
    toolbar(w).vm.$emit('next');
    await flushPromises();
    expect(w.findAllComponents(ScriptLineCueEditor)[0].props('previousLine')).toBeNull();
  });

  it('keys lines by id, so a line inserted above keeps the other lines’ state', async () => {
    const { scriptStore } = setup();
    const w = await mountEditor();
    const before = lineProps(w);

    scriptStore.script = { ...scriptStore.script, '1': [line(9, 1), line(1, 1), line(2, 1)] };
    await flushPromises();
    const after = lineProps(w);

    for (const kept of [1, 2]) {
      expect(after.find((l) => l.id === kept)!.uid).toBe(before.find((l) => l.id === kept)!.uid);
    }
    expect(after.map((l) => l.id)).toEqual([9, 1, 2]);
  });
});
