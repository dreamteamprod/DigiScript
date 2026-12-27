"""align script line acts with scenes

Revision ID: 07ff1be0fc5d
Revises: 891bdeaab5bc
Create Date: 2026-12-27 15:05:34.093722


Until now, moving a scene to another act left the scene's script lines on the old
act, so deleting that act deleted them. Each line is put on the act of its scene,
which is what the user moved. Lines already deleted can't be recovered.

Compiled scripts hold each line's act, so those of changed revisions are dropped.
"""

import logging
from typing import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "07ff1be0fc5d"
down_revision: str | None = "891bdeaab5bc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


logger = logging.getLogger("alembic.runtime.migration")

# Lines whose act isn't their scene's. A scene without an act says nothing
_MISMATCHED = (
    "SELECT script_lines.id FROM script_lines "
    "JOIN scene ON scene.id = script_lines.scene_id "
    "WHERE scene.act_id IS NOT NULL AND script_lines.act_id IS NOT scene.act_id"
)


def upgrade() -> None:
    conn = op.get_bind()
    moved = conn.execute(
        sa.text(
            "SELECT shows.name AS show_name, scene.name AS scene_name, "
            "scene.id AS scene_id, COUNT(*) AS line_count "
            "FROM script_lines "
            "JOIN scene ON scene.id = script_lines.scene_id "
            "LEFT JOIN shows ON shows.id = scene.show_id "
            f"WHERE script_lines.id IN ({_MISMATCHED}) "
            "GROUP BY scene.id ORDER BY scene.id"
        )
    ).all()
    if not moved:
        return

    conn.execute(
        sa.text(
            "DELETE FROM compiled_scripts WHERE revision_id IN ("
            "SELECT revision_id FROM script_line_revision_association "
            f"WHERE line_id IN ({_MISMATCHED}))"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE script_lines SET act_id = "
            "(SELECT scene.act_id FROM scene WHERE scene.id = script_lines.scene_id) "
            f"WHERE id IN ({_MISMATCHED})"
        )
    )
    for row in moved:
        logger.warning(
            "Show '%s', scene '%s' (ID %d): moved %d script line(s) to the scene's act.",
            row.show_name,
            row.scene_name,
            row.scene_id,
            row.line_count,
        )


def downgrade() -> None:
    pass  # data repair cannot be reversed
