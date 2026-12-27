/** The server's refusal, or a null status if it could not be reached. */
export type SaveError = { status: number; message: string } | { status: null };

/** Why saving a page of the script failed, and how far the save had got. */
export type SaveFailure = SaveError & {
  page: number;
  /** Pages saved by this attempt before the failure. */
  saved: number[];
  /** Later pages whose changes this attempt never reached. */
  unsaved: number[];
};

/** What to say when the server rejects a page without sending a reason. */
export function saveFailureFallback(status: number): string {
  if (status === 401) return 'You are no longer logged in';
  if (status === 403) return 'You do not have permission to edit the script';
  if (status === 409) return 'The script cannot be changed at the moment, e.g. during a live show';
  return `The server reported an error (${status})`;
}

/** True if the server refused the page, so that sending the same thing again will not help. */
export function isRejectedSave(status: number | null): boolean {
  // 408 and 429 ask the client to try again
  return status !== null && status >= 400 && status < 500 && status !== 408 && status !== 429;
}

function pageList(pages: number[]): string {
  if (pages.length === 1) return `Page ${pages[0]}`;
  return `Pages ${pages.slice(0, -1).join(', ')} and ${pages.at(-1)}`;
}

function nextStep(status: number | null): string {
  if (status === null) {
    // Sending it again could add the same lines twice
    return 'Your changes are still in the editor. Check the saved script before saving again, for example in a new tab, or lines could be added twice.';
  }
  return isRejectedSave(status)
    ? 'Your changes are still in the editor, but saving will keep failing until this is resolved. Reloading would discard them.'
    : 'Your changes are still in the editor, so try saving again.';
}

/** True if autosave should not send the page again by itself. */
export function shouldPauseAutosave(status: number | null): boolean {
  // With no answer at all, the page may already have been saved
  return status === null || isRejectedSave(status);
}

export function describeSaveFailure(failure: SaveFailure): string {
  const { page, status, saved, unsaved } = failure;
  const sentences = [
    failure.status === null
      ? `Could not reach the server while saving page ${page}, so it may or may not have been saved.`
      : `Page ${page} was not saved: ${failure.message.replace(/\.$/, '')}.`,
  ];
  if (saved.length > 0) {
    sentences.push(`${pageList(saved)} ${saved.length === 1 ? 'was' : 'were'} saved.`);
  }
  if (unsaved.length > 0) {
    const verb = unsaved.length === 1 ? 'has' : 'have';
    sentences.push(`${pageList(unsaved)} still ${verb} unsaved changes.`);
  }
  sentences.push(nextStep(status));
  return sentences.join(' ');
}
