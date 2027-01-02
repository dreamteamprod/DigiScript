export interface ScriptLinePart {
  id: number | null;
  line_id: number | null;
  part_index: number | null;
  character_id: number | null;
  character_group_id: number | null;
  line_text: string | null;
}

export interface ScriptLine {
  id: number | null;
  act_id: number | null;
  scene_id: number | null;
  page: number | null;
  line_type: number;
  stage_direction_style_id: number | null;
  line_parts: ScriptLinePart[];
}

export interface ScriptRevision {
  id: number;
  script_id: number | null;
  revision: number | null;
  created_at: string | null;
  edited_at: string | null;
  description: string | null;
  previous_revision_id: number | null;
  has_draft?: boolean;
  /** Why the revision can't be used in a live show; empty when it can. */
  live_problems?: ReadinessProblem[];
}

export interface ReadinessProblem {
  pages: number[];
  message: string;
  /** What to do about it on the repair page. Empty if it can't be fixed there. */
  advice: string;
  /** Whether the repair page can fix this. */
  fixable: boolean;
}

/** The problems of one revision, and the pages to save to repair them. */
export interface RepairSummary {
  revision_id: number;
  problems: ReadinessProblem[];
  pages: number[];
  fixable: boolean;
}

export interface RepairPage {
  page: number;
  lines: ScriptLine[];
  /** `n` means the stored order doesn't say that `lines[n]` follows `lines[n - 1]`. */
  breaks: number[];
  /** Lines stored with no page number. */
  unnumbered: number[];
  previous_line: ScriptLine | null;
  next_line: ScriptLine | null;
}

export interface StageDirectionStyle {
  id: number;
  script_id: number | null;
  description: string | null;
  bold: boolean | null;
  italic: boolean | null;
  underline: boolean | null;
  text_format: string | null;
  text_colour: string | null;
  enable_background_colour: boolean | null;
  background_colour: string | null;
}

/** Request body for adding or editing a style. The server reads camelCase, unlike the GET shape. */
export interface StageDirectionStylePayload {
  id?: number;
  description: string;
  bold: boolean;
  italic: boolean;
  underline: boolean;
  textFormat: string;
  textColour: string;
  enableBackgroundColour: boolean;
  backgroundColour: string;
}

export type ScriptCut = number; // NOSONAR

export interface CompiledScript {
  revision_id: number;
  created_at: string | null;
  updated_at: string | null;
  data_path: string | null;
}

export interface PageStatus {
  added: number[];
  updated: number[];
  deleted: number[];
  inserted: number[];
}
