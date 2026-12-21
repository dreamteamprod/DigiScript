import log from 'loglevel';
import { toast } from '@/js/toast';

const STALE_LIST_WARNING = 'Your change was saved, but the list could not be refreshed';

/**
 * Reload after a change was saved. A failure here must not reach the caller, which would report
 * the save itself as having failed. A reload which resolves to `false`, or rejects, gives one
 * warning however many of them failed.
 */
export async function reloadAfterSave(...reloads: (() => Promise<unknown>)[]): Promise<void> {
  try {
    const results = [];
    for (const reload of reloads) results.push(await reload());
    if (results.includes(false)) toast.warning(STALE_LIST_WARNING);
  } catch (error) {
    log.error('Unable to refresh after saving:', error);
    toast.warning(STALE_LIST_WARNING);
  }
}
