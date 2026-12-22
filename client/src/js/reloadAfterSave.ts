import log from 'loglevel';
import { toast } from '@/js/toast';

/**
 * Reload after a change was saved. The list getters log a failed response and return false
 * rather than throwing, so both that and a throw leave a list stale. Neither must reach the
 * caller, which would report the save itself as having failed. One warning is given however
 * many of the reloads failed.
 */
export async function reloadAfterSave(...reloads: (() => Promise<boolean>)[]): Promise<void> {
  let reloaded = true;
  try {
    for (const reload of reloads) {
      if (!(await reload())) reloaded = false;
    }
  } catch (error) {
    log.error('Unable to refresh after saving:', error);
    reloaded = false;
  }
  if (!reloaded) toast.warning('Your change was saved, but the list could not be refreshed');
}
