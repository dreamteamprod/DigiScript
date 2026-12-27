import { walkChain } from './chainUtils';
import type { Act, Scene } from '@/types/api/show';

type LineWithActScene = { act_id: number | null; scene_id: number | null };

/** `entries` up to and including the one with `lastId`, or all of them if it isn't there. */
function upTo<T extends { id: number }>(entries: T[], lastId: number | null | undefined): T[] {
  const end = entries.findIndex((entry) => entry.id === lastId);
  return end === -1 ? entries : entries.slice(0, end + 1);
}

/**
 * The acts a line's act select may offer: the chain starting from the previous line's
 * act (or the show's first act, if there is no previous line), stopping once the next
 * line's own act is reached.
 */
export function computeValidActs(
  acts: Act[],
  previousLine: LineWithActScene | null,
  nextLine: LineWithActScene | null
): Act[] {
  let startAct = acts.find((a) => a.previous_act == null) ?? null;
  if (previousLine) {
    startAct = acts.find((a) => a.id === previousLine.act_id) ?? startAct;
  }
  const chain = walkChain(startAct, (act) => acts.find((a) => a.id === act.next_act));
  return upTo(chain, nextLine?.act_id);
}

/** The scenes a line's scene select may offer, within `actId`. Same traversal shape as {@link computeValidActs}. */
export function computeValidScenes(
  scenes: Scene[],
  actId: number | null,
  previousLine: LineWithActScene | null,
  nextLine: LineWithActScene | null
): Scene[] {
  if (actId == null) return [];
  const actScenes = scenes.filter((s) => s.act === actId);
  let startScene = actScenes.find((s) => s.previous_scene == null) ?? null;
  if (previousLine?.act_id === actId) {
    startScene = actScenes.find((s) => s.id === previousLine.scene_id) ?? startScene;
  }
  const chain = walkChain(startScene, (scene) => actScenes.find((s) => s.id === scene.next_scene));
  return upTo(chain, nextLine?.scene_id);
}
