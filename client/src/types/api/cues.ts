import type { EventPosition } from './events';

export interface CueType {
  id: number;
  show_id: number | null;
  prefix: string | null;
  description: string | null;
  colour: string | null;
}

export interface CueGroup {
  id: number;
  cue_type_id: number;
  label_override: string | null;
}

export interface Cue {
  id: number;
  cue_type_id: number | null;
  ident: string | null;
  group_id: number | null;
  sort_order: number | null;
  line_position: number | null;
}

/**
 * Where a line that has cues sits in the current revision's script, from
 * `GET show/cues`. `index` is zero-based within the page, in script order. Lines
 * without an entry have an unknown position (never treat that as "first").
 */
export interface LinePosition {
  page: number | null;
  index: number;
  act_id: number | null;
  scene_id: number | null;
}

/**
 * Records replaced by an edit, as `{ old_id: new_id }`. A cue or group shared with another
 * script revision is forked the first time it is edited, so it gets a new id. Sent in the
 * PATCH responses and in the `LOAD_CUES` message; only forked records appear.
 */
export interface CueReplacements {
  replaced_cues?: Record<string, number>;
  replaced_groups?: Record<string, number>;
}

/** `GET /api/v1/show/cues`. */
export interface CuesResponse extends Partial<EventPosition> {
  cues: Record<string, Cue[]>;
  cue_groups?: CueGroup[];
  line_positions?: Record<string, LinePosition>;
  revision_id?: number;
}

/** The body of a successful cue or cue group change. */
export interface CueChangeResponse extends CueReplacements, Partial<EventPosition> {
  scope?: string | null;
}
