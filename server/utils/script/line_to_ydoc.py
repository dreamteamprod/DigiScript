"""Converts ScriptLine models to a pycrdt Y.Doc for collaborative editing.

Two-phase approach for thread safety:
- Phase A (main thread): DB query + extract to plain Python dicts
- Phase B (background thread): CPU-bound Y.Doc construction from plain data

SQLAlchemy Sessions must not cross thread boundaries, so Phase A extracts
all necessary data before Phase B runs in an executor.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pycrdt
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from digi_server.logger import get_logger
from models.script import ScriptLine, ScriptLineRevisionAssociation


if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def fetch_script_line_data(session: Session, revision_id: int) -> list[dict]:
    """Phase A: Query DB and extract script line data as plain dicts.

    Must run on the main thread where the SQLAlchemy session is valid.
    Uses selectinload to eagerly load all associations in a single query
    batch, avoiding N+1 queries.

    :param session: Active SQLAlchemy session.
    :param revision_id: The script revision to extract.
    :returns: List of dicts with line and part data, safe to pass across threads.
    """
    assocs = session.scalars(
        select(ScriptLineRevisionAssociation)
        .where(ScriptLineRevisionAssociation.revision_id == revision_id)
        .options(
            selectinload(ScriptLineRevisionAssociation.line).selectinload(
                ScriptLine.line_parts
            )
        )
    ).all()

    return [
        {
            "line_id": a.line_id,
            "next_line_id": a.next_line_id,
            "previous_line_id": a.previous_line_id,
            "line": {
                "id": a.line.id,
                "act_id": a.line.act_id,
                "scene_id": a.line.scene_id,
                "page": a.line.page,
                "line_type": a.line.line_type.value if a.line.line_type else None,
                "stage_direction_style_id": a.line.stage_direction_style_id,
                "line_parts": sorted(
                    [
                        {
                            "id": p.id,
                            "part_index": p.part_index,
                            "character_id": p.character_id,
                            "character_group_id": p.character_group_id,
                            "line_text": p.line_text or "",
                        }
                        for p in a.line.line_parts
                    ],
                    key=lambda p: p["part_index"] or 0,
                ),
            },
        }
        for a in assocs
    ]


def _or_zero(value):
    """Y.Doc maps cannot hold ``None`` here; the draft format uses 0 for "unset"."""
    return value if value is not None else 0


def is_usable_page(page: int | None) -> bool:
    """Whether a stored page number names a real page (pages start at 1).

    Older rows can hold NULL, 0 or a negative number.
    """
    return page is not None and page >= 1


def _walk_linked_list(script_data: list[dict], revision_id: int):
    """Yield each script line's data in linked-list order, starting at the head.

    Yields nothing for an empty script or one with no head (no line without a
    ``previous_line_id``). A composite FK constraint on
    ``ScriptLineRevisionAssociation`` (revision_id, next_line_id) prevents dangling
    pointers at the DB layer, but a cycle is still structurally possible — the
    visited-set guard below is defense in depth against both.
    """
    # In-memory index for O(1) linked list traversal
    data_by_line_id = {d["line_id"]: d for d in script_data}
    current = next((d for d in script_data if d["previous_line_id"] is None), None)
    visited: set[int] = set()

    while current is not None:
        if current["line_id"] in visited:
            get_logger().warning(
                f"build_ydoc: cycle detected in linked list for revision "
                f"{revision_id} at line_id={current['line_id']} — stopping traversal"
            )
            return
        visited.add(current["line_id"])
        yield current

        next_id = current["next_line_id"]
        if next_id is not None and next_id not in data_by_line_id:
            get_logger().warning(
                f"build_ydoc: dangling next_line_id={next_id} for revision "
                f"{revision_id} at line_id={current['line_id']} — "
                f"remaining lines will not appear in the Y.Doc"
            )
        current = data_by_line_id.get(next_id) if next_id is not None else None


def _fill_line_map(line_map: pycrdt.Map, line_data: dict) -> None:
    """Populate an already-integrated line Y.Map from the line's data."""
    line_map["_id"] = str(line_data["id"])
    # Never rewritten: `_id` becomes the DB id when a save patches it, but
    # clients address lines by `_uid` so they survive that patch.
    line_map["_uid"] = str(line_data["id"])
    line_map["act_id"] = _or_zero(line_data["act_id"])
    line_map["scene_id"] = _or_zero(line_data["scene_id"])
    line_map["line_type"] = _or_zero(line_data["line_type"])
    line_map["stage_direction_style_id"] = _or_zero(
        line_data["stage_direction_style_id"]
    )

    parts_array = pycrdt.Array()
    line_map["parts"] = parts_array
    for part_data in line_data["line_parts"]:
        part_map = pycrdt.Map()
        parts_array.append(part_map)
        _fill_part_map(part_map, part_data)


def _fill_part_map(part_map: pycrdt.Map, part_data: dict) -> None:
    """Populate an already-integrated line-part Y.Map."""
    part_map["_id"] = str(part_data["id"])
    part_map["_uid"] = str(part_data["id"])
    part_map["part_index"] = _or_zero(part_data["part_index"])
    part_map["character_id"] = _or_zero(part_data["character_id"])
    part_map["character_group_id"] = _or_zero(part_data["character_group_id"])
    # Y.Text for concurrent text editing
    part_map["line_text"] = pycrdt.Text(part_data["line_text"])


def _build_ydoc_content(script_data: list[dict], revision_id: int) -> pycrdt.Doc:
    """Build a Y.Doc holding the script's lines (no trailing page — see build_ydoc).

    A line without a usable page joins the page of the line before it (page 1 if
    there is none), which keeps the script order. Saving the draft then stores
    that page on the line.

    CPU-bound — safe to run in a background thread via run_in_executor.
    No SQLAlchemy Session or ORM objects are used.

    :param script_data: List of dicts from fetch_script_line_data.
    :param revision_id: The revision ID for metadata.
    :returns: A pycrdt.Doc representing the full script.
    """
    doc = pycrdt.Doc()

    # Initialize top-level shared types
    meta = doc.get("meta", type=pycrdt.Map)
    pages = doc.get("pages", type=pycrdt.Map)
    doc.get("deleted_line_ids", type=pycrdt.Array)

    meta["revision_id"] = revision_id
    meta["last_saved_at"] = ""

    current_page: str | None = None
    current_page_array: pycrdt.Array | None = None
    for entry in _walk_linked_list(script_data, revision_id):
        line_data = entry["line"]
        page = line_data["page"]
        if is_usable_page(page):
            page_key = str(page)
        else:
            page_key = current_page or "1"
            get_logger().warning(
                f"build_ydoc: line {entry['line_id']} has page {page!r}; "
                f"placing it on page {page_key}"
            )

        # Create new page array if page changed
        if page_key != current_page:
            current_page = page_key
            current_page_array = pycrdt.Array()
            pages[current_page] = current_page_array

        line_map = pycrdt.Map()
        current_page_array.append(line_map)
        _fill_line_map(line_map, line_data)

    return doc


def numeric_page_keys(pages: pycrdt.Map) -> list[str]:
    """The page keys of a ``pages`` map that are canonical page numbers of 1 or more.

    The one definition of "a page key" shared by the trailing-page check, save and
    the extractor, so a stray key is ignored everywhere rather than tolerated in one
    place and raising in another. Pages start at 1, so ``"0"`` is not one, and save
    refuses to drop a non-empty array or map filed under it.

    Canonical means ``str(int(key)) == key``: that
    excludes ``"01"`` (which ``int()`` reads as page 1 next to a real ``"1"``) and
    keys such as ``"٣"`` (ASCII-only, since ``int()`` accepts non-ASCII digits but
    ``pages[str(n)]`` would then never find them).
    """
    return [
        key
        for key in pages.keys()
        if isinstance(key, str)
        and key.isascii()
        and key.isdecimal()
        and str(int(key)) == key
        and int(key) >= 1
    ]


def _unusable_page_keys(pages: pycrdt.Map) -> list[str]:
    """Keys which are whole numbers below 1, in ascending page order."""
    return sorted(
        (
            key
            for key in pages.keys()
            if key == "0" or re.fullmatch(r"-[1-9]\d*", key, re.ASCII)
        ),
        key=int,
    )


def _clone_shared(value):
    """Copy a shared type into a new, unintegrated one (Yjs cannot move them)."""
    if isinstance(value, pycrdt.Map):
        return pycrdt.Map({key: _clone_shared(value[key]) for key in value.keys()})
    if isinstance(value, pycrdt.Array):
        return pycrdt.Array([_clone_shared(item) for item in value])
    if isinstance(value, pycrdt.Text):
        return pycrdt.Text(str(value))
    return value


def _page_arrays(pages: pycrdt.Map) -> list[tuple[str, pycrdt.Array]]:
    """``(key, array)`` for each well-formed page, in page order."""
    return [
        (key, pages[key])
        for key in sorted(numeric_page_keys(pages), key=int)
        if isinstance(pages[key], pycrdt.Array)
    ]


def _line_id(line) -> str | None:
    """The ``_id`` of an item in a page array, or None if it has none."""
    if isinstance(line, pycrdt.Map) and "_id" in line:
        return str(line["_id"])
    return None


class _DraftLines:
    """Where each line of a draft is, held in plain Python.

    Reading a line out of a Y.Array is slow enough that searching the draft again
    for every line moved would stall the event loop on a long script.
    """

    def __init__(self, pages: pycrdt.Map):
        self.pages = pages
        self.ids = {
            key: [_line_id(line) for line in array]
            for key, array in _page_arrays(pages)
        }
        self.page_of = {
            line_id: key for key, ids in self.ids.items() for line_id in ids if line_id
        }

    def insert(
        self,
        line: pycrdt.Map,
        line_id: str,
        after: str | None,
        page_key: str | None,
    ) -> bool:
        """Insert *line* into the draft.

        :param line_id: The id of *line*.
        :param after: Id of the line it follows, if there is one.
        :param page_key: The page it must be on. None to stay with the line before
            it, or go to page 1 if the draft holds none.
        :returns: False if that page is not an array, so nothing was inserted.
        """
        key = self.page_of.get(after)
        if key is not None and page_key in (None, key):
            index = self.ids[key].index(after) + 1
        else:
            key, index = page_key or "1", 0
            if key not in self.pages:
                self.pages[key] = pycrdt.Array()
                self.ids[key] = []
            if key not in self.ids:
                return False
        self.pages[key].insert(index, line)
        self.ids[key].insert(index, line_id)
        self.page_of[line_id] = key
        return True


def restore_missing_lines(
    doc: pycrdt.Doc, script_data: list[dict], revision_id: int
) -> None:
    """Add back stored lines which a loaded draft neither holds nor deleted.

    A draft built while the script's line order was broken lacks some of its lines,
    and saving it would cut them out of the script again. Only for drafts being
    loaded, before any client has joined.

    :param doc: The loaded draft.
    :param script_data: ``fetch_script_line_data`` for the revision.
    :param revision_id: The draft's revision.
    """
    pages = doc.get("pages", type=pycrdt.Map)
    deleted = {str(i) for i in doc.get("deleted_line_ids", type=pycrdt.Array)}
    _restore_stored_lines(_DraftLines(pages), {}, deleted, script_data, revision_id)


def _restore_stored_lines(
    draft: _DraftLines,
    stray: dict[str, pycrdt.Map],
    deleted: set[str],
    script_data: list[dict],
    revision_id: int,
) -> None:
    """Put the revision's lines back into the draft, in their stored order.

    Takes the ones filed under a stray page out of *stray*. Lines the draft holds
    nowhere were lost when it was built (by the old builder replacing a page array,
    or from a broken line order), and are rebuilt from the database unless the
    draft records them as deleted.
    """
    previous: str | None = None
    for entry in _walk_linked_list(script_data, revision_id):
        line_id = str(entry["line_id"])
        if line_id in stray:
            # Its stored page was not usable, whatever it was filed under
            draft.insert(_clone_shared(stray.pop(line_id)), line_id, previous, None)
        elif line_id not in draft.page_of:
            if line_id in deleted:
                continue
            get_logger().warning(
                f"Restoring line {line_id} of revision {revision_id}, which its "
                f"draft had lost"
            )
            page = entry["line"]["page"]
            page_key = str(page) if is_usable_page(page) else None
            line = pycrdt.Map()
            if not draft.insert(line, line_id, previous, page_key):
                continue
            _fill_line_map(line, entry["line"])
        previous = line_id


def fold_unusable_pages(
    doc: pycrdt.Doc, script_data: list[dict], revision_id: int
) -> None:
    """Move lines stored under a page below 1 onto real pages.

    Drafts built by older versions filed lines with no page under ``"0"``, and kept
    negative page numbers as they were. Neither can be saved. Saved lines go back
    after the line they follow in the database; new ones stay with the line before
    them, or go to the start of page 1. Only for drafts being loaded, before any
    client has joined.

    :param doc: The loaded draft.
    :param script_data: ``fetch_script_line_data`` for the revision.
    :param revision_id: The draft's revision.
    """
    pages = doc.get("pages", type=pycrdt.Map)
    # Content which is not an array is left where it is
    stray_keys = [
        key
        for key in _unusable_page_keys(pages)
        if isinstance(pages[key], pycrdt.Array)
    ]
    if not stray_keys or ("1" in pages and not isinstance(pages["1"], pycrdt.Array)):
        return  # nothing to do, or ensure_trailing_page reports the malformed draft

    stray_lines = [line for key in stray_keys for line in pages[key]]
    stray = {_line_id(line): line for line in stray_lines if _line_id(line)}
    if len(stray) != len(stray_lines):
        # Moving only some would lose the rest; left as it is, save refuses it
        get_logger().warning(
            f"fold_unusable_pages: revision {revision_id} pages {stray_keys} hold "
            f"items without a unique line id; leaving them in place, so this draft "
            f"cannot be saved"
        )
        return
    stray_ids = list(stray)
    deleted = {str(i) for i in doc.get("deleted_line_ids", type=pycrdt.Array)}
    draft = _DraftLines(pages)
    _restore_stored_lines(draft, stray, deleted, script_data, revision_id)

    # What is left was never saved, or is not in the stored order
    previous: str | None = None
    for line_id, line in zip(stray_ids, stray_lines):
        if line_id in stray:
            get_logger().warning(
                f"fold_unusable_pages: moving line {line_id} off a page below 1"
            )
            draft.insert(_clone_shared(line), line_id, previous, None)
        previous = line_id

    for key in stray_keys:
        del pages[key]


def _repair_non_array_pages(
    pages: pycrdt.Map, numeric: list[int], repair: bool
) -> list[int]:
    """Replace any non-Y.Array page with an empty one (or raise if not repairing).

    :returns: The page numbers that were replaced.
    :raises ValueError: If a page is not a Y.Array and *repair* is False.
    """
    repaired_pages: list[int] = []
    for page_num in numeric:
        value = pages[str(page_num)]
        if isinstance(value, pycrdt.Array):
            continue
        if not repair:
            raise ValueError(
                f"Page {page_num} is not a Y.Array; the draft is malformed"
            )
        get_logger().warning(
            f"ensure_trailing_page: replacing non-array page {page_num} "
            f"({type(value).__name__}) with an empty page; any content a "
            f"client wrote there is discarded"
        )
        pages[str(page_num)] = pycrdt.Array()
        repaired_pages.append(page_num)
    return repaired_pages


def ensure_trailing_page(
    doc: pycrdt.Doc, repair: bool = False
) -> tuple[bytes | None, list[int]]:
    """Make sure the doc's last page is an empty one, so clients never create pages.

    ``pages`` is a Y.Map keyed by page number. If two editors each create the same
    new page key, Yjs keeps only one of the two arrays and silently discards the
    other editor's lines. If the array already exists, concurrent inserts into it
    merge cleanly. So the server is the only writer that ever creates a page array:
    it always keeps an empty page at the end, and clients only insert into pages
    that already exist.

    Every numeric page key is inspected for non-array corruption (not just the
    last one): a lower page left non-array by the same kind of bad client write
    would otherwise never self-heal — ``extract_lines_from_ydoc`` rejects it on
    every future save attempt instead, with no recovery (unlike the last page's
    own equivalent case below). This is still cheap enough to run after every
    applied update — a draft has at most a handful of pages. Non-numeric keys are
    ignored. Pages are never removed, so the doc always *ends* in an empty page;
    it may also contain earlier empty ones.

    :param doc: The Y.Doc to check and, if needed, extend.
    :param repair: If a page is not a Y.Array (a client update wrote garbage under
        a page key), replace it with an empty page instead of raising, so the doc
        heals and the fix is broadcast. Loading a stored draft leaves this off:
        there a malformed doc is discarded and rebuilt instead.
    :returns: ``(update, repaired_pages)`` — ``update`` is the Y.Doc update to
        broadcast to clients (``None`` if nothing changed), and ``repaired_pages``
        lists the page numbers whose non-array content was just replaced (always
        empty unless *repair* is True and corruption was found — the caller can
        use a non-empty list to warn whoever's update caused it).
    :raises ValueError: If a page is not a Y.Array and *repair* is False.
    """
    pages = doc.get("pages", type=pycrdt.Map)
    numeric = sorted(int(key) for key in numeric_page_keys(pages))
    last = numeric[-1] if numeric else 0

    state_before = doc.get_state()
    repaired_pages = _repair_non_array_pages(pages, numeric, repair)

    if numeric and len(pages[str(last)]) == 0:
        update = doc.get_update(state_before) if repaired_pages else None
        return update, repaired_pages

    pages[str(last + 1)] = pycrdt.Array()
    return doc.get_update(state_before), repaired_pages


def _backfill_uid(item) -> None:
    """Set ``_uid`` to ``_id`` on a line or part Y.Map that has an ``_id`` but no ``_uid``."""
    if "_uid" not in item and "_id" in item:
        item["_uid"] = str(item["_id"])


def align_line_acts(doc: pycrdt.Doc, scene_acts: dict[int, int]) -> None:
    """Give the lines of a draft stored before their scene moved the scene's act.

    :param doc: The Y.Doc of the draft.
    :param scene_acts: ``{scene_id: act_id}``.
    """
    pages = doc.get("pages", type=pycrdt.Map)
    page_arrays = (
        pages[key]
        for key in numeric_page_keys(pages)
        # malformed pages are skipped; the extractor reports them at save time
        if isinstance(pages[key], pycrdt.Array)
    )
    for page_array in page_arrays:
        for line in page_array:
            scene_id = line.get("scene_id")
            # Anything else can't be looked up, and is left for the save to report
            if not isinstance(scene_id, (int, float)):
                continue
            act_id = scene_acts.get(scene_id)
            if act_id and line.get("act_id") != act_id:
                line["act_id"] = act_id


def backfill_uids(doc: pycrdt.Doc) -> None:
    """Give lines and parts of a draft that predates ``_uid`` a ``_uid`` equal to ``_id``.

    Clients address lines by ``_uid``; without one they fall back to ``_id``, which a
    save rewrites, so such a draft would keep the write-after-save problem.
    """
    pages = doc.get("pages", type=pycrdt.Map)
    page_arrays = (
        pages[key]
        for key in numeric_page_keys(pages)
        # malformed pages are skipped; the extractor reports them at save time
        if isinstance(pages[key], pycrdt.Array)
    )
    for page_array in page_arrays:
        for line in page_array:
            _backfill_uid(line)
            for part in line.get("parts", []):
                _backfill_uid(part)


def build_ydoc(script_data: list[dict], revision_id: int) -> pycrdt.Doc:
    """Phase B: Build a Y.Doc from plain script line data.

    CPU-bound — safe to run in a background thread via run_in_executor.
    No SQLAlchemy Session or ORM objects are used. The doc always ends in an empty
    trailing page (page 1 for an empty script), see ``ensure_trailing_page``.

    :param script_data: List of dicts from fetch_script_line_data.
    :param revision_id: The revision ID for metadata.
    :returns: A pycrdt.Doc representing the full script.
    """
    doc = _build_ydoc_content(script_data, revision_id)
    ensure_trailing_page(doc)
    return doc
