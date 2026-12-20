import { describe, it, expect, vi } from 'vitest';
import { isPreventedOk, useModalSave } from './useModalSave';
import type { BvTriggerableEvent } from 'bootstrap-vue-next';

/** A write that stays pending until `finish` is called. */
function pendingWrite() {
  let finish: () => void = () => {};
  const write = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
  return { write, finish: () => finish() };
}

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
    const { saving, save } = useModalSave();
    const { write, finish } = pendingWrite();
    const onSaved = vi.fn();

    const running = save(write, onSaved);
    expect(saving.value).toBe(true);
    expect(onSaved).not.toHaveBeenCalled();

    finish();
    await running;
    expect(onSaved).toHaveBeenCalledOnce();
    expect(saving.value).toBe(false);
  });

  it('ignores the reply, and refuses a second save, after the modal was dismissed', async () => {
    const { saving, save, dismiss } = useModalSave();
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

  it('allows another save after a failed one', async () => {
    const { saving, save } = useModalSave();
    const onSaved = vi.fn();

    await save(() => Promise.reject(new Error('offline')), onSaved);

    expect(onSaved).not.toHaveBeenCalled();
    expect(saving.value).toBe(false);
  });
});
