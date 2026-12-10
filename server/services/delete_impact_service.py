"""
Deleting an act or a scene, and what that takes with it.

One :class:`DeletePlan` serves both the impact endpoints (what the delete dialog
lists) and the delete itself, so the figures shown, the ``fingerprint`` the client
sends back and what is really deleted can never disagree.

Deleting a scene deletes its script lines from every revision, with their line parts,
cuts and cue placements (cues left with no placement are deleted too), its
allocations and crew assignments; the running order joins up (promoting the next
first scene) and crew assignments on other scenes that the delete strands are removed
(the rule in :func:`utils.show.block_computation.find_affected_crew_assignments`).
Deleting an act does the same for each of its scenes and for lines filed under the
act, deletes its past interval records, and promotes the next first act.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from models.cue import CueAssociation
from models.script import (
    ScriptCuts,
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
)
from models.session import Interval
from models.show import Act, Scene, Show
from models.stage import CrewAssignment
from services.order_counts_service import (
    line_filter,
    load_allocation_counts,
    load_interval_counts,
    load_script_figures,
    sum_allocations,
)
from services.running_order_service import (
    load_snapshot,
    serialise_assignment,
)
from utils.show.block_computation import find_affected_crew_assignments
from utils.show.running_order import (
    ChainSnapshot,
    OrderedAct,
    remove_items,
    to_ordered,
    walk_order,
)


KIND_ACT = "act"
KIND_SCENE = "scene"


@dataclass
class DeletePlan:
    """Everything a delete of one act or scene would do.

    :param kind: ``act`` or ``scene``
    :param item_id: Id of the act or scene
    :param snapshot: The chains before the delete
    :param ordered: The running order after the delete
    :param removed_acts: Acts that go
    :param removed_scenes: Scenes that go, in display order (walked order first,
        then scenes that are not in the order, by id)
    :param stranded: Crew assignments on other scenes that the delete strands, with
        their reason
    """

    kind: str
    item_id: int
    snapshot: ChainSnapshot
    ordered: List[OrderedAct]
    removed_acts: List[int]
    removed_scenes: List[int]
    stranded: List[Tuple[CrewAssignment, str]] = field(default_factory=list)

    @property
    def line_act_ids(self) -> List[int]:
        """Acts whose lines go even if their scene does not (lines with no scene)."""
        return list(self.removed_acts)


def _scene_display_order(snapshot: ChainSnapshot, act_id: int) -> List[int]:
    walked = walk_order(snapshot)
    in_order = next((list(a.scenes) for a in walked.acts if a.id == act_id), [])
    rest = sorted(s for s, link in snapshot.scenes.items() if link.act_id == act_id)
    return in_order + [s for s in rest if s not in in_order]


def plan_delete(session: Session, show: Show, kind: str, item_id: int) -> DeletePlan:
    """
    Work out what deleting an act or scene would do, without changing anything.

    :param session: Database session
    :param show: The show
    :param kind: ``act`` or ``scene``
    :param item_id: Id of the act or scene (must belong to the show)
    :returns: The plan
    """
    snapshot = load_snapshot(session, show)
    current = walk_order(snapshot)
    if kind == KIND_ACT:
        removed_acts = [item_id]
        removed_scenes = _scene_display_order(snapshot, item_id)
        ordered = remove_items(to_ordered(current), act_ids=[item_id])
    else:
        removed_acts = []
        removed_scenes = [item_id]
        ordered = remove_items(to_ordered(current), scene_ids=[item_id])

    stranded = find_affected_crew_assignments(
        session, show, current.acts, ordered, ignore_scene_ids=removed_scenes
    )
    stranded.sort(key=lambda pair: pair[0].id)
    return DeletePlan(
        kind, item_id, snapshot, ordered, removed_acts, removed_scenes, stranded
    )


def build_impact(session: Session, show: Show, plan: DeletePlan) -> Dict[str, Any]:
    """
    Describe what *plan* deletes, for the delete dialogs.

    :param session: Database session
    :param show: The show
    :param plan: The plan
    :returns: The impact payload, ``fingerprint`` included
    """
    scene_ids = plan.removed_scenes
    figures = load_script_figures(session, show, scene_ids, plan.line_act_ids)
    allocations = load_allocation_counts(session, scene_ids)
    names = dict(
        session.execute(
            select(Scene.id, Scene.name).where(Scene.id.in_(scene_ids))
        ).all()
    )

    impact: Dict[str, Any] = {
        "kind": plan.kind,
        "id": plan.item_id,
        "current_revision_id": figures.current_revision_id,
    }
    if plan.kind == KIND_SCENE:
        scene = session.get(Scene, plan.item_id)
        act = session.get(Act, scene.act_id) if scene.act_id else None
        impact.update(
            {
                "name": scene.name,
                "act_id": scene.act_id,
                "act_name": act.name if act else None,
                "revisions": figures.scene_revisions(plan.item_id),
                "allocations": allocations[plan.item_id],
            }
        )
    else:
        act = session.get(Act, plan.item_id)
        impact.update(
            {
                "name": act.name,
                "scenes": [
                    {
                        "id": scene_id,
                        "name": names.get(scene_id),
                        "revisions": figures.scene_revisions(scene_id),
                        "allocations": allocations[scene_id],
                    }
                    for scene_id in scene_ids
                ],
                # Lines filed under the act but not under one of its scenes.
                "lines_without_scene": figures.scene_revisions(None),
                "revisions": figures.totals([*scene_ids, None]),
                "allocations": sum_allocations(allocations, scene_ids),
                "interval_records": load_interval_counts(session, [plan.item_id])[
                    plan.item_id
                ],
            }
        )
    impact["stranded_crew_assignments"] = [
        serialise_assignment(assignment, reason) for assignment, reason in plan.stranded
    ]
    impact["fingerprint"] = fingerprint(impact)
    return impact


def fingerprint(impact: Dict[str, Any]) -> str:
    """
    Return a stable hash of everything an impact lists.

    The draft state is not part of it: a draft blocks the delete on its own, and its
    start or end does not change what would be deleted.

    :param impact: An impact payload (its own ``fingerprint`` and ``draft`` keys are
        ignored)
    :returns: A hex digest
    """
    body = {k: v for k, v in impact.items() if k not in ("fingerprint", "draft")}
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:32]


class BrokenLineList(Exception):
    """A revision's line list is inconsistent around lines that are to be deleted.

    :ivar links: ``(revision_id, line_id)`` of surviving lines that would still point
        at a deleted line
    """

    def __init__(self, links: List[Tuple[int, int]]):
        self.links = sorted(links)
        self.revision_ids = sorted({revision_id for revision_id, _line in links})
        super().__init__(
            "Lines still linked to deleted lines (revision, line): "
            + ", ".join(str(link) for link in self.links)
        )


@dataclass
class DeletedLines:
    """What :func:`delete_script_lines` removed.

    :param revision_ids: Revisions that lost lines
    :param cue_revision_ids: Revisions that lost cue placements
    :param pages: ``{revision_id: pages whose lines changed}``
    """

    revision_ids: Set[int] = field(default_factory=set)
    cue_revision_ids: Set[int] = field(default_factory=set)
    pages: Dict[int, Set[int]] = field(default_factory=dict)


def _walk_out(gone: Dict[int, Tuple[Optional[int], Optional[int]]], start, index):
    """Follow previous (index 0) or next (index 1) links out of the deleted run."""
    seen: Set[int] = set()
    current = start
    while current is not None and current in gone and current not in seen:
        seen.add(current)
        current = gone[current][index]
    return None if current in gone else current


def _relink_around_deleted_lines(
    session: Session, lines: Dict[int, Optional[int]], result: DeletedLines
) -> None:
    """
    In every revision, link the surviving neighbours of each run of deleted lines to
    each other, and record the revisions and pages that change.

    :param session: Database session
    :param lines: ``{line id: page}`` of the lines to be deleted
    :param result: Filled in with the affected revisions and pages
    :raises BrokenLineList: if a surviving line would still point at a deleted one
    """
    line_ids = list(lines)
    by_revision: Dict[int, Dict[int, Tuple[Optional[int], Optional[int]]]] = {}
    for revision_id, line_id, previous, following in session.execute(
        select(
            ScriptLineRevisionAssociation.revision_id,
            ScriptLineRevisionAssociation.line_id,
            ScriptLineRevisionAssociation.previous_line_id,
            ScriptLineRevisionAssociation.next_line_id,
        ).where(ScriptLineRevisionAssociation.line_id.in_(line_ids))
    ):
        by_revision.setdefault(revision_id, {})[line_id] = (previous, following)

    #: Surviving lines that now follow a deleted run, per revision
    followers: Dict[int, Set[int]] = {}
    for revision_id, gone in by_revision.items():
        result.revision_ids.add(revision_id)
        result.pages[revision_id] = {
            lines[line_id] for line_id in gone if lines[line_id] is not None
        }
        for previous, following in gone.values():
            if previous is not None and previous not in gone:
                # ``previous`` survives: it now points past the run.
                _set_link(
                    session,
                    revision_id,
                    previous,
                    next_line_id=_walk_out(gone, following, 1),
                )
            if following is not None and following not in gone:
                # ``following`` survives: it now points back past the run.
                _set_link(
                    session,
                    revision_id,
                    following,
                    previous_line_id=_walk_out(gone, previous, 0),
                )
                followers.setdefault(revision_id, set()).add(following)

    # A link with no matching link back is not repaired above, and would only fail
    # as a foreign key error when the line goes.
    broken = session.execute(
        select(
            ScriptLineRevisionAssociation.revision_id,
            ScriptLineRevisionAssociation.line_id,
        ).where(
            ScriptLineRevisionAssociation.line_id.not_in(line_ids),
            or_(
                ScriptLineRevisionAssociation.next_line_id.in_(line_ids),
                ScriptLineRevisionAssociation.previous_line_id.in_(line_ids),
            ),
        )
    ).all()
    if broken:
        raise BrokenLineList([tuple(row) for row in broken])

    follower_ids = set().union(*followers.values())
    if follower_ids:
        pages = dict(
            session.execute(
                select(ScriptLine.id, ScriptLine.page).where(
                    ScriptLine.id.in_(follower_ids)
                )
            ).all()
        )
        for revision_id, ids in followers.items():
            result.pages[revision_id].update(
                pages[i] for i in ids if pages[i] is not None
            )


def _set_link(session: Session, revision_id: int, line_id: int, **values) -> None:
    session.execute(
        update(ScriptLineRevisionAssociation)
        .where(
            ScriptLineRevisionAssociation.revision_id == revision_id,
            ScriptLineRevisionAssociation.line_id == line_id,
        )
        .values(**values)
    )


def delete_script_lines(
    session: Session, scene_ids: List[int], act_ids: List[int]
) -> DeletedLines:
    """
    Delete every script line of some scenes (and acts) from every revision.

    For each revision, the surviving neighbours of each run of deleted lines are
    linked to each other first, so every revision's line list stays one consistent
    list. Then the cue placements on the lines go (and cues and cue groups left with
    none), then their cuts, revision associations, line parts and the lines
    themselves. A line only exists within its revision associations (CLAUDE.md), and
    every association of these lines is deleted, so no line is left orphaned and
    nothing else references them.

    Runs inside the caller's transaction; nothing is committed.

    :param session: Database session
    :param scene_ids: Scenes whose lines go
    :param act_ids: Acts whose lines go, scene or not
    :returns: What was removed
    :raises BrokenLineList: if a surviving line would still point at a deleted one
    """
    result = DeletedLines()
    condition = line_filter(scene_ids, act_ids)
    if condition is None:
        return result

    lines = dict(
        session.execute(select(ScriptLine.id, ScriptLine.page).where(condition)).all()
    )
    if not lines:
        return result
    line_ids = list(lines)

    # 1. Join each revision's line list up around the lines that go.
    _relink_around_deleted_lines(session, lines, result)

    # 2. Cue placements, then any cue or cue group left with none (same helpers as
    # the script PATCH path).
    cue_associations = session.scalars(
        select(CueAssociation).where(CueAssociation.line_id.in_(line_ids))
    ).all()
    cue_ids = {a.cue_id for a in cue_associations}
    group_ids = {a.group_id for a in cue_associations if a.group_id is not None}
    result.cue_revision_ids = {a.revision_id for a in cue_associations}
    for association in cue_associations:
        session.delete(association)
    session.flush()
    with session.no_autoflush:
        for cue_id in sorted(cue_ids):
            CueAssociation.cleanup_orphaned_cue(session, cue_id, flush=False)
        for group_id in sorted(group_ids):
            CueAssociation.cleanup_orphaned_group(session, group_id)
    session.flush()

    # 3. Cuts, associations, line parts and lines, in foreign-key order.
    part_ids = select(ScriptLinePart.id).where(ScriptLinePart.line_id.in_(line_ids))
    session.execute(delete(ScriptCuts).where(ScriptCuts.line_part_id.in_(part_ids)))
    session.execute(
        delete(ScriptLineRevisionAssociation).where(
            ScriptLineRevisionAssociation.line_id.in_(line_ids)
        )
    )
    session.execute(delete(ScriptLinePart).where(ScriptLinePart.line_id.in_(line_ids)))
    session.execute(delete(ScriptLine).where(ScriptLine.id.in_(line_ids)))
    session.flush()
    # Bulk statements bypass the identity map: drop anything loaded before them.
    session.expire_all()
    return result


def delete_interval_records(session: Session, act_ids: List[int]) -> None:
    """
    Delete the past interval records of some acts.

    :param session: Database session
    :param act_ids: The acts
    """
    if act_ids:
        session.execute(delete(Interval).where(Interval.act_id.in_(act_ids)))
