import { LINE_TYPES } from '@/constants/lineTypes';
import type { ScriptLine } from '@/types/api/script';

export function isWholeLineCut(line: ScriptLine, cuts: readonly (number | null)[]): boolean {
  if (line.line_type === LINE_TYPES.CUE_LINE) {
    return false;
  }

  if (line.line_type === LINE_TYPES.SPACING) {
    return true;
  }

  return line.line_parts.every(
    (linePart) =>
      cuts.includes(linePart.id) ||
      linePart.line_text == null ||
      linePart.line_text.trim().length === 0
  );
}

export default { isWholeLineCut };

/** Whether two lists of cut line part ids hold the same cuts. Order is ignored: it changes
 * when a cut is toggled off and on again, and the server does not guarantee one. Neither
 * list may contain duplicate ids. */
export function sameCuts(a: readonly number[], b: readonly number[]): boolean {
  if (a.length !== b.length) return false;
  const ids = new Set(b);
  return a.every((id) => ids.has(id));
}
