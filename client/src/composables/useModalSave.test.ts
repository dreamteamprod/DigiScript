import { describe, it, expect, vi } from 'vitest';
import { toast } from '@/js/toast';
import { isPreventedOk, useModalSave } from './useModalSave';
import type { BvTriggerableEvent } from 'bootstrap-vue-next';

/** A write that stays pending until `finish` is called. */
function pendingWrite() {
  let finish: (saved: boolean) => void = () => {};
  const write = vi.fn(() => new Promise<boolean>((resolve) => (finish = resolve)));
  return { write, finish: (saved = true) => finish(saved) };
}

vi.mock('@/js/toast', () => ({ toast: { error: vi.fn() } }));

describe('isPreventedOk', () => {
  it('is true only for the hide that comes with an OK press', () => {
    const hide = (trigger: string | null) => ({ trigger }) as BvTriggerableEvent;

    expect(isPreventedOk(hide('ok'))).toBe(true);
    expect(isPreventedOk(hide('cancel'))).toBe(false);
    expect(isPreventedOk(hide(null))).toBe(false);
    expect(isPreventedOk()).toBe(false);
  });
});

describe('useModalSave', () => {
  it('runs onSaved once the write returns', async () => {
    const { saving, locked, save } = useModalSave('thing');
    expect(locked.value).toBe(false);
    const { write, finish } = pendingWrite();
    const onSaved = vi.fn();

    const running = save(write, onSaved);
    expect(saving.value).toBe(true);
    expect(onSaved).not.toHaveBeenCalled();

    finish();
    await running;
    expect(onSaved).toHaveBeenCalledOnce();
    expect(saving.value).toBe(false);
    expect(locked.value).toBe(false);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('ignores the reply, and refuses a second save, after the modal was dismissed', async () => {
    const { saving, save, dismiss } = useModalSave('thing');
    const first = pendingWrite();
    const second = pendingWrite();
    const onSaved = vi.fn();

    const running = save(first.write, onSaved);
    dismiss();
    expect(saving.value).toBe(true);
    await save(second.write, onSaved);
    expect(second.write).not.toHaveBeenCalled();

    first.finish();
    await running;
    expect(onSaved).not.toHaveBeenCalled();
    expect(saving.value).toBe(false);
  });

  it('does not run onSaved for a rejected write, which has already been reported', async () => {
    const { saving, save } = useModalSave('thing');
    const onSaved = vi.fn();

    await save(() => Promise.resolve(false), onSaved);

    expect(onSaved).not.toHaveBeenCalled();
    expect(saving.value).toBe(false);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('allows another save after a failed one', async () => {
    const { saving, locked, save } = useModalSave('thing');
    const onSaved = vi.fn();

    await save(() => Promise.reject(new Error('offline')), onSaved);

    expect(onSaved).not.toHaveBeenCalled();
    expect(saving.value).toBe(false);
    expect(locked.value).toBe(false);
    expect(toast.error).toHaveBeenCalledWith(
      "Couldn't confirm the save. Check whether your changes were applied before trying again."
    );

    await save(() => Promise.resolve(true), onSaved);
    expect(onSaved).toHaveBeenCalledOnce();
  });

  it('saves and closes as normal on an opening after a dismissal', async () => {
    const { save, dismiss } = useModalSave('thing');
    const onSaved = vi.fn();

    dismiss();
    await save(() => Promise.resolve(true), onSaved);

    expect(onSaved).toHaveBeenCalledOnce();
  });

  it('moves focus to the modal, so Esc still reaches it once the button is disabled', async () => {
    const modal = document.createElement('div');
    modal.className = 'modal';
    modal.tabIndex = -1;
    const button = modal.appendChild(document.createElement('button'));
    document.body.appendChild(modal);
    button.focus();
    const { write, finish } = pendingWrite();

    try {
      const running = useModalSave('thing').save(write, vi.fn());
      // What the template does while saving. A browser then drops focus to <body> (jsdom doesn't).
      button.disabled = true;
      expect(document.activeElement).toBe(modal);

      finish();
      await running;
    } finally {
      modal.remove();
    }
  });

  it('locks only the opening that is being saved', async () => {
    const { locked, save, dismiss } = useModalSave('thing');
    const { write, finish } = pendingWrite();

    const running = save(write, vi.fn());
    expect(locked.value).toBe(true);
    dismiss();
    expect(locked.value).toBe(false);

    finish();
    await running;
    expect(locked.value).toBe(false);
  });
});
