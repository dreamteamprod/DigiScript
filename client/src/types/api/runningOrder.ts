/** Shapes of the running-order endpoints (`/api/v1/show/order`). */

export interface RunningOrderAct {
  id: number;
  scenes: number[];
}

export interface RunningOrderDisagreement {
  /** Scene listed first. */
  first_scene_id: number;
  /** Scene listed later, which the script requires earlier. */
  second_scene_id: number;
  source: 'current' | 'other_revision';
  revision_ids: number[];
}

export interface RunningOrder {
  acts: RunningOrderAct[];
  not_in_order: { acts: number[]; scenes: number[] };
  token: string;
  disagreements: RunningOrderDisagreement[];
}

export interface RemovedCrewAssignment {
  id: number;
  assignment_type: 'set' | 'strike';
  item_type: 'prop' | 'scenery';
  item_id: number;
  item_name: string | null;
  scene_id: number;
  scene_name: string | null;
  act_id: number | null;
  act_name: string | null;
  /**
   * Why its item was affected (an affected item loses every crew assignment it has):
   * `scene_moved` when the item is allocated to a scene that moved (including a change
   * of act), `block_changed` when the item's blocks are not the same after the change.
   */
  reason: 'scene_moved' | 'block_changed';
  crew_id: number;
  crew_name: string | null;
}

/**
 * Fields added to a successful response of every act/scene endpoint that can change
 * the order: act/scene `POST`, scene `PATCH`, act/scene `DELETE` and
 * `POST /api/v1/show/act/first_scene`.
 */
export interface RunningOrderChangeResult {
  message: string;
  /** The order token after the change. */
  token: string;
  /** Always empty for adds. */
  removed_crew_assignments: RemovedCrewAssignment[];
}

/** Response of act/scene `POST`, which also returns the new item's id. */
export interface RunningOrderAddResult extends RunningOrderChangeResult {
  id: number;
}

/** Body of `PUT /api/v1/show/order`. */
export interface RunningOrderUpdate {
  token: string;
  acts: RunningOrderAct[];
}

/** Response of a successful `PUT /api/v1/show/order`. */
export interface RunningOrderUpdated extends RunningOrder {
  message: string;
  removed_crew_assignments: RemovedCrewAssignment[];
}

export interface PageRange {
  revision_id: number;
  first: number;
  last: number;
}

export type RunningOrderRefusalReason = 'script_order' | 'change_of_act' | 'other_revision';

export interface RunningOrderViolation {
  kind: RunningOrderRefusalReason;
  scene_ids: number[];
  /** `script_order` / `other_revision`: the scene the script needs first. */
  required_earlier?: number;
  /** `script_order` / `other_revision`: the scene the script needs second. */
  required_later?: number;
  /** `change_of_act` only. */
  from_act_id?: number;
  to_act_id?: number;
  revision_ids?: number[];
  revisions?: { id: number; revision: number | null }[];
  pages: Record<string, PageRange | null>;
}

/** 409 body when a PUT / POST / PATCH / DELETE is refused. */
export type RunningOrderRefusal =
  | {
      reason: RunningOrderRefusalReason;
      message: string;
      details: RunningOrderViolation;
      violations: RunningOrderViolation[];
    }
  | { reason: 'stale'; message: string; latest: RunningOrder }
  | { reason: 'draft'; message: string; details: BlockingDraftStatus }
  /** `POST /api/v1/show/order/add` only: the new disagreements the item would create. */
  | {
      reason: 'no_clean_position';
      message: string;
      details: { conflicts: RunningOrderConflict[] };
    };

/** 400 body when a PUT is malformed. */
export interface RunningOrderMalformed {
  reason: 'malformed';
  message: string;
  details: {
    unknown?: Record<string, number[]>;
    duplicates?: Record<string, number[]>;
    missing?: Record<string, number[]>;
  };
}

/**
 * 400 body of `POST /api/v1/show/order/add` when the item is unknown, already in the
 * order, or a scene whose act is not in the order.
 */
export interface RunningOrderInvalidItem {
  reason: 'invalid_item';
  message: string;
  details: Record<string, never>;
}

/**
 * Why an item is where it is in a suggestion:
 * - `in_order`: was in the order and keeps its place relative to the others that were;
 * - `moved`: was in the order and the suggestion moves it;
 * - `added_script`: was not in the order; placed where the script puts it;
 * - `added_created`: was not in the order and has no script lines; placed by creation
 *   order and links.
 */
export type SuggestedStatus = 'in_order' | 'moved' | 'added_script' | 'added_created';

/** A clean suggestion: send the ids back with the token to `PUT /api/v1/show/order`. */
export interface SuggestedRunningOrderClean {
  token: string;
  /** Never present; lets callers branch on `suggestion === null`. */
  suggestion?: undefined;
  acts: {
    id: number;
    status: SuggestedStatus;
    /** First page of the act's scenes in the script, if any. */
    page: number | null;
    scenes: { id: number; status: SuggestedStatus; page: number | null }[];
  }[];
}

export interface RunningOrderConflict {
  /** The pair as the order lists it. */
  scene_ids: [number, number];
  /** Each scene's act. */
  act_ids: [number, number];
  required_earlier: number;
  required_later: number;
  source: 'current' | 'other_revision';
  revision_ids: number[];
  revisions: { id: number; revision: number | null }[];
  pages: Record<string, PageRange | null>;
}

/** Returned instead of a suggestion when no order avoids every disagreement. */
export interface SuggestedRunningOrderNone {
  token: string;
  suggestion: null;
  reason: 'no_clean_order';
  conflicts: RunningOrderConflict[];
}

/** Response of `GET /api/v1/show/order/suggestion`. */
export type SuggestedRunningOrder = SuggestedRunningOrderClean | SuggestedRunningOrderNone;

/** Lines, pages and cues of a scene (or act) in one script revision. */
export interface RevisionLineFigures {
  revision_id: number;
  revision: number | null;
  current: boolean;
  /** Every line, cut lines and every line type included. */
  lines: number;
  first_page: number | null;
  last_page: number | null;
  cues: number;
}

export interface AllocationCounts {
  mics: number;
  props: number;
  scenery: number;
  crew: number;
}

export interface ScriptRevisionSummary {
  id: number;
  revision: number | null;
  description: string | null;
  current: boolean;
}

/**
 * Response of `GET /api/v1/show/order/stats`. A scene lists only revisions with lines
 * in it, current first: empty means "No script lines yet"; non-empty without a
 * `current` entry means "No lines in this revision".
 */
export interface RunningOrderStats {
  current_revision_id: number | null;
  /** Current revision first, then the others, newest first. */
  revisions: ScriptRevisionSummary[];
  scenes: {
    id: number;
    act_id: number | null;
    revisions: RevisionLineFigures[];
    allocations: AllocationCounts;
  }[];
  acts: { id: number; interval_records: number }[];
}

/** Script draft status (`GET /api/v1/show/script/draft_status`, WS `GET_SCRIPT_DRAFT_STATUS`). */
export interface ScriptDraftStatus {
  /** `draft`: unsaved changes on some revision; `editing`: someone has the editor open. */
  state: 'none' | 'editing' | 'draft';
  revision_ids: number[];
}

interface DeleteImpactBase {
  id: number;
  name: string | null;
  current_revision_id: number | null;
  /** Per revision, current first; only revisions with lines. */
  revisions: RevisionLineFigures[];
  allocations: AllocationCounts;
  /** Crew assignments on other scenes the delete removes. */
  stranded_crew_assignments: RemovedCrewAssignment[];
  /** Non-null when a script draft blocks the delete. */
  draft: BlockingDraftStatus | null;
  /** Send back as `fingerprint` on DELETE. */
  fingerprint: string;
}

/** Response of `GET /api/v1/show/scene/impact?id=`. */
export interface SceneDeleteImpact extends DeleteImpactBase {
  kind: 'scene';
  act_id: number | null;
  act_name: string | null;
}

/** Response of `GET /api/v1/show/act/impact?id=`; `revisions` are totals for the act. */
export interface ActDeleteImpact extends DeleteImpactBase {
  kind: 'act';
  /** In running order, then scenes not in the order. */
  scenes: {
    id: number;
    name: string | null;
    revisions: RevisionLineFigures[];
    allocations: AllocationCounts;
  }[];
  /** Lines filed under the act with no scene of it. */
  lines_without_scene: RevisionLineFigures[];
  interval_records: number;
}

export type DeleteImpact = SceneDeleteImpact | ActDeleteImpact;

/** Response of a successful `DELETE /api/v1/show/act|scene?id=[&fingerprint=]`. */
export interface DeleteResult extends RunningOrderChangeResult {
  /** What was deleted (the impact at the time of the delete). */
  deleted: DeleteImpact;
}

/** 409 body when the impact changed since the client fetched it. */
export interface DeleteImpactChanged {
  reason: 'impact_changed';
  message: string;
  impact: DeleteImpact;
}

/** A draft status that blocks order changes and deletes. */
export type BlockingDraftStatus = ScriptDraftStatus & { state: 'editing' | 'draft' };

/** 409 body when a revision's line list needs repair before anything can be deleted. */
export interface DeleteBrokenScript {
  reason: 'broken_script';
  message: string;
  details: { revision_ids: number[] };
}

/**
 * The JSON bodies a refused `DELETE /api/v1/show/act|scene` can have. A live session
 * also answers 409, but its body is not JSON.
 */
export type DeleteRefusal =
  | Extract<RunningOrderRefusal, { reason: RunningOrderRefusalReason | 'draft' }>
  | DeleteImpactChanged
  | DeleteBrokenScript;

/** Body of `POST /api/v1/show/order/add`: exactly one of `act_id` / `scene_id`. */
export type AddToRunningOrder =
  | { token: string; act_id: number; scene_id?: never }
  | { token: string; scene_id: number; act_id?: never };
