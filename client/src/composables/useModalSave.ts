import { ref } from 'vue';
import log from 'loglevel';
import type { BvTriggerableEvent } from 'bootstrap-vue-next';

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
 * `onSaved` (close and reset) only runs if the modal wasn't dismissed in the meantime, so a late
 * reply never closes or wipes a newer opening.
 */
export function useModalSave() {
  const saving = ref(false);
  let opening = 0;

  /** Call whenever the modal's form is reset for closing or reopening. */
  function dismiss(): void {
    opening += 1;
  }

  async function save(write: () => Promise<unknown>, onSaved: () => void): Promise<void> {
    if (saving.value) return;
    saving.value = true;
    const savingFrom = opening;
    try {
      await write();
      if (opening === savingFrom) onSaved();
    } catch (error) {
      log.error('Error saving from modal:', error);
    } finally {
      saving.value = false;
    }
  }

  return { saving, save, dismiss };
}
