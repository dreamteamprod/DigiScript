import { afterEach, describe, expect, it, vi } from 'vitest';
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

  it('passes options on to the toast, and returns it to be dismissed', async () => {
    const shown = toast.warning('Stay', { duration: 0, dismissible: true });

    const item = await shownToast();
    expect(item.textContent).toContain('Stay');
    shown.dismiss();
    await vi.waitFor(() => expect(document.querySelector('.v-toast__item')).toBeNull());
  });
});
