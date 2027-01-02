import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import CueTypesTab from './CueTypesTab.vue';
import {
  buttonByText,
  cueTypeStubs,
  LX,
  setCueTypes,
  setLive,
  signIn,
  SND,
} from './cueTypeTestUtils';
import { useScriptStore } from '@/stores/script';
import { useShowStore } from '@/stores/show';
import { useUserStore } from '@/stores/user';
import type { Cue } from '@/types/api/cues';

enableAutoUnmount(afterEach);

vi.mock('@/js/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function cue(id: number, typeId: number | null, groupId: number | null = null): Cue {
  return {
    id,
    cue_type_id: typeId,
    ident: String(id),
    group_id: groupId,
    sort_order: groupId ? id : null,
    line_position: 1,
  };
}

function mountTab() {
  return mount(CueTypesTab, {
    attachTo: document.body,
    global: { stubs: cueTypeStubs },
  });
}

type Wrapper = ReturnType<typeof mountTab>;

const rows = (w: Wrapper) => w.findAll('tbody tr');
const cells = (w: Wrapper, row: number) => rows(w)[row].findAll('td');
const rowButton = (w: Wrapper, label: string) =>
  w.find<HTMLButtonElement>(`button[aria-label="${label}"]`);
const panel = (w: Wrapper) => w.find('aside');
const dialog = (w: Wrapper, title: string) => w.find(`[aria-label="${title}"]`);

function setCues(cues: Record<string, Cue[]>, loaded = true) {
  const scriptStore = useScriptStore();
  scriptStore.cues = cues;
  scriptStore.cuesLoaded = loaded;
}

describe('CueTypesTab', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    signIn();
    setCueTypes([LX, SND]);
    setLive(false);
    setCues({ '1': [cue(1, 1), cue(2, 1), cue(3, 2)], '2': [cue(4, 1, 7), cue(5, 1, 7)] });
    vi.spyOn(useScriptStore(), 'loadCues').mockResolvedValue(true);
    vi.spyOn(useShowStore(), 'getImportableCueTypes').mockResolvedValue({ cue_type_groups: [] });
  });

  describe('the list', () => {
    it('shows each type with a sample chip, prefix, description and its cues in this revision', () => {
      const w = mountTab();

      expect(rows(w)).toHaveLength(2);
      expect(cells(w, 0)[0].find('.chip').text()).toBe('LX 1');
      expect(cells(w, 0)[1].text()).toBe('LX');
      expect(cells(w, 0)[2].text()).toBe('Lighting');
      expect(cells(w, 0)[3].text()).toBe('4');
      expect(cells(w, 1)[3].text()).toBe('1');
      expect(w.text()).toContain('Cue totals are for the current script revision.');
    });

    it('counts a cue in a group like any other cue', () => {
      setCues({ '1': [cue(1, 1, 7), cue(2, 1, 7), cue(3, 1, 7)] });

      expect(cells(mountTab(), 0)[3].text()).toBe('3');
    });

    it('shows a type with no cues as 0, and none yet as a dash while cues are loading', () => {
      setCues({ '1': [cue(1, 1)] });
      expect(cells(mountTab(), 1)[3].text()).toBe('0');

      setCues({}, false);
      expect(cells(mountTab(), 0)[3].text()).toBe('–');
    });

    it('draws the sample chip in the colour this person sees, honouring their own override', () => {
      useUserStore().cueColourOverrides = [{ id: 7, settings: { id: 1, colour: '#123456' } }];

      expect(cells(mountTab(), 0)[0].find('.chip').attributes('style')).toContain(
        'background: rgb(18, 52, 86)'
      );
    });

    it('loads the cues when they have not been loaded, and not when they have', async () => {
      const load = vi.spyOn(useScriptStore(), 'loadCues').mockResolvedValue(true);
      setCues({}, false);
      mountTab();
      await flushPromises();
      expect(load).toHaveBeenCalledTimes(1);

      setCues({}, true);
      mountTab();
      await flushPromises();
      expect(load).toHaveBeenCalledTimes(1);
    });

    it('says the counts could not be loaded, and Try Again loads them', async () => {
      setCues({}, false);
      const load = vi.spyOn(useScriptStore(), 'loadCues').mockResolvedValue(false);
      const w = mountTab();
      await flushPromises();

      expect(w.find('output').text()).toContain('could not be loaded');
      expect(cells(w, 0)[3].text()).toBe('–');

      load.mockImplementation(async () => {
        setCues({ '1': [cue(1, 1)] });
        return true;
      });
      await buttonByText(w, 'Try Again')!.trigger('click');
      await flushPromises();

      expect(load).toHaveBeenCalledTimes(2);
      expect(w.text()).not.toContain('could not be loaded');
      expect(cells(w, 0)[3].text()).toBe('1');
    });

    it('does not say the counts failed to load while they are loading', async () => {
      setCues({}, false);
      vi.spyOn(useScriptStore(), 'loadCues').mockReturnValue(new Promise(() => {}));
      const w = mountTab();
      await flushPromises();

      expect(w.text()).not.toContain('could not be loaded');
    });

    it('does not flash the failure banner on the very first render', () => {
      setCues({}, false);
      vi.spyOn(useScriptStore(), 'loadCues').mockReturnValue(new Promise(() => {}));

      // No waiting: this is what is on screen before the load has started.
      expect(mountTab().text()).not.toContain('could not be loaded');
    });

    it('says so when the cues stop being loaded after the tab was open', async () => {
      const w = mountTab();
      expect(w.text()).not.toContain('could not be loaded');

      setCues({}, false);
      await flushPromises();

      expect(w.text()).toContain('could not be loaded');
    });

    it('updates the counts when cues change', async () => {
      const w = mountTab();
      expect(cells(w, 0)[3].text()).toBe('4');

      setCues({ '1': [cue(1, 1)] });
      await flushPromises();

      expect(cells(w, 0)[3].text()).toBe('1');
    });
  });

  describe('who can change what', () => {
    it('offers New, Import, Edit and Delete to someone who can edit the show', () => {
      const w = mountTab();

      expect(buttonByText(w, 'New Cue Type')).toBeDefined();
      expect(buttonByText(w, 'Import from Another Show')).toBeDefined();
      expect(rowButton(w, 'Edit LX').exists()).toBe(true);
      expect(rowButton(w, 'Delete SND').exists()).toBe(true);
    });

    it('offers no actions, and says why, to someone who cannot edit the show', () => {
      signIn({ admin: false, showMask: 1 });
      const w = mountTab();

      expect(buttonByText(w, 'New Cue Type')).toBeUndefined();
      expect(buttonByText(w, 'Import from Another Show')).toBeUndefined();
      expect(w.findAll('button')).toHaveLength(0);
      expect(w.text()).toContain('Only people who can edit the show can change them.');
      expect(rows(w)).toHaveLength(2);
      expect(w.text()).not.toContain('Actions');
    });
  });

  describe('during a live show', () => {
    it('explains, and disables every action', () => {
      setLive(true);
      const w = mountTab();

      expect(w.find('output').text()).toContain(
        'A show is running. Cue types cannot be changed until the session ends.'
      );
      for (const button of w.findAll('button')) {
        expect(button.attributes('disabled')).toBeDefined();
      }
      expect(w.findAll('button').length).toBeGreaterThanOrEqual(6);
    });

    it('turns the actions off and on as the session starts and ends', async () => {
      const w = mountTab();
      expect(buttonByText(w, 'New Cue Type')!.attributes('disabled')).toBeUndefined();

      setLive(true);
      await flushPromises();
      expect(buttonByText(w, 'New Cue Type')!.attributes('disabled')).toBeDefined();
      expect(rowButton(w, 'Edit LX').attributes('disabled')).toBeDefined();
      expect(w.find('output').exists()).toBe(true);

      setLive(false);
      await flushPromises();
      expect(buttonByText(w, 'New Cue Type')!.attributes('disabled')).toBeUndefined();
      expect(w.find('output').exists()).toBe(false);
    });

    it('keeps an open panel, and what was typed, but stops it saving when a show starts', async () => {
      const w = mountTab();
      await buttonByText(w, 'New Cue Type')!.trigger('click');
      await panel(w).find('input.prefix-input').setValue('FX');

      setLive(true);
      await flushPromises();

      expect(panel(w).exists()).toBe(true);
      expect(panel(w).find<HTMLInputElement>('input.prefix-input').element.value).toBe('FX');
      expect(
        buttonByText(panel(w) as never, 'Save Cue Type')!.attributes('disabled')
      ).toBeDefined();
    });

    it('will not open the panel from a stale click while a show is running', async () => {
      setLive(true);
      const w = mountTab();

      (w.vm as unknown as { startNew: (p: null) => void }).startNew(null);
      await flushPromises();

      expect(panel(w).exists()).toBe(false);
    });
  });

  describe('the panel', () => {
    it('opens empty beside the list for a new type, and closes on Cancel', async () => {
      const w = mountTab();

      await buttonByText(w, 'New Cue Type')!.trigger('click');
      expect(panel(w).find('h5').text()).toBe('New Cue Type');
      expect(panel(w).find<HTMLInputElement>('input.prefix-input').element.value).toBe('');

      await buttonByText(panel(w) as never, 'Cancel')!.trigger('click');
      expect(panel(w).exists()).toBe(false);
    });

    it('opens for the type whose Edit was pressed, and marks its row', async () => {
      const w = mountTab();

      await rowButton(w, 'Edit SND').trigger('click');

      expect(panel(w).find('h5').text()).toBe('Edit SND');
      expect(panel(w).find<HTMLInputElement>('input.prefix-input').element.value).toBe('SND');
      expect(rows(w)[1].classes()).toContain('editing-row');
      expect(rows(w)[0].classes()).not.toContain('editing-row');
    });

    it('switches to another type, with that type’s values, when its Edit is pressed', async () => {
      const w = mountTab();
      await rowButton(w, 'Edit LX').trigger('click');
      await panel(w).find('input.prefix-input').setValue('LX9');

      await rowButton(w, 'Edit SND').trigger('click');

      expect(panel(w).find<HTMLInputElement>('input.prefix-input').element.value).toBe('SND');
    });

    it('starts afresh, not from what was typed, when New is pressed again', async () => {
      const w = mountTab();
      await buttonByText(w, 'New Cue Type')!.trigger('click');
      await panel(w).find('input.prefix-input').setValue('FX');

      await buttonByText(w, 'New Cue Type')!.trigger('click');

      expect(panel(w).find<HTMLInputElement>('input.prefix-input').element.value).toBe('');
    });

    it('closes once saved, and gives the focus back to the button that opened it', async () => {
      vi.spyOn(useShowStore(), 'updateCueType').mockResolvedValue(true);
      const w = mountTab();
      const edit = rowButton(w, 'Edit LX');
      edit.element.focus();
      await edit.trigger('click');

      await panel(w).find('form').trigger('submit');
      await flushPromises();

      expect(panel(w).exists()).toBe(false);
      expect(document.activeElement).toBe(edit.element);
    });

    it('gives the focus back to where each one came from, even when both were open', async () => {
      const w = mountTab();
      const editA = rowButton(w, 'Edit LX');
      const deleteB = rowButton(w, 'Delete SND');
      editA.element.focus();
      await editA.trigger('click');
      deleteB.element.focus();
      await deleteB.trigger('click');

      await buttonByText(dialog(w, 'Delete Cue Type') as never, 'Keep SND')!.trigger('click');
      await flushPromises();
      expect(document.activeElement).toBe(deleteB.element);

      await buttonByText(panel(w) as never, 'Cancel')!.trigger('click');
      await flushPromises();
      expect(document.activeElement).toBe(editA.element);
    });

    it('closes when the type being edited is deleted by someone else', async () => {
      const w = mountTab();
      await rowButton(w, 'Edit SND').trigger('click');

      setCueTypes([LX]);
      await flushPromises();

      expect(panel(w).exists()).toBe(false);
    });

    it('stays open when a different type is deleted by someone else', async () => {
      const w = mountTab();
      await rowButton(w, 'Edit LX').trigger('click');

      setCueTypes([LX]);
      await flushPromises();

      expect(panel(w).exists()).toBe(true);
    });

    it('can be started from a suggestion, filled in', async () => {
      const w = mountTab();

      (
        w.vm as unknown as {
          startNew: (p: { prefix: string; description: string; colour: string }) => void;
        }
      ).startNew({ prefix: 'VID', description: 'Video', colour: '#17744f' });
      await flushPromises();

      expect(panel(w).find<HTMLInputElement>('input.prefix-input').element.value).toBe('VID');
      expect(panel(w).find('button.swatch[aria-label="Green"]').attributes('aria-pressed')).toBe(
        'true'
      );
    });
  });

  describe('where the focus goes', () => {
    it('lands on New Cue Type after a row is deleted, as the row and its button are gone', async () => {
      const showStore = useShowStore();
      vi.spyOn(showStore, 'deleteCueType').mockImplementation(async () => {
        setCueTypes([SND]);
        return true;
      });
      const w = mountTab();
      const remove = rowButton(w, 'Delete LX');
      remove.element.focus();
      await remove.trigger('click');
      await dialog(w, 'Delete Cue Type').find('input[type="checkbox"]').setValue(true);

      await buttonByText(dialog(w, 'Delete Cue Type') as never, 'Delete LX and Its Cues')!.trigger(
        'click'
      );
      await flushPromises();

      expect(remove.element.isConnected).toBe(false);
      expect(document.activeElement).toBe(buttonByText(w, 'New Cue Type')!.element);
    });

    it('lands on the New Cue Type button after the first type is saved from the empty state', async () => {
      setCueTypes([]);
      const showStore = useShowStore();
      vi.spyOn(showStore, 'addCueType').mockImplementation(async () => {
        setCueTypes([LX]);
        return true;
      });
      const w = mountTab();
      const first = buttonByText(w, 'New Cue Type')!;
      first.element.focus();
      await first.trigger('click');
      await panel(w).find('input.prefix-input').setValue('LX');
      await panel(w).find('button.swatch').trigger('click');

      await panel(w).find('form').trigger('submit');
      await flushPromises();

      expect(first.element.isConnected).toBe(false);
      expect(document.activeElement).toBe(buttonByText(w, 'New Cue Type')!.element);
    });

    it('lands on New Cue Type when the panel opened from outside (a suggestion) is cancelled', async () => {
      setCueTypes([]);
      const w = mountTab();
      (w.vm as unknown as { startNew: (p: null) => void }).startNew(null);
      await flushPromises();

      await buttonByText(panel(w) as never, 'Cancel')!.trigger('click');
      await flushPromises();

      expect(document.activeElement).toBe(buttonByText(w, 'New Cue Type')!.element);
    });
  });

  describe('when the cue types did not load', () => {
    beforeEach(() => {
      setCueTypes([]);
      useShowStore().cueTypesLoaded = false;
    });

    it('says so, with Try Again, rather than that there are no cue types', async () => {
      const get = vi.spyOn(useShowStore(), 'getCueTypes').mockResolvedValue(false);
      const w = mountTab();
      await flushPromises();

      expect(w.text()).toContain('The cue types could not be loaded.');
      expect(w.text()).not.toContain('No cue types yet');
      expect(buttonByText(w, 'New Cue Type')).toBeUndefined();

      get.mockImplementation(async () => {
        setCueTypes([LX]);
        return true;
      });
      await buttonByText(w, 'Try Again')!.trigger('click');
      await flushPromises();

      expect(get).toHaveBeenCalledTimes(2);
      expect(w.text()).not.toContain('could not be loaded.');
      expect(rows(w)).toHaveLength(1);
    });

    it('does not say so while they are loading, nor on the first render', async () => {
      vi.spyOn(useShowStore(), 'getCueTypes').mockReturnValue(new Promise(() => {}));
      const w = mountTab();
      expect(w.text()).not.toContain('could not be loaded.');

      await flushPromises();
      expect(w.text()).not.toContain('could not be loaded.');
    });

    it('shows the empty state once they have loaded and there are none', async () => {
      vi.spyOn(useShowStore(), 'getCueTypes').mockImplementation(async () => {
        setCueTypes([]);
        return true;
      });
      const w = mountTab();
      await flushPromises();

      expect(w.text()).toContain('No cue types yet');
    });
  });

  describe('deleting', () => {
    it('opens the dialog for the type, with its cue count for the current revision', async () => {
      const w = mountTab();

      await rowButton(w, 'Delete LX').trigger('click');

      expect(dialog(w, 'Delete Cue Type').exists()).toBe(true);
      expect(dialog(w, 'Delete Cue Type').text().replace(/\s+/g, ' ')).toContain(
        '4 cues in the current script revision will be deleted.'
      );
    });

    it('says 0 cues for a type with none', async () => {
      setCues({ '1': [cue(1, 1)] });
      const w = mountTab();

      await rowButton(w, 'Delete SND').trigger('click');

      expect(dialog(w, 'Delete Cue Type').text().replace(/\s+/g, ' ')).toContain(
        '0 cues in the current'
      );
    });

    it('does not state a count when the cues have not been loaded', async () => {
      setCues({}, false);
      const w = mountTab();

      await rowButton(w, 'Delete LX').trigger('click');

      expect(dialog(w, 'Delete Cue Type').text()).not.toMatch(/\d+ cues? in the current/);
    });

    it('deletes the type once the box is ticked and Delete pressed, then closes', async () => {
      const remove = vi.spyOn(useShowStore(), 'deleteCueType').mockResolvedValue(true);
      const w = mountTab();
      await rowButton(w, 'Delete LX').trigger('click');

      await dialog(w, 'Delete Cue Type').find('input[type="checkbox"]').setValue(true);
      await buttonByText(dialog(w, 'Delete Cue Type') as never, 'Delete LX and Its Cues')!.trigger(
        'click'
      );
      await flushPromises();

      expect(remove).toHaveBeenCalledWith(1);
      expect(dialog(w, 'Delete Cue Type').exists()).toBe(false);
    });

    it('closes the dialog when the type is deleted by someone else first', async () => {
      const w = mountTab();
      await rowButton(w, 'Delete SND').trigger('click');

      setCueTypes([LX]);
      await flushPromises();

      expect(dialog(w, 'Delete Cue Type').exists()).toBe(false);
    });
  });

  describe('importing', () => {
    it('opens the import dialog', async () => {
      const w = mountTab();

      await buttonByText(w, 'Import from Another Show')!.trigger('click');
      await flushPromises();

      expect(dialog(w, 'Import Cue Types').exists()).toBe(true);
    });

    it('can be opened from outside, but not during a live show', async () => {
      const w = mountTab();
      const open = () => (w.vm as unknown as { openImport: () => void }).openImport();

      setLive(true);
      open();
      await flushPromises();
      expect(dialog(w, 'Import Cue Types').exists()).toBe(false);

      setLive(false);
      open();
      await flushPromises();
      expect(dialog(w, 'Import Cue Types').exists()).toBe(true);
    });
  });

  describe('a show with no cue types', () => {
    beforeEach(() => setCueTypes([]));

    it('offers New and Import to someone who can edit the show', () => {
      const w = mountTab();

      expect(w.text()).toContain('No cue types yet');
      expect(w.text()).toContain(
        'Add the kinds of cue this show uses, or copy them from another show.'
      );
      expect(buttonByText(w, 'New Cue Type')).toBeDefined();
      expect(buttonByText(w, 'Import from Another Show')).toBeDefined();
      expect(w.find('table').exists()).toBe(false);
    });

    it('tells everyone else that only editors can add them', () => {
      signIn({ admin: false, showMask: 1 });
      const w = mountTab();

      expect(w.text()).toContain('Cue types can only be added by people who can edit the show.');
      expect(w.findAll('button')).toHaveLength(0);
    });

    it('opens the panel for the first type', async () => {
      const w = mountTab();

      await buttonByText(w, 'New Cue Type')!.trigger('click');

      expect(panel(w).find('h5').text()).toBe('New Cue Type');
    });

    it('disables New and Import during a live show', () => {
      setLive(true);
      const w = mountTab();

      expect(buttonByText(w, 'New Cue Type')!.attributes('disabled')).toBeDefined();
      expect(buttonByText(w, 'Import from Another Show')!.attributes('disabled')).toBeDefined();
    });
  });
});
