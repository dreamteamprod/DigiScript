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

from digi_server.logger import get_logger
from models.cue import CueAssociation
from models.script import (
    ScriptCuts,
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
    ScriptLineType,
)
from utils.show.line_type_validator import LineTypeValidatorRegistry
from utils.show.script_lines import act_of_scene


if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from models.script import ScriptRevision
    from models.show import Show


# The range of integers SQLite can hold
MIN_DB_INTEGER = -(2**63)
MAX_DB_INTEGER = 2**63 - 1


def _is_id(value) -> bool:
    """Whether *value* can be stored in an integer column."""
    # Not isinstance, which would let booleans through
    return type(value) is int and MIN_DB_INTEGER <= value <= MAX_DB_INTEGER


def _is_optional_id(value) -> bool:
    return value is None or _is_id(value)


def _is_optional_text(value) -> bool:
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    try:
        # A lone surrogate can arrive in JSON, but can't be stored
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


_LINE_FIELDS = {
    "act_id": _is_optional_id,
    "scene_id": _is_optional_id,
    "stage_direction_style_id": _is_optional_id,
    "line_type": lambda value: value is not None,
    "line_parts": lambda value: isinstance(value, list),
}

_LINE_PART_FIELDS = {
    "part_index": _is_id,
    "character_id": _is_optional_id,
    "character_group_id": _is_optional_id,
    "line_text": _is_optional_text,
}


def _field_error(data, fields: dict, name: str) -> str | None:
    if not isinstance(data, dict):
        return f"{name} must be an object"
    for field, is_valid in fields.items():
        if field not in data or not is_valid(data[field]):
            return f"{name} has a missing or invalid `{field}`"
    return None


def line_shape_error(line_json) -> str | None:
    """Check that a line from a request has the fields needed to store it.

    A value of the wrong type can fail to store, or be stored and then stop
    its page from being read. ``page`` is not checked here. ``validate_line``
    checks the line type rules, but not that referenced ids exist.

    :param line_json: Line data from the request body.
    :returns: A description of the first problem, or None.
    """
    if error := _field_error(line_json, _LINE_FIELDS, "Line"):
        return error
    for part in line_json["line_parts"]:
        if error := _field_error(part, _LINE_PART_FIELDS, "Line part"):
            return error
    return None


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

    Both the REST endpoints and the collaborative save path use this function so
    the line-creation logic stays in one place.

    :param session: Active SQLAlchemy session.
    :param revision: The target ``ScriptRevision``.
    :param line: Dict of line fields (``act_id``, ``scene_id``, ``page``,
        ``line_type``, ``stage_direction_style_id``, ``line_parts``).
    :param previous_line: Preceding ``ScriptLineRevisionAssociation`` used to
        set linked-list ``next_line`` / ``previous_line`` pointers.
    :param with_association: When ``True`` (default) a
        ``ScriptLineRevisionAssociation`` is created and its pointers set.
        Pass ``False`` when the caller will manage the association itself
        (e.g. when replacing an edited line).
    :returns: ``(association_or_None, line_object)`` tuple.
    """
    # From the scene, as the caller's copy predates any move of the scene
    line_obj = ScriptLine(
        act_id=act_of_scene(session, line["scene_id"], line["act_id"]),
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


def validate_page_line(show: Show, line_json, page: int) -> tuple[bool, str]:
    """Validate a line from a request which is about to be written to ``page``.

    :param show: Show model instance.
    :param line_json: Line data from the request body.
    :param page: The page number given in the request.
    :returns: ``(is_valid, error_message)`` tuple.
    """
    if shape_error := line_shape_error(line_json):
        return False, shape_error
    valid_status, valid_reason = validate_line(show, line_json)
    # A line is stored under its own page number, not the requested one
    if valid_status and line_json.get("page") != page:
        return False, "Line page does not match the requested page"
    return valid_status, valid_reason


def replace_line(
    session: Session,
    revision: ScriptRevision,
    association: ScriptLineRevisionAssociation,
    line: dict,
) -> None:
    """Point *association* at a new line built from *line*, moving the
    revision's cues and cuts across to it.

    The old line is left in place, as other links may still refer to it.

    :param session: Active SQLAlchemy session.
    :param revision: The revision being changed.
    :param association: The revision's association for the line being replaced.
    :param line: Dict of line fields, as :func:`create_new_line` takes.
    """
    old_line = association.line
    _, new_line = create_new_line(session, revision, line, None, with_association=False)
    association.line = new_line

    for old_cue_assoc in session.scalars(
        select(CueAssociation).where(
            CueAssociation.revision_id == revision.id,
            CueAssociation.line_id == old_line.id,
        )
    ).all():
        session.add(
            CueAssociation(
                revision_id=revision.id,
                line_id=new_line.id,
                cue_id=old_cue_assoc.cue_id,
                group_id=old_cue_assoc.group_id,
                sort_order=old_cue_assoc.sort_order,
            )
        )
        session.delete(old_cue_assoc)

    # Parts are matched by index, or by position if the old indexes can't tell
    # them apart, as cuts must not be merged
    old_parts = list(old_line.line_parts)
    # The relationship can list a new part twice
    built_parts = list(dict.fromkeys(new_line.line_parts))
    indexes = {part.part_index for part in old_parts}
    if None in indexes or len(indexes) != len(old_parts):
        matches = dict(zip(old_parts, built_parts))
    else:
        by_index = {part.part_index: part for part in built_parts}
        matches = {part: by_index.get(part.part_index) for part in old_parts}
    for old_part in old_parts:
        for old_cut in session.scalars(
            select(ScriptCuts).where(
                ScriptCuts.revision_id == revision.id,
                ScriptCuts.line_part_id == old_part.id,
            )
        ).all():
            if new_part := matches.get(old_part):
                session.add(
                    ScriptCuts(revision_id=revision.id, line_part_id=new_part.id)
                )
            session.delete(old_cut)
    session.flush()
