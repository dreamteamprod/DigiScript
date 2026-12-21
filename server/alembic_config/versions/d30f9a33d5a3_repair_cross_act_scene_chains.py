"""repair_cross_act_scene_chains

Revision ID: d30f9a33d5a3
Revises: f341c640b571
Create Date: 2026-12-21 23:01:49.546720


Until now, moving a scene to another act left the old act's chain pointing at
it: a scene could follow a scene in a different act, and an act's first scene
could belong to another act.

The order before the move cannot always be recovered, because the move
overwrote the moved scene's own previous scene. A scene is therefore only
re-attached when there is one possible place for it: it is the only scene
following another act's scene, and the act has no other unlinked scene.
Otherwise it is detached, logged, and left for the user to order on the Acts &
Scenes page.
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


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, act_id, previous_scene_id FROM scene ORDER BY id")
    ).all()
    scene_acts = {row.id: row.act_id for row in rows}
    acts = conn.execute(sa.text("SELECT id, first_scene_id FROM act")).all()

    for act_id, first_id in acts:
        scenes = {row.id: row.previous_scene_id for row in rows if row.act_id == act_id}
        # Scenes which follow a scene in another act
        strays = [
            sid
            for sid, previous in scenes.items()
            if previous in scene_acts and previous not in scenes
        ]
        foreign_first = first_id is not None and first_id not in scenes
        if not strays and not foreign_first:
            continue

        # A scene with nothing before it, other than the act's first scene, means
        # there is more than one place a stray could belong
        loose = [
            sid
            for sid, previous in scenes.items()
            if previous is None and sid != first_id
        ]
        if len(strays) == 1:
            stray = strays[0]
            if stray == first_id or (foreign_first and not loose):
                _set_previous(conn, stray, None)
                _set_first(conn, act_id, stray)
                continue
            tail = _find_tail(first_id, scenes)
            if tail is not None and not loose:
                _set_previous(conn, stray, tail)
                continue

        for stray in strays:
            _set_previous(conn, stray, None)
        if foreign_first:
            _set_first(conn, act_id, None)
        if scenes:
            logger.warning(
                "Could not work out the scene order of act %s (detached scenes: %s). "
                "Set its first scene and scene order on the Acts & Scenes page.",
                act_id,
                strays,
            )


def downgrade() -> None:
    pass  # data repair cannot be reversed
