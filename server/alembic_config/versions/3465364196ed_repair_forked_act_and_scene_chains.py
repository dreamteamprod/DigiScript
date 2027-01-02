"""repair forked act and scene chains

Revision ID: 3465364196ed
Revises: d30f9a33d5a3
Create Date: 2026-12-27 11:57:25.118085


Until now the API let two scenes, or two acts, have the same previous entry. A
walk of the order follows only one of them, so the others were silently missed.

Self-links, links to entries which don't exist and links which leave the act (for
scenes) or the show (for acts) are removed, as are a first scene belonging to
another act and a first act belonging to another show. Each forked chain is then
joined into a single line: every branch is kept whole, and the branch starting
with the lowest ID comes first. A first scene or act part way through a chain is
moved to its start. Loops are left as they are, but a first scene or act in one, or
leading off one, is removed, as there is no start to move it to. Every change and
loop is logged.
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


shows = sa.table("shows", sa.column("id"), sa.column("name"), sa.column("first_act_id"))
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


def _walk(followers: dict, start: int) -> list:
    """
    :param followers: As returned by :func:`_followers`
    :param start: An entry with no previous one
    :returns: The start and every entry which follows it, depth first and lowest ID
        first
    """
    order, pending = [], [start]
    while pending:
        current = pending.pop()
        order.append(current)
        pending.extend(reversed(followers.get(current, [])))
    return order


def _chain_start(previous: dict, entry_id: int) -> int | None:
    """
    :param previous: ``{entry_id: previous_entry_id}``
    :param entry_id: Entry to walk back from
    :returns: The start of its chain, or None if the chain loops
    """
    visited = set()
    while entry_id not in visited:
        visited.add(entry_id)
        if previous[entry_id] is None:
            return entry_id
        entry_id = previous[entry_id]
    return None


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
        order = _walk(followers, start)
        if any(len(followers.get(entry_id, [])) > 1 for entry_id in order):
            orders.append(order)
    return orders


def _set_previous(conn, table, column: str, entry_id: int, previous_id: int | None):
    conn.execute(
        table.update().where(table.c.id == entry_id).values({column: previous_id})
    )


def _repair_group(conn, table, column: str, rows: list, label: str) -> dict:
    """
    Repair the chain of one show's acts, or of one act's scenes.

    :param conn: Database connection
    :param table: Table the entries are in
    :param column: Name of its previous-entry column
    :param rows: The entries of the group
    :param label: What the group is, for logging
    :returns: ``{entry_id: previous_entry_id}`` as repaired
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

    # Anything which can't be reached from a start is in, or leads off, a loop
    followers = _followers(previous)
    reached = {
        entry_id
        for first in followers.get(None, [])
        for entry_id in _walk(followers, first)
    }
    looped = [names[entry_id] for entry_id in previous if entry_id not in reached]
    if looped:
        logger.warning(
            "%s: the order loops back on itself, leaving out %s. Fix it on the Acts "
            "& Scenes page, then check which entry is first.",
            label,
            ", ".join(looped),
        )
    return previous


def _repair_first(conn, table, column: str, row, links: dict, label: str, kind: str):
    """
    Repair a show's first act, or an act's first scene.

    :param conn: Database connection
    :param table: Table holding the pointer
    :param column: Name of the pointer column
    :param row: The show or act
    :param links: ``{entry_id: previous_entry_id}`` of the entries it may point to
    :param label: What the show or act is, for logging
    :param kind: ``"act"`` or ``"scene"``
    """
    current = getattr(row, column)
    if current is None:
        return
    if current not in links:
        start = None
        message = f"removed its first {kind}, which does not belong to it. Set one"
    else:
        start = _chain_start(links, current)
        if start == current:
            return
        if start is None:
            message = f"removed its first {kind}, as the {kind} order loops. Set one"
        else:
            message = (
                f"moved its first {kind} to the start of the {kind} order. Check it"
            )
    conn.execute(table.update().where(table.c.id == row.id).values({column: start}))
    page = "show config" if kind == "act" else "Acts & Scenes"
    logger.warning("%s: %s on the %s page.", label, message, page)


def upgrade() -> None:
    conn = op.get_bind()
    show_rows = conn.execute(sa.select(shows).order_by(shows.c.id)).all()
    show_names = {row.id: row.name for row in show_rows}
    act_rows = conn.execute(sa.select(acts).order_by(acts.c.id)).all()
    scene_rows = conn.execute(sa.select(scenes).order_by(scenes.c.id)).all()

    acts_by_show = defaultdict(list)
    for act in act_rows:
        acts_by_show[act.show_id].append(act)
    act_links = {}
    for show_id, rows in acts_by_show.items():
        label = f"Show '{show_names.get(show_id)}', acts"
        act_links[show_id] = _repair_group(conn, acts, "previous_act_id", rows, label)

    for show in show_rows:
        links = act_links.get(show.id, {})
        label = f"Show '{show.name}'"
        _repair_first(conn, shows, "first_act_id", show, links, label, "act")

    scenes_by_act = defaultdict(list)
    for scene in scene_rows:
        scenes_by_act[scene.act_id].append(scene)

    for act in act_rows:
        rows = scenes_by_act.pop(act.id, [])
        label = f"Show '{show_names.get(act.show_id)}', act '{act.name}' (ID {act.id})"
        links = _repair_group(conn, scenes, "previous_scene_id", rows, label)
        _repair_first(conn, acts, "first_scene_id", act, links, label, "scene")


def downgrade() -> None:
    pass  # data repair cannot be reversed
