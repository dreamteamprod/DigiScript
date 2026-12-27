"""The script lines which belong to acts and scenes.

A line stores its act as well as its scene, and the act is always the scene's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, or_, select

from models.script import ScriptLine, ScriptLineRevisionAssociation, ScriptRevision
from models.show import Scene


if TYPE_CHECKING:
    from sqlalchemy.orm import Session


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
