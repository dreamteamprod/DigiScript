/**
 * Marks navigation which the app makes for itself, such as when a show starts or the current
 * show changes. The user cannot refuse it, so they are not asked about unsaved changes
 * (see `useLeaveWarning`).
 */
let forced = false;

/** Clears what `forceReload` leaves set, as a test's page is not really reloaded. */
export function resetForcedLeaveForTests(): void {
  forced = false;
}

export function isLeaveForced(): boolean {
  return forced;
}

export async function forceLeave(navigate: () => unknown): Promise<void> {
  forced = true;
  try {
    await navigate();
  } finally {
    forced = false;
  }
}

export function forceReload(): void {
  forced = true;
  window.location.reload();
}
