import log from 'loglevel';
import { toast } from '@/js/toast';

/**
 * Reload a list after a change to it was saved. The list getters log a failed response and
 * return false rather than throwing, so both that and a throw leave the list stale. Neither
 * must reach the caller, which would report the save itself as having failed.
 */
export async function reloadAfterSave(reload: () => Promise<boolean>): Promise<void> {
  let reloaded = false;
  try {
    reloaded = await reload();
  } catch (error) {
    log.error('Unable to refresh after saving:', error);
  }
  if (!reloaded) toast.warning('Your change was saved, but the list could not be refreshed');
}
