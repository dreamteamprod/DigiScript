import { nextTick, onMounted, watch, type Ref } from 'vue';
import { LINE_TYPES } from '@/constants/lineTypes';

/**
 * Keeps keyboard focus inside a script line editor card whose line type has no text
 * input to autofocus (Cue/Gap). Without it, focus would fall to `<body>` when Up/Down
 * lands on such a line, and Esc/Up/Down would stop working.
 *
 * Focuses the card row itself (it must carry `tabindex="-1"` and its own `.self`
 * Up/Down handlers). On an in-place type change it is deferred a tick, so it runs after
 * the old text input has unmounted and focus has fallen away.
 *
 * @param rowRef Template ref to the card's root element (a Bootstrap-Vue-Next
 *   component instance, hence `$el`).
 * @param lineType The line's current type.
 * @param options.refocusOnTypeChange Also re-focus when the type changes without the
 *   component remounting. The classic editor switches type in place, which unmounts the
 *   text input under focus. The collaborative editor never does: a retype deletes the
 *   line and re-adds it under a new `_uid`, so the keyed component remounts instead.
 */
export function useFocusRowWithoutTextInput(
  rowRef: Ref<{ $el: HTMLElement } | null>,
  lineType: Readonly<Ref<number>>,
  options: { refocusOnTypeChange?: boolean } = {}
): void {
  function focusRowIfNoTextInput(): void {
    if (lineType.value !== LINE_TYPES.DIALOGUE && lineType.value !== LINE_TYPES.STAGE_DIRECTION) {
      nextTick(() => rowRef.value?.$el?.focus());
    }
  }

  onMounted(focusRowIfNoTextInput);
  if (options.refocusOnTypeChange) watch(lineType, focusRowIfNoTextInput);
}
