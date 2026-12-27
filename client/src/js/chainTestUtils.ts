import type { Act, Scene } from '@/types/api/show';

/**
 * Makes reading `key` on the entries throw after 100 reads. A walk which never stops is
 * synchronous, so Vitest's timeout couldn't interrupt it.
 */
export function limitReads<T extends object>(entries: T[], key: keyof T): T[] {
  let reads = 0;
  for (const entry of entries) {
    const value = entry[key];
    Object.defineProperty(entry, key, {
      enumerable: true,
      get: () => {
        if (++reads > 100) throw new Error(`the walk of ${String(key)} did not stop`);
        return value;
      },
    });
  }
  return entries;
}

const act = (id: number, next: number | null, previous: number | null): Act => ({
  id,
  show_id: 1,
  name: `Act ${id}`,
  interval_after: false,
  first_scene: null,
  next_act: next,
  previous_act: previous,
});

const scene = (id: number, next: number | null, previous: number | null): Scene => ({
  id,
  show_id: 1,
  act: 1,
  name: `Scene ${id}`,
  next_scene: next,
  previous_scene: previous,
});

/** Acts 1, 2 and 3, where 3 leads back to 2, so the loop doesn't include the start. */
export function loopedActs(): Act[] {
  const acts = [act(1, 2, null), act(2, 3, 1), act(3, 2, 2)];
  return limitReads(acts, 'next_act');
}

/** Scenes 11, 12 and 13 of act 1, where 13 leads back to 12. */
export function loopedScenes(): Scene[] {
  const scenes = [scene(11, 12, null), scene(12, 13, 11), scene(13, 12, 12)];
  return limitReads(scenes, 'next_scene');
}
