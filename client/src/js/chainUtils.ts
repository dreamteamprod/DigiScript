import log from 'loglevel';

/**
 * The entries of an act or scene chain from `start`, each listed once, so that a loop stored
 * in the database ends the walk rather than hanging the page. Matches `walk_chain` on the
 * server.
 */
export function walkChain<T extends { id: number }>(
  start: T | null | undefined,
  next: (entry: T) => T | null | undefined
): T[] {
  const entries: T[] = [];
  const seen = new Set<number>();
  let current = start;
  while (current && !seen.has(current.id)) {
    seen.add(current.id);
    entries.push(current);
    current = next(current);
  }
  if (current) log.warn(`Loop in act/scene chain at id ${current.id}`);
  return entries;
}
