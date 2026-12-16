import type { Cue, CueGroup, LinePosition } from '@/types/api/cues';

/** One thing to show in the list under a count: a single cue, or a group as one chip. */
export interface CountChip {
  key: string;
  /** The cues it stands for: one, or every member of a group, in order. */
  cues: Cue[];
  /** Set for a group chip. */
  group: CueGroup | null;
  lineId: number;
  /** The page of its line, or null when the line is not on a page that can be shown. */
  page: number | null;
}

export interface CellQuery {
  cuesByLine: Record<string, Cue[]>;
  groups: readonly CueGroup[];
  linePositions: Record<string, LinePosition>;
  typeId: number;
  actId: number | null;
  sceneId: number;
}

const byPlaceOnLine = (a: Cue, b: Cue) =>
  (a.line_position ?? 0) - (b.line_position ?? 0) ||
  (a.sort_order ?? 0) - (b.sort_order ?? 0) ||
  a.id - b.id;

/** The chips for one line: its cues of the type, with each group as one chip. */
function chipsForLine(
  lineId: number,
  page: number | null,
  cues: readonly Cue[],
  groups: ReadonlyMap<number, CueGroup>
): CountChip[] {
  const chips: CountChip[] = [];
  const members = new Map<number, Cue[]>();
  for (const cue of [...cues].sort(byPlaceOnLine)) {
    const group = cue.group_id == null ? undefined : groups.get(cue.group_id);
    // A group that cannot be found is shown as its cues, so that the list still adds up.
    if (cue.group_id == null || !group) {
      chips.push({ key: `cue_${cue.id}`, cues: [cue], group: null, lineId, page });
    } else if (members.has(group.id)) {
      members.get(group.id)!.push(cue);
    } else {
      const list = [cue];
      members.set(group.id, list);
      chips.push({ key: `group_${group.id}`, cues: list, group, lineId, page });
    }
  }
  return chips;
}

/**
 * The cues behind one cell of the counts table, in script order. Each group is one chip, so the
 * cues the chips stand for are the cues the cell counts, provided every line has a position.
 *
 * A line without an entry in `linePositions` has an unknown place, so it is left out of the list
 * even though the server still counts its cues.
 */
export function cuesInCell(query: CellQuery): CountChip[] {
  const { cuesByLine, groups, linePositions, typeId, actId, sceneId } = query;
  const groupsById = new Map(groups.map((g) => [g.id, g]));
  const lines: { lineId: number; position: LinePosition; chips: CountChip[] }[] = [];
  for (const [id, cues] of Object.entries(cuesByLine)) {
    const position = linePositions[id];
    if (position?.act_id !== actId || position.scene_id !== sceneId) continue;
    const ofType = cues.filter((c) => c.cue_type_id === typeId);
    if (ofType.length === 0) continue;
    const lineId = Number(id);
    lines.push({
      lineId,
      position,
      chips: chipsForLine(lineId, position.page, ofType, groupsById),
    });
  }
  lines.sort(
    (a, b) =>
      (a.position.page ?? Number.POSITIVE_INFINITY) -
        (b.position.page ?? Number.POSITIVE_INFINITY) ||
      a.position.index - b.position.index ||
      a.lineId - b.lineId
  );
  return lines.flatMap((l) => l.chips);
}

/** How many cues a list of chips stands for. */
export function cueCount(chips: readonly CountChip[]): number {
  return chips.reduce((total, chip) => total + chip.cues.length, 0);
}

/**
 * `cue_counts` from `GET show/cues/stats`: cue type id, then act id, then scene id. A line with
 * no act is under `null` (the JSON key for Python's `None`).
 */
export type CueCounts = Record<string, Record<string, Record<string, number>>>;

/** One cell of the counts table. The server leaves out a count of none. */
export function countFor(
  counts: CueCounts,
  typeId: number,
  actId: number | null,
  sceneId: number
): number {
  return counts[typeId]?.[actId ?? 'null']?.[sceneId] ?? 0;
}
