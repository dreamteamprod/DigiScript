import log from 'loglevel';
import { toast } from '@/js/toast';
import { reloadAfterSave } from '@/js/reloadAfterSave';

/**
 * Log a failed request, and return the server's explanation of it, or the fallback if it
 * didn't send one.
 */
export async function errorMessage(response: Response, fallback: string): Promise<string> {
  const body = await response.json().catch(() => null);
  const message = body?.message || fallback;
  log.error(`${fallback} (${response.status}): ${message}`);
  return message;
}

export interface Write {
  url: string;
  method: 'POST' | 'PATCH' | 'DELETE';
  body?: unknown;
  success: string;
  /** Shown if the server rejects the write without saying why. */
  failure: string;
}

/**
 * Send a change to the server, then reload whatever it affects. Resolves to whether the server
 * accepted the change: a failed reload afterwards is only a warning, as reporting it as a failed
 * save would invite the user to save the same thing twice.
 *
 * Rejects if the server can't be reached, as it is then unknown whether the change was applied.
 */
export async function sendWrite(
  { url, method, body, success, failure }: Write,
  ...reloads: (() => Promise<boolean>)[]
): Promise<boolean> {
  const response = await fetch(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    toast.error(await errorMessage(response, failure));
    return false;
  }
  await reloadAfterSave(...reloads);
  toast.success(success);
  return true;
}
