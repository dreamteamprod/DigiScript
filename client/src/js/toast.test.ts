import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ToastPropsWithMessage } from 'vue-toast-notification';
import { toast } from './toast';

const markup = '<img src=x onerror="document.title=\'xss\'"><b>bold</b> & "quoted"';

/** The real library renders into the document, so these tests look at what the user would see. */
async function shownToast(): Promise<Element> {
  return vi.waitFor(() => {
    const item = document.querySelector('.v-toast__item');
    if (!item) throw new Error('no toast yet');
    return item;
  });
}

describe('toast', () => {
  afterEach(() => {
    toast.clear();
    document.body.innerHTML = '';
  });

  it.each(['success', 'error', 'info', 'warning'] as const)(
    '%s shows a message containing markup as text, not as elements',
    async (type) => {
      toast[type](markup);

      const item = await shownToast();
      expect(item.querySelector('img')).toBeNull();
      expect(item.querySelector('b')).toBeNull();
      expect(item.textContent).toContain(markup);
    }
  );

  it('clears every toast when the E2E suite asks it to', async () => {
    toast.success('First');
    toast.error('Second');
    await shownToast();

    window.dispatchEvent(new Event('digiscript:clear-toasts'));

    await vi.waitFor(() => expect(document.querySelector('.v-toast__item')).toBeNull());
  });

  it('passes options on to the toast, and returns it to be dismissed', async () => {
    const shown = toast.warning('Stay', { position: 'bottom-left' });

    const item = await shownToast();
    expect(item.textContent).toContain('Stay');
    expect(item.classList).toContain('v-toast__item--bottom-left');
    shown.dismiss();
    await vi.waitFor(() => expect(document.querySelector('.v-toast__item')).toBeNull());
  });

  it('does not let a message in the options bypass the escaping', async () => {
    // The library merges options over the message, and a variable of this type is accepted
    const options: ToastPropsWithMessage = { message: markup };

    toast.error('Safe', options);

    const item = await shownToast();
    expect(item.querySelector('img')).toBeNull();
    expect(item.textContent).toContain('Safe');
  });
});
