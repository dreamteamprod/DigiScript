import { computed, ref } from 'vue';
import log from 'loglevel';
import type { BvTriggerableEvent } from 'bootstrap-vue-next';
import { toast } from '@/js/toast';

/**
 * BModal emits `hide` for an OK press even when `@ok.prevent` keeps it open, so a `@hide` reset
 * handler must skip that one or it wipes the form while it is being saved. The modal is later
 * closed with `hide()`, which has no 'ok' trigger.
 */
export function isPreventedOk(event?: BvTriggerableEvent): boolean {
  return event?.trigger === 'ok';
}

/**
 * State for saving from a modal that the user can dismiss, and reopen, before the save returns.
 *
 * `saving` stays true until the request settles, so a reopened modal can't send a second save.
 * `locked` is true only for the opening being saved: bind the fields' `disabled` to it, as edits
 * made there after the data was sent would be lost.
 * `onSaved` (close and reset) only runs if the modal wasn't dismissed in the meantime, so a late
 * reply never closes or wipes a newer opening. The modal also stays open if `write` resolves to
 * `false`, meaning the server rejected it and `write` has said why, or if it rejects.
 *
 * @param label what is being saved, for the log.
 */
export function useModalSave(label: string) {
  const saving = ref(false);
  const opening = ref(0);
  const savingFrom = ref(0);
  const locked = computed(() => saving.value && savingFrom.value === opening.value);

  /** Call whenever the modal's form is reset for closing or reopening. */
  function dismiss(): void {
    opening.value += 1;
  }

  async function save(write: () => Promise<boolean>, onSaved: () => void): Promise<void> {
    if (saving.value) return;
    // Saving disables whatever has focus (OK, or a field), which drops focus to <body>, where
    // the modal can't hear Esc.
    (document.activeElement as HTMLElement | null)?.closest<HTMLElement>('.modal')?.focus();
    saving.value = true;
    savingFrom.value = opening.value;
    try {
      const saved = await write();
      if (saved && opening.value === savingFrom.value) onSaved();
    } catch (error) {
      log.error(`Error saving ${label}:`, error);
      // The reply never arrived, so the server may or may not have applied the change.
      toast.error(
        "Couldn't confirm the save. Check whether your changes were applied before trying again."
      );
    } finally {
      saving.value = false;
    }
  }

  return { saving, locked, save, dismiss };
}
