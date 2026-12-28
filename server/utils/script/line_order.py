"""The stored order of a revision's lines.

The lines of a revision form one doubly linked list across all of its pages. A page
may have no lines, so the line before a page's first line can be on any earlier page.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from models.script import ScriptLine, ScriptLineRevisionAssociation
from utils.script.line_to_ydoc import is_usable_page


if TYPE_CHECKING:
    from sqlalchemy.orm import Session


PAGE_ORDER_ERROR = "Failed to establish page line order"


class LineOrderError(ValueError):
    """The stored line order is too broken to be read or changed.

    :param message: What the user is told.
    :param page: The page which could not be read, if the error is about one.
    """

    def __init__(self, message: str, page: int | None = None):
        super().__init__(message if page is None else f"{message} on page {page}")
        self.page = page


class BrokenScriptError(LineOrderError):
    """A revision's whole line order is broken. The message is shown to the user.

    :param message: What the user is told.
    :param problem: What is wrong with the order.
    """

    def __init__(self, message: str, problem: str):
        super().__init__(message)
        self.problem = problem


def _association(
    session: Session, revision_id: int, line_id: int | None
) -> ScriptLineRevisionAssociation | None:
    if line_id is None:
        return None
    return session.get(ScriptLineRevisionAssociation, (revision_id, line_id))


def _page_before(
    session: Session, revision_id: int, association: ScriptLineRevisionAssociation
) -> int | None:
    """The page of the nearest line before this one which has a usable page."""
    seen = {association.line_id}
    while association and (line := association.previous_line):
        if is_usable_page(line.page):
            return line.page
        if line.id in seen:
            break
        seen.add(line.id)
        association = _association(session, revision_id, line.id)
    return None


def read_page(
    session: Session, revision_id: int, page: int
) -> tuple[list[ScriptLineRevisionAssociation], bool]:
    """Every line of one page, in the best order available, however it is linked.

    A page's first line is one with no line before it, or whose line before is on
    another page. Lines without a usable page number are looked past when finding
    it, but a run of lines is only followed up to the next of them.

    A sound page is one run from one first line. Otherwise the run from each first
    line comes first, then the lines which none of those reach.

    :returns: ``(lines, sound)``. ``sound`` is False if the page is not one run.
    """
    associations = session.scalars(
        select(ScriptLineRevisionAssociation)
        .where(
            ScriptLineRevisionAssociation.revision_id == revision_id,
            ScriptLineRevisionAssociation.line.has(page=page),
        )
        .order_by(ScriptLineRevisionAssociation.line_id)
    ).all()
    firsts = [a for a in associations if _page_before(session, revision_id, a) != page]

    lines = []
    seen = set()

    def follow(current):
        while current and current.line.page == page and current.line_id not in seen:
            seen.add(current.line_id)
            lines.append(current)
            current = _association(session, revision_id, current.next_line_id)

    for first in firsts:
        follow(first)
    sound = len(firsts) <= 1 and len(lines) == len(associations)

    # Start at the lines which no other leftover line leads to, to keep runs whole
    leftovers = [a for a in associations if a.line_id not in seen]
    led_to = {a.next_line_id for a in leftovers}
    for start in sorted(leftovers, key=lambda a: a.line_id in led_to):
        follow(start)

    return lines, sound


def load_page(
    session: Session, revision_id: int, page: int
) -> list[ScriptLineRevisionAssociation]:
    """The lines of one page, in order.

    :raises LineOrderError: If the page's lines are not one run from one first line.
    """
    lines, sound = read_page(session, revision_id, page)
    if not sound:
        raise LineOrderError(PAGE_ORDER_ERROR, page)
    return lines


def check_pages(session: Session, revision_id: int) -> None:
    """Make sure every page of a revision can be read, as compiling needs.

    A different test from ``check_revision``: it checks each page on its own.

    :raises LineOrderError: For the first page which can't be.
    """
    # Held so that following the links is answered from the session, not queried
    associations = session.scalars(
        select(ScriptLineRevisionAssociation)
        .where(ScriptLineRevisionAssociation.revision_id == revision_id)
        .options(selectinload(ScriptLineRevisionAssociation.line))
    ).all()
    pages = {a.line.page for a in associations if is_usable_page(a.line.page)}
    for page in sorted(pages):
        load_page(session, revision_id, page)


def page_neighbours(
    session: Session,
    revision_id: int,
    page: int,
    lines: list[ScriptLineRevisionAssociation],
) -> tuple[int | None, int | None]:
    """The ids of the lines either side of a page.

    :param lines: The page's lines, from ``load_page``. May be empty.
    :returns: ``(id of the line before, id of the line after)``.
    :raises LineOrderError: If a page needed to find them can't be read.
    """
    if lines:
        return lines[0].previous_line_id, lines[-1].next_line_id

    def nearest(aggregate, condition):
        number = session.scalar(
            select(aggregate(ScriptLine.page))
            .join(
                ScriptLineRevisionAssociation,
                ScriptLineRevisionAssociation.line_id == ScriptLine.id,
            )
            .where(
                ScriptLineRevisionAssociation.revision_id == revision_id,
                ScriptLine.page >= 1,
                condition,
            )
        )
        if number is None:
            return None
        found = load_page(session, revision_id, number)
        if not found:
            raise LineOrderError(PAGE_ORDER_ERROR, number)
        return found

    if earlier := nearest(func.max, ScriptLine.page < page):
        return earlier[-1].line_id, earlier[-1].next_line_id
    if later := nearest(func.min, ScriptLine.page > page):
        return later[0].previous_line_id, later[0].line_id
    return None, None


def link_lines(
    session: Session,
    revision_id: int,
    before_id: int | None,
    lines: list[ScriptLineRevisionAssociation],
    after_id: int | None,
) -> None:
    """Link *lines*, in order, between the lines either side of them.

    :raises LineOrderError: If either neighbour is not in the revision.
    """
    before = _association(session, revision_id, before_id)
    after = _association(session, revision_id, after_id)
    if (before_id and not before) or (after_id and not after):
        raise LineOrderError(PAGE_ORDER_ERROR)

    chain = [a for a in (before, *lines, after) if a is not None]
    if not chain:
        return
    for left, right in zip(chain, chain[1:]):
        left.next_line_id = right.line_id
        right.previous_line_id = left.line_id
    if before is None:
        chain[0].previous_line_id = None
    if after is None:
        chain[-1].next_line_id = None


def find_order_problem(
    lines: Iterable[tuple[int, int | None, int | None, int | None]],
) -> str | None:
    """Explain what is wrong with a revision's line order, if anything.

    Sound lines form one chain, linked both ways, whose page numbers never go
    backwards. Lines without a usable page number are ignored by the last rule.

    :param lines: ``(line_id, previous_line_id, next_line_id, page)`` for every
        line of the revision.
    :returns: A description for the user, or None if the order is sound.
    """
    by_id = {line[0]: line[1:] for line in lines}
    if not by_id:
        return None

    firsts = [line_id for line_id, line in by_id.items() if line[0] is None]
    if not firsts:
        return "no line is marked as the first line of the script"
    if len(firsts) > 1:
        return (
            f"{len(firsts)} lines are marked as the first line of the script "
            f"(on pages: {_pages_of(by_id, firsts)})"
        )
    return _walk_problem(by_id, firsts[0])


def _pages_of(by_id: dict, line_ids) -> str:
    """The page numbers of some lines, for a message."""
    pages = sorted({by_id[i][2] for i in line_ids if by_id[i][2] is not None})
    return ", ".join(str(page) for page in pages) or "unknown"


def _walk_problem(by_id: dict, first: int) -> str | None:
    """Follow the chain from its first line, and explain what is wrong with it.

    :param by_id: ``{line_id: (previous_line_id, next_line_id, page)}``
    """
    seen: set[int] = set()
    previous = None
    highest = 0
    current = first
    while current is not None:
        if current in seen or current not in by_id:
            return (
                f"the line order loops or breaks on page {_pages_of(by_id, [previous])}"
            )
        previous_id, next_id, page = by_id[current]
        if previous_id != previous:
            return (
                f"the lines on page {_pages_of(by_id, [current])} are not linked "
                "both ways"
            )
        if page is not None and page >= 1:
            if page < highest:
                return f"a line on page {page} comes after a line on page {highest}"
            highest = page
        seen.add(current)
        previous, current = current, next_id

    if len(seen) != len(by_id):
        missed = by_id.keys() - seen
        return (
            f"{len(missed)} lines are cut off from the rest of the script "
            f"(on pages: {_pages_of(by_id, missed)})"
        )
    return None


def check_revision(session: Session, revision_id: int) -> None:
    """Make sure a revision's stored line order is sound.

    :raises BrokenScriptError: If it is not, saying what is wrong.
    """
    problem = find_order_problem(
        session.execute(
            select(
                ScriptLineRevisionAssociation.line_id,
                ScriptLineRevisionAssociation.previous_line_id,
                ScriptLineRevisionAssociation.next_line_id,
                ScriptLine.page,
            )
            .join(ScriptLine, ScriptLine.id == ScriptLineRevisionAssociation.line_id)
            .where(ScriptLineRevisionAssociation.revision_id == revision_id)
        ).all()
    )
    if problem:
        raise BrokenScriptError(
            f"The line order of this script is broken: {problem}. Nothing has been "
            "changed, but it can't be edited collaboratively until this is fixed.",
            problem,
        )
