import log from 'loglevel';
import { toast } from '@/js/toast';

/**
 * Reload a list after a change to it was saved. A failure here must not reach the caller,
 * which would report the save itself as having failed.
 */
export async function reloadAfterSave(reload: () => Promise<void>): Promise<void> {
  try {
    await reload();
  } catch (error) {
    log.error('Unable to refresh after saving:', error);
    toast.warning('Your change was saved, but the list could not be refreshed');
  }
}
