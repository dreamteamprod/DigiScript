"""Whether a script revision is ready for a live show.

A revision is ready when every stored value of its lines can be read, the lines form
one chain linked both ways, and every line has a page number which never goes
backwards along it. This is worked out when asked and never stored, so nothing which
changes a script has to remember to invalidate it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable

from sqlalchemy import Integer, and_, func, or_, select, type_coerce

from models.script import (
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
    ScriptLineType,
)
from utils.script.line_to_ydoc import is_usable_page
from utils.script.repair import (
    LineLinks,
    line_links,
    linked_both_ways,
    order_page,
    shown_pages,
)


if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@dataclass
class Problem:
    """One thing which stops a revision being used for a live show.

    :param pages: The pages which need saving to put it right. Empty if the line
        it is about has no usable page number.
    :param message: What is wrong.
    :param advice: What to do about it on the repair page.
    :param fixable: Whether saving those pages on the repair page can fix it.
    """

    pages: list[int]
    message: str
    advice: str = ""
    fixable: bool = True


def _not_stored_as(column, *types: str):
    return func.typeof(column).not_in(types)


def _value_problems(
    session: Session, revision_ids: list[int]
) -> dict[int, list[Problem]]:
    """Stored values which would stop a page being read."""
    line_type = type_coerce(ScriptLine.line_type, Integer)
    bad_line = or_(
        _not_stored_as(ScriptLine.line_type, "integer"),
        line_type.not_in([member.value for member in ScriptLineType]),
        *(
            _not_stored_as(column, "integer", "null")
            for column in (
                ScriptLine.page,
                ScriptLine.act_id,
                ScriptLine.scene_id,
                ScriptLine.stage_direction_style_id,
            )
        ),
    )
    bad_part = or_(
        _not_stored_as(ScriptLinePart.line_text, "text", "null"),
        *(
            _not_stored_as(column, "integer", "null")
            for column in (
                ScriptLinePart.part_index,
                ScriptLinePart.character_id,
                ScriptLinePart.character_group_id,
            )
        ),
    )
    in_revisions = and_(
        ScriptLineRevisionAssociation.revision_id.in_(revision_ids),
        ScriptLine.id == ScriptLineRevisionAssociation.line_id,
    )
    # The page as text, as it may be the value which can't be read
    columns = (
        ScriptLineRevisionAssociation.revision_id,
        func.cast(ScriptLine.page, ScriptLinePart.line_text.type),
    )
    queries = (
        select(*columns).join(ScriptLine, in_revisions).where(bad_line),
        select(*columns)
        .join(ScriptLine, in_revisions)
        .join(ScriptLinePart, ScriptLinePart.line_id == ScriptLine.id)
        .where(bad_part),
    )

    found: dict[int, set[int | None]] = {}
    for query in queries:
        for revision_id, page in session.execute(query):
            number = int(page) if page and page.isdecimal() and int(page) else None
            found.setdefault(revision_id, set()).add(number)

    problems = {}
    for revision_id, pages in found.items():
        problems[revision_id] = [
            Problem(
                [] if page is None else [page],
                "A line holds a value which can't be read"
                if page is None
                else f"Page {page} has a line holding a value which can't be read",
                fixable=False,
            )
            for page in sorted(pages, key=lambda p: p or 0)
        ]
    return problems


def _order_problems(lines: dict[int, LineLinks]) -> list[Problem]:
    """What is wrong with the line order of one revision."""
    if not lines:
        return []
    pages = shown_pages(lines)
    numbers = sorted(set(pages.values()))
    orders = {number: order_page(lines, pages, number) for number in numbers}
    problems = []

    for number in numbers:
        order = orders[number]
        if unnumbered := sum(not is_usable_page(lines[i].page) for i in order):
            one = unnumbered == 1
            problems.append(
                Problem(
                    [number],
                    f"{unnumbered} {'line' if one else 'lines'} on page {number} "
                    f"{'has' if one else 'have'} no page number",
                    f"Check {'it is' if one else 'they are'} in the right place, "
                    "then save.",
                )
            )
        if not all(linked_both_ways(lines, a, b) for a, b in zip(order, order[1:])):
            problems.append(
                Problem(
                    [number],
                    f"The script doesn't record the full order of page {number}",
                    "Put the lines in order, checking any marked gaps, then save.",
                )
            )

    if lines[orders[numbers[0]][0]].previous_line_id is not None:
        problems.append(
            Problem(
                [numbers[0]],
                "The script doesn't record where it starts",
                f"Check page {numbers[0]} begins with the right line, then save it.",
            )
        )
    for earlier, later in zip(numbers, numbers[1:]):
        if not linked_both_ways(lines, orders[earlier][-1], orders[later][0]):
            problems.append(
                Problem(
                    [earlier, later],
                    f"The script doesn't record that page {later} follows "
                    f"page {earlier}",
                    f"Check the last line of page {earlier} and the first line of "
                    f"page {later}, then save either page.",
                )
            )
    if lines[orders[numbers[-1]][-1]].next_line_id is not None:
        problems.append(
            Problem(
                [numbers[-1]],
                "The script doesn't record where it ends",
                f"Check page {numbers[-1]} finishes with the right line, then save it.",
            )
        )
    return problems


def revision_problems(
    session: Session, revision_ids: Iterable[int]
) -> dict[int, list[Problem]]:
    """What stops each of some revisions being used for a live show.

    :returns: The problems of every revision asked for. Ready ones have none.
    """
    revision_ids = list(revision_ids)
    unreadable = _value_problems(session, revision_ids)
    return {
        revision_id: unreadable.get(revision_id)
        # The order can't be worked out from values which can't be read
        or _order_problems(line_links(session, revision_id))
        for revision_id in revision_ids
    }


def pages_to_save(problems: list[Problem]) -> list[int]:
    """Every page named by some problem, in order."""
    return sorted({page for problem in problems for page in problem.pages})


def describe(problems: list[Problem], limit: int = 3) -> str:
    """The first few problems as one sentence, for a message."""
    text = "; ".join(problem.message for problem in problems[:limit])
    if len(problems) > limit:
        text += f"; and {len(problems) - limit} more"
    return text
