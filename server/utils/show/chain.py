"""
Helpers for the linked lists which order acts and scenes.
"""

from typing import Any, Iterator


def parse_optional_id(value: Any) -> int | None:
    """
    Convert an ID from a request body to an int.

    :param value: Raw value from the decoded JSON body
    :returns: The ID, or None if the value is empty (None, "" or 0)
    :raises ValueError: If the value is not an integer or a string of one
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"Invalid ID: {value!r}")
    return int(value) or None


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
