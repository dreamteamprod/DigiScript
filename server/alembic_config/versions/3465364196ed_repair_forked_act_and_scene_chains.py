"""repair forked act and scene chains

Revision ID: 3465364196ed
Revises: d30f9a33d5a3
Create Date: 2026-12-27 11:57:25.118085


Until now the API let two scenes, or two acts, have the same previous entry. A
walk of the order follows only one of them, so the others were silently missed.

Links which leave the act (for scenes) or the show (for acts) are removed, as is
a first scene belonging to another act. Each forked chain is then joined into a
single line: every branch is kept whole, and the branch starting with the lowest
ID comes first. Loops are left alone. Every change is logged.
"""

import logging
from collections import defaultdict
from typing import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "3465364196ed"
down_revision: str | None = "d30f9a33d5a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


logger = logging.getLogger("alembic.runtime.migration")


shows = sa.table("shows", sa.column("id"), sa.column("name"))
acts = sa.table(
    "act",
    sa.column("id"),
    sa.column("show_id"),
    sa.column("name"),
    sa.column("first_scene_id"),
    sa.column("previous_act_id"),
)
scenes = sa.table(
    "scene",
    sa.column("id"),
    sa.column("act_id"),
    sa.column("name"),
    sa.column("previous_scene_id"),
)


def _followers(previous: dict) -> dict:
    """
    :param previous: ``{entry_id: previous_entry_id}``
    :returns: ``{entry_id: [IDs which follow it, lowest first]}``
    """
    followers = defaultdict(list)
    for entry_id in sorted(previous):
        followers[previous[entry_id]].append(entry_id)
    return followers


def _join_forks(previous: dict) -> list:
    """
    Put every forked chain into a single order, one whole branch after another.

    :param previous: ``{entry_id: previous_entry_id}``, where every previous entry
        is also a key, or None
    :returns: The new order of each chain which was forked, as lists of IDs
    """
    followers = _followers(previous)
    orders = []
    for start in followers.get(None, []):
        order, pending = [], [start]
        while pending:
            current = pending.pop()
            order.append(current)
            pending.extend(reversed(followers.get(current, [])))
        if any(len(followers.get(entry_id, [])) > 1 for entry_id in order):
            orders.append(order)
    return orders


def _set_previous(conn, table, column: str, entry_id: int, previous_id: int | None):
    conn.execute(
        table.update().where(table.c.id == entry_id).values({column: previous_id})
    )


def _repair_group(conn, table, column: str, rows: list, label: str):
    """
    Repair the chain of one show's acts, or of one act's scenes.

    :param conn: Database connection
    :param table: Table the entries are in
    :param column: Name of its previous-entry column
    :param rows: The entries of the group
    :param label: What the group is, for logging
    """
    names = {row.id: f"'{row.name}' (ID {row.id})" for row in rows}
    previous = {row.id: getattr(row, column) for row in rows}

    for entry_id, previous_id in previous.items():
        if previous_id is None:
            continue
        if previous_id == entry_id or previous_id not in previous:
            previous[entry_id] = None
            _set_previous(conn, table, column, entry_id, None)
            logger.warning(
                "%s: removed an invalid link from %s. Check the order on the Acts "
                "& Scenes page.",
                label,
                names[entry_id],
            )

    for order in _join_forks(previous):
        for before, entry_id in zip(order, order[1:]):
            if previous[entry_id] != before:
                previous[entry_id] = before
                _set_previous(conn, table, column, entry_id, before)
        logger.warning(
            "%s: the order was forked and is now %s. Check it on the Acts & Scenes "
            "page.",
            label,
            ", ".join(names[entry_id] for entry_id in order),
        )

    # Only a loop can still have two followers, and it has no start to order from
    looped = [
        names[entry_id]
        for entry_id, following in _followers(previous).items()
        if entry_id is not None and len(following) > 1
    ]
    if looped:
        logger.warning(
            "%s: the order loops back on itself at %s. Fix it on the Acts & Scenes "
            "page.",
            label,
            ", ".join(looped),
        )


def upgrade() -> None:
    conn = op.get_bind()
    show_names = {row.id: row.name for row in conn.execute(sa.select(shows))}
    act_rows = conn.execute(sa.select(acts).order_by(acts.c.id)).all()
    scene_rows = conn.execute(sa.select(scenes).order_by(scenes.c.id)).all()

    acts_by_show = defaultdict(list)
    for act in act_rows:
        acts_by_show[act.show_id].append(act)
    for show_id, rows in acts_by_show.items():
        label = f"Show '{show_names.get(show_id)}', acts"
        _repair_group(conn, acts, "previous_act_id", rows, label)

    scenes_by_act = defaultdict(list)
    for scene in scene_rows:
        scenes_by_act[scene.act_id].append(scene)

    for act in act_rows:
        rows = scenes_by_act.pop(act.id, [])
        label = f"Show '{show_names.get(act.show_id)}', act '{act.name}' (ID {act.id})"
        if act.first_scene_id is not None and act.first_scene_id not in {
            row.id for row in rows
        }:
            conn.execute(
                acts.update().where(acts.c.id == act.id).values(first_scene_id=None)
            )
            logger.warning(
                "%s: removed its first scene, which is not in the act. Set one on "
                "the Acts & Scenes page.",
                label,
            )
        _repair_group(conn, scenes, "previous_scene_id", rows, label)


def downgrade() -> None:
    pass  # data repair cannot be reversed
