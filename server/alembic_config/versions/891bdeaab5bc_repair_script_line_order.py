"""repair_script_line_order

Revision ID: 891bdeaab5bc
Revises: 3465364196ed

Repairs script revisions left with more than one first line, by a collaborative
save which replaced the first line (#1707), by PATCH (#1684), or by posting an
emptied page 1 again (#1677).

Lines joined by their next pointers are kept together. Separate runs of lines are
ordered by page number, if their page ranges don't overlap. Otherwise the order is
unknown: the revision is left as it is, and reported. No line is ever removed.

Compiled scripts which are stale, after a repair or because a page is missing,
are dropped.
"""

import logging
from typing import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "891bdeaab5bc"
down_revision: str | None = "3465364196ed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


logger = logging.getLogger("alembic.runtime.migration")


def _runs(lines: dict) -> list[list[int]] | None:
    """
    Split lines into the runs joined by their next pointers.

    :param lines: ``{line_id: (page, previous_line_id, next_line_id)}``
    :returns: The runs, or None if they loop, meet or lead out of the revision
    """
    followers = {next_id for _, _, next_id in lines.values()}
    seen = set()
    runs = []
    for start in sorted(lines.keys() - followers):
        run = []
        current = start
        while current is not None:
            if current in seen or current not in lines:
                return None
            seen.add(current)
            run.append(current)
            current = lines[current][2]
        runs.append(run)
    return runs if len(seen) == len(lines) else None


def _line_order(lines: dict) -> list[int] | None:
    """
    Work out the order of a revision's lines.

    :param lines: ``{line_id: (page, previous_line_id, next_line_id)}``
    :returns: Every line id in order, or None if the order can't be known
    """
    runs = _runs(lines)
    if runs is None:
        return None

    ranges = []
    for run in runs:
        pages = [lines[i][0] for i in run if lines[i][0] and lines[i][0] >= 1]
        # Page numbers can't go backwards, and a run with none can't be placed
        if pages != sorted(pages) or (not pages and len(runs) > 1):
            return None
        ranges.append((pages[0] if pages else 0, pages[-1] if pages else 0, run))
    ranges.sort()
    if any(before[1] >= after[0] for before, after in zip(ranges, ranges[1:])):
        return None
    return [line_id for _, _, run in ranges for line_id in run]


def _drop_compiled_script(conn, revision_id: int):
    """Drop a stale compiled copy. The script is then loaded page by page, and
    compiled again on its next change."""
    conn.execute(
        sa.text("DELETE FROM compiled_scripts WHERE revision_id = :rev"),
        {"rev": revision_id},
    )


def _repair_revision(conn, row, lines: dict):
    """
    Repair the line order of one script revision.

    :param conn: Database connection
    :param row: Row with the revision's ``id``, ``revision`` and ``show_name``
    :param lines: ``{line_id: (page, previous_line_id, next_line_id)}``
    """
    order = _line_order(lines)
    if order is None:
        pages = sorted({page for page, _, _ in lines.values() if page is not None})
        logger.warning(
            "Show '%s', script revision %s (pages %s): the line order is broken "
            "and can't be worked out, so it was left unchanged. It can't be edited "
            "collaboratively.",
            row.show_name,
            row.revision,
            ", ".join(str(page) for page in pages),
        )
        return

    updates = []
    for index, line_id in enumerate(order):
        previous_id = order[index - 1] if index else None
        next_id = order[index + 1] if index + 1 < len(order) else None
        if lines[line_id][1:] != (previous_id, next_id):
            updates.append(
                {"rev": row.id, "line": line_id, "prev": previous_id, "next": next_id}
            )
    if not updates:
        # Compiling stored the pages after an emptied page as empty, or failed
        # and left an older copy
        pages = {page for page, _, _ in lines.values() if page and page >= 1}
        if pages and len(pages) != max(pages):
            _drop_compiled_script(conn, row.id)
        return

    conn.execute(
        sa.text(
            "UPDATE script_line_revision_association "
            "SET previous_line_id = :prev, next_line_id = :next "
            "WHERE revision_id = :rev AND line_id = :line"
        ),
        updates,
    )
    _drop_compiled_script(conn, row.id)
    logger.warning(
        "Show '%s', script revision %s: repaired the order of %d line(s).",
        row.show_name,
        row.revision,
        len(updates),
    )


def upgrade() -> None:
    conn = op.get_bind()
    revisions = conn.execute(
        sa.text(
            "SELECT r.id, r.revision, shows.name AS show_name "
            "FROM script_revisions r "
            "LEFT JOIN script ON script.id = r.script_id "
            "LEFT JOIN shows ON shows.id = script.show_id ORDER BY r.id"
        )
    ).all()
    for row in revisions:
        lines = {
            line.line_id: (line.page, line.previous_line_id, line.next_line_id)
            for line in conn.execute(
                sa.text(
                    "SELECT a.line_id, l.page, a.previous_line_id, a.next_line_id "
                    "FROM script_line_revision_association a "
                    "JOIN script_lines l ON l.id = a.line_id "
                    "WHERE a.revision_id = :rev"
                ),
                {"rev": row.id},
            )
        }
        _repair_revision(conn, row, lines)


def downgrade() -> None:
    pass  # data repair cannot be reversed
