import { describe, it, expect } from 'vitest';
import { countFor, cueCount, cuesInCell, type CueCounts } from './cueCounts';
import type { Cue, CueGroup, LinePosition } from '@/types/api/cues';

function cue(id: number, typeId: number, over: Partial<Cue> = {}): Cue {
  return {
    id,
    cue_type_id: typeId,
    ident: String(id),
    group_id: null,
    sort_order: null,
    line_position: 0,
    ...over,
  };
}

const at = (
  page: number | null,
  index: number,
  act: number | null,
  scene: number
): LinePosition => ({
  page,
  index,
  act_id: act,
  scene_id: scene,
});

// Lines 1 and 2 are in act 1 scene 1; line 3 is act 1 scene 2; line 4 is act 2 scene 3.
const POSITIONS: Record<string, LinePosition> = {
  '1': at(1, 0, 1, 1),
  '2': at(1, 1, 1, 1),
  '3': at(2, 0, 1, 2),
  '4': at(3, 0, 2, 3),
};
const GROUPS: CueGroup[] = [{ id: 9, cue_type_id: 1, label_override: null }];

function query(cuesByLine: Record<string, Cue[]>, over: Record<string, unknown> = {}) {
  return {
    cuesByLine,
    groups: GROUPS,
    linePositions: POSITIONS,
    typeId: 1,
    actId: 1,
    sceneId: 1,
    ...over,
  };
}

describe('cuesInCell', () => {
  it('lists the cues of the type in that act and scene, in script order', () => {
    const chips = cuesInCell(
      query({
        '2': [cue(21, 1)],
        '1': [cue(11, 1), cue(12, 1, { line_position: 1 })],
        '3': [cue(31, 1)],
        '4': [cue(41, 1)],
      })
    );

    expect(chips.map((c) => c.cues[0].id)).toEqual([11, 12, 21]);
    expect(chips.map((c) => c.lineId)).toEqual([1, 1, 2]);
  });

  it('leaves out cues of other types', () => {
    const chips = cuesInCell(query({ '1': [cue(11, 1), cue(12, 2)] }));

    expect(chips.map((c) => c.cues[0].id)).toEqual([11]);
  });

  it('shows a group as one chip, with its members in order', () => {
    const chips = cuesInCell(
      query({
        '1': [
          cue(11, 1, { group_id: 9, sort_order: 2, line_position: 3 }),
          cue(12, 1, { group_id: 9, sort_order: 1, line_position: 3 }),
          cue(10, 1, { line_position: 1 }),
        ],
      })
    );

    expect(chips).toHaveLength(2);
    expect(chips[0]).toMatchObject({ key: 'cue_10', group: null });
    expect(chips[1].group?.id).toBe(9);
    expect(chips[1].cues.map((c) => c.id)).toEqual([12, 11]);
    expect(cueCount(chips)).toBe(3);
  });

  it('keeps cues and groups in their order along the line', () => {
    const chips = cuesInCell(
      query({
        '1': [
          cue(1, 1, { line_position: 5 }),
          cue(2, 1, { group_id: 9, sort_order: 1, line_position: 2 }),
          cue(3, 1, { group_id: 9, sort_order: 2, line_position: 2 }),
        ],
      })
    );

    expect(chips.map((c) => c.key)).toEqual(['group_9', 'cue_1']);
  });

  it('shows the members of a group it cannot find as single cues, so the list still adds up', () => {
    const chips = cuesInCell(
      query({ '1': [cue(11, 1, { group_id: 77 }), cue(12, 1, { group_id: 77 })] })
    );

    expect(chips.map((c) => c.key)).toEqual(['cue_11', 'cue_12']);
    expect(cueCount(chips)).toBe(2);
  });

  it('puts lines that are not on a page last, and still lists them', () => {
    const chips = cuesInCell(
      query(
        { '5': [cue(51, 1)], '1': [cue(11, 1)] },
        { linePositions: { ...POSITIONS, '5': at(null, 0, 1, 1) } }
      )
    );

    expect(chips.map((c) => c.cues[0].id)).toEqual([11, 51]);
    expect(chips[1].page).toBeNull();
  });

  it('leaves out a line with no known position, never treating it as the first line', () => {
    const chips = cuesInCell(query({ '1': [cue(11, 1)], '99': [cue(991, 1)] }));

    expect(chips.map((c) => c.lineId)).toEqual([1]);
  });

  it('can ask about a scene with no act', () => {
    const chips = cuesInCell(
      query(
        { '6': [cue(61, 1)] },
        { linePositions: { '6': at(1, 0, null, 4) }, actId: null, sceneId: 4 }
      )
    );

    expect(chips.map((c) => c.cues[0].id)).toEqual([61]);
  });

  it('is empty for a cell with no cues', () => {
    expect(cuesInCell(query({ '1': [cue(11, 1)] }, { sceneId: 2 }))).toEqual([]);
  });
});

describe('countFor', () => {
  const counts: CueCounts = { '1': { '1': { '1': 12, '2': 14 } }, '2': { null: { '4': 3 } } };

  it('reads a cell, and treats one the server left out as none', () => {
    expect(countFor(counts, 1, 1, 2)).toBe(14);
    expect(countFor(counts, 1, 1, 9)).toBe(0);
    expect(countFor(counts, 7, 1, 1)).toBe(0);
    expect(countFor({}, 1, 1, 1)).toBe(0);
  });

  it('reads a scene with no act', () => {
    expect(countFor(counts, 2, null, 4)).toBe(3);
  });
});

/** What GET show/cues/stats does: one count per cue association, by its line's act and scene. */
function statsFor(cuesByLine: Record<string, Cue[]>, positions: Record<string, LinePosition>) {
  const counts: CueCounts = {};
  for (const [lineId, cues] of Object.entries(cuesByLine)) {
    const position = positions[lineId];
    if (!position) continue;
    for (const c of cues) {
      const byAct = (counts[c.cue_type_id!] ??= {});
      const byScene = (byAct[position.act_id ?? 'null'] ??= {});
      byScene[position.scene_id!] = (byScene[position.scene_id!] ?? 0) + 1;
    }
  }
  return counts;
}

describe('a cell and its list agree', () => {
  it('for every cell, including groups, several types and lines off a page', () => {
    const cuesByLine: Record<string, Cue[]> = {
      '1': [
        cue(1, 1),
        cue(2, 1, { group_id: 9, sort_order: 1, line_position: 2 }),
        cue(3, 1, { group_id: 9, sort_order: 2, line_position: 2 }),
        cue(4, 2),
      ],
      '2': [cue(5, 1), cue(6, 2)],
      '3': [cue(7, 1, { group_id: 9, sort_order: 1 }), cue(8, 1, { group_id: 9, sort_order: 2 })],
      '4': [cue(9, 2), cue(10, 2)],
      '5': [cue(11, 1)],
    };
    const positions = { ...POSITIONS, '5': at(null, 0, 1, 1) };
    const stats = statsFor(cuesByLine, positions);

    let cells = 0;
    for (const typeId of [1, 2]) {
      for (const [actId, sceneId] of [
        [1, 1],
        [1, 2],
        [2, 3],
      ]) {
        const chips = cuesInCell({
          cuesByLine,
          groups: GROUPS,
          linePositions: positions,
          typeId,
          actId,
          sceneId,
        });
        expect(cueCount(chips)).toBe(countFor(stats, typeId, actId, sceneId));
        cells += 1;
      }
    }
    expect(cells).toBe(6);
  });
});
