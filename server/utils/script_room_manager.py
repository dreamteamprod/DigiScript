"""Manages collaborative editing rooms for script revisions.

Each ScriptRoom holds a pycrdt Y.Doc and tracks connected WebSocket clients.
The RoomManager handles room lifecycle: creation, persistence, and checkpointing.

DigiScript loads exactly one show at a time, so there is at most one active
ScriptRoom at any given time. The manager stores a single ``_room`` instead of
a dict keyed by revision_id.
"""

from __future__ import annotations

import asyncio
import base64
import datetime
import glob
import math
import os
import tempfile
import time
from functools import partial
from typing import TYPE_CHECKING

import pycrdt
from sqlalchemy import select
from tornado.ioloop import IOLoop
from tornado.websocket import WebSocketClosedError

from controllers.api.constants import ERROR_EDIT_BLOCKED_BY_LIVE_SESSION
from digi_server.logger import get_logger
from models.script import CompiledScript, Script, ScriptRevision
from models.script_draft import ScriptDraft
from models.session import Session
from models.show import Scene
from models.user import User
from utils.database import DigiDBSession
from utils.script.line_order import BrokenScriptError, check_revision
from utils.script.line_to_ydoc import (
    align_line_acts,
    backfill_uids,
    build_ydoc,
    ensure_trailing_page,
    fetch_script_line_data,
    fold_unusable_pages,
    numeric_page_keys,
    restore_missing_lines,
)
from utils.script.ydoc_to_lines import _save_script_page, extract_lines_from_ydoc
from utils.script.yjs_debug import attach_trace_observers
from utils.web import app_metrics
from utils.web.repair_lock import holds_repair_lock
from utils.web.ws_session_lifecycle import get_live_session


if TYPE_CHECKING:
    from tornado.websocket import WebSocketHandler

    from digi_server.app_server import DigiScriptServer

DEFAULT_CHECKPOINT_INTERVAL = 30.0
CHECKPOINT_INTERVAL_ENV = "DIGISCRIPT_CHECKPOINT_INTERVAL"


def _checkpoint_interval() -> float:
    """Seconds between draft checkpoints. The environment variable exists so that the E2E
    suite does not have to wait out the default.

    :returns: The override if it is a positive, finite number, else the default.
    """
    override = os.environ.get(CHECKPOINT_INTERVAL_ENV)
    if override is None:
        return DEFAULT_CHECKPOINT_INTERVAL
    try:
        interval = float(override)
    except ValueError:
        interval = math.nan
    if not (math.isfinite(interval) and interval > 0):
        get_logger().warning(
            f"Ignoring {CHECKPOINT_INTERVAL_ENV}={override!r}, "
            "which is not a positive number of seconds"
        )
        return DEFAULT_CHECKPOINT_INTERVAL
    return interval


# How often to checkpoint the Y.Doc to disk (seconds)
CHECKPOINT_INTERVAL = _checkpoint_interval()
# Most writes made while closing a room which clients are still editing
CLOSE_CHECKPOINT_ATTEMPTS = 5
ERROR_DRAFT_EDITS_LOST = (
    "The latest changes to the collaborative script draft could not be saved, "
    "and have been lost"
)


def _write_checkpoint_sync(state: bytes, draft_path: str, draft_dir: str) -> None:
    """Atomic file write for Y.Doc checkpoints. Runs in a thread pool executor.

    Uses the pattern: write to tmp file → fsync → rename, which is crash-safe
    because ``rename`` is atomic on POSIX systems.

    :param state: The serialised Y.Doc state bytes.
    :param draft_path: Final destination path for the checkpoint file.
    :param draft_dir: Directory for the temporary file (same filesystem as
        *draft_path* to ensure rename is atomic).
    """
    fd, tmp_path = tempfile.mkstemp(dir=draft_dir, suffix=".yjs.tmp")
    try:
        os.write(fd, state)
        os.fsync(fd)
        os.close(fd)
        os.rename(tmp_path, draft_path)
    except Exception:
        try:
            os.close(fd)
        except OSError as close_err:
            # Usually already closed by the failing step; not the root cause.
            get_logger().debug(
                f"Checkpoint cleanup: could not close fd for {tmp_path}: {close_err}"
            )
        try:
            os.unlink(tmp_path)
        except OSError as unlink_err:
            get_logger().warning(
                f"Checkpoint cleanup: could not remove temporary file "
                f"{tmp_path}: {unlink_err}"
            )
        raise


def _read_draft_sync(path: str) -> bytes:
    """Read the contents of a draft file. Runs in a thread pool executor.

    :param path: Path to the draft ``.yjs`` file.
    :returns: Raw bytes of the draft file.
    """
    with open(path, "rb") as f:
        return f.read()


def _checkpoint_status_message(failing: bool, saved: bool = False) -> dict:
    data = {"failing": failing}
    if saved:
        data["saved"] = True
    return {"OP": "NOOP", "ACTION": "CHECKPOINT_STATUS", "DATA": data}


async def _try_write(ws, message: dict, failure_message: str) -> None:
    """Send *message* to *ws*, logging (never raising) if the send fails."""
    try:
        await ws.write_message(message)
    except Exception:
        get_logger().warning(failure_message, exc_info=True)


async def _broadcast_to_room(room, message: dict, failure_message: str) -> None:
    """Send *message* to every client in *room*, tolerating individual failures.

    Iterates over a snapshot: each send awaits, and clients can disconnect (and so
    leave ``room.clients``) mid-broadcast.
    """
    for client_ws in list(room.clients.keys()):
        await _try_write(client_ws, message, failure_message)


class ScriptRoom:
    """A collaborative editing room for a single script revision.

    Holds the in-memory Y.Doc and tracks connected WebSocket clients.
    Each client is stored as a tuple of (ws_handler, role) where role
    is 'editor' or 'viewer'.
    """

    def __init__(self, revision_id: int, doc: pycrdt.Doc):
        """
        :param revision_id: The script revision this room belongs to.
        :param doc: The pycrdt Y.Doc holding the shared document state.
        """
        self.revision_id = revision_id
        self.doc = doc
        self.clients: dict[WebSocketHandler, str] = {}  # ws -> role
        self.save_lock = asyncio.Lock()
        self.last_activity = time.monotonic()
        self._last_checkpoint = time.monotonic()
        self._dirty = False
        # Counts doc updates, so a checkpoint can tell whether one arrived mid-write
        self._update_count = 0
        # Users with edits which may not be in the draft file yet, to be told if
        # those edits are lost. They may have left the room since (#1748)
        self.unsaved_user_ids: set[int] = set()
        # Whether clients have been told the draft cannot be checkpointed (#1765)
        self.checkpoint_failing = False
        # Ids that saves have rewritten, {old: new}, so a deletion a lagging client
        # recorded against a stale id can be resolved (see save_draft). In memory only:
        # after the room closes a pending stale-id deletion resolves to itself and is
        # dropped. Resolving by `_uid` would be immune to that, and to a lagging
        # client's *edits* to a rewritten id, which are still skipped with a warning.
        # Both are Step 2+ follow-ups (see the plan).
        self.id_aliases: dict[str, str] = {}
        self._doc_subscription = None
        self._trace_pages_sub = None
        self._trace_deleted_sub = None

    def start_observing(self):
        self._doc_subscription = self.doc.observe(self._on_doc_update)
        self._trace_pages_sub, self._trace_deleted_sub = attach_trace_observers(self)

    def stop_observing(self):
        if self._doc_subscription is not None:
            del self._doc_subscription
            self._doc_subscription = None
        if self._trace_pages_sub is not None:
            del self._trace_pages_sub
            self._trace_pages_sub = None
        if self._trace_deleted_sub is not None:
            del self._trace_deleted_sub
            self._trace_deleted_sub = None

    def _on_doc_update(self, event):
        self._dirty = True
        self._update_count += 1
        self.last_activity = time.monotonic()

    def add_client(self, ws: WebSocketHandler, role: str = "editor"):
        """Add a WebSocket client to this room."""
        self.clients[ws] = role
        self.last_activity = time.monotonic()
        get_logger().info(
            f"Client joined room for revision {self.revision_id} "
            f"as {role} ({len(self.clients)} total)"
        )

    def remove_client(self, ws: WebSocketHandler):
        """Remove a WebSocket client from this room."""
        self.clients.pop(ws, None)
        get_logger().info(
            f"Client left room for revision {self.revision_id} "
            f"({len(self.clients)} remaining)"
        )

    async def broadcast_update(
        self, update: bytes, sender: WebSocketHandler | None = None
    ):
        """Broadcast a Y.Doc update to all clients except the sender.

        :param update: The binary update to broadcast.
        :param sender: The client that originated the update (excluded from broadcast).
        """
        payload = base64.b64encode(update).decode("ascii")
        message = {
            "OP": "NOOP",
            "ACTION": "YJS_UPDATE",
            "DATA": {"payload": payload},
        }

        for ws in list(self.clients.keys()):
            if ws is sender:
                continue
            try:
                await ws.write_message(message)
            except WebSocketClosedError:
                get_logger().debug(
                    f"Client disconnected during update broadcast "
                    f"in room {self.revision_id}"
                )
            except Exception:
                get_logger().warning(
                    f"Unexpected error sending update to client "
                    f"in room {self.revision_id}",
                    exc_info=True,
                )

    async def broadcast_awareness(
        self, data: bytes, sender: WebSocketHandler | None = None
    ):
        """Broadcast awareness state to all clients except the sender.

        :param data: The binary awareness data to broadcast.
        :param sender: The client that originated the update (excluded from broadcast).
        """
        payload = base64.b64encode(data).decode("ascii")
        message = {
            "OP": "NOOP",
            "ACTION": "YJS_AWARENESS",
            "DATA": {"payload": payload},
        }

        for ws in list(self.clients.keys()):
            if ws is sender:
                continue
            try:
                await ws.write_message(message)
            except WebSocketClosedError:
                get_logger().debug(
                    f"Client disconnected during awareness broadcast "
                    f"in room {self.revision_id}"
                )
            except Exception:
                get_logger().warning(
                    f"Unexpected error sending awareness to client "
                    f"in room {self.revision_id}",
                    exc_info=True,
                )

    async def set_checkpoint_failing(self, failing: bool, saved: bool = False) -> None:
        """Set or clear the warning that the draft cannot be checkpointed.

        Nothing is sent unless this changes what the room's clients were last told.

        :param failing: Whether to warn that the draft is not being written.
        :param saved: The warning is cleared because the script was saved, which
            says nothing about whether checkpoints work again.
        """
        if failing == self.checkpoint_failing:
            return
        self.checkpoint_failing = failing
        await _broadcast_to_room(
            self,
            _checkpoint_status_message(failing, saved),
            "Failed to send checkpoint status to client",
        )

    async def send_checkpoint_status(self, ws: WebSocketHandler) -> None:
        """Tell a client which has just joined if checkpoints are failing.

        :param ws: The joining client.
        """
        if self.checkpoint_failing:
            await _try_write(
                ws,
                _checkpoint_status_message(True),
                "Failed to send checkpoint status to client",
            )

    async def broadcast_members(self, session):
        """Broadcast the current room membership to all clients.

        Sent whenever a client joins or leaves the room so all
        participants have an up-to-date collaborator list.

        :param session: A SQLAlchemy session for looking up usernames.
        """
        members = []
        for ws, role in list(self.clients.items()):
            user_id = getattr(ws, "current_user_id", None)
            username = "Unknown"
            if user_id:
                user = session.get(User, user_id)
                if user:
                    username = user.username or f"User {user_id}"
            members.append(
                {
                    "user_id": user_id,
                    "username": username,
                    "role": role,
                    # Per-connection key: user_id alone can't tell apart one user
                    # connected from two tabs.
                    "client_id": getattr(ws, "internal_id", None),
                }
            )

        message = {
            "OP": "NOOP",
            "ACTION": "ROOM_MEMBERS",
            "DATA": {"members": members},
        }

        for ws in list(self.clients.keys()):
            try:
                await ws.write_message(message)
            except WebSocketClosedError:
                get_logger().debug(
                    f"Client disconnected during members broadcast "
                    f"in room {self.revision_id}"
                )
            except Exception:
                get_logger().warning(
                    f"Unexpected error sending members to client "
                    f"in room {self.revision_id}",
                    exc_info=True,
                )

    async def _broadcast_save_progress(self, page: int, total: int) -> None:
        """Broadcast save progress to all connected clients.

        :param page: Number of pages saved so far (0 = starting).
        :param total: Total number of pages to save.
        """
        percent = round((page / total) * 100) if total else 100
        for client_ws in list(self.clients.keys()):
            try:
                await client_ws.write_message(
                    {
                        "OP": "NOOP",
                        "ACTION": "SAVE_PROGRESS",
                        "DATA": {"page": page, "total": total, "percent": percent},
                    }
                )
            except WebSocketClosedError:
                get_logger().debug(
                    f"Client disconnected during SAVE_PROGRESS broadcast "
                    f"in room {self.revision_id}"
                )
            except Exception:
                get_logger().debug(
                    f"Unexpected error sending save progress "
                    f"in room {self.revision_id}",
                    exc_info=True,
                )

    async def _save_pages(
        self,
        session: DigiDBSession,
        revision: ScriptRevision,
        show,
        lines_by_page: list[dict],
        deleted_line_ids: list[int],
    ) -> tuple[dict[str, str], dict[str, str], set[int]]:
        """Persist every page, broadcasting save progress after each one.

        :returns: ``(new_line_id_map, new_part_id_map, changed_pages)``.
        """
        log = get_logger()
        new_line_id_map: dict[str, str] = {}
        new_part_id_map: dict[str, str] = {}
        changed_pages: set[int] = set()

        total_pages = len(lines_by_page)
        if total_pages:
            await self._broadcast_save_progress(0, total_pages)

        previous_line = None
        for i, page in enumerate(lines_by_page):
            log.debug(
                f"save_draft: processing page {page['page']} "
                f"({len(page['lines'])} lines)"
            )
            previous_line, line_map, part_map = _save_script_page(
                revision,
                page["page"],
                page["lines"],
                deleted_line_ids,
                session,
                show,
                previous_line,
                changed_pages,
            )
            new_line_id_map.update(line_map)
            new_part_id_map.update(part_map)
            await self._broadcast_save_progress(i + 1, total_pages)
        return new_line_id_map, new_part_id_map, changed_pages

    def _record_id_aliases(self, new_line_id_map: dict[str, str]) -> None:
        """Remember every id a save rewrites (UUID -> DB id, and old -> new DB id).

        A client that has not received the id patch yet can still record a deletion
        against the id it knows.
        """
        for old, new in new_line_id_map.items():
            # An id this save just assigned names a live row, so it must stop being
            # an alias key: SQLite reuses freed rowids, and a stale `new -> later`
            # entry would send a later deletion of a *reused* id to the wrong row.
            self.id_aliases.pop(new, None)
            self.id_aliases[old] = new

    def _patch_ydoc_ids(
        self, new_line_id_map: dict[str, str], new_part_id_map: dict[str, str]
    ) -> tuple[int, int]:
        """Replace UUID/stale ``_id`` values in the Y.Doc with real DB ids.

        :returns: ``(patched_lines, patched_parts)``.
        """
        log = get_logger()
        pages_map = self.doc.get("pages", type=pycrdt.Map)
        patched_lines = 0
        patched_parts = 0
        for page_key in sorted(numeric_page_keys(pages_map), key=int):
            page_arr = pages_map[page_key]
            for i in range(len(page_arr)):
                line_map_obj = page_arr[i]
                line_id_str = str(line_map_obj["_id"])
                if line_id_str in new_line_id_map:
                    new_id = new_line_id_map[line_id_str]
                    log.debug(
                        f"save_draft: patching Y.Doc line _id "
                        f"{line_id_str!r} → {new_id!r}"
                    )
                    line_map_obj["_id"] = new_id
                    patched_lines += 1
                parts_arr = line_map_obj["parts"]
                for j in range(len(parts_arr)):
                    part_map_obj = parts_arr[j]
                    part_id_str = str(part_map_obj["_id"])
                    if part_id_str in new_part_id_map:
                        new_pid = new_part_id_map[part_id_str]
                        log.debug(
                            f"save_draft: patching Y.Doc part _id "
                            f"{part_id_str!r} → {new_pid!r}"
                        )
                        part_map_obj["_id"] = new_pid
                        patched_parts += 1
        return patched_lines, patched_parts

    async def save_draft(self, session: DigiDBSession) -> tuple[bytes, list[int]]:
        """Persist the current Y.Doc state to the database.

        Processes all pages in Y.Doc order, carrying the linked-list
        ``previous_line`` across page boundaries.  After the commit, patches
        any UUID ``_id`` values in the Y.Doc with real DB ids, updates
        ``meta.last_saved_at``, and returns the resulting Y.Doc update delta
        (so callers can broadcast it to clients).

        :param session: Active SQLAlchemy session.
        :returns: ``(update, changed_pages)``: Y.Doc update bytes containing the
            id-patch and meta update, and the sorted pages whose DB content this
            save altered. Returned per call, not stored on the room, so a second
            save cannot overwrite the first save's list before it is announced.
        :raises Exception: Propagates any save/validation error after rolling
            back.
        """
        log = get_logger()
        log.info(f"save_draft: starting for revision={self.revision_id}")
        async with self.save_lock:
            revision = session.get(ScriptRevision, self.revision_id)
            if not revision:
                raise ValueError(f"ScriptRevision {self.revision_id} not found")
            show = revision.script.show

            lines_by_page, deleted_line_ids = extract_lines_from_ydoc(
                self.doc, self.id_aliases
            )
            total_lines = sum(len(p["lines"]) for p in lines_by_page)
            log.info(
                f"save_draft: revision={self.revision_id} "
                f"pages={len(lines_by_page)} total_lines={total_lines} "
                f"deleted_line_ids={deleted_line_ids}"
            )

            # The caller may handle the error and leave its session block normally,
            # which commits, so whatever was written has to be undone here
            try:
                (
                    new_line_id_map,
                    new_part_id_map,
                    changed_pages,
                ) = await self._save_pages(
                    session, revision, show, lines_by_page, deleted_line_ids
                )
                # Better to refuse the save than to store lines which can't be read back
                session.flush()
                try:
                    check_revision(session, revision.id)
                except BrokenScriptError as exc:
                    # The stored script is fine; it is the result which would not be
                    raise BrokenScriptError(
                        f"Not saved: saving this draft would break the line order "
                        f"({exc.problem}). Your changes are still in the draft.",
                        exc.problem,
                    ) from exc

                log.info(
                    f"save_draft: revision={self.revision_id} commit starting. "
                    f"new_line_id_map={new_line_id_map} "
                    f"new_part_ids={list(new_part_id_map.keys())}"
                )
                # Sorted before the commit so bookkeeping can never fail after it.
                saved_pages = sorted(changed_pages)
                # The row goes with the save: a draft which outlived it names lines
                # by ids the save replaced, and loading it would add them again
                draft = session.scalar(
                    select(ScriptDraft).where(
                        ScriptDraft.revision_id == self.revision_id
                    )
                )
                if draft:
                    session.delete(draft)
                session.commit()
            except BaseException:
                session.rollback()
                raise
            log.info(f"save_draft: revision={self.revision_id} commit successful")
            self._record_id_aliases(new_line_id_map)

            # Capture state before mutating so we can compute the delta to broadcast.
            # Must come before the deleted_line_ids wipe below — otherwise the wipe
            # is already "in the past" relative to state_before and never makes it
            # into the broadcast diff, leaving other clients with stale entries.
            state_before = self.doc.get_state()

            # Wipe deleted_line_ids from the Y.Doc now that the commit succeeded.
            # Entries left here cause stale integer IDs to be re-processed on future
            # saves, which can delete freshly-created lines if SQLite reuses an ID.
            deleted_arr = self.doc.get("deleted_line_ids", type=pycrdt.Array)
            n = len(deleted_arr)
            if n > 0:
                del deleted_arr[0:n]

            # Always update meta.last_saved_at so late-joining clients see the timestamp.
            meta = self.doc.get("meta", type=pycrdt.Map)
            meta["last_saved_at"] = datetime.datetime.now(
                tz=datetime.timezone.utc
            ).isoformat()

            if not new_line_id_map and not new_part_id_map:
                log.info(f"save_draft: revision={self.revision_id} no new IDs to patch")
                update = self.doc.get_update(state_before)
                self.mark_checkpointed()
                return update, saved_pages

            # Patch the Y.Doc: replace UUID _id values with real DB ids.
            patched_lines, patched_parts = self._patch_ydoc_ids(
                new_line_id_map, new_part_id_map
            )
            log.info(
                f"save_draft: revision={self.revision_id} Y.Doc patched "
                f"({patched_lines} line IDs, {patched_parts} part IDs)"
            )
            update = self.doc.get_update(state_before)
            # Clear the dirty flag here, still inside ``save_lock`` and with no await
            # since the doc was last touched: an edit cannot land between the save and
            # this reset, so it can never have its flag cleared without being saved.
            # (The id patch above marks the doc dirty itself, hence resetting after it.)
            self.mark_checkpointed()
            return update, saved_pages

    async def apply_update(self, update: bytes) -> tuple[bytes | None, list[int]]:
        """Apply a binary update to the Y.Doc.

        Acquires ``save_lock`` before mutating the Y.Doc so that concurrent
        ``apply_update`` calls are serialised with ``save_draft``, preventing
        interleaved writes during a save.

        If the update filled the last page, the server adds a fresh empty trailing
        page (see ``ensure_trailing_page``) inside the same lock; that update is
        returned so the caller can broadcast it to *every* client, sender included.

        :param update: The binary update from a client.
        :returns: ``(follow_up, repaired_pages)`` — a server-made follow-up update
            to broadcast to all clients (or None), and any page numbers whose
            corrupted content this update's own repair just discarded (so the
            caller can warn specifically whoever sent it).
        :raises Exception: Propagates any Y.Doc update error to the caller.
        """
        async with self.save_lock:
            try:
                self.doc.apply_update(update)
            except Exception:
                get_logger().exception(
                    f"Failed to apply Y.Doc update for revision {self.revision_id}"
                )
                raise
            try:
                # repair=True: a client that wrote a non-array under a page key would
                # otherwise fail this check on every later update, forever. Replacing
                # the value with an empty page heals the doc and is broadcast to all.
                return ensure_trailing_page(self.doc, repair=True)
            except Exception:
                # The client's update is already applied and must still be relayed;
                # this is not a recoverable-by-retry error, so make it loud.
                get_logger().exception(
                    f"Failed to maintain trailing page for revision {self.revision_id}"
                )
                return None, []

    def get_sync_state(self) -> bytes:
        return self.doc.get_update()

    def get_state_vector(self) -> bytes:
        return self.doc.get_state()

    def get_update_for(self, state_vector: bytes) -> bytes:
        return self.doc.get_update(state_vector)

    @property
    def has_editors(self) -> bool:
        return any(role == "editor" for role in self.clients.values())

    @property
    def is_empty(self) -> bool:
        return len(self.clients) == 0

    @property
    def is_in_use(self) -> bool:
        """Whether the script must not be changed from outside the room.

        Edits not yet checkpointed count even with no editor left: a save removes
        the draft record, so until the next checkpoint nothing else shows them.
        """
        return self.has_editors or self._dirty

    @property
    def needs_checkpoint(self) -> bool:
        return self._dirty and (
            time.monotonic() - self._last_checkpoint > CHECKPOINT_INTERVAL
        )

    def note_unsaved_edit(self, user_id: int | None):
        """Remember who to tell if an edit just applied never reaches the draft.

        :param user_id: The edit's author, or None if they had already logged out.
        """
        if user_id is not None:
            self.unsaved_user_ids.add(user_id)

    def mark_checkpointed(self, update_count: int | None = None):
        """Record that the doc's state has been written out, or is to be dropped.

        :param update_count: ``_update_count`` when the written state was taken. The
            room stays dirty if the doc has been updated since. None marks it clean
            regardless.
        """
        if update_count is None or update_count == self._update_count:
            self._dirty = False
            self.unsaved_user_ids.clear()
        self._last_checkpoint = time.monotonic()


class RoomManager:
    """Manages the single active ScriptRoom for the loaded show.

    DigiScript loads exactly one show at a time, so there is at most one
    collaborative editing room active at any moment. This manager stores a
    single ``_room`` (instead of a dict keyed by revision_id) and provides
    helpers for room lifecycle: creation, checkpointing, closing, and draft
    status queries.
    """

    def __init__(self, application: DigiScriptServer):
        self._application = application
        self._room: ScriptRoom | None = None
        # Serializes every operation that creates, saves, discards, checkpoints or
        # closes the active room: get_or_create_room, save_room, discard_room,
        # discard_active_room, close_active_room/_close_active_room_locked, and
        # checkpoint_if_dirty. The act and scene handlers which must not overlap a
        # draft hold it too, through ``script_lock``. Without this, e.g. a discard's _delete_draft could
        # race a save's own _delete_draft, or a periodic maintenance checkpoint
        # could fire mid-discard and write the just-discarded content straight
        # back to a new draft file. `asyncio.Lock` is not reentrant: any method
        # that already holds it must call `_close_active_room_locked()` directly,
        # never the public `close_active_room()`.
        self._room_lock: asyncio.Lock = asyncio.Lock()
        self._maintenance_handle = None
        self._stopped = False
        app_metrics.register_room_manager(self)

    @property
    def script_lock(self) -> asyncio.Lock:
        """The lock which stops drafts being opened, saved or discarded."""
        return self._room_lock

    def has_open_draft(self, session: DigiDBSession, show_id: int) -> bool:
        """Whether a room has an editor or unsaved edits, or any revision of a show's
        script has a stored draft.

        :param session: Active SQLAlchemy session.
        :param show_id: ID of the show.
        :returns: True if there is a draft which a change could conflict with.
        """
        if self._room is not None and self._room.is_in_use:
            return True
        draft = session.scalar(
            select(ScriptDraft)
            .join(ScriptRevision, ScriptRevision.id == ScriptDraft.revision_id)
            .join(Script, Script.id == ScriptRevision.script_id)
            .where(Script.show_id == show_id)
        )
        return draft is not None

    def start(self):
        self._schedule_maintenance()

    async def shutdown(self):
        """Write any unsaved edits and stop, ready for the server to exit."""
        async with self._room_lock:
            room = self._room
            if room is not None:
                await self._checkpoint_until_clean(room)
            # No await since the last write, so no edit can be missed here
            self.stop()
            if room is not None and room._dirty:
                await self._report_lost_edits(room)

    def stop(self):
        """Stop maintenance and drop the room without writing it, see
        :meth:`shutdown`.
        """
        self._stopped = True
        if self._maintenance_handle is not None:
            IOLoop.current().remove_timeout(self._maintenance_handle)
            self._maintenance_handle = None

        if self._room is not None:
            self._room.stop_observing()
            self._room = None

    def _schedule_maintenance(self):
        self._maintenance_handle = IOLoop.current().call_later(
            CHECKPOINT_INTERVAL, self._run_maintenance
        )

    async def _run_maintenance(self):
        try:
            room = self._room
            # needs_checkpoint is a cheap, unlocked, time-gated pre-check so a
            # quiet room doesn't take the lock every tick; checkpoint_if_dirty
            # re-verifies identity and _dirty once it actually has the lock.
            if room and room.needs_checkpoint:
                await self.checkpoint_if_dirty(room)
        except Exception:
            get_logger().exception("Error during room maintenance")
        finally:
            # A tick which was running during stop() must not start another
            if not self._stopped:
                self._schedule_maintenance()

    async def get_or_create_room(self, revision_id: int) -> ScriptRoom:
        """Get the active room or create a new one for the given revision.

        If the current room belongs to a different revision, it is closed
        first (checkpointing if dirty) before the new room is created.

        If a draft file exists on disk, the Y.Doc is loaded from it.
        Otherwise, the Y.Doc is built from the ScriptLine models.

        Uses ``_room_lock`` — the same lock ``save_room``/``discard_room``/
        ``discard_active_room``/``close_active_room`` all take — both to prevent
        concurrent JOIN_SCRIPT_ROOM handlers from each creating a separate
        ScriptRoom (race condition: both see the room absent, both await
        _load_or_build_doc, the second overwrites _room leaving the first client
        orphaned), and so a revision switch can't interleave with a save/discard
        of the room it's about to close.

        :param revision_id: The script revision ID.
        :returns: The ScriptRoom for this revision.
        """
        # Fast-path: same revision already open (no lock needed)
        if self._room and self._room.revision_id == revision_id:
            return self._room

        async with self._room_lock:
            # Recheck after acquiring lock
            if self._room and self._room.revision_id == revision_id:
                return self._room

            # Close the current room if it belongs to a different revision. Calls
            # the lock-free variant — this method already holds `_room_lock`, and
            # `asyncio.Lock` is not reentrant.
            if self._room is not None:
                await self._close_active_room_locked()

            doc = await self._load_or_build_doc(revision_id)
            room = ScriptRoom(revision_id, doc)
            room.start_observing()
            self._room = room

        get_logger().info(f"Created room for revision {revision_id}")
        return room

    def get_active_room(self) -> ScriptRoom | None:
        """Get the active room, if any."""
        return self._room

    def get_room_for_client(self, ws: WebSocketHandler) -> ScriptRoom | None:
        """Find the room that a WebSocket client belongs to.

        :param ws: The WebSocket handler.
        :returns: The ScriptRoom if the client is in the active room, else None.
        """
        return self._room if self._room and ws in self._room.clients else None

    async def save_room(self, ws: WebSocketHandler):
        """Save the draft for the room that *ws* belongs to.

        Sequence (all under ``_room_lock``, see that attribute's docstring for
        why — a concurrent discard/close must not interleave with any of this):
        1. Look up the room (after acquiring the lock — looking it up first
           would act on a room that discard/close may have just torn down).
        2. Call ``save_draft()`` which commits to DB and returns the ID-patch bytes
           and the pages it changed. It also resets ``_dirty`` (inside its own
           ``ScriptRoom.save_lock``, so ``hasDraft`` becomes ``False`` without
           racing an edit).
        3. Broadcast the ID-patch update to **all** clients (so everyone's
           Y.Doc has real DB ids).
        4. Broadcast ``SCRIPT_SAVED`` to all clients.
        5. Broadcast ``SCRIPT_PAGE_CHANGED`` for each changed page, so clients
           caching script pages reload them.
        6. Delete the draft file (step 2 deleted its DB record).
        Script compilation is scheduled fire-and-forget after the lock is
        released — it doesn't touch any state the lock protects.

        On any error, sends ``SAVE_ERROR`` to the requesting client only.

        :param ws: The WebSocket handler that requested the save.
        """
        async with self._room_lock:
            room = self.get_room_for_client(ws)
            if room is None:
                get_logger().warning("Attempted to save draft for client with no room")
                return

            with self._application.get_db().sessionmaker() as session:
                # A session may have started while this waited for the lock
                if get_live_session(self._application, session) is not None:
                    await _try_write(
                        ws,
                        {
                            "OP": "NOOP",
                            "ACTION": "SAVE_ERROR",
                            "DATA": {"error": ERROR_EDIT_BLOCKED_BY_LIVE_SESSION},
                        },
                        "Failed to notify client of save error",
                    )
                    return
                try:
                    id_update, saved_pages = await room.save_draft(session)
                except Exception as e:
                    get_logger().exception("save_draft failed")
                    await _try_write(
                        ws,
                        {
                            "OP": "NOOP",
                            "ACTION": "SAVE_ERROR",
                            "DATA": {"error": str(e)},
                        },
                        "Failed to notify client of save error",
                    )
                    return

            # The draft is saved, so there is nothing left for a checkpoint to lose
            await room.set_checkpoint_failing(False, saved=True)

            # Broadcast ID-patch update so all clients get real DB ids
            if id_update:
                payload = base64.b64encode(id_update).decode("ascii")
                await _broadcast_to_room(
                    room,
                    {
                        "OP": "NOOP",
                        "ACTION": "YJS_UPDATE",
                        "DATA": {"payload": payload},
                    },
                    "Failed to broadcast ID-patch update to client",
                )

            # Notify all clients of successful save
            now = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
            await _broadcast_to_room(
                room,
                {
                    "OP": "NOOP",
                    "ACTION": "SCRIPT_SAVED",
                    "DATA": {"last_saved_at": now},
                },
                "Failed to notify client of successful save",
            )

            # The classic REST save tells every client which page it touched so any
            # that cache script pages (cue editor, live view) reload them; a
            # collaborative save must do the same. Only the pages the save actually
            # changed are named: each notification makes every client reload its
            # cached copy of that page over HTTP, so naming every page of a long
            # script would flood the event loop.
            for page in saved_pages:
                try:
                    await self._application.ws_send_to_all(
                        "NOOP", "SCRIPT_PAGE_CHANGED", {"page": page}
                    )
                except Exception:
                    get_logger().exception(
                        f"Failed to broadcast change of page {page} after saving "
                        f"revision {room.revision_id}"
                    )

            # Remove the draft file; the save removed its DB record. A failure here
            # does not undo the save, and a file with no record is never loaded, but
            # surface it to the requester rather than letting it propagate silently.
            try:
                await self._delete_draft(room.revision_id)
            except Exception:
                get_logger().exception(
                    f"Failed to delete draft after successful save for "
                    f"revision {room.revision_id}"
                )
                await _try_write(
                    ws,
                    {
                        "OP": "NOOP",
                        "ACTION": "COLLAB_ERROR",
                        "DATA": {
                            "error": (
                                "Save succeeded, but the old draft file could not "
                                "be removed"
                            )
                        },
                    },
                    "Failed to notify client of draft cleanup failure",
                )

            revision_id = room.revision_id

        # Schedule script compilation (fire-and-forget), outside the lock.
        IOLoop.current().add_callback(
            partial(CompiledScript.compile_script, self._application, revision_id)
        )

    async def discard_room(self, ws: WebSocketHandler):
        """Discard the draft for the room that *ws* belongs to.

        Deletes the draft file and DB record, then closes the room so all
        clients receive ``ROOM_CLOSED`` and revert to the saved script.

        If the room is no longer active (e.g. the last editor already stopped
        editing and the room was closed), derives the revision_id from the
        active draft in the database.

        :param ws: The WebSocket handler that requested the discard.
        """
        async with self._room_lock:
            room = self.get_room_for_client(ws)
            if room is not None:
                revision_id = room.revision_id
            else:
                with self._application.get_db().sessionmaker() as session:
                    draft = session.scalar(select(ScriptDraft))
                revision_id = draft.revision_id if draft is not None else None
                if revision_id is None:
                    get_logger().warning(
                        "discard_room called with no room and no active draft"
                    )
                    # Nothing to delete, but REQUEST_SCRIPT_EDIT's own
                    # write-access check requires the caller to already be
                    # marked as an editor in the DB to have reached this op at
                    # all (e.g. the room closed from under them, or a rejected
                    # join left them stuck) — demote them directly so they
                    # aren't left as a phantom editor with nothing to show for
                    # it. close_active_room()'s own demote step only reaches
                    # clients inside an active room.
                    self._demote_caller(ws)
                    return
                get_logger().info(
                    f"Discarding draft for revision {revision_id} (no active room)"
                )

            try:
                await self._delete_draft(revision_id)
            except Exception:
                get_logger().exception(
                    f"Failed to discard draft for revision {revision_id}"
                )
                try:
                    await ws.write_message(
                        {
                            "OP": "NOOP",
                            "ACTION": "COLLAB_ERROR",
                            "DATA": {"error": "Failed to discard draft"},
                        }
                    )
                except Exception:
                    get_logger().warning(
                        "Failed to notify client of discard failure", exc_info=True
                    )
                return

            if room is not None:
                # The draft file is gone, but the in-memory doc is still the
                # discarded content and `_dirty` is still True from before the
                # discard — without this, the close step's own "checkpoint if
                # dirty" would immediately re-write that same content straight
                # back to a new draft file, undoing the discard just performed.
                room.mark_checkpointed()
                await self._close_active_room_locked()
            else:
                # See the no-draft-either branch above for why this matters.
                self._demote_caller(ws)

    def _demote_caller(self, ws: WebSocketHandler) -> None:
        """Clear *ws*'s own ``is_editor``/``is_cutting`` row directly.

        For the ``discard_room`` no-room paths only — every other place that
        demotes a client does so as part of iterating ``room.clients``, which
        this client isn't a member of by definition here.
        """
        internal_id = getattr(ws, "internal_id", None)
        if internal_id is None:
            return
        with self._application.get_db().sessionmaker() as session:
            entry = session.get(Session, internal_id)
            if entry and (entry.is_editor or entry.is_cutting):
                entry.is_editor = False
                entry.is_cutting = False
                session.commit()

    async def discard_active_room(self):
        """Discard the active draft without a WebSocket context (HTTP DELETE endpoint).

        Deletes the draft file and DB record, then closes the room so all
        clients receive ``ROOM_CLOSED`` and revert to the saved script.
        """
        async with self._room_lock:
            if self._room is not None:
                revision_id = self._room.revision_id
            else:
                with self._application.get_db().sessionmaker() as session:
                    draft = session.scalar(select(ScriptDraft))
                revision_id = draft.revision_id if draft else None
            if revision_id is not None:
                await self._delete_draft(revision_id)
            if self._room is not None:
                # See discard_room()'s own comment: without this, a dirty room's
                # checkpoint-on-close would immediately re-write the just-discarded
                # content back to a new draft file.
                self._room.mark_checkpointed()
            await self._close_active_room_locked()

    async def close_active_room(self):
        """Write any unsaved edits, detach the active room, demote its editors and
        cutters and broadcast ROOM_CLOSED — under ``_room_lock``.

        Safe to call when no room is active (no-op). Safe to call concurrently
        with itself, a save or a discard — they all serialize on the same lock
        (see that attribute's docstring).
        """
        async with self._room_lock:
            await self._close_active_room_locked()

    async def close_revision_room_locked(self, revision_id: int) -> None:
        """Close the active room if it is for *revision_id*.

        For a caller which has changed that revision outside the room, and already
        holds :attr:`script_lock`.

        :param revision_id: The revision which was changed.
        """
        if self._room is not None and self._room.revision_id == revision_id:
            await self._close_active_room_locked()

    async def _close_active_room_locked(self):
        """``close_active_room()``'s body. Callers that already hold
        ``_room_lock`` (``get_or_create_room``, ``discard_room``,
        ``discard_active_room``) must call this directly — ``asyncio.Lock`` is
        not reentrant, so going through ``close_active_room()`` from inside the
        lock would deadlock.

        Demoting here (not just trusting each client to have already demoted
        itself) matters for ``DISCARD_SCRIPT_DRAFT``: a discard closes the room
        for *everyone* in it, but only ``STOP_SCRIPT_EDIT`` ever cleared the
        caller's own ``is_editor``/``is_cutting`` — every *other* editor still
        in a discarded room would otherwise stay marked as an editor forever,
        with no room or draft left to show for it. Harmless to repeat for a
        client that already demoted itself (e.g. the one calling STOP, whose
        row is already clear) — a plain idempotent re-clear, in a session
        separate from that caller's own commit.
        """
        room = self._room
        if room is None:
            return

        await self._checkpoint_until_clean(room)
        # Detached before anything else is awaited, so that no further update is
        # applied to a doc which will not be written again
        room.stop_observing()
        self._room = None
        self._demote_room_clients(room)
        if room._dirty:
            # Before ROOM_CLOSED, which alone reads as a normal close
            await self._report_lost_edits(room)

        message = {"OP": "NOOP", "ACTION": "ROOM_CLOSED", "DATA": {}}
        for ws in list(room.clients.keys()):
            try:
                await ws.write_message(message)
            except WebSocketClosedError:
                get_logger().debug(
                    f"Client disconnected during ROOM_CLOSED broadcast "
                    f"in room {room.revision_id}"
                )
            except Exception:
                get_logger().warning(
                    f"Unexpected error sending ROOM_CLOSED in room {room.revision_id}",
                    exc_info=True,
                )

        get_logger().info(f"Closed active room for revision {room.revision_id}")

    async def _checkpoint_until_clean(self, room: ScriptRoom) -> None:
        """Write a closing room's draft until it holds every edit.

        Clients can go on editing during a write. The caller must detach the room
        without awaiting anything further, so that nothing lands after the last check.

        :param room: The room being closed.
        """
        for _ in range(CLOSE_CHECKPOINT_ATTEMPTS):
            if not room._dirty or not await self._checkpoint_room(room):
                break
        if room._dirty:
            get_logger().error(
                f"Closing the room for revision {room.revision_id} with edits "
                f"by users {sorted(room.unsaved_user_ids)} which are not in its draft"
            )

    async def _report_lost_edits(self, room: ScriptRoom) -> None:
        """Tell those affected that a closing room's last edits are not in its draft.

        That is everyone still in the room, and every connection of a user who made
        such an edit, as they may have left it already.

        :param room: The room which could not be written.
        """
        recipients = dict.fromkeys(room.clients)
        for user_id in room.unsaved_user_ids:
            recipients.update(dict.fromkeys(self._application.get_all_ws(user_id)))
        for ws in recipients:
            await _try_write(
                ws,
                {
                    "OP": "NOOP",
                    "ACTION": "DRAFT_EDITS_LOST",
                    "DATA": {"error": ERROR_DRAFT_EDITS_LOST},
                },
                "Failed to tell a client that draft edits were lost",
            )

    def _demote_room_clients(self, room: ScriptRoom) -> None:
        """Clear the edit and cut flags of every client of a closing room.

        A failure is logged and not raised, as the close must still be announced.

        :param room: The room being closed.
        """
        try:
            with self._application.get_db().sessionmaker() as session:
                for ws in room.clients.keys():
                    internal_id = getattr(ws, "internal_id", None)
                    if internal_id is None:
                        continue
                    entry = session.get(Session, internal_id)
                    # A repair closes the room itself, and may be watching it
                    if holds_repair_lock(self._application, entry):
                        continue
                    if entry and (entry.is_editor or entry.is_cutting):
                        entry.is_editor = False
                        entry.is_cutting = False
                session.commit()
        except Exception:
            # A client left marked as editor with no room or draft is bad, but a room
            # which never tells anyone it closed is worse (and for a discard, the
            # draft is already gone, so the caller would get no feedback at all).
            get_logger().exception(
                f"Failed to demote remaining editors/cutters while closing room "
                f"{room.revision_id}"
            )

    async def checkpoint_if_dirty(self, room: ScriptRoom) -> bool:
        """Checkpoint *room* under ``_room_lock`` if it is dirty and still the
        active room.

        The only correct way to checkpoint from outside ``save_room``/
        ``discard_room``/``close_active_room`` themselves (``_run_maintenance``'s
        periodic tick, and the pre-close checkpoints in ``_op_stop_script_edit``
        and the last-editor-left handler) — calling ``_checkpoint_room`` directly
        from any of those, unlocked, is exactly how a maintenance tick firing
        mid-discard can resurrect content a discard just deleted (the room is
        still ``_dirty`` from the discarded edit until the discard's own
        ``mark_checkpointed()`` runs). Re-checks both ``is`` identity and
        ``_dirty`` after acquiring the lock, since *room* may have been saved,
        discarded, or replaced by another operation while this call was waiting.

        :param room: The room to checkpoint, as seen by the caller before it
            took the lock.
        :returns: Whether a checkpoint was actually written.
        """
        async with self._room_lock:
            if self._room is room and room._dirty:
                written = await self._checkpoint_room(room)
                # Here rather than in _checkpoint_room, which closing a room also
                # calls: a failure there is reported as lost edits instead
                await room.set_checkpoint_failing(not written)
                return written
        return False

    async def close_room_if_empty(self, room: ScriptRoom) -> bool:
        """Close *room* under ``_room_lock`` if it is still active and empty.

        A caller that checks ``room.is_empty`` and then calls
        ``close_active_room()`` as two separate steps leaves a window between
        them, unguarded by any lock, for a ``JOIN_SCRIPT_ROOM`` to land (via
        ``get_or_create_room``'s own unlocked fast path) and add a new client
        to *room* right before it gets closed out from under them anyway —
        ``close_active_room()`` itself closes whichever room is active, not
        conditionally on emptiness. Re-checks both ``is`` identity and
        ``is_empty`` after acquiring the lock, same reasoning as
        :meth:`checkpoint_if_dirty`.

        :param room: The room to close, as seen by the caller before it took
            the lock.
        :returns: Whether the room was actually closed.
        """
        async with self._room_lock:
            if self._room is room and room.is_empty:
                await self._close_active_room_locked()
                return True
        return False

    async def close_room_if_stale_revision(self, current_revision_id: int) -> bool:
        """Close the active room if it is not for *current_revision_id*.

        The room is looked for under ``_room_lock``, so one which a client's join
        is still building is waited for rather than missed, and one already
        built for the new revision is left open.

        :param current_revision_id: The revision which is now current.
        :returns: Whether a room was closed.
        """
        async with self._room_lock:
            if self._room and self._room.revision_id != current_revision_id:
                await self._close_active_room_locked()
                return True
        return False

    async def has_unsaved_changes(self) -> bool:
        """Return True if there are unsaved changes for the active revision."""
        if self._room and self._room._dirty:
            return True
        with self._application.get_db().sessionmaker() as session:
            draft = session.scalar(select(ScriptDraft))
            return draft is not None

    async def _delete_draft(self, revision_id: int):
        """Delete the draft file and DB record for *revision_id*.

        Does not evict the room — the room stays open so editors can keep
        working after a save.

        :param revision_id: The script revision whose draft to remove.
        """
        draft_path = self._get_draft_path(revision_id)
        if os.path.exists(draft_path):
            # Let a failure here propagate — callers (e.g. the discard-draft HTTP
            # endpoint) need to know the discard didn't fully succeed rather than
            # silently reporting success while the draft file remains on disk.
            await IOLoop.current().run_in_executor(None, os.remove, draft_path)

        with self._application.get_db().sessionmaker() as session:
            draft = session.scalar(
                select(ScriptDraft).where(ScriptDraft.revision_id == revision_id)
            )
            if draft:
                session.delete(draft)
                session.commit()

    async def _load_or_build_doc(self, revision_id: int) -> pycrdt.Doc:
        """Load a Y.Doc from draft file or build from ScriptLine models.

        :param revision_id: The script revision ID.
        :returns: A pycrdt.Doc instance.
        :raises BrokenScriptError: If the stored line order is broken. A draft
            built from it would drop lines, so any stored draft is left alone.
        """
        with self._application.get_db().sessionmaker() as session:
            check_revision(session, revision_id)

            draft: ScriptDraft | None = session.scalar(
                select(ScriptDraft).where(ScriptDraft.revision_id == revision_id)
            )

            if draft and draft.data_path and os.path.exists(draft.data_path):
                # Outside the try: a failed query says nothing about the draft file,
                # which would otherwise be discarded as corrupt
                stored_lines = fetch_script_line_data(session, revision_id)
                scene_acts = dict(session.execute(select(Scene.id, Scene.act_id)).all())
                # Load from existing draft file
                try:
                    data = await IOLoop.current().run_in_executor(
                        None, _read_draft_sync, draft.data_path
                    )
                    doc = pycrdt.Doc()
                    doc.get("meta", type=pycrdt.Map)
                    doc.get("pages", type=pycrdt.Map)
                    doc.get("deleted_line_ids", type=pycrdt.Array)
                    doc.apply_update(data)
                    # Before the trailing page check, as this can fill page 1
                    fold_unusable_pages(doc, stored_lines, revision_id)
                    restore_missing_lines(doc, stored_lines, revision_id)
                    # A draft checkpointed before the trailing-page rule existed may
                    # lack one. Done here so a malformed pages map takes the same
                    # corrupt-draft recovery as any other undecodable draft.
                    ensure_trailing_page(doc)
                    backfill_uids(doc)
                    align_line_acts(doc, scene_acts)
                    get_logger().info(
                        f"Loaded draft for revision {revision_id} "
                        f"from {draft.data_path}"
                    )
                    return doc
                except Exception:
                    get_logger().exception(
                        f"Failed to load draft file {draft.data_path}, "
                        f"rebuilding from ScriptLine models"
                    )
                    # Notify all connected clients that the draft was corrupted
                    await self._application.ws_send_to_all(
                        "NOOP",
                        "COLLAB_ERROR",
                        {
                            "error": (
                                "Draft file was corrupted and has been discarded. "
                                "Work may have been lost."
                            )
                        },
                    )
                    # Delete stale DB record
                    session.delete(draft)
                    session.commit()
            elif draft and (
                not draft.data_path or not os.path.exists(draft.data_path or "")
            ):
                # Draft record exists but file is missing — clean up
                get_logger().warning(
                    f"Draft record for revision {revision_id} has missing file, "
                    f"removing stale record"
                )
                session.delete(draft)
                session.commit()

            # Build from ScriptLine models
            script_data = fetch_script_line_data(session, revision_id)

        # Phase B: CPU-bound Y.Doc construction in background thread
        doc = await IOLoop.current().run_in_executor(
            None, build_ydoc, script_data, revision_id
        )
        get_logger().info(
            f"Built Y.Doc for revision {revision_id} "
            f"from {len(script_data)} line associations"
        )
        return doc

    async def _checkpoint_room(self, room: ScriptRoom) -> bool:
        """Checkpoint a room's Y.Doc to disk using atomic write.

        Uses the pattern: write to tmp → fsync → rename for crash safety.

        :param room: The ScriptRoom to checkpoint.
        :returns: Whether the draft was written. The room is still dirty if the doc
            was updated during the write.
        """
        draft_path = self._get_draft_path(room.revision_id)
        draft_dir = os.path.dirname(draft_path)

        try:
            # Get the full doc state
            update_count = room._update_count
            state = room.get_sync_state()

            # Atomic write: tmp → fsync → rename (blocking I/O in thread pool)
            await IOLoop.current().run_in_executor(
                None, _write_checkpoint_sync, state, draft_path, draft_dir
            )

            # Update DB record
            with self._application.get_db().sessionmaker() as session:
                draft: ScriptDraft | None = session.scalar(
                    select(ScriptDraft).where(
                        ScriptDraft.revision_id == room.revision_id
                    )
                )
                now = datetime.datetime.now(tz=datetime.timezone.utc)
                if draft:
                    draft.data_path = draft_path
                    draft.last_modified = now
                else:
                    session.add(
                        ScriptDraft(
                            revision_id=room.revision_id,
                            data_path=draft_path,
                            created_at=now,
                            last_modified=now,
                        )
                    )
                session.commit()

            room.mark_checkpointed(update_count)
            get_logger().debug(f"Checkpointed room {room.revision_id} to {draft_path}")
            return True
        except Exception:
            # Advance the checkpoint clock (but NOT _dirty — the write failed, so
            # changes are still unsaved) so a persistent error (e.g. disk full)
            # backs off to the normal interval instead of retrying — and flooding
            # the logs — on every maintenance tick.
            room._last_checkpoint = time.monotonic()
            get_logger().exception(f"Failed to checkpoint room {room.revision_id}")
            return False

    def _get_draft_path(self, revision_id: int) -> str:
        """Get the filesystem path for a draft file.

        :param revision_id: The script revision ID.
        :returns: The full path to the draft .yjs file.
        """
        draft_dir = self._application.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        return os.path.join(draft_dir, f"draft_{revision_id}.yjs")

    async def cleanup_stale_drafts(self):
        """Clean up stale draft files on startup.

        Removes DB records where the file is missing, and removes files
        that have no corresponding DB record.
        """
        draft_dir = self._application.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()

        with self._application.get_db().sessionmaker() as session:
            # Remove DB records with missing files
            removed_drafts = []
            drafts: list[ScriptDraft] = session.scalars(select(ScriptDraft)).all()
            for draft in drafts:
                if not draft.data_path or not os.path.exists(draft.data_path):
                    get_logger().info(
                        f"Removing draft record for revision {draft.revision_id} "
                        f"— data file not found at {draft.data_path}"
                    )
                    session.delete(draft)
                    removed_drafts.append(draft)
            if removed_drafts:
                session.commit()
                get_logger().info(f"Removed {len(removed_drafts)} stale draft records")

            # Remove unreferenced draft files
            if os.path.isdir(draft_dir):
                for yjs_file in glob.glob(os.path.join(draft_dir, "*.yjs")):
                    found = any(
                        d.data_path == yjs_file
                        for d in drafts
                        if d not in removed_drafts
                    )
                    if not found:
                        get_logger().info(
                            f"Removing unreferenced draft file: {yjs_file}"
                        )
                        try:
                            os.remove(yjs_file)
                        except Exception:
                            get_logger().exception(
                                f"Failed to remove draft file: {yjs_file}"
                            )
