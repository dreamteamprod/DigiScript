import { LINE_TYPES } from '@/constants/lineTypes';
import { isWholeLineCut } from '@/js/scriptUtils';
import type { ScriptLine } from '@/types/api/script';

function checkIsUntaggedStageDirection(line: ScriptLine): boolean {
  return (
    line.line_type === LINE_TYPES.STAGE_DIRECTION &&
    line.line_parts[0]?.character_id == null &&
    line.line_parts[0]?.character_group_id == null
  );
}

/**
 * The nearest page with lines before (`step` -1) or after (`step` 1) page `from`, no
 * further than page `lastPage`; null if there is none. Page numbers can have gaps:
 * deleting a scene leaves its pages empty, and the script may start after page 1.
 */
export function findPageWithLines(
  from: number,
  step: 1 | -1,
  lastPage: number,
  getPage: (page: number) => ScriptLine[]
): number | null {
  for (let page = from + step; page >= 1 && page <= lastPage; page += step) {
    if (getPage(page).length > 0) return page;
  }
  return null;
}

/** The last line on any page before `page`, or null. */
export function lastLineBefore(
  page: number,
  getPage: (page: number) => ScriptLine[]
): ScriptLine | null {
  const previousPage = findPageWithLines(page, -1, page, getPage);
  return previousPage == null ? null : (getPage(previousPage).at(-1) ?? null);
}

export function getPreviousLineAcrossPages(
  current: ScriptLine,
  getPage: (page: number) => ScriptLine[]
): ScriptLine | null {
  const page = getPage(current.page ?? 0);
  const idx = page.indexOf(current);
  if (idx > 0) return page[idx - 1];
  return lastLineBefore(current.page ?? 0, getPage);
}

function needsActSceneLabel(
  line: ScriptLine,
  previousLine: ScriptLine | null,
  cuts: (number | null)[],
  getPage: (page: number) => ScriptLine[]
): boolean {
  let prev: ScriptLine | null = previousLine;
  while (prev != null && isWholeLineCut(prev, cuts)) {
    prev = getPreviousLineAcrossPages(prev, getPage);
  }
  if (prev == null) return true;
  return !(prev.act_id === line.act_id && prev.scene_id === line.scene_id);
}

export function useScriptNavigation() {
  function needsHeadings(
    line: ScriptLine,
    previousLine: ScriptLine | null,
    cuts: (number | null)[],
    getPage: (page: number) => ScriptLine[]
  ): boolean[] {
    let prev: ScriptLine | null = previousLine;
    while (prev != null && (checkIsUntaggedStageDirection(prev) || isWholeLineCut(prev, cuts))) {
      prev = getPreviousLineAcrossPages(prev, getPage);
    }

    return line.line_parts.map((part) => {
      if (prev?.line_parts.length !== line.line_parts.length) return true;
      if (prev.act_id !== line.act_id || prev.scene_id !== line.scene_id) return true;
      const match = prev.line_parts.find((p) => p.part_index === part.part_index);
      if (!match) return true;
      return !(
        match.character_id === part.character_id &&
        match.character_group_id === part.character_group_id
      );
    });
  }

  return { needsHeadings, needsActSceneLabel, checkIsUntaggedStageDirection };
}
