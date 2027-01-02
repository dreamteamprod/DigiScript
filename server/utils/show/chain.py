"""
Helpers for the linked lists which order acts and scenes.
"""

from typing import Any, Iterator

from sqlalchemy import select
from sqlalchemy.orm import InstrumentedAttribute, Session


# SQLite integers are signed 64-bit, and binding anything larger raises
MAX_ID = 2**63 - 1


def parse_optional_id(value: Any) -> int | None:
    """
    Convert an ID from a request body to an int.

    :param value: Raw value from the decoded JSON body
    :returns: The ID, or None if the value is empty (None, "" or 0)
    :raises ValueError: If the value is not an integer or a string of one, or
        is too large for the database
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"Invalid ID: {value!r}")
    number = int(value)
    if not -MAX_ID <= number <= MAX_ID:
        raise ValueError(f"Invalid ID: {value!r}")
    return number or None


def get_in_show(session: Session, model: type, entry_id: int, show_id: int) -> Any:
    """
    Get an act or scene, only if it belongs to the show.

    :param session: Database session
    :param model: Model class with a ``show_id`` column
    :param entry_id: ID of the entry
    :param show_id: ID of the show it must belong to
    :returns: The entry, or None
    """
    entry = session.get(model, entry_id)
    return entry if entry and entry.show_id == show_id else None


def has_successor(session: Session, link: InstrumentedAttribute, entry_id: int) -> bool:
    """
    Check whether an act or scene already follows the given one.

    Queries the column, as the ``next_act`` and ``next_scene`` relationships hold
    only one entry and so can't be relied on if a chain has already forked.

    :param session: Database session
    :param link: Previous-entry column, e.g. ``Scene.previous_scene_id``
    :param entry_id: ID of the act or scene which would be followed
    :returns: True if any entry has it as its previous entry
    """
    query = select(link).where(link == entry_id).limit(1)
    return session.scalar(query) is not None


def walk_chain(start: Any, link: str) -> Iterator[Any]:
    """
    Iterate a chain of acts or scenes, stopping if it loops back on itself.

    :param start: First entry of the chain, or None
    :param link: Name of the attribute holding the next entry to visit
    :returns: Iterator over the entries, each yielded once
    """
    visited = set()
    current = start
    while current is not None and current.id not in visited:
        visited.add(current.id)
        yield current
        current = getattr(current, link)


def forms_loop(entry_id: int, previous: Any, link: str) -> bool:
    """
    Check whether placing an entry after ``previous`` would create a loop.

    Also true if the chain behind ``previous`` already loops.

    :param entry_id: ID of the act or scene being edited
    :param previous: The act or scene it would follow
    :param link: Name of the previous-entry attribute
    :returns: True if the chain behind ``previous`` reaches the entry or itself
    """
    visited = {entry_id}
    current = previous
    while current is not None:
        if current.id in visited:
            return True
        visited.add(current.id)
        current = getattr(current, link)
    return False
