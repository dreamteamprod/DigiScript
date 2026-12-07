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

from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptRevision,
)
from models.show import Act, Scene, Show
from models.stage import CrewAssignment
from utils.show.block_computation import find_affected_crew_assignments
from utils.show.running_order import (
    ActLink,
    ChainSnapshot,
    OrderedAct,
    RevisionScript,
    RunningOrder,
    SceneLink,
    ScriptContext,
    order_token,
    rebuild_snapshot,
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


def parse_position(
    data: Dict[str, Any], after_key: str
) -> Tuple[Optional[int], Optional[int]]:
    """
    Read the optional insert position from a request body.

    :param data: The decoded JSON body
    :param after_key: ``after_act_id`` or ``after_scene_id``
    :returns: ``(index, after_id)``; both ``None`` means "at the end"
    :raises ValueError: if a value is not a whole number
    """
    values = []
    for key in ("index", after_key):
        value = data.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int)
        ):
            raise ValueError(f"{key} must be a whole number")
        values.append(value)
    return values[0], values[1]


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


def _revision_scene_order(
    nodes: Dict[int, Tuple[Optional[int], Optional[int], Optional[int], Optional[int]]],
) -> List[int]:
    """Return scene ids in the order a revision's line list first reaches them."""
    heads = sorted(
        line_id
        for line_id, (previous, _next, _scene, _page) in nodes.items()
        if previous is None or previous not in nodes
    )
    seen: set = set()
    order: List[int] = []
    for head in heads:
        current: Optional[int] = head
        while current is not None and current in nodes and current not in seen:
            seen.add(current)
            scene_id = nodes[current][2]
            if scene_id is not None and scene_id not in order:
                order.append(scene_id)
            current = nodes[current][1]
    return order


def load_script_context(session: Session, show: Show) -> ScriptContext:
    """
    Load what every script revision says about scene order.

    :param session: Database session
    :param show: The show
    :returns: The script context (empty if the show has no script lines)
    """
    scripts = session.scalars(select(Script).where(Script.show_id == show.id)).all()
    if not scripts:
        return ScriptContext.empty()

    revisions = session.scalars(
        select(ScriptRevision)
        .where(ScriptRevision.script_id.in_([s.id for s in scripts]))
        .order_by(ScriptRevision.id)
    ).all()
    if not revisions:
        return ScriptContext.empty()

    nodes_by_revision: Dict[int, Dict[int, Tuple]] = {r.id: {} for r in revisions}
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

    revision_scripts: List[RevisionScript] = []
    for revision in revisions:
        nodes = nodes_by_revision[revision.id]
        pages: Dict[int, Tuple[int, int]] = {}
        for _previous, _next, scene_id, page in nodes.values():
            if scene_id is None:
                continue
            low, high = pages.get(scene_id, (page, page))
            if page is not None:
                low = page if low is None else min(low, page)
                high = page if high is None else max(high, page)
            pages[scene_id] = (low, high)
        revision_scripts.append(
            RevisionScript(
                id=revision.id,
                number=revision.revision,
                scene_order=tuple(_revision_scene_order(nodes)),
                pages={k: v for k, v in pages.items() if v[0] is not None},
            )
        )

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


DraftCheck = Callable[[Session, Show], Optional[Dict[str, Any]]]

#: Checks that can refuse an order change because the script is being edited. Each
#: returns ``None`` to allow the change, or details of the blocking draft. The draft
#: status work registers its check here; until then nothing blocks.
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
        if details:
            return details
    return None


def serialise_assignment(assignment: CrewAssignment, reason: str) -> Dict[str, Any]:
    """
    Describe a removed crew assignment for the API.

    :param assignment: The assignment (set/strike, item, scene, crew member)
    :param reason: ``scene_moved``, ``not_on_boundary`` or ``block_changed``
    :returns: The JSON-serialisable description
    """
    item = assignment.prop if assignment.prop_id is not None else assignment.scenery
    scene = assignment.scene
    crew = assignment.crew
    return {
        "id": assignment.id,
        "assignment_type": assignment.assignment_type,
        "item_type": "prop" if assignment.prop_id is not None else "scenery",
        "item_id": assignment.prop_id
        if assignment.prop_id is not None
        else assignment.scenery_id,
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


def write_chains(session: Session, show: Show, new: ChainSnapshot) -> None:
    """
    Write the differences between the database and *new* to the chain columns.

    :param session: Database session
    :param show: The show
    :param new: The chains to persist
    """
    show.first_act_id = new.first_act_id
    for act_id, link in new.acts.items():
        act = session.get(Act, act_id)
        if act is None:
            continue
        if act.previous_act_id != link.previous_act_id:
            act.previous_act_id = link.previous_act_id
        if act.first_scene_id != link.first_scene_id:
            act.first_scene_id = link.first_scene_id
    for scene_id, link in new.scenes.items():
        scene = session.get(Scene, scene_id)
        if scene is None:
            continue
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

    Rewrites the chains from *ordered*, then removes any crew assignments the new order
    strands. Nothing is committed here.

    :param session: Database session
    :param show: The show
    :param old: The chains before the change
    :param ordered: The complete new in-order structure
    :param removed_acts: Acts about to be deleted by the caller
    :param removed_scenes: Scenes about to be deleted by the caller
    :param append_to_detached: Scenes to add to the end of acts that are not in the
        order (act id to scene ids)
    :param reassign_acts: Scenes that change act without being listed in *ordered*
        (scene id to new act id); they stay out of the order
    :returns: A description of each crew assignment removed
    :raises RuntimeError: if the rewritten chains do not walk back to *ordered*
    """
    gone_acts = set(removed_acts)
    gone_scenes = set(removed_scenes)
    gone_scenes.update(s for s, link in old.scenes.items() if link.act_id in gone_acts)

    new = rebuild_snapshot(
        old, ordered, gone_acts, gone_scenes, append_to_detached, reassign_acts
    )
    walked = walk_order(new)
    expected = [(a.id, list(a.scenes)) for a in ordered]
    if [(a.id, list(a.scenes)) for a in walked.acts] != expected:
        raise RuntimeError("Rewritten chains do not reproduce the requested order")

    old_order = walk_order(old).acts
    affected = find_affected_crew_assignments(
        session, show, old_order, ordered, ignore_scene_ids=gone_scenes
    )
    removed = [serialise_assignment(a, reason) for a, reason in affected]

    write_chains(session, show, new)
    for assignment, _reason in affected:
        session.delete(assignment)
    session.flush()
    # The chain columns were written directly; make the ORM relationships reload.
    session.expire_all()
    return removed


class ChangeRefused(Exception):
    """A change was refused by the running-order rules.

    :param violations: the :class:`utils.show.running_order.Violation` list
    """

    def __init__(self, violations):
        super().__init__("The change is not allowed by the running-order rules")
        self.violations = violations


class DraftBlocked(Exception):
    """A change was refused because the script has an active draft.

    :param details: whatever :func:`check_script_draft` reported
    """

    def __init__(self, details):
        super().__init__("The script has an active draft")
        self.details = details


def apply_validated_change(
    session: Session,
    show: Show,
    snapshot: ChainSnapshot,
    ordered: List[OrderedAct],
    **kwargs: Any,
) -> List[Dict[str, Any]]:
    """
    Judge a change against the script rules and, if allowed, persist it.

    :param session: Database session
    :param show: The show
    :param snapshot: The chains before the change
    :param ordered: The complete new in-order structure
    :param kwargs: Passed to :func:`commit_order`
    :returns: The crew assignments removed
    :raises ChangeRefused: if the rules refuse the change
    :raises DraftBlocked: if the script has an active draft
    """
    violations = validate_change(
        to_ordered(walk_order(snapshot)),
        ordered,
        {sid: link.act_id for sid, link in snapshot.scenes.items()},
        load_script_context(session, show),
        kwargs.get("reassign_acts"),
    )
    if violations:
        raise ChangeRefused(violations)
    blocking = check_script_draft(session, show)
    if blocking:
        raise DraftBlocked(blocking)
    return commit_order(session, show, snapshot, ordered, **kwargs)
