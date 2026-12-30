"""The script lines which belong to acts and scenes.

A line stores its act as well as its scene, and the act is always the scene's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Mapping

from sqlalchemy import ColumnElement, or_, select

from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptRevision,
)
from models.session import Session as ClientSession
from models.show import Act, Scene


if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from utils.script_room_manager import ScriptRoomManager


def lines_in_act(act_id: int) -> ColumnElement[bool]:
    """
    The condition matching the lines which deleting an act would delete.

    :param act_id: ID of the act
    :returns: Lines stored on the act, or on any of its scenes
    """
    scene_ids = select(Scene.id).where(Scene.act_id == act_id)
    return or_(ScriptLine.act_id == act_id, ScriptLine.scene_id.in_(scene_ids))


def act_of_scene(
    session: Session, scene_id: int | None, fallback: int | None
) -> int | None:
    """
    The act a line in a scene belongs to.

    :param session: Database session
    :param scene_id: ID of the line's scene
    :param fallback: The act to use if there is no such scene
    :returns: ID of the act
    """
    scene = session.get(Scene, scene_id) if scene_id else None
    return scene.act_id if scene and scene.act_id else fallback


def script_in_use(
    session: Session, room_manager: ScriptRoomManager, show_id: int
) -> bool:
    """
    Whether anyone may hold unsaved lines of a show's script.

    The classic editor's are only in the browser, so its lock is all there is to
    check.

    :param session: Database session
    :param room_manager: The collaborative editing room manager
    :param show_id: ID of the show
    :returns: True if there is a draft, or someone is editing
    """
    if room_manager.has_open_draft(session, show_id):
        return True
    editors = select(ClientSession).where(ClientSession.is_editor)
    return session.scalars(editors).first() is not None


def revisions_with_lines(session: Session, condition: ColumnElement[bool]) -> list[int]:
    """
    Find the script revisions which hold any line matching a condition.

    :param session: Database session
    :param condition: Condition on ``ScriptLine``
    :returns: The revision numbers, in order
    """
    return list(
        session.scalars(
            select(ScriptRevision.revision)
            .join(
                ScriptLineRevisionAssociation,
                ScriptLineRevisionAssociation.revision_id == ScriptRevision.id,
            )
            .join(ScriptLine, ScriptLine.id == ScriptLineRevisionAssociation.line_id)
            .where(condition)
            .distinct()
            .order_by(ScriptRevision.revision)
        )
    )


def _entries_in_order(
    session: Session, revision_id: int, line_column: str
) -> list[int]:
    """
    Read the acts or scenes of a revision's lines in script order.

    Only the columns needed are read, as this is done for every revision while a
    request waits.

    :param session: Database session
    :param revision_id: ID of the revision
    :param line_column: ``act_id`` or ``scene_id``
    :returns: The entries, with each run of lines in one reduced to one. A broken
        linked list is read as far as each of its heads reaches
    """
    rows = session.execute(
        select(
            ScriptLineRevisionAssociation.line_id,
            ScriptLineRevisionAssociation.previous_line_id,
            ScriptLineRevisionAssociation.next_line_id,
            getattr(ScriptLine, line_column),
        )
        .join(ScriptLine, ScriptLine.id == ScriptLineRevisionAssociation.line_id)
        .where(ScriptLineRevisionAssociation.revision_id == revision_id)
    ).all()
    by_id = {line_id: (next_id, entry) for line_id, _, next_id, entry in rows}
    visited = set()
    entries: list[int] = []
    for head_id, previous_id, _, _ in rows:
        line_id = head_id if previous_id is None else None
        while line_id in by_id and line_id not in visited:
            visited.add(line_id)
            line_id, entry = by_id[line_id]
            if entry is not None and (not entries or entries[-1] != entry):
                entries.append(entry)
    return entries


def _script_pairs(entries: list[int]) -> dict[tuple[int, int], None]:
    """
    Find which entries a script has before which.

    :param entries: Acts or scenes in the order their lines come
    :returns: ``(earlier, later)`` pairs, as the keys of a dict to keep their order
    """
    pairs: dict[tuple[int, int], None] = {}
    seen: dict[int, None] = {}
    for later in entries:
        pairs.update(dict.fromkeys((earlier, later) for earlier in seen))
        seen[later] = None
    return pairs


def _reaches(follows: Mapping[int, set[int]], start: int, end: int) -> bool:
    """
    Whether the scripts lead from one entry to another, directly or through others.

    :param follows: The entries to go on to from each entry
    :param start: ID of the act or scene to start from
    :param end: ID of the act or scene looked for
    :returns: True if it can be reached
    """
    waiting = [start]
    visited = set()
    while waiting:
        current = waiting.pop()
        if current == end:
            return True
        if current not in visited:
            visited.add(current)
            waiting.extend(follows.get(current, ()))
    return False


def _comes_before(previous: Mapping[int, int | None], first: int, second: int) -> bool:
    """
    Whether an order puts one entry somewhere before another.

    :param previous: The entry each entry follows
    :param first: ID of the act or scene which may come first
    :param second: ID of the act or scene which may come after it
    :returns: True if following the links back from ``second`` reaches ``first``
    """
    visited = set()
    current = previous.get(second)
    while current is not None and current not in visited:
        if current == first:
            return True
        visited.add(current)
        current = previous.get(current)
    return False


def order_reversal(
    session: Session,
    show_id: int,
    line_column: str,
    before: Mapping[int, int | None],
    after: Mapping[int, int | None],
) -> tuple[list[int], int, int] | None:
    """
    Find where a change of order would newly contradict a script.

    Only an order which says the opposite of the script counts. Entries which an
    order doesn't relate say nothing, as reordering passes through such states.
    A pair which the scripts have both ways round, whether within a revision or
    between two, can't be satisfied, so isn't enforced. Nor are pairs which only
    one way round still form a longer circle. Every other pair is.

    :param session: Database session
    :param show_id: ID of the show
    :param line_column: ``act_id`` or ``scene_id``, naming what is being ordered
    :param before: The entry each act or scene follows now
    :param after: The entry each would follow after the change
    :returns: The IDs of the first two entries contradicted, in the order the script
        has them, after the numbers of the revisions which have them that way. There
        may be other pairs. None if the change contradicts nothing
    """
    revisions = session.execute(
        select(ScriptRevision.id, ScriptRevision.revision)
        .join(Script, Script.id == ScriptRevision.script_id)
        .where(Script.show_id == show_id)
        .order_by(ScriptRevision.revision)
    ).all()
    pairs_by_number = {
        number: _script_pairs(
            [
                entry
                for entry in _entries_in_order(session, revision_id, line_column)
                if entry in after
            ]
        )
        for revision_id, number in revisions
    }
    follows: dict[int, set[int]] = {}
    for pairs in pairs_by_number.values():
        for earlier, later in pairs:
            follows.setdefault(earlier, set()).add(later)
    # Longer circles are only looked for through these. Going through a pair which
    # is both ways round would exempt everything between a scene and its reprise
    one_way = {
        entry: {later for later in laters if entry not in follows.get(later, ())}
        for entry, laters in follows.items()
    }

    for pairs in pairs_by_number.values():
        for earlier, later in pairs:
            if (
                _comes_before(after, later, earlier)
                and not _comes_before(before, later, earlier)
                and earlier not in follows.get(later, ())
                and not _reaches(one_way, later, earlier)
            ):
                numbers = [
                    number
                    for number, others in pairs_by_number.items()
                    if (earlier, later) in others
                ]
                return numbers, earlier, later
    return None


def order_reversal_error(
    entry_type: str, revisions: list[int], earlier: str, later: str
) -> str:
    """
    Explain why an act or scene order would contradict the script.

    :param entry_type: ``act`` or ``scene``
    :param revisions: Revision numbers which have the two the other way round
    :param earlier: Name of the one whose lines come first in the script
    :param later: Name of the one whose lines come after them
    :returns: The message shown to the user
    """
    numbers = ", ".join(str(revision) for revision in revisions)
    several = len(revisions) > 1
    return (
        f"The {entry_type} order can't be changed like this, as script "
        f"revision{'s' if several else ''} {numbers} "
        f"{'have' if several else 'has'} lines in {entry_type} {earlier} before "
        f"lines in {entry_type} {later}. To allow it, load "
        f"{'each of them' if several else 'that revision'} and move those lines"
    )


def _act_order(session: Session, show_id: int) -> dict[int, int | None]:
    """
    Read which act each act of a show follows.

    :param session: Database session
    :param show_id: ID of the show
    :returns: The act each act follows
    """
    acts = session.scalars(select(Act).where(Act.show_id == show_id))
    return {act.id: act.previous_act_id for act in acts}


def moved_line_error(
    session: Session,
    show_id: int,
    corrected: list[ScriptLineRevisionAssociation],
) -> str | None:
    """
    Check lines whose act was corrected to their scene's when they were saved.

    The sender had the scene in another act, so where it put the line may no longer
    make sense. Only corrected lines are checked, so that a script which is already
    out of order can still be saved.

    :param session: Database session
    :param show_id: ID of the show
    :param corrected: The corrected lines' associations, linked into the script
    :returns: Why they can't be saved, or None if the acts are still in order
    """
    if not corrected:
        return None
    order = _act_order(session, show_id)

    def act_of(line_id: int | None) -> int | None:
        line = session.get(ScriptLine, line_id) if line_id else None
        return line.act_id if line else None

    for association in corrected:
        line = association.line
        previous = act_of(association.previous_line_id)
        following = act_of(association.next_line_id)
        if _comes_before(order, line.act_id, previous) or _comes_before(
            order, following, line.act_id
        ):
            scene = session.get(Scene, line.scene_id)
            return (
                f"Scene {scene.name} is now in {scene.act.name}, so the line in it "
                f"on page {line.page} would leave the acts out of order. Use Move to "
                "Scene to put it in a scene of an act that fits there, then save "
                "again"
            )
    return None


def page_start_error(
    session: Session,
    show_id: int,
    first: ScriptLineRevisionAssociation,
    old_first_act_id: int | None,
) -> str | None:
    """
    Check that a saved page doesn't start in an earlier act than the page before ends.

    Pages are saved one at a time and in order, so a line which was acceptable with
    nothing after it can be followed by one from an editor which didn't know it had
    changed act. The page after isn't checked, as it may be about to be saved too.

    Only for a first line which this save added, or gave another act: one which a
    deletion brought to the top, or whose text changed, has made nothing worse.

    :param session: Database session
    :param show_id: ID of the show
    :param first: The page's first line, linked into the script
    :param old_first_act_id: The act the page started in before, or None if it's new
    :returns: Why it can't be saved, or None if it can
    """
    previous = (
        session.get(ScriptLine, first.previous_line_id)
        if first.previous_line_id
        else None
    )
    if not previous:
        return None
    order = _act_order(session, show_id)
    # A script which was already out of order here can still be edited
    if _comes_before(order, old_first_act_id, previous.act_id):
        return None
    if not _comes_before(order, first.line.act_id, previous.act_id):
        return None
    act = session.get(Act, first.line.act_id).name
    previous_act = session.get(Act, previous.act_id).name
    return (
        f"The lines on page {first.line.page} would start in {act}, after lines in "
        f"{previous_act} on page {previous.page}. Move the lines at the start of "
        f"page {first.line.page} to a scene in {previous_act} or a later act, or "
        f"correct page {previous.page}, then save again"
    )


def lines_in_use_error(
    entry_type: str, revisions: list[int], action: str = "deleted"
) -> str:
    """
    Explain why an act or scene which has script lines can't be changed.

    :param entry_type: ``act`` or ``scene``
    :param revisions: Revision numbers which have lines in it
    :param action: What was refused, completing "can't be ..."
    :returns: The message shown to the user
    """
    numbers = ", ".join(str(revision) for revision in revisions)
    plural = "s" if len(revisions) > 1 else ""
    return (
        f"This {entry_type} can't be {action}, as it has lines in script "
        f"revision{plural} {numbers}"
    )
