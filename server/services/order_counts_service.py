"""
Counts of what hangs off acts and scenes: script lines, pages and cues per revision,
allocations, crew assignments and past interval records.

Shared by ``GET /api/v1/show/order/stats`` (the counts on the Acts & Scenes page) and
the delete impact endpoints, so both report the same figures. Every function runs a
fixed number of grouped queries however many acts, scenes or lines the show has.

"Lines" are script line revision associations: a line counts once in every revision
that contains it, cut or not, whatever its type.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from models.cue import CueAssociation
from models.mics import MicrophoneAllocation
from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptRevision,
)
from models.session import Interval
from models.show import Show
from models.stage import CrewAssignment, PropsAllocation, SceneryAllocation


#: Allocation kinds, in the order the dialogs list them.
ALLOCATION_KINDS = ("mics", "props", "scenery", "crew")


@dataclass(frozen=True)
class RevisionInfo:
    """A script revision of the show.

    :param id: Revision id
    :param revision: Revision number shown to people
    :param description: Revision description
    :param current: Whether it is the script's current revision
    """

    id: int
    revision: Optional[int]
    description: Optional[str]
    current: bool


@dataclass
class LineFigures:
    """Lines, pages and cues of some part of one revision.

    :param lines: Number of lines
    :param first_page: Lowest page, ``None`` if unknown
    :param last_page: Highest page, ``None`` if unknown
    :param cues: Number of cue placements on those lines
    """

    lines: int = 0
    first_page: Optional[int] = None
    last_page: Optional[int] = None
    cues: int = 0

    def add(self, other: "LineFigures") -> None:
        """Add *other* into this one (pages widen)."""
        self.lines += other.lines
        self.cues += other.cues
        for page in (other.first_page, other.last_page):
            if page is None:
                continue
            self.first_page = (
                page if self.first_page is None else min(self.first_page, page)
            )
            self.last_page = (
                page if self.last_page is None else max(self.last_page, page)
            )

    def to_dict(self, revision: RevisionInfo) -> Dict[str, Any]:
        return {
            "revision_id": revision.id,
            "revision": revision.revision,
            "current": revision.current,
            "lines": self.lines,
            "first_page": self.first_page,
            "last_page": self.last_page,
            "cues": self.cues,
        }


@dataclass
class ScriptFigures:
    """Line figures per revision and per scene.

    ``by_scene[scene_id][revision_id]``; lines matched through their act but with no
    scene (or a scene outside the requested set) are filed under scene ``None``.
    """

    revisions: List[RevisionInfo] = field(default_factory=list)
    by_scene: Dict[Optional[int], Dict[int, LineFigures]] = field(default_factory=dict)

    @property
    def current_revision_id(self) -> Optional[int]:
        return next((r.id for r in self.revisions if r.current), None)

    def ordered_revisions(self) -> List[RevisionInfo]:
        """Current revision first, then the others, newest first."""
        return sorted(
            self.revisions,
            key=lambda r: (not r.current, -(r.revision or 0), -r.id),
        )

    def scene_revisions(self, scene_id: Optional[int]) -> List[Dict[str, Any]]:
        """Figures for one scene: one entry per revision with lines, current first."""
        per_revision = self.by_scene.get(scene_id, {})
        return [
            per_revision[r.id].to_dict(r)
            for r in self.ordered_revisions()
            if r.id in per_revision and per_revision[r.id].lines
        ]

    def totals(self, scene_ids: Iterable[Optional[int]]) -> List[Dict[str, Any]]:
        """Figures summed over *scene_ids*: one entry per revision with lines."""
        wanted = list(scene_ids)
        result = []
        for revision in self.ordered_revisions():
            total = LineFigures()
            for scene_id in wanted:
                figures = self.by_scene.get(scene_id, {}).get(revision.id)
                if figures:
                    total.add(figures)
            if total.lines:
                result.append(total.to_dict(revision))
        return result


def load_revisions(session: Session, show: Show) -> List[RevisionInfo]:
    """Return every script revision of the show (one query)."""
    rows = session.execute(
        select(
            ScriptRevision.id,
            ScriptRevision.revision,
            ScriptRevision.description,
            Script.current_revision,
        )
        .join(Script, Script.id == ScriptRevision.script_id)
        .where(Script.show_id == show.id)
        .order_by(ScriptRevision.id)
    ).all()
    return [
        RevisionInfo(rev_id, number, description, rev_id == current)
        for rev_id, number, description, current in rows
    ]


def line_filter(scene_ids: Sequence[int], act_ids: Sequence[int]):
    """
    The condition for the script lines of some scenes and acts, shared by the
    impact figures and the delete so they cannot disagree.

    :param scene_ids: Scenes whose lines match
    :param act_ids: Acts whose lines match, scene or not
    :returns: A SQL condition, or ``None`` if both are empty
    """
    clauses = []
    if scene_ids:
        clauses.append(ScriptLine.scene_id.in_(list(scene_ids)))
    if act_ids:
        clauses.append(ScriptLine.act_id.in_(list(act_ids)))
    return or_(*clauses) if clauses else None


def load_script_figures(
    session: Session,
    show: Show,
    scene_ids: Sequence[int],
    act_ids: Sequence[int] = (),
) -> ScriptFigures:
    """
    Count lines, pages and cues per revision for a set of scenes (three queries).

    :param session: Database session
    :param show: The show
    :param scene_ids: Scenes whose lines count
    :param act_ids: Acts whose lines also count, scene or not (for an act delete)
    :returns: The figures
    """
    revisions = load_revisions(session, show)
    figures = ScriptFigures(revisions=revisions)
    condition = line_filter(scene_ids, act_ids)
    if not revisions or condition is None:
        return figures
    revision_ids = [r.id for r in revisions]
    wanted = set(scene_ids)

    def bucket(scene_id):
        return scene_id if scene_id in wanted else None

    line_rows = session.execute(
        select(
            ScriptLineRevisionAssociation.revision_id,
            ScriptLine.scene_id,
            func.count(),
            func.min(ScriptLine.page),
            func.max(ScriptLine.page),
        )
        .join(ScriptLine, ScriptLine.id == ScriptLineRevisionAssociation.line_id)
        .where(ScriptLineRevisionAssociation.revision_id.in_(revision_ids), condition)
        .group_by(ScriptLineRevisionAssociation.revision_id, ScriptLine.scene_id)
    )
    for revision_id, scene_id, count, low, high in line_rows:
        figures.by_scene.setdefault(bucket(scene_id), {}).setdefault(
            revision_id, LineFigures()
        ).add(LineFigures(count, low, high))

    cue_rows = session.execute(
        select(CueAssociation.revision_id, ScriptLine.scene_id, func.count())
        .join(ScriptLine, ScriptLine.id == CueAssociation.line_id)
        .where(CueAssociation.revision_id.in_(revision_ids), condition)
        .group_by(CueAssociation.revision_id, ScriptLine.scene_id)
    )
    for revision_id, scene_id, count in cue_rows:
        figures.by_scene.setdefault(bucket(scene_id), {}).setdefault(
            revision_id, LineFigures()
        ).cues += count
    return figures


def load_allocation_counts(
    session: Session, scene_ids: Sequence[int]
) -> Dict[int, Dict[str, int]]:
    """
    Count mic, prop and scenery allocations and crew assignments per scene (four
    queries).

    :param session: Database session
    :param scene_ids: The scenes
    :returns: ``{scene_id: {"mics", "props", "scenery", "crew"}}`` for every scene
    """
    counts = {scene_id: dict.fromkeys(ALLOCATION_KINDS, 0) for scene_id in scene_ids}
    if not scene_ids:
        return counts
    ids = list(scene_ids)
    for kind, column in (
        ("mics", MicrophoneAllocation.scene_id),
        ("props", PropsAllocation.scene_id),
        ("scenery", SceneryAllocation.scene_id),
        ("crew", CrewAssignment.scene_id),
    ):
        rows = session.execute(
            select(column, func.count()).where(column.in_(ids)).group_by(column)
        )
        for scene_id, count in rows:
            counts[scene_id][kind] = count
    return counts


def sum_allocations(
    counts: Dict[int, Dict[str, int]], scene_ids: Iterable[int]
) -> Dict[str, int]:
    """Add up the allocation counts of several scenes."""
    total = dict.fromkeys(ALLOCATION_KINDS, 0)
    for scene_id in scene_ids:
        for kind, value in counts.get(scene_id, {}).items():
            total[kind] += value
    return total


def load_interval_counts(session: Session, act_ids: Sequence[int]) -> Dict[int, int]:
    """
    Count the past interval records of each act (one query).

    :param session: Database session
    :param act_ids: The acts
    :returns: ``{act_id: count}`` for every act
    """
    counts = dict.fromkeys(act_ids, 0)
    if not act_ids:
        return counts
    rows = session.execute(
        select(Interval.act_id, func.count())
        .where(Interval.act_id.in_(list(act_ids)))
        .group_by(Interval.act_id)
    )
    for act_id, count in rows:
        counts[act_id] = count
    return counts


def build_stats_payload(
    session: Session,
    show: Show,
    scenes: Sequence[Tuple[int, Optional[int]]],
    act_ids: List[int],
) -> Dict[str, Any]:
    """
    Build the ``GET /api/v1/show/order/stats`` payload.

    :param session: Database session
    :param show: The show
    :param scenes: ``(scene_id, act_id)`` for every scene of the show
    :param act_ids: Every act of the show
    :returns: ``current_revision_id``, ``revisions``, ``scenes`` and ``acts``
    """
    scene_ids = [scene_id for scene_id, _act in scenes]
    figures = load_script_figures(session, show, scene_ids)
    allocations = load_allocation_counts(session, scene_ids)
    intervals = load_interval_counts(session, act_ids)
    return {
        "current_revision_id": figures.current_revision_id,
        "revisions": [
            {
                "id": r.id,
                "revision": r.revision,
                "description": r.description,
                "current": r.current,
            }
            for r in figures.ordered_revisions()
        ],
        "scenes": [
            {
                "id": scene_id,
                "act_id": act_id,
                "revisions": figures.scene_revisions(scene_id),
                "allocations": allocations[scene_id],
            }
            for scene_id, act_id in scenes
        ],
        "acts": [
            {"id": act_id, "interval_records": intervals[act_id]} for act_id in act_ids
        ],
    }
