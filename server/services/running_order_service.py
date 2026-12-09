"""
Database side of the running-order engine.

:mod:`utils.show.running_order` is pure; this module loads its inputs from the database
(the persisted chains and every script revision's scene order) and writes its outputs
back (rewritten chains, removal of stranded crew assignments). It is the only place
that writes ``first_act_id`` / ``previous_act_id`` / ``first_scene_id`` /
``previous_scene_id``.

None of the functions here commit: the caller owns the transaction, so that a change is
all-or-nothing.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from digi_server.logger import get_logger
from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptRevision,
)
from models.show import Act, Scene, Show
from models.stage import CrewAssignment
from utils.show.block_computation import (
    assignment_item_key,
    find_affected_crew_assignments,
)
from utils.show.running_order import (
    ActLink,
    ChainSnapshot,
    OrderedAct,
    OrderStructureError,
    PositionError,
    RevisionScript,
    RunningOrder,
    SceneLink,
    ScriptContext,
    Violation,
    insert_act,
    insert_scene,
    order_token,
    plan_scene_act_change,
    rebuild_snapshot,
    remove_items,
    to_ordered,
    validate_change,
    walk_order,
)


# =============================================================================
# Request helpers shared by the act, scene and order endpoints
# =============================================================================


async def notify_order_changed(application, removed_assignments=()) -> None:
    """
    Tell connected clients that the running order changed.

    The act list, scene list and show details (which carries the first act) all hold
    chain pointers, so they are refreshed along with the running order.

    :param application: The Tornado application
    :param removed_assignments: Crew assignments removed by the change; if any, the
        crew assignment list is refreshed too
    """
    for action in (
        "GET_ACT_LIST",
        "GET_SCENE_LIST",
        "GET_RUNNING_ORDER",
        "GET_SHOW_DETAILS",
    ):
        await application.ws_send_to_all("NOOP", action, {})
    if removed_assignments:
        await application.ws_send_to_all("NOOP", "GET_CREW_ASSIGNMENTS", {})


def is_whole_number(value: Any) -> bool:
    """
    Say whether a decoded JSON value is an integer (``true`` / ``false`` are not).

    Ids need this check at the request: SQLite resolves ``"10"`` to row 10, so a
    string id would get past the lookups and fail later.

    :param value: The decoded value
    :returns: Whether it can be used as an id or index
    """
    return isinstance(value, int) and not isinstance(value, bool)


def parse_position(
    data: Dict[str, Any], after_key: str
) -> Tuple[Optional[int], Optional[int]]:
    """
    Read the optional insert position from a request body.

    :param data: The decoded JSON body
    :param after_key: ``after_act_id`` or ``after_scene_id``
    :returns: ``(index, after_id)``; both ``None`` means "at the end"
    :raises PositionError: if a value is not a whole number, or both are given
    """
    values = []
    for key in ("index", after_key):
        value = data.get(key)
        if value is not None and not is_whole_number(value):
            raise PositionError(f"{key} must be a whole number")
        values.append(value)
    if values[0] is not None and values[1] is not None:
        raise PositionError("Give either an index or an item to insert after, not both")
    return values[0], values[1]


# =============================================================================
# Loading
# =============================================================================


def load_snapshot(session: Session, show: Show) -> ChainSnapshot:
    """
    Load the persisted chains of a show.

    :param session: Database session
    :param show: The show
    :returns: A plain-data copy of the chains
    """
    acts = {
        act_id: ActLink(previous, first_scene)
        for act_id, previous, first_scene in session.execute(
            select(Act.id, Act.previous_act_id, Act.first_scene_id).where(
                Act.show_id == show.id
            )
        )
    }
    scenes = {
        scene_id: SceneLink(act_id, previous)
        for scene_id, act_id, previous in session.execute(
            select(Scene.id, Scene.act_id, Scene.previous_scene_id).where(
                or_(Scene.show_id == show.id, Scene.act_id.in_(list(acts)))
            )
        )
    }
    return ChainSnapshot(show.first_act_id, acts, scenes)


def current_token(session: Session, show: Show) -> str:
    """Return the order token of the show's persisted chains."""
    return order_token(load_snapshot(session, show))


LineNode = Tuple[Optional[int], Optional[int], Optional[int], Optional[int]]


def _revision_scene_order(revision_id: int, nodes: Dict[int, LineNode]) -> List[int]:
    """
    Return scene ids in the order a revision's line list first reaches them.

    The list is walked from each head (a line with no previous line, or one whose
    previous line is not in the revision), lowest id first, stopping at loops. A list
    that is not one clean chain is logged, since it can make the script order (and so
    the running-order rules) look different from what the user sees.

    :param revision_id: The revision, for the log message
    :param nodes: line id to ``(previous, next, scene id, page)``
    :returns: The scene ids, each once
    """
    heads = sorted(
        line_id
        for line_id, (previous, _next, _scene, _page) in nodes.items()
        if previous is None or previous not in nodes
    )
    seen: set = set()
    order: List[int] = []
    looped = False
    for head in heads:
        current: Optional[int] = head
        while current is not None and current in nodes:
            if current in seen:
                looped = True
                break
            seen.add(current)
            scene_id = nodes[current][2]
            if scene_id is not None and scene_id not in order:
                order.append(scene_id)
            current = nodes[current][1]
    if nodes and (len(heads) != 1 or looped or len(seen) != len(nodes)):
        get_logger().warning(
            f"Script revision {revision_id} line list is not one chain "
            f"({len(heads)} heads, loop: {looped}, "
            f"{len(nodes) - len(seen)} lines not reached)"
        )
    return order


def _scene_pages(nodes: Dict[int, LineNode]) -> Dict[int, Tuple[int, int]]:
    """Return scene id to ``(first page, last page)`` over a revision's lines."""
    pages: Dict[int, Tuple[Optional[int], Optional[int]]] = {}
    for _previous, _next, scene_id, page in nodes.values():
        if scene_id is None:
            continue
        low, high = pages.get(scene_id, (page, page))
        if page is not None:
            low = page if low is None else min(low, page)
            high = page if high is None else max(high, page)
        pages[scene_id] = (low, high)
    return {k: v for k, v in pages.items() if v[0] is not None}


def load_script_context(session: Session, show: Show) -> ScriptContext:
    """
    Load what every script revision says about scene order.

    :param session: Database session
    :param show: The show
    :returns: The script context (empty if the show has no script lines)
    """
    scripts = session.scalars(select(Script).where(Script.show_id == show.id)).all()
    revisions = (
        session.scalars(
            select(ScriptRevision)
            .where(ScriptRevision.script_id.in_([s.id for s in scripts]))
            .order_by(ScriptRevision.id)
        ).all()
        if scripts
        else []
    )
    if not revisions:
        return ScriptContext.empty()

    nodes_by_revision: Dict[int, Dict[int, LineNode]] = {r.id: {} for r in revisions}
    rows = session.execute(
        select(
            ScriptLineRevisionAssociation.revision_id,
            ScriptLineRevisionAssociation.line_id,
            ScriptLineRevisionAssociation.previous_line_id,
            ScriptLineRevisionAssociation.next_line_id,
            ScriptLine.scene_id,
            ScriptLine.page,
        )
        .join(ScriptLine, ScriptLine.id == ScriptLineRevisionAssociation.line_id)
        .where(ScriptLineRevisionAssociation.revision_id.in_([r.id for r in revisions]))
    )
    for revision_id, line_id, previous, next_line, scene_id, page in rows:
        nodes_by_revision[revision_id][line_id] = (previous, next_line, scene_id, page)

    revision_scripts = [
        RevisionScript(
            id=revision.id,
            number=revision.revision,
            scene_order=tuple(
                _revision_scene_order(revision.id, nodes_by_revision[revision.id])
            ),
            pages=_scene_pages(nodes_by_revision[revision.id]),
        )
        for revision in revisions
    ]
    current = next((s.current_revision for s in scripts if s.current_revision), None)
    return ScriptContext(revision_scripts, current)


def build_order_payload(
    snapshot: ChainSnapshot, order: RunningOrder, context: ScriptContext
) -> Dict[str, Any]:
    """
    Build the ``GET /api/v1/show/order`` payload.

    :param snapshot: The persisted chains
    :param order: The walk of *snapshot*
    :param context: The script context
    :returns: ``acts``, ``not_in_order``, ``token`` and ``disagreements``
    """
    payload = order.to_payload()
    payload["token"] = order_token(snapshot)
    payload["disagreements"] = [
        d.to_dict() for d in context.disagreements(order.flat_scenes())
    ]
    return payload


def get_order_payload(session: Session, show: Show) -> Dict[str, Any]:
    """Load the show's running order and return the ``GET show/order`` payload."""
    snapshot = load_snapshot(session, show)
    return build_order_payload(
        snapshot, walk_order(snapshot), load_script_context(session, show)
    )


# =============================================================================
# Draft hook
# =============================================================================

DraftCheck = Callable[[Session, Show], Optional[Dict[str, Any]]]

#: Checks that can refuse an order change because the script is being edited. Each
#: returns ``None`` to allow the change, or details (possibly empty) of the blocking
#: draft. PR 3 of the Acts & Scenes redesign (delete impact and draft status) registers
#: the script draft check here; until then nothing blocks.
DRAFT_CHECKS: List[DraftCheck] = []


def check_script_draft(session: Session, show: Show) -> Optional[Dict[str, Any]]:
    """
    Ask every registered draft check whether the script has an active draft.

    Callers answer ``409`` with ``{"reason": "draft", ...}`` when this returns a value,
    so a check can be registered without changing any endpoint.

    :param session: Database session
    :param show: The show
    :returns: ``None`` when changes are allowed, otherwise details of the blocking draft
    """
    for check in DRAFT_CHECKS:
        details = check(session, show)
        if details is not None:
            return details
    return None


# =============================================================================
# Writing
# =============================================================================


def serialise_assignment(assignment: CrewAssignment, reason: str) -> Dict[str, Any]:
    """
    Describe a removed crew assignment for the API.

    :param assignment: The assignment (set/strike, item, scene, crew member)
    :param reason: why its item was affected: ``scene_moved`` or ``block_changed``
    :returns: The JSON-serialisable description
    """
    item_type, item_id = assignment_item_key(assignment)
    item = assignment.prop if item_type == "prop" else assignment.scenery
    scene = assignment.scene
    crew = assignment.crew
    return {
        "id": assignment.id,
        "assignment_type": assignment.assignment_type,
        "item_type": item_type,
        "item_id": item_id,
        "item_name": item.name if item else None,
        "scene_id": assignment.scene_id,
        "scene_name": scene.name if scene else None,
        "act_id": scene.act_id if scene else None,
        "act_name": scene.act.name if scene and scene.act else None,
        "reason": reason,
        "crew_id": assignment.crew_id,
        "crew_name": " ".join(
            part for part in (crew.first_name, crew.last_name) if part
        )
        if crew
        else None,
    }


class ChainRewriteError(RuntimeError):
    """The chains could not be written as the engine computed them.

    This means an invariant was broken (a row vanished mid-change, or the rewritten
    chains do not walk back to the requested order). :func:`commit_order` logs it with
    the show id.
    """


def write_chains(session: Session, show: Show, new: ChainSnapshot) -> None:
    """
    Write the differences between the database and *new* to the chain columns.

    :param session: Database session
    :param show: The show
    :param new: The chains to persist
    :raises ChainRewriteError: if an act or scene in *new* no longer exists
    """
    show.first_act_id = new.first_act_id
    for act_id, link in new.acts.items():
        act = session.get(Act, act_id)
        if act is None:
            raise ChainRewriteError(f"Act {act_id} vanished while rewriting the order")
        if act.previous_act_id != link.previous_act_id:
            act.previous_act_id = link.previous_act_id
        if act.first_scene_id != link.first_scene_id:
            act.first_scene_id = link.first_scene_id
    for scene_id, link in new.scenes.items():
        scene = session.get(Scene, scene_id)
        if scene is None:
            raise ChainRewriteError(
                f"Scene {scene_id} vanished while rewriting the order"
            )
        if scene.act_id != link.act_id:
            scene.act_id = link.act_id
        if scene.previous_scene_id != link.previous_scene_id:
            scene.previous_scene_id = link.previous_scene_id
    session.flush()


def commit_order(
    session: Session,
    show: Show,
    old: ChainSnapshot,
    ordered: List[OrderedAct],
    removed_acts: Iterable[int] = (),
    removed_scenes: Iterable[int] = (),
    append_to_detached: Optional[Dict[int, List[int]]] = None,
    reassign_acts: Optional[Dict[int, int]] = None,
) -> List[Dict[str, Any]]:
    """
    Persist a new running order inside the caller's transaction.

    Rewrites the chains from *ordered*, checks that they walk back to *ordered*, removes
    the crew assignments the new order strands (each is logged), writes the chains,
    and then expires the session (``session.expire_all()``) so ORM relationships reload
    from the new pointers. Nothing is committed here.

    :param session: Database session
    :param show: The show
    :param old: The chains before the change
    :param ordered: The complete new in-order structure
    :param removed_acts: Acts about to be deleted by the caller (with their scenes)
    :param removed_scenes: Scenes about to be deleted by the caller
    :param append_to_detached: Scenes to add to the end of acts that are not in the
        order (act id to scene ids)
    :param reassign_acts: Scenes that change act without being listed in *ordered*
        (scene id to new act id); they stay out of the order
    :returns: A description of each crew assignment removed
    :raises OrderStructureError: if *ordered* or a side input is not a legal
        arrangement of the show's items
    :raises ChainRewriteError: if the rewritten chains do not walk back to *ordered*,
        or a row vanished while writing
    """
    removed_acts, removed_scenes = list(removed_acts), list(removed_scenes)
    try:
        new = rebuild_snapshot(
            old,
            ordered,
            removed_acts,
            removed_scenes,
            append_to_detached,
            reassign_acts,
        )
        walked = walk_order(new)
        expected = [(a.id, list(a.scenes)) for a in ordered]
        if [(a.id, list(a.scenes)) for a in walked.acts] != expected:
            raise ChainRewriteError(
                "Rewritten chains do not reproduce the requested order"
            )
        gone_scenes = set(removed_scenes) | {
            s for s, link in old.scenes.items() if link.act_id in set(removed_acts)
        }
        affected = find_affected_crew_assignments(
            session, show, walk_order(old).acts, ordered, ignore_scene_ids=gone_scenes
        )
        removed = [serialise_assignment(a, reason) for a, reason in affected]
        write_chains(session, show, new)
    except (OrderStructureError, ChainRewriteError):
        get_logger().error(
            f"Running order rewrite failed for show {show.id}", exc_info=True
        )
        raise
    for assignment, reason in affected:
        item_type, item_id = assignment_item_key(assignment)
        get_logger().info(
            f"Removing crew assignment {assignment.id} ({assignment.assignment_type} "
            f"of {item_type} {item_id} by crew {assignment.crew_id} on scene "
            f"{assignment.scene_id}) of show {show.id}: {reason}"
        )
        session.delete(assignment)
    session.flush()
    session.expire_all()
    return removed


# =============================================================================
# Judging a change
# =============================================================================


class ChangeRefused(Exception):
    """A change was refused by the running-order rules.

    :param violations: the violations, at least one
    """

    def __init__(self, violations: List[Violation]):
        super().__init__("The change is not allowed by the running-order rules")
        self.violations = violations


class DraftBlocked(Exception):
    """A change was refused because the script has an active draft.

    :param details: whatever :func:`check_script_draft` reported
    """

    def __init__(self, details: Dict[str, Any]):
        super().__init__("The script has an active draft")
        self.details = details


def apply_validated_change(
    session: Session,
    show: Show,
    snapshot: ChainSnapshot,
    ordered: List[OrderedAct],
    removed_acts: Iterable[int] = (),
    removed_scenes: Iterable[int] = (),
    append_to_detached: Optional[Dict[int, List[int]]] = None,
    reassign_acts: Optional[Dict[int, int]] = None,
    context: Optional[ScriptContext] = None,
) -> List[Dict[str, Any]]:
    """
    Judge a change against the script rules and, if allowed, persist it.

    The rules are checked first, then the draft hook, so a change that breaks the rules
    is reported as such even while a draft is active.

    :param session: Database session
    :param show: The show
    :param snapshot: The chains before the change
    :param ordered: The complete new in-order structure
    :param removed_acts: Acts about to be deleted by the caller (with their scenes)
    :param removed_scenes: Scenes about to be deleted by the caller
    :param append_to_detached: See :func:`commit_order`
    :param reassign_acts: See :func:`commit_order`; validated as changes of act too
    :param context: The script context, if the caller already loaded it
    :returns: The crew assignments removed
    :raises ChangeRefused: if the rules refuse the change
    :raises DraftBlocked: if the script has an active draft
    """
    violations = validate_change(
        to_ordered(walk_order(snapshot)),
        ordered,
        {sid: link.act_id for sid, link in snapshot.scenes.items()},
        context if context is not None else load_script_context(session, show),
        reassign_acts,
    )
    if violations:
        raise ChangeRefused(violations)
    blocking = check_script_draft(session, show)
    if blocking is not None:
        raise DraftBlocked(blocking)
    return commit_order(
        session,
        show,
        snapshot,
        ordered,
        removed_acts=removed_acts,
        removed_scenes=removed_scenes,
        append_to_detached=append_to_detached,
        reassign_acts=reassign_acts,
    )


# =============================================================================
# Changes made by the act and scene endpoints
# =============================================================================

#: Stand-in id used to check an insert position before the new row exists.
_NEW_ITEM = -1


def add_act_to_order(
    session: Session,
    show: Show,
    act: Act,
    index: Optional[int] = None,
    after_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Add a new act to the session and place it in the running order.

    The position is checked before anything is written. Adding never strands a crew
    assignment and never breaks the script rules, so it is not judged.

    :param session: Database session
    :param show: The show
    :param act: The new, unsaved act
    :param index: Zero based position (clamped to the end)
    :param after_id: Place it straight after this in-order act
    :returns: The crew assignments removed (always empty)
    :raises PositionError: if the position is invalid (nothing is written)
    """
    current = to_ordered(walk_order(load_snapshot(session, show)))
    insert_act(current, _NEW_ITEM, index, after_id)
    session.add(act)
    session.flush()
    snapshot = load_snapshot(session, show)
    ordered = insert_act(to_ordered(walk_order(snapshot)), act.id, index, after_id)
    return commit_order(session, show, snapshot, ordered)


def add_scene_to_order(
    session: Session,
    show: Show,
    scene: Scene,
    index: Optional[int] = None,
    after_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Add a new scene to the session and place it in its act.

    If the act is not in the running order the scene joins the end of the act's own
    chain and stays out of the order with it; a position cannot be given then. The
    position is checked before anything is written. Adding is not judged (see
    :func:`add_act_to_order`).

    :param session: Database session
    :param show: The show
    :param scene: The new, unsaved scene (with its ``act_id`` set)
    :param index: Zero based position within the act (clamped to the end)
    :param after_id: Place it straight after this scene of the same act
    :returns: The crew assignments removed (always empty)
    :raises PositionError: if the position is invalid (nothing is written)
    """
    current = walk_order(load_snapshot(session, show))
    detached = scene.act_id in current.not_in_order_acts
    if detached and (index is not None or after_id is not None):
        raise PositionError(
            "The act is not in the running order, so its new scene cannot be given "
            "a position"
        )
    if not detached:
        insert_scene(to_ordered(current), scene.act_id, _NEW_ITEM, index, after_id)
    session.add(scene)
    session.flush()
    snapshot = load_snapshot(session, show)
    ordered = to_ordered(walk_order(snapshot))
    if detached:
        return commit_order(
            session,
            show,
            snapshot,
            ordered,
            append_to_detached={scene.act_id: [scene.id]},
        )
    ordered = insert_scene(ordered, scene.act_id, scene.id, index, after_id)
    return commit_order(session, show, snapshot, ordered)


def remove_from_order(
    session: Session,
    show: Show,
    act_ids: Iterable[int] = (),
    scene_ids: Iterable[int] = (),
) -> List[Dict[str, Any]]:
    """
    Rewrite the order without some acts (and their scenes) and scenes.

    Call it before deleting the rows, in the same transaction: the order is joined up
    around the removed items, and the next act or scene becomes first if a first one
    is removed. The change is judged by the script rules and the draft hook.

    :param session: Database session
    :param show: The show
    :param act_ids: Acts about to be deleted
    :param scene_ids: Scenes about to be deleted
    :returns: The crew assignments removed
    :raises ChangeRefused: if the rules refuse the change
    :raises DraftBlocked: if the script has an active draft
    """
    act_ids, scene_ids = list(act_ids), list(scene_ids)
    snapshot = load_snapshot(session, show)
    ordered = remove_items(
        to_ordered(walk_order(snapshot)), act_ids=act_ids, scene_ids=scene_ids
    )
    return apply_validated_change(
        session,
        show,
        snapshot,
        ordered,
        removed_acts=act_ids,
        removed_scenes=scene_ids,
    )


def change_scene_act(
    session: Session, show: Show, scene_id: int, act_id: int
) -> List[Dict[str, Any]]:
    """
    Move a scene to another act, rewriting both acts' chains together.

    See :func:`utils.show.running_order.plan_scene_act_change` for where it goes. The
    change is judged by the script rules (a scene in the script cannot change act) and
    the draft hook.

    :param session: Database session
    :param show: The show
    :param scene_id: The scene
    :param act_id: Its new act (in this show)
    :returns: The crew assignments removed
    :raises ChangeRefused: if the rules refuse the change
    :raises DraftBlocked: if the script has an active draft
    """
    snapshot = load_snapshot(session, show)
    ordered, reassign, detached = plan_scene_act_change(
        walk_order(snapshot), scene_id, act_id
    )
    return apply_validated_change(
        session,
        show,
        snapshot,
        ordered,
        reassign_acts=reassign,
        append_to_detached=detached,
    )


def move_scene_to_front(
    session: Session, show: Show, act_id: int, scene_id: int
) -> List[Dict[str, Any]]:
    """
    Make a scene the first scene of its act by moving it to the front.

    The change is judged by the script rules and the draft hook.

    :param session: Database session
    :param show: The show
    :param act_id: The act
    :param scene_id: A scene of that act
    :returns: The crew assignments removed
    :raises PositionError: if the act, or the scene, is not in the running order
    :raises ChangeRefused: if the rules refuse the change
    :raises DraftBlocked: if the script has an active draft
    """
    snapshot = load_snapshot(session, show)
    ordered = to_ordered(walk_order(snapshot))
    target = next((a for a in ordered if a.id == act_id), None)
    if target is None:
        raise PositionError("Act is not in the running order")
    if scene_id not in target.scenes:
        raise PositionError("Scene is not in the running order")
    target.scenes.remove(scene_id)
    target.scenes.insert(0, scene_id)
    return apply_validated_change(session, show, snapshot, ordered)
