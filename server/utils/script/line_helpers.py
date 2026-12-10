"""Shared helpers for creating and validating script lines.

These functions are called both by the REST PATCH/POST endpoints
(``ScriptController``) and by the collaborative save path
(``_save_script_page`` in ``ydoc_to_lines``).

Extracting them here avoids a circular import between the controller
module and the save utilities.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from digi_server.logger import get_logger
from models.script import (
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
    ScriptLineType,
)
from utils.show.line_type_validator import LineTypeValidatorRegistry


if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from models.script import ScriptRevision
    from models.show import Show


def validate_line(show: Show, line_json: dict) -> tuple[bool, str]:
    """Validate a script line JSON dict against show constraints.

    :param show: Show model instance.
    :param line_json: Dict with line fields (same shape as the REST API body).
    :returns: ``(is_valid, error_message)`` tuple.
    """
    registry = LineTypeValidatorRegistry()
    result = registry.validate_line(line_json, show)
    return result.is_valid, result.error_message


def create_new_line(
    session: Session,
    revision: ScriptRevision,
    line: dict,
    previous_line: ScriptLineRevisionAssociation | None,
    with_association: bool = True,
) -> tuple[ScriptLineRevisionAssociation | None, ScriptLine]:
    """Create a new ``ScriptLine`` and optionally its revision association.

    Mirrors the logic in ``ScriptController._create_new_line``.  Both the
    REST endpoint and the collaborative save path use this function so the
    line-creation logic stays in one place.

    :param session: Active SQLAlchemy session.
    :param revision: The target ``ScriptRevision``.
    :param line: Dict of line fields (``act_id``, ``scene_id``, ``page``,
        ``line_type``, ``stage_direction_style_id``, ``line_parts``).
    :param previous_line: Preceding ``ScriptLineRevisionAssociation`` used to
        set linked-list ``next_line`` / ``previous_line`` pointers.
    :param with_association: When ``True`` (default) a
        ``ScriptLineRevisionAssociation`` is created and its pointers set.
        Pass ``False`` when the caller will manage the association itself
        (e.g. the PATCH "updated" branch).
    :returns: ``(association_or_None, line_object)`` tuple.
    """
    line_obj = ScriptLine(
        act_id=line["act_id"],
        scene_id=line["scene_id"],
        page=line["page"],
        line_type=ScriptLineType(line["line_type"]),
        stage_direction_style_id=line["stage_direction_style_id"],
    )
    session.add(line_obj)
    session.flush()

    line_association = None
    if with_association:
        line_association = ScriptLineRevisionAssociation(
            revision_id=revision.id, line_id=line_obj.id
        )
        session.add(line_association)
        session.flush()

        if previous_line:
            # previous_line.next_line may already point to real content (e.g. a
            # blank line appended to a page that isn't the script's last one) —
            # preserve it on the new line instead of dropping it, or the forward
            # chain is permanently severed from everything after it even though
            # those associations still exist in the table.
            old_next = previous_line.next_line
            previous_line.next_line = line_obj
            line_association.previous_line = previous_line.line
            line_association.next_line = old_next
            if old_next is not None:
                next_association = session.get(
                    ScriptLineRevisionAssociation, (revision.id, old_next.id)
                )
                if next_association is not None:
                    next_association.previous_line = line_obj
                else:
                    # previous_line.next_line pointed at a line with no
                    # association in this revision — the chain was already
                    # broken ahead of this insert point. Raise now, with the
                    # context to diagnose it, rather than let line_association
                    # keep a next_line_id that the composite FK on
                    # (revision_id, next_line_id) will reject as an opaque
                    # IntegrityError at commit.
                    get_logger().error(
                        f"create_new_line: previous_line.next_line="
                        f"{old_next.id} has no ScriptLineRevisionAssociation "
                        f"for revision={revision.id} — the chain is already "
                        f"broken ahead of this insert (previous_line="
                        f"{previous_line.line_id})"
                    )
                    raise ValueError(
                        f"Cannot insert a new line after line "
                        f"{previous_line.line_id}: its next line "
                        f"{old_next.id} has no association in revision "
                        f"{revision.id}."
                    )
            session.flush()

    for line_part in line["line_parts"]:
        part_obj = ScriptLinePart(
            line_id=line_obj.id,
            part_index=line_part["part_index"],
            character_id=line_part["character_id"],
            character_group_id=line_part["character_group_id"],
            line_text=line_part["line_text"],
        )
        session.add(part_obj)
        line_obj.line_parts.append(part_obj)

    session.flush()
    return line_association, line_obj


def find_page_insertion_point(
    session: Session, revision_id: int, page: int
) -> tuple[ScriptLineRevisionAssociation | None, ScriptLineRevisionAssociation | None]:
    """Find where new lines of a page go in a revision's line list.

    Page numbers need not be contiguous (deleting a scene leaves pages with no lines,
    and the script may then start after page 1), so this follows the list instead of
    looking for ``page - 1``.

    :param session: Active SQLAlchemy session.
    :param revision_id: The revision.
    :param page: The page the new lines are on.
    :returns: ``(before, after)``: the last line on an earlier page (``None`` if the
        new lines start the script) and the line that follows it, which is on this
        page or a later one (``None`` if the new lines end the script).
    :raises ValueError: If the revision's line list is not a single list.
    """
    associations = session.scalars(
        select(ScriptLineRevisionAssociation)
        .where(ScriptLineRevisionAssociation.revision_id == revision_id)
        .options(selectinload(ScriptLineRevisionAssociation.line))
    ).all()
    by_line_id = {a.line_id: a for a in associations}
    first_lines = [a for a in associations if a.previous_line_id is None]
    if associations and len(first_lines) != 1:
        raise ValueError(
            f"revision {revision_id} has {len(first_lines)} first lines "
            f"({sorted(a.line_id for a in first_lines)})"
        )

    before = None
    current = first_lines[0] if first_lines else None
    seen: set[int] = set()
    while current is not None and (current.line.page or 0) < page:
        seen.add(current.line_id)
        before = current
        next_id = current.next_line_id
        current = by_line_id.get(next_id)
        if next_id is not None and (current is None or next_id in seen):
            raise ValueError(
                f"revision {revision_id}: line {before.line_id} has a broken link "
                f"to line {next_id}"
            )
    return before, current


def link_as_first_line(
    session: Session, association: ScriptLineRevisionAssociation
) -> None:
    """Link a new, unlinked association in front of the revision's first line.

    :param session: Active SQLAlchemy session.
    :param association: The new association.
    """
    old_first = session.scalars(
        select(ScriptLineRevisionAssociation).where(
            ScriptLineRevisionAssociation.revision_id == association.revision_id,
            ScriptLineRevisionAssociation.previous_line_id.is_(None),
            ScriptLineRevisionAssociation.line_id != association.line_id,
        )
    ).first()
    if old_first is not None:
        new_line = session.get(ScriptLine, association.line_id)
        association.next_line = old_first.line
        old_first.previous_line = new_line
    session.flush()
