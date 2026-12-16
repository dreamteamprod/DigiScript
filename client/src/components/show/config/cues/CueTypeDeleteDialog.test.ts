import { afterEach, describe, it, expect, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import CueTypeDeleteDialog from './CueTypeDeleteDialog.vue';
import { buttonByText, cueTypeStubs, LX, ModalStub, setCueTypes } from './cueTypeTestUtils';
import { useShowStore } from '@/stores/show';

enableAutoUnmount(afterEach);

vi.mock('@/js/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

type Props = InstanceType<typeof CueTypeDeleteDialog>['$props'];

function mountDialog(props: Partial<Props> = {}) {
  return mount(CueTypeDeleteDialog, {
    props: { modelValue: true, cueType: LX, cueCount: 86, locked: false, ...props },
    global: { stubs: cueTypeStubs },
  });
}

const deleteButton = (w: ReturnType<typeof mountDialog>) =>
  buttonByText(w, 'Delete LX and Its Cues')!;
const tick = (w: ReturnType<typeof mountDialog>) => w.find('input[type="checkbox"]');
/** The words as shown: runs of spaces and line breaks display as one space. */
const shown = (w: ReturnType<typeof mountDialog>) => w.text().replace(/\s+/g, ' ');

describe('CueTypeDeleteDialog', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    setCueTypes([LX]);
  });

  it('names the type and says how many cues in the current revision will go', () => {
    const w = mountDialog();

    expect(shown(w)).toContain('Delete LX Lighting and all of its cues?');
    expect(shown(w)).toContain('86 cues in the current script revision will be deleted.');
  });

  it('says "1 cue", and "0 cues" when there are none', () => {
    expect(shown(mountDialog({ cueCount: 1 }))).toContain('1 cue in the current');
    expect(shown(mountDialog({ cueCount: 0 }))).toContain('0 cues in the current');
  });

  it('does not claim a count while the cues are not loaded', () => {
    const w = mountDialog({ cueCount: null });

    expect(w.text()).toContain('The cues of this type in the current script revision');
    expect(w.text()).not.toMatch(/\d+ cues?/);
  });

  it('always warns that the other revisions lose their cues of the type too', () => {
    for (const cueCount of [0, 1, 86]) {
      expect(mountDialog({ cueCount }).text()).toContain(
        'LX cues and cue groups in every other revision are deleted too.'
      );
    }
  });

  it('keeps Delete disabled until the box is ticked, and disables it again when unticked', async () => {
    const w = mountDialog();
    expect(deleteButton(w).attributes('disabled')).toBeDefined();

    await tick(w).setValue(true);
    expect(deleteButton(w).attributes('disabled')).toBeUndefined();

    await tick(w).setValue(false);
    expect(deleteButton(w).attributes('disabled')).toBeDefined();
  });

  it('does not delete when Delete is pressed without the box ticked', async () => {
    const remove = vi.spyOn(useShowStore(), 'deleteCueType').mockResolvedValue(true);
    const w = mountDialog();

    await deleteButton(w).trigger('click');

    expect(remove).not.toHaveBeenCalled();
  });

  it('deletes the type, reports it, and closes', async () => {
    const remove = vi.spyOn(useShowStore(), 'deleteCueType').mockResolvedValue(true);
    const w = mountDialog();
    await tick(w).setValue(true);

    await deleteButton(w).trigger('click');
    await flushPromises();

    expect(remove).toHaveBeenCalledWith(1);
    expect(w.emitted('deleted')).toHaveLength(1);
    expect(w.emitted('update:modelValue')?.at(-1)).toEqual([false]);
  });

  it('stays open and says so when the delete fails', async () => {
    vi.spyOn(useShowStore(), 'deleteCueType').mockResolvedValue(false);
    const w = mountDialog();
    await tick(w).setValue(true);

    await deleteButton(w).trigger('click');
    await flushPromises();

    expect(w.emitted('deleted')).toBeUndefined();
    expect(w.emitted('update:modelValue')).toBeUndefined();
    expect(w.find('[role="alert"]').text()).toContain('could not be deleted');
  });

  it('sends one request however many times Delete is pressed', async () => {
    let finish: (ok: boolean) => void = () => {};
    const remove = vi.spyOn(useShowStore(), 'deleteCueType').mockReturnValue(
      new Promise<boolean>((resolve) => {
        finish = resolve;
      })
    );
    const w = mountDialog();
    await tick(w).setValue(true);

    await deleteButton(w).trigger('click');
    await deleteButton(w).trigger('click');

    expect(remove).toHaveBeenCalledTimes(1);
    expect(deleteButton(w).attributes('disabled')).toBeDefined();
    finish(true);
    await flushPromises();
  });

  it('cannot be closed by Esc, a click outside or the X while the delete is running', async () => {
    let finish: (ok: boolean) => void = () => {};
    vi.spyOn(useShowStore(), 'deleteCueType').mockReturnValue(
      new Promise<boolean>((resolve) => {
        finish = resolve;
      })
    );
    const w = mountDialog();
    const modal = () => w.findComponent(ModalStub).props();
    expect(modal().noCloseOnEsc).toBe(false);
    await tick(w).setValue(true);

    await deleteButton(w).trigger('click');

    expect(modal()).toMatchObject({
      noCloseOnEsc: true,
      noCloseOnBackdrop: true,
      noHeaderClose: true,
    });
    finish(true);
    await flushPromises();
  });

  it('cannot delete while a show is running, even when ticked, and says why', async () => {
    const remove = vi.spyOn(useShowStore(), 'deleteCueType').mockResolvedValue(true);
    const w = mountDialog({ locked: true });
    await tick(w).setValue(true);

    await deleteButton(w).trigger('click');

    expect(deleteButton(w).attributes('disabled')).toBeDefined();
    expect(remove).not.toHaveBeenCalled();
    expect(w.find('output').text()).toContain('while a show is running');
  });

  it('Keep closes it without deleting', async () => {
    const remove = vi.spyOn(useShowStore(), 'deleteCueType').mockResolvedValue(true);
    const w = mountDialog();

    await buttonByText(w, 'Keep LX')!.trigger('click');

    expect(remove).not.toHaveBeenCalled();
    expect(w.emitted('update:modelValue')?.at(-1)).toEqual([false]);
  });

  it('asks for the box to be ticked again the next time it is opened', async () => {
    const w = mountDialog();
    await tick(w).setValue(true);

    await w.setProps({ modelValue: false });
    await w.setProps({ modelValue: true });

    expect((tick(w).element as HTMLInputElement).checked).toBe(false);
    expect(deleteButton(w).attributes('disabled')).toBeDefined();
  });
});
