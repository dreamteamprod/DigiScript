"""repair_cross_act_scene_chains

Revision ID: d30f9a33d5a3
Revises: f341c640b571
Create Date: 2026-12-21 23:01:49.546720


Until now, moving a scene to another act left the old act's chain pointing at
it: a scene could follow a scene in a different act, and an act's first scene
could belong to another act.

The order before the move cannot always be recovered, because the move
overwrote the moved scene's own previous scene. A "stray" (a scene following a
scene in another act) is handled like this:

- If it is already the act's first scene, only the link is removed.
- If it is the act's only stray and the act has no other unlinked scene, it
  replaces a first scene which belongs to another act, or goes on the end of the
  chain from the act's own first scene, if that chain has one loop-free end.
- Otherwise it is detached, for the user to order on the Acts & Scenes page.

A first scene belonging to another act is cleared unless a stray replaces it.
Every change is logged.
"""

import logging
from typing import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "d30f9a33d5a3"
down_revision: str | None = "f341c640b571"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


logger = logging.getLogger("alembic.runtime.migration")


def _find_tail(first_id: int | None, scenes: dict) -> int | None:
    """
    Find the last scene of the chain starting at an act's first scene.

    :param first_id: The act's first scene ID
    :param scenes: ``{scene_id: previous_scene_id}`` for the act's own scenes
    :returns: The last scene ID, or None if there is no single, loop-free end
    """
    if first_id not in scenes:
        return None
    visited = set()
    current = first_id
    while current not in visited:
        visited.add(current)
        successors = [sid for sid, previous in scenes.items() if previous == current]
        if not successors:
            return current
        if len(successors) > 1:
            return None
        current = successors[0]
    return None


def _set_previous(conn, scene_id: int, previous_id: int | None):
    conn.execute(
        sa.text("UPDATE scene SET previous_scene_id = :previous WHERE id = :id"),
        {"previous": previous_id, "id": scene_id},
    )


def _set_first(conn, act_id: int, scene_id: int | None):
    conn.execute(
        sa.text("UPDATE act SET first_scene_id = :scene WHERE id = :id"),
        {"scene": scene_id, "id": act_id},
    )


def _place_stray(conn, act, scenes: dict, stray: int, label: str, describe) -> bool:
    """
    Re-attach an act's only stray scene, if there is one possible place for it.

    :param conn: Database connection
    :param act: Row with the act's ``id`` and ``first_scene_id``
    :param scenes: ``{scene_id: previous_scene_id}`` for the act's own scenes
    :param stray: ID of the scene which follows a scene in another act
    :param label: Show and act names, for logging
    :param describe: Returns the name of a scene ID, for logging
    :returns: True if the scene was placed
    """
    first_id = act.first_scene_id
    if stray == first_id:
        _set_previous(conn, stray, None)
        logger.warning(
            "%s: first scene %s no longer follows a scene in another act.",
            label,
            describe(stray),
        )
        return True

    # A scene with nothing before it, other than the act's first scene, means
    # there is more than one place a stray could belong
    if any(previous is None and sid != first_id for sid, previous in scenes.items()):
        return False

    if first_id is not None and first_id not in scenes:
        _set_previous(conn, stray, None)
        _set_first(conn, act.id, stray)
        logger.warning("%s: %s is now the first scene.", label, describe(stray))
        return True

    tail = _find_tail(first_id, scenes)
    if tail is None:
        return False
    _set_previous(conn, stray, tail)
    logger.warning("%s: %s now follows %s.", label, describe(stray), describe(tail))
    return True


def _repair_act(conn, act, scenes: dict, scene_names: dict):
    """
    Repair the scene chain of one act.

    :param conn: Database connection
    :param act: Row with the act's ``id``, ``first_scene_id`` and names
    :param scenes: ``{scene_id: previous_scene_id}`` for the act's own scenes
    :param scene_names: ``{scene_id: name}`` for every scene
    """
    act_id, first_id = act.id, act.first_scene_id
    # Scenes which follow a scene in another act
    strays = [
        sid
        for sid, previous in scenes.items()
        if previous in scene_names and previous not in scenes
    ]
    foreign_first = first_id is not None and first_id not in scenes
    if not strays and not foreign_first:
        return

    label = f"Show '{act.show_name}', act '{act.name}' (ID {act_id})"

    def describe(sid: int) -> str:
        return f"'{scene_names[sid]}' (ID {sid})"

    if len(strays) == 1 and _place_stray(conn, act, scenes, strays[0], label, describe):
        return

    for stray in strays:
        _set_previous(conn, stray, None)
    if foreign_first:
        _set_first(conn, act_id, None)
        # An act whose only scene was moved out has nothing to set
        advice = " Set a first scene on the Acts & Scenes page." if scenes else ""
        logger.warning(
            "%s: removed its first scene, which is in another act.%s", label, advice
        )
    if strays:
        logger.warning(
            "%s: could not work out the scene order. Set it on the Acts & Scenes "
            "page for: %s.",
            label,
            ", ".join(describe(sid) for sid in strays),
        )


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, act_id, previous_scene_id, name FROM scene ORDER BY id")
    ).all()
    scene_names = {row.id: row.name for row in rows}
    acts = conn.execute(
        sa.text(
            "SELECT act.id, act.first_scene_id, act.name, shows.name AS show_name "
            "FROM act LEFT JOIN shows ON shows.id = act.show_id"
        )
    ).all()

    for act in acts:
        scenes = {row.id: row.previous_scene_id for row in rows if row.act_id == act.id}
        _repair_act(conn, act, scenes, scene_names)


def downgrade() -> None:
    pass  # data repair cannot be reversed
