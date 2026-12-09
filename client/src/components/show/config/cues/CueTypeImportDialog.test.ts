import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import CueTypeImportDialog from './CueTypeImportDialog.vue';
import { buttonByText, cueTypeStubs, LX, ModalStub, SND, setCueTypes } from './cueTypeTestUtils';
import { toast } from '@/js/toast';
import { useShowStore } from '@/stores/show';
import type { CueType } from '@/types/api/cues';

enableAutoUnmount(afterEach);

vi.mock('@/js/toast', () => ({
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}));

const other = (id: number, prefix: string, description: string, colour = '#b3261e'): CueType => ({
  id,
  show_id: 9,
  prefix,
  description,
  colour,
});
const PYRO = other(11, 'PYRO', 'Pyrotechnics');
const SM = other(12, 'SM', 'Stage management', '#adb5bd');
const SMOKE = other(14, 'SMOKE', 'Haze and smoke', '#6f42c1');
const THEIR_LX = other(10, 'LX', 'Lighting', '#ffd23f');
const THEIR_SND = other(13, 'snd', 'Sound', '#2563c9');

const GROUPS = {
  cue_type_groups: [
    { id: 2, name: 'Other Show', cue_types: [THEIR_LX, PYRO, SM] },
    { id: 3, name: 'Another Show', cue_types: [THEIR_SND, SMOKE] },
  ],
};

function mountDialog(props: { modelValue?: boolean; locked?: boolean } = {}) {
  return mount(CueTypeImportDialog, {
    props: { modelValue: true, locked: false, ...props },
    global: { stubs: cueTypeStubs },
  });
}

const rows = (w: ReturnType<typeof mountDialog>) => w.findAll('label.import-row');
const rowFor = (w: ReturnType<typeof mountDialog>, prefix: string) =>
  rows(w).find((r) => r.find('.chip').text() === prefix)!;
const importButton = (w: ReturnType<typeof mountDialog>) =>
  w.findAll('button').find((b) => /^Import \d+ Cue Types?$/.test(b.text().trim()))!;

async function open(groups: unknown = GROUPS) {
  vi.spyOn(useShowStore(), 'getImportableCueTypes').mockResolvedValue(groups);
  const w = mountDialog();
  await flushPromises();
  return w;
}

describe('CueTypeImportDialog', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    setCueTypes([LX, SND]);
    // The list is refreshed once after an import; each test that cares says what that gives.
    vi.spyOn(useShowStore(), 'getCueTypes').mockResolvedValue(true);
  });

  describe('choosing', () => {
    it('lists the types of each other show under its name, with the explanation', async () => {
      const w = await open();

      expect(w.text()).toContain('Other Show');
      expect(w.text()).toContain('Another Show');
      expect(rows(w).map((r) => r.find('.chip').text())).toEqual([
        'LX',
        'PYRO',
        'SM',
        'snd',
        'SMOKE',
      ]);
      expect(w.text()).toContain('Copies are independent.');
      expect(w.text()).toContain('Cues are not copied.');
    });

    it('starts with the types this show lacks ticked, and the ones it has unticked with a note', async () => {
      const w = await open();

      const ticked = rows(w).map((r) => r.find<HTMLInputElement>('input').element.checked);
      expect(ticked).toEqual([false, true, true, false, true]);
      expect(rowFor(w, 'LX').text()).toContain('This show already has LX');
      expect(rowFor(w, 'snd').text()).toContain('This show already has snd');
      expect(rowFor(w, 'PYRO').text()).not.toContain('already has');
    });

    it('compares prefixes ignoring case and spaces', async () => {
      setCueTypes([{ ...LX, prefix: ' pyro ' }]);
      const w = await open();

      expect(rowFor(w, 'PYRO').text()).toContain('This show already has PYRO');
      expect(rowFor(w, 'PYRO').find<HTMLInputElement>('input').element.checked).toBe(false);
    });

    it('counts the ticked types in the button, with the right plural', async () => {
      const w = await open();
      expect(importButton(w).text().trim()).toBe('Import 3 Cue Types');

      await rowFor(w, 'SM').find('input').setValue(false);
      await rowFor(w, 'SMOKE').find('input').setValue(false);
      expect(importButton(w).text().trim()).toBe('Import 1 Cue Type');
    });

    it('lets a type this show already has be ticked anyway', async () => {
      const w = await open();

      await rowFor(w, 'LX').find('input').setValue(true);

      expect(importButton(w).text().trim()).toBe('Import 4 Cue Types');
    });

    it('disables the button at zero', async () => {
      const w = await open();
      for (const prefix of ['PYRO', 'SM', 'SMOKE']) {
        await rowFor(w, prefix).find('input').setValue(false);
      }

      expect(importButton(w).text().trim()).toBe('Import 0 Cue Types');
      expect(importButton(w).attributes('disabled')).toBeDefined();
    });

    it('cannot import while a show is running, and says why', async () => {
      vi.spyOn(useShowStore(), 'getImportableCueTypes').mockResolvedValue(GROUPS);
      const w = mountDialog({ locked: true });
      await flushPromises();

      expect(importButton(w).attributes('disabled')).toBeDefined();
      expect(w.find('output').text()).toContain('while a show is running');
    });
  });

  describe('importing', () => {
    it('adds the ticked types one at a time, in order, then reports once and closes', async () => {
      const order: string[] = [];
      let active = 0;
      let overlapped = false;
      const add = vi.spyOn(useShowStore(), 'addCueType').mockImplementation(async (type) => {
        active += 1;
        overlapped ||= active > 1;
        await Promise.resolve();
        order.push(type.prefix as string);
        active -= 1;
        return true;
      });
      const w = await open();

      await importButton(w).trigger('click');
      await flushPromises();

      expect(order).toEqual(['PYRO', 'SM', 'SMOKE']);
      expect(overlapped).toBe(false);
      expect(add.mock.calls[0]).toEqual([
        { prefix: 'PYRO', description: 'Pyrotechnics', colour: '#b3261e' },
        { quiet: true },
      ]);
      expect(toast.success).toHaveBeenCalledTimes(1);
      expect(toast.success).toHaveBeenCalledWith('Imported 3 cue types');
      expect(w.emitted('update:modelValue')?.at(-1)).toEqual([false]);
    });

    it('refreshes the cue types once, after the last one, not after each', async () => {
      const calls: string[] = [];
      vi.spyOn(useShowStore(), 'addCueType').mockImplementation(async (type) => {
        calls.push(`add ${type.prefix}`);
        return true;
      });
      vi.spyOn(useShowStore(), 'getCueTypes').mockImplementation(async () => {
        calls.push('refresh');
        return true;
      });
      const w = await open();

      await importButton(w).trigger('click');
      await flushPromises();

      expect(calls).toEqual(['add PYRO', 'add SM', 'add SMOKE', 'refresh']);
    });

    it('does not refresh when nothing was imported', async () => {
      vi.spyOn(useShowStore(), 'addCueType').mockResolvedValue(false);
      const refresh = vi.spyOn(useShowStore(), 'getCueTypes').mockResolvedValue(true);
      const w = await open();

      await importButton(w).trigger('click');
      await flushPromises();

      expect(refresh).not.toHaveBeenCalled();
    });

    it('still reports the import, with a warning, when the refresh fails', async () => {
      vi.spyOn(useShowStore(), 'addCueType').mockResolvedValue(true);
      vi.spyOn(useShowStore(), 'getCueTypes').mockResolvedValue(false);
      const w = await open();

      await importButton(w).trigger('click');
      await flushPromises();

      expect(toast.warning).toHaveBeenCalledTimes(1);
      expect(toast.success).toHaveBeenCalledWith('Imported 3 cue types');
      expect(w.emitted('update:modelValue')?.at(-1)).toEqual([false]);
    });

    it('cannot be closed by Esc, a click outside or the X while types are being added', async () => {
      let finish: (ok: boolean) => void = () => {};
      vi.spyOn(useShowStore(), 'addCueType').mockReturnValue(
        new Promise<boolean>((resolve) => {
          finish = resolve;
        })
      );
      const w = await open();
      const modal = () => w.findComponent(ModalStub).props();
      expect(modal().noCloseOnEsc).toBe(false);

      await importButton(w).trigger('click');

      expect(modal()).toMatchObject({
        noCloseOnEsc: true,
        noCloseOnBackdrop: true,
        noHeaderClose: true,
      });
      finish(true);
      await flushPromises();
    });

    it('says "1 cue type" for a single import', async () => {
      vi.spyOn(useShowStore(), 'addCueType').mockResolvedValue(true);
      const w = await open();
      await rowFor(w, 'SM').find('input').setValue(false);
      await rowFor(w, 'SMOKE').find('input').setValue(false);

      await importButton(w).trigger('click');
      await flushPromises();

      expect(toast.success).toHaveBeenCalledWith('Imported 1 cue type');
    });

    it('does nothing more when the button is pressed again during an import', async () => {
      let finish: (ok: boolean) => void = () => {};
      const add = vi.spyOn(useShowStore(), 'addCueType').mockReturnValue(
        new Promise<boolean>((resolve) => {
          finish = resolve;
        })
      );
      const w = await open();
      await rowFor(w, 'SM').find('input').setValue(false);
      await rowFor(w, 'SMOKE').find('input').setValue(false);

      await importButton(w).trigger('click');
      await importButton(w).trigger('click');

      expect(add).toHaveBeenCalledTimes(1);
      expect(importButton(w).attributes('disabled')).toBeDefined();
      finish(true);
      await flushPromises();
    });
  });

  describe('when some fail', () => {
    async function importWithFailure(failing: string[]) {
      const add = vi
        .spyOn(useShowStore(), 'addCueType')
        .mockImplementation(async (type) => !failing.includes(type.prefix as string));
      const w = await open();
      await rowFor(w, 'SMOKE').find('input').setValue(false);
      await importButton(w).trigger('click');
      await flushPromises();
      return { w, add };
    }

    it('names what was not imported, and keeps the dialog open without a success toast', async () => {
      const { w } = await importWithFailure(['SM']);

      expect(w.find('[role="alert"]').text()).toBe(
        '1 of 2 cue types was imported. SM was not imported.'
      );
      expect(toast.success).not.toHaveBeenCalled();
      expect(w.emitted('update:modelValue')).toBeUndefined();
    });

    it('tries on to the end, rather than stopping at the first failure', async () => {
      const { add } = await importWithFailure(['PYRO']);

      expect(add).toHaveBeenCalledTimes(2);
    });

    it('lists several failures, and says none were imported when all fail', async () => {
      const { w } = await importWithFailure(['PYRO', 'SM']);

      expect(w.find('[role="alert"]').text()).toBe(
        '0 of 2 cue types were imported. PYRO and SM were not imported.'
      );
      expect(buttonByText(w, 'Try Again')).toBeDefined();
    });

    it('offers to retry just the one that failed, by name', async () => {
      const { w, add } = await importWithFailure(['SM']);
      add.mockClear();
      add.mockResolvedValue(true);

      await buttonByText(w, 'Try SM Again')!.trigger('click');
      await flushPromises();

      expect(add).toHaveBeenCalledTimes(1);
      expect(add.mock.calls[0][0]).toMatchObject({ prefix: 'SM' });
      expect(toast.success).toHaveBeenCalledWith('Imported 2 cue types');
      expect(w.emitted('update:modelValue')?.at(-1)).toEqual([false]);
    });

    it('keeps reporting when the retry fails too', async () => {
      const { w, add } = await importWithFailure(['SM']);
      add.mockResolvedValue(false);

      await buttonByText(w, 'Try SM Again')!.trigger('click');
      await flushPromises();

      expect(w.find('[role="alert"]').text()).toContain(
        '1 of 2 cue types was imported. SM was not imported.'
      );
      expect(toast.success).not.toHaveBeenCalled();
    });
  });

  describe('other states', () => {
    it('shows a spinner while the list loads', async () => {
      vi.spyOn(useShowStore(), 'getImportableCueTypes').mockReturnValue(new Promise(() => {}));
      const w = mountDialog();
      await flushPromises();

      expect(w.find('b-spinner-stub').exists()).toBe(true);
      expect(rows(w)).toHaveLength(0);
    });

    it('says there is nothing to import, with only a Close button', async () => {
      const w = await open({ cue_type_groups: [] });

      expect(w.text()).toContain('No cue types available to import from other shows.');
      expect(buttonByText(w, 'Close')).toBeDefined();
      expect(w.findAll('button').map((b) => b.text().trim())).toEqual(['Close']);
    });

    it.each([
      ['no list', {}],
      ['no body', null],
      ['a list that is not an array', { cue_type_groups: 'x' }],
    ])(
      'treats an answer with %s as the list not loading, not as an endless spinner',
      async (_what, body) => {
        vi.spyOn(useShowStore(), 'getImportableCueTypes').mockResolvedValue(body);
        const w = mountDialog();
        await flushPromises();

        expect(w.find('[role="alert"]').text()).toBe('Unable to load cue types from other shows.');
        expect(w.find('b-spinner-stub').exists()).toBe(false);
        expect(buttonByText(w, 'Try Again')).toBeDefined();
      }
    );

    it('says the list could not be loaded, and Try Again loads it', async () => {
      const get = vi
        .spyOn(useShowStore(), 'getImportableCueTypes')
        .mockRejectedValueOnce(new Error('offline'))
        .mockResolvedValueOnce(GROUPS);
      const w = mountDialog();
      await flushPromises();

      expect(w.find('[role="alert"]').text()).toBe('Unable to load cue types from other shows.');

      await buttonByText(w, 'Try Again')!.trigger('click');
      await flushPromises();

      expect(get).toHaveBeenCalledTimes(2);
      expect(rows(w)).toHaveLength(5);
    });

    it('loads afresh each time it is opened', async () => {
      const get = vi.spyOn(useShowStore(), 'getImportableCueTypes').mockResolvedValue(GROUPS);
      const w = mountDialog({ modelValue: false });
      await flushPromises();
      expect(get).not.toHaveBeenCalled();

      await w.setProps({ modelValue: true });
      await flushPromises();
      await w.setProps({ modelValue: false });
      await w.setProps({ modelValue: true });
      await flushPromises();

      expect(get).toHaveBeenCalledTimes(2);
    });
  });
});
