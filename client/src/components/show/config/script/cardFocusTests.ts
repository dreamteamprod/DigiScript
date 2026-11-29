import { afterEach, describe, expect, it } from 'vitest';
import { flushPromises, type VueWrapper } from '@vue/test-utils';
import { LINE_TYPES } from '@/constants/lineTypes';

/** Dispatch a real key event at whatever currently holds focus, as a browser would. */
export function pressKey(key: string): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { key, cancelable: true, bubbles: true });
  document.activeElement?.dispatchEvent(event);
  return event;
}

/**
 * The keyboard-focus contract shared by the classic and collaborative line editor cards
 * (#1545, #1562): a Cue/Gap line has no text input, so the card itself must take focus
 * and handle Up/Down/Esc; Dialogue/Direction leave focus on their text input.
 *
 * Call inside a `describe`. `mountEditor` must mount the editor attached to the document
 * (focus only exists there) for a line of the given type. In the part stub it uses, the
 * first part's `<input type="text">` must take focus on mount. (The real parts defer that
 * to a requestAnimationFrame + nextTick; the E2E specs cover the deferral, not these.)
 * Wrappers are unmounted here after each test.
 */
export function describeCardLineFocus(mountEditor: (lineType: number) => VueWrapper): void {
  let wrapper: VueWrapper | null = null;

  async function mountAndSettle(lineType: number): Promise<VueWrapper> {
    wrapper = mountEditor(lineType);
    await flushPromises();
    return wrapper;
  }

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
  });

  describe.each([
    ['cue', LINE_TYPES.CUE_LINE],
    ['spacing', LINE_TYPES.SPACING],
  ])('a %s line, which has no text input to hold focus', (_name, lineType) => {
    it('focuses the row itself, so Up/Down/Esc keep working', async () => {
      const w = await mountAndSettle(lineType);
      expect(document.activeElement).toBe(w.find('.line-editor-card').element);

      pressKey('ArrowUp');
      pressKey('ArrowDown');

      expect(w.emitted('navigateUp')).toHaveLength(1);
      expect(w.emitted('navigateDown')).toHaveLength(1);
    });

    it('closes on Esc sent to the focused element', async () => {
      const w = await mountAndSettle(lineType);
      // Esc was already bound on the row, so only a focused row proves the fix.
      expect(document.activeElement).toBe(w.find('.line-editor-card').element);

      pressKey('Escape');

      expect(w.emitted('doneEditing')).toHaveLength(1);
    });

    it('prevents the arrow keys’ default scroll while navigating from the row', async () => {
      await mountAndSettle(lineType);

      expect(pressKey('ArrowDown').defaultPrevented).toBe(true);
    });
  });

  it.each([
    ['dialogue', LINE_TYPES.DIALOGUE],
    ['stage direction', LINE_TYPES.STAGE_DIRECTION],
  ])('leaves focus on the text input, not the row, for a %s line', async (_n, lineType) => {
    const w = await mountAndSettle(lineType);

    const active = document.activeElement as HTMLElement;
    expect(active.tagName).toBe('INPUT');
    expect(active.closest('.part-stub')).not.toBeNull();
    expect(active).not.toBe(w.find('.line-editor-card').element);
  });

  it('ignores arrow keys bubbling up from an inner element (.self), leaving them to that element', async () => {
    const w = await mountAndSettle(LINE_TYPES.DIALOGUE);
    expect(document.activeElement?.tagName).toBe('INPUT');

    pressKey('ArrowUp');
    pressKey('ArrowDown');

    expect(w.emitted('navigateUp')).toBeUndefined();
    expect(w.emitted('navigateDown')).toBeUndefined();
  });
}
