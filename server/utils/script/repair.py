"""Reading and saving the pages of a revision whose line order is broken.

The links between lines cannot be trusted here, so a page is every line stored with
its number, put in the best order the links allow. A person then corrects it and
saves it, which links the page between its neighbours again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from sqlalchemy import select

from models.script import ScriptLine, ScriptLineRevisionAssociation
from utils.script.line_order import link_lines
from utils.script.line_to_ydoc import is_usable_page


if TYPE_CHECKING:
    from sqlalchemy.orm import Session


class LineLinks(NamedTuple):
    """A line of a revision, as stored."""

    line_id: int
    previous_line_id: int | None
    next_line_id: int | None
    page: int | None


def line_links(session: Session, revision_id: int) -> dict[int, LineLinks]:
    """The stored links of every line of a revision, by line id."""
    rows = session.execute(
        select(
            ScriptLineRevisionAssociation.line_id,
            ScriptLineRevisionAssociation.previous_line_id,
            ScriptLineRevisionAssociation.next_line_id,
            ScriptLine.page,
        )
        .join(ScriptLine, ScriptLine.id == ScriptLineRevisionAssociation.line_id)
        .where(ScriptLineRevisionAssociation.revision_id == revision_id)
    )
    return {row.line_id: LineLinks(*row) for row in rows}


def shown_pages(lines: dict[int, LineLinks]) -> dict[int, int]:
    """The page each line is shown and repaired on.

    That is its own page number. A line without a usable one goes with the nearest
    line before it which has one, or failing that on the script's first page.
    """
    first_page = min(
        (line.page for line in lines.values() if is_usable_page(line.page)), default=1
    )
    pages: dict[int, int] = {}
    for line_id in lines:
        current = line_id
        passed: list[int] = []
        while current in lines and current not in pages:
            if is_usable_page(lines[current].page):
                pages[current] = lines[current].page
                break
            if current in passed:
                break
            passed.append(current)
            current = lines[current].previous_line_id
        found = pages.get(current, first_page)
        for passed_id in passed:
            pages[passed_id] = found
    return pages


def linked_both_ways(lines: dict[int, LineLinks], first: int, second: int) -> bool:
    """Whether *second* follows *first* according to both of them."""
    return (
        lines[first].next_line_id == second and lines[second].previous_line_id == first
    )


def order_page(
    lines: dict[int, LineLinks], pages: dict[int, int], page: int
) -> list[int]:
    """The ids of one page's lines, in the best order their links allow.

    Links which both lines agree on are used first, then forward links, then
    backward ones. Runs of lines coming from an earlier page are put first and
    runs leading to a later page last, otherwise they are in id order.

    :param lines: From :func:`line_links`.
    :param pages: From :func:`shown_pages`.
    :param page: The page number.
    """
    members = sorted(line_id for line_id, number in pages.items() if number == page)
    on_page = set(members)
    after: dict[int, int] = {}
    led_to: set[int] = set()

    def join(first: int, second: int) -> None:
        if first not in on_page or second not in on_page:
            return
        if first in after or second in led_to:
            return
        end = second
        while end in after:
            end = after[end]
        if end == first:
            # Would close a loop
            return
        after[first] = second
        led_to.add(second)

    for line_id in members:
        following = lines[line_id].next_line_id
        if following in on_page and lines[following].previous_line_id == line_id:
            join(line_id, following)
    for line_id in members:
        join(line_id, lines[line_id].next_line_id)
    for line_id in members:
        join(lines[line_id].previous_line_id, line_id)

    runs = []
    for head in members:
        if head in led_to:
            continue
        run = [head]
        while run[-1] in after:
            run.append(after[run[-1]])
        runs.append(run)

    def position(run: list[int]) -> tuple[int, int]:
        previous = lines[run[0]].previous_line_id
        if previous in pages and pages[previous] < page:
            return 0, run[0]
        following = lines[run[-1]].next_line_id
        if following in pages and pages[following] > page:
            return 2, run[0]
        return 1, run[0]

    return [line_id for run in sorted(runs, key=position) for line_id in run]


def page_breaks(lines: dict[int, LineLinks], order: list[int]) -> list[int]:
    """Where a page's order is a guess.

    :returns: Each index ``n`` for which neither link says that ``order[n]``
        follows ``order[n - 1]``.
    """
    return [
        index
        for index, (first, second) in enumerate(zip(order, order[1:]), start=1)
        if lines[first].next_line_id != second
        and lines[second].previous_line_id != first
    ]


def relink_page(
    session: Session,
    revision_id: int,
    page: int,
    page_lines: list[ScriptLineRevisionAssociation],
    removed: dict[int, int | None],
) -> None:
    """Link a repaired page between the nearest pages which have lines.

    The page's own outer links are not used, as they may be what is broken.

    :param page_lines: The page's associations, in their new order. Their lines
        must already be on this page.
    :param removed: Each line id no longer in the revision, mapped to the id of the
        line which replaced it, or None if it was deleted.
    """
    if removed:
        for association in session.scalars(
            select(ScriptLineRevisionAssociation).where(
                ScriptLineRevisionAssociation.revision_id == revision_id
            )
        ):
            if association.next_line_id in removed:
                association.next_line_id = removed[association.next_line_id]
            if association.previous_line_id in removed:
                association.previous_line_id = removed[association.previous_line_id]
    session.flush()

    lines = line_links(session, revision_id)
    pages = shown_pages(lines)
    saved = {association.line_id for association in page_lines}
    others = {
        number
        for line_id, number in pages.items()
        if number != page and line_id not in saved
    }
    earlier = max((number for number in others if number < page), default=None)
    later = min((number for number in others if number > page), default=None)
    before_id = None if earlier is None else order_page(lines, pages, earlier)[-1]
    after_id = None if later is None else order_page(lines, pages, later)[0]
    link_lines(session, revision_id, before_id, page_lines, after_id)
    session.flush()
    # Relationships loaded before the links changed would otherwise be read as they were
    session.expire_all()
