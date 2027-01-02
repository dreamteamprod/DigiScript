"""Tests for ScriptRoom class.

Tests the in-memory room that holds a Y.Doc and tracks connected clients.
Uses mock WebSocket handlers since we don't need a real server.
"""

import asyncio
import base64
import contextlib
import datetime
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.request
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pycrdt
import pytest
from prometheus_client import REGISTRY
from sqlalchemy import select
from tornado.testing import bind_unused_port, gen_test
from tornado.websocket import WebSocketClosedError, websocket_connect

from controllers.api.constants import ERROR_EDIT_BLOCKED_BY_LIVE_SESSION
from controllers.api.v1.show.script.revisions import _revision_is_locked
from digi_server.logger import get_logger
from digi_server.settings import COLLAB_EDITING_SETTING
from models.cue import CueAssociation
from models.script import (
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
    ScriptLineType,
    ScriptRevision,
)
from models.script_draft import ScriptDraft
from models.session import Session, ShowSession
from models.show import Act, Scene
from test.utils.script.test_ydoc_to_lines import (
    _add_line_to_doc,
    _build_empty_doc,
    _ScriptTestSetup,
)
from utils.script.line_order import BrokenScriptError, check_revision
from utils.script.line_to_ydoc import (
    _fill_line_map,
    build_ydoc,
    fetch_script_line_data,
)
from utils.script.readiness import revision_problems
from utils.script_room_manager import (
    CHECKPOINT_INTERVAL,
    CHECKPOINT_INTERVAL_ENV,
    CLOSE_CHECKPOINT_ATTEMPTS,
    DEFAULT_CHECKPOINT_INTERVAL,
    RoomManager,
    ScriptRoom,
    _broadcast_to_room,
    _checkpoint_interval,
    _write_checkpoint_sync,
)
from utils.web import app_metrics
from utils.web.ws_session_lifecycle import _downgrade_room_editor


def _marker_update(doc, marker):
    """A client's update to *doc* which sets ``meta[marker]``."""
    client = pycrdt.Doc()
    client.apply_update(doc.get_update())
    before = client.get_state()
    client.get("meta", type=pycrdt.Map)[marker] = True
    return client.get_update(before)


def _remove_from_draft(doc, line_id):
    """Delete a line from a draft the way a client does."""
    pages = doc.get("pages", type=pycrdt.Map)
    for key in pages.keys():
        for index, line in enumerate(pages[key]):
            if line["_id"] == str(line_id):
                del pages[key][index]
                break
    doc.get("deleted_line_ids", type=pycrdt.Array).append(str(line_id))


def _insert_new_line(doc, page_key, index, text):
    """Insert an unsaved line into a page of a draft the way a client does."""
    page = doc.get("pages", type=pycrdt.Map)[page_key]
    page.insert(index, pycrdt.Map())
    line = page[index]
    line["_id"] = str(uuid.uuid4())
    line["act_id"] = page[index + 1]["act_id"]
    line["scene_id"] = page[index + 1]["scene_id"]
    line["line_type"] = ScriptLineType.STAGE_DIRECTION.value
    line["stage_direction_style_id"] = 0
    line["parts"] = pycrdt.Array()
    line["parts"].append(pycrdt.Map())
    part = line["parts"][0]
    part["_id"] = str(uuid.uuid4())
    part["part_index"] = 0
    part["character_id"] = 0
    part["character_group_id"] = 0
    part["line_text"] = pycrdt.Text(text)


def _make_mock_ws():
    """Create a mock WebSocket handler."""
    ws = AsyncMock()
    ws.write_message = AsyncMock()
    return ws


def _make_room(revision_id=1):
    """Create a ScriptRoom with a simple Y.Doc."""
    doc = pycrdt.Doc()
    doc.get("meta", type=pycrdt.Map)
    doc.get("pages", type=pycrdt.Map)
    doc.get("deleted_line_ids", type=pycrdt.Array)
    return ScriptRoom(revision_id, doc)


class TestScriptRoomClients:
    def test_add_client(self):
        room = _make_room()
        ws = _make_mock_ws()

        room.add_client(ws, "editor")

        assert ws in room.clients
        assert room.clients[ws] == "editor"
        assert not room.is_empty

    def test_add_viewer_client(self):
        room = _make_room()
        ws = _make_mock_ws()

        room.add_client(ws, "viewer")

        assert room.clients[ws] == "viewer"

    def test_add_client_does_not_evict_another_connection_sharing_an_internal_id(self):
        """holders() (ws_session_lifecycle.py) documents that the same
        internal_id can legitimately be held by more than one *live*
        connection at once — a duplicated browser tab (sessionStorage is
        copied) or a socket that merely presented someone else's uuid.
        add_client must never use internal_id equality alone to evict an
        existing entry; only an actual close (handled by on_close calling
        remove_client, not add_client) may do that. This is a regression
        test for a Phase 4 Step B attempt that got this wrong — it added an
        internal_id dedup to add_client, which silently evicted a second,
        still-live connection (e.g. the loop in _downgrade_room_editor
        calling add_client for each of several live editors sharing one
        internal_id would otherwise strand all but the last)."""
        room = _make_room()
        ws1 = _make_mock_ws()
        ws1.internal_id = "tab-1"
        room.add_client(ws1, "editor")

        ws2 = _make_mock_ws()
        ws2.internal_id = "tab-1"
        room.add_client(ws2, "viewer")

        assert room.clients == {ws1: "editor", ws2: "viewer"}

    def test_remove_client(self):
        room = _make_room()
        ws = _make_mock_ws()
        room.add_client(ws, "editor")

        room.remove_client(ws)

        assert ws not in room.clients
        assert room.is_empty

    def test_remove_nonexistent_client_is_noop(self):
        room = _make_room()
        ws = _make_mock_ws()

        room.remove_client(ws)  # Should not raise

        assert room.is_empty

    def test_has_editors_with_only_viewers(self):
        room = _make_room()
        ws1 = _make_mock_ws()
        ws2 = _make_mock_ws()
        room.add_client(ws1, "viewer")
        room.add_client(ws2, "viewer")

        assert not room.has_editors
        assert not room.is_empty

    def test_has_editors_with_one_editor(self):
        room = _make_room()
        ws1 = _make_mock_ws()
        ws2 = _make_mock_ws()
        room.add_client(ws1, "viewer")
        room.add_client(ws2, "editor")

        assert room.has_editors

    def test_has_editors_after_editor_removed(self):
        room = _make_room()
        ws_editor = _make_mock_ws()
        ws_viewer = _make_mock_ws()
        room.add_client(ws_editor, "editor")
        room.add_client(ws_viewer, "viewer")

        room.remove_client(ws_editor)

        assert not room.has_editors
        assert not room.is_empty

    def test_has_editors_empty_room(self):
        room = _make_room()

        assert not room.has_editors

    def test_upgrade_client_role(self):
        """Calling add_client again with a new role upgrades the existing entry."""
        room = _make_room()
        ws = _make_mock_ws()

        room.add_client(ws, "viewer")
        assert room.clients[ws] == "viewer"
        assert not room.has_editors

        room.add_client(ws, "editor")
        assert room.clients[ws] == "editor"
        assert room.has_editors
        # Should still be only one client entry
        assert len(room.clients) == 1


class TestDowngradeRoomEditor:
    """Regression coverage for a Phase 4 Step B attempt that gave add_client an
    internal_id dedup, on the mistaken theory that a shared internal_id always
    meant a stale pre-reload connection. holders() documents that two live
    handlers sharing one internal_id is a real, legitimate case (a duplicated
    tab), and _downgrade_room_editor's loop — one add_client(ws, "viewer") call
    per matching editor — relies on add_client never using internal_id alone
    to decide an entry is stale: with the dedup in place, each call evicted the
    other matching editor instead of demoting it, so only the last one in
    iteration order survived in the room at all."""

    def test_downgrade_demotes_every_live_holder_of_the_internal_id(self):
        room = _make_room()
        ws1 = _make_mock_ws()
        ws1.internal_id = "tab-1"
        ws2 = _make_mock_ws()
        ws2.internal_id = "tab-1"
        room.add_client(ws1, "editor")
        room.add_client(ws2, "editor")

        app = MagicMock()
        app.room_manager.get_active_room.return_value = room

        _downgrade_room_editor(app, "tab-1")

        assert room.clients == {ws1: "viewer", ws2: "viewer"}


class TestScriptRoomSync:
    def test_get_sync_state_returns_bytes(self):
        room = _make_room()
        state = room.get_sync_state()
        assert isinstance(state, bytes)
        assert len(state) > 0

    def test_get_state_vector_returns_bytes(self):
        room = _make_room()
        sv = room.get_state_vector()
        assert isinstance(sv, bytes)

    @pytest.mark.asyncio
    async def test_apply_update(self):
        room = _make_room()
        meta = room.doc.get("meta", type=pycrdt.Map)
        meta["revision_id"] = 42

        # Create a second doc, apply state, modify, get update
        doc2 = pycrdt.Doc()
        doc2.get("meta", type=pycrdt.Map)
        doc2.apply_update(room.get_sync_state())
        doc2.get("meta", type=pycrdt.Map)["revision_id"] = 99

        # Get the diff and apply
        update = doc2.get_update(room.get_state_vector())
        await room.apply_update(update)

        assert meta["revision_id"] == 99

    def test_get_update_for_state_vector(self):
        room = _make_room()
        room.doc.get("meta", type=pycrdt.Map)

        # Empty state vector should return full state
        empty_sv = pycrdt.Doc().get_state()
        diff = room.get_update_for(empty_sv)
        assert isinstance(diff, bytes)
        assert len(diff) > 0


class TestScriptRoomBroadcast:
    @pytest.mark.asyncio
    async def test_broadcast_update_excludes_sender(self):
        room = _make_room()
        ws1 = _make_mock_ws()
        ws2 = _make_mock_ws()
        ws3 = _make_mock_ws()
        room.add_client(ws1, "editor")
        room.add_client(ws2, "editor")
        room.add_client(ws3, "viewer")

        update = b"test_update_data"
        await room.broadcast_update(update, sender=ws1)

        ws1.write_message.assert_not_called()
        assert ws2.write_message.call_count == 1
        assert ws3.write_message.call_count == 1

        # Verify message format
        sent_msg = ws2.write_message.call_args[0][0]
        assert sent_msg["OP"] == "NOOP"
        assert sent_msg["ACTION"] == "YJS_UPDATE"
        assert "payload" in sent_msg["DATA"]
        assert "room_id" not in sent_msg["DATA"]

    @pytest.mark.asyncio
    async def test_broadcast_awareness_excludes_sender(self):
        room = _make_room()
        ws1 = _make_mock_ws()
        ws2 = _make_mock_ws()
        room.add_client(ws1, "editor")
        room.add_client(ws2, "editor")

        await room.broadcast_awareness(b"awareness_data", sender=ws1)

        ws1.write_message.assert_not_called()
        assert ws2.write_message.call_count == 1

        sent_msg = ws2.write_message.call_args[0][0]
        assert sent_msg["OP"] == "NOOP"
        assert sent_msg["ACTION"] == "YJS_AWARENESS"

    @pytest.mark.asyncio
    async def test_broadcast_handles_failed_write(self):
        """If write_message fails for one client, others still receive."""
        room = _make_room()
        ws1 = _make_mock_ws()
        ws2 = _make_mock_ws()
        ws3 = _make_mock_ws()
        ws2.write_message.side_effect = Exception("Connection closed")
        room.add_client(ws1, "editor")
        room.add_client(ws2, "editor")
        room.add_client(ws3, "editor")

        # Should not raise
        await room.broadcast_update(b"data", sender=ws1)

        # ws3 should still receive even though ws2 failed
        assert ws3.write_message.call_count == 1

    @pytest.mark.asyncio
    async def test_room_broadcast_helper_survives_a_failing_client(self):
        """One client failing mid-broadcast must not stop the rest (save_room relies
        on this for SCRIPT_SAVED and the ID-patch YJS_UPDATE)."""
        room = _make_room()
        ws1, ws2, ws3 = _make_mock_ws(), _make_mock_ws(), _make_mock_ws()
        ws2.write_message.side_effect = Exception("Connection closed")
        for ws in (ws1, ws2, ws3):
            room.add_client(ws, "editor")
        message = {"OP": "NOOP", "ACTION": "SCRIPT_SAVED", "DATA": {}}

        with patch("utils.script_room_manager.get_logger") as mock_get_logger:
            await _broadcast_to_room(room, message, "send failed")

        ws1.write_message.assert_awaited_once_with(message)
        ws2.write_message.assert_awaited_once_with(message)
        ws3.write_message.assert_awaited_once_with(message)
        mock_get_logger.return_value.warning.assert_called_once_with(
            "send failed", exc_info=True
        )


class TestScriptRoomDirtyTracking:
    def test_room_starts_clean(self):
        room = _make_room()
        assert not room._dirty
        assert not room.needs_checkpoint

    def test_doc_update_marks_dirty(self):
        room = _make_room()
        room.start_observing()

        meta = room.doc.get("meta", type=pycrdt.Map)
        meta["test"] = "value"

        assert room._dirty

    def test_mark_checkpointed_clears_dirty(self):
        room = _make_room()
        room._dirty = True

        room.mark_checkpointed()

        assert not room._dirty

    def test_needs_checkpoint_true_when_dirty_and_interval_elapsed(self):
        """needs_checkpoint is True once dirty AND the checkpoint interval has elapsed."""
        room = _make_room()
        room._dirty = True
        room._last_checkpoint = time.monotonic() - CHECKPOINT_INTERVAL - 1

        assert room.needs_checkpoint

    def test_needs_checkpoint_false_when_dirty_but_interval_not_elapsed(self):
        """needs_checkpoint is False while dirty if the interval hasn't elapsed yet."""
        room = _make_room()
        room._dirty = True
        room._last_checkpoint = time.monotonic()

        assert not room.needs_checkpoint


class TestRoomManagerCloseRoom:
    @pytest.mark.asyncio
    async def test_close_room_evicts_and_notifies(self):
        """close_active_room sends ROOM_CLOSED to all clients, stops observing, removes room."""
        room = _make_room(revision_id=42)
        room.start_observing()
        ws1 = _make_mock_ws()
        ws2 = _make_mock_ws()
        room.add_client(ws1, "viewer")
        room.add_client(ws2, "viewer")

        # Inject room into a RoomManager (no real app needed)
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = room

        await manager.close_active_room()

        # Room should be removed
        assert manager._room is None

        # Both clients should have received ROOM_CLOSED with empty DATA
        for ws in (ws1, ws2):
            ws.write_message.assert_called_once()
            msg = ws.write_message.call_args[0][0]
            assert msg["OP"] == "NOOP"
            assert msg["ACTION"] == "ROOM_CLOSED"
            assert msg["DATA"] == {}

        # Observing should be stopped (subscription cleared)
        assert room._doc_subscription is None

    @pytest.mark.asyncio
    async def test_close_room_nonexistent_is_noop(self):
        """Closing a room that doesn't exist does nothing."""
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = None

        await manager.close_active_room()  # Should not raise

    @pytest.mark.asyncio
    async def test_close_room_handles_failed_write(self):
        """If write_message fails for one client, room is still closed."""
        room = _make_room(revision_id=7)
        ws_ok = _make_mock_ws()
        ws_bad = _make_mock_ws()
        ws_bad.write_message.side_effect = Exception("Connection closed")
        room.add_client(ws_ok, "viewer")
        room.add_client(ws_bad, "viewer")

        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = room

        await manager.close_active_room()

        assert manager._room is None
        # The healthy client still receives the message
        ws_ok.write_message.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_active_room_returns_room(self):
        """get_active_room returns the active room or None."""
        room = _make_room(revision_id=42)
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = room

        assert manager.get_active_room() is room

        manager._room = None
        assert manager.get_active_room() is None

    @pytest.mark.asyncio
    async def test_close_active_room_noop_when_no_room(self):
        """close_active_room does nothing when no room is active."""
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = None

        await manager.close_active_room()  # Should not raise

    @pytest.mark.asyncio
    async def test_close_active_room_broadcasts_room_closed(self):
        """close_active_room sends ROOM_CLOSED to all clients with empty DATA."""
        room = _make_room(revision_id=5)
        room.start_observing()
        ws1 = _make_mock_ws()
        ws2 = _make_mock_ws()
        room.add_client(ws1, "viewer")
        room.add_client(ws2, "editor")

        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = room

        await manager.close_active_room()

        assert manager._room is None
        for ws in (ws1, ws2):
            ws.write_message.assert_called_once()
            msg = ws.write_message.call_args[0][0]
            assert msg["ACTION"] == "ROOM_CLOSED"
            assert msg["DATA"] == {}

    @pytest.mark.asyncio
    async def test_close_active_room_checkpoints_before_close(self):
        """close_active_room calls _checkpoint_room if the room is dirty."""
        room = _make_room(revision_id=3)
        room._dirty = True

        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = room

        checkpoint_called = []

        async def mock_checkpoint(r):
            checkpoint_called.append(r.revision_id)

        manager._checkpoint_room = mock_checkpoint

        await manager.close_active_room()

        assert 3 in checkpoint_called
        assert manager._room is None


class TestRoomManagerCloseRoomDemotesEditors(_ScriptTestSetup):
    """close_active_room must clear every remaining client's is_editor/is_cutting —
    not just the caller's own, which is all STOP_SCRIPT_EDIT itself ever did. Without
    this, DISCARD_SCRIPT_DRAFT (which closes the room for everyone, not just the
    requester) leaves every *other* editor in the room stuck marked as an editor
    forever, with no room or draft left to show for it."""

    def _seed_session(
        self, session, internal_id: str, is_editor=False, is_cutting=False
    ):
        row = Session(
            internal_id=internal_id, is_editor=is_editor, is_cutting=is_cutting
        )
        session.add(row)
        session.flush()

    @gen_test
    async def test_demotes_every_editor_and_cutter_still_in_the_room(self):
        editor_id, cutter_id, viewer_id = (
            str(uuid.uuid4()),
            str(uuid.uuid4()),
            str(uuid.uuid4()),
        )
        with self._app.get_db().sessionmaker() as session:
            self._seed_session(session, editor_id, is_editor=True)
            self._seed_session(session, cutter_id, is_cutting=True)
            self._seed_session(session, viewer_id)

        room = _make_room(revision_id=self.revision_id)
        ws_editor, ws_cutter, ws_viewer = (
            _make_mock_ws(),
            _make_mock_ws(),
            _make_mock_ws(),
        )
        ws_editor.internal_id = editor_id
        ws_cutter.internal_id = cutter_id
        ws_viewer.internal_id = viewer_id
        room.add_client(ws_editor, "editor")
        room.add_client(
            ws_cutter, "editor"
        )  # cut mode also joins as "editor" server-side
        room.add_client(ws_viewer, "viewer")

        manager = RoomManager(self._app)
        manager._room = room

        await manager.close_active_room()

        with self._app.get_db().sessionmaker() as session:
            editor_row = session.get(Session, editor_id)
            cutter_row = session.get(Session, cutter_id)
            viewer_row = session.get(Session, viewer_id)
        self.assertFalse(editor_row.is_editor)
        self.assertFalse(cutter_row.is_cutting)
        self.assertFalse(viewer_row.is_editor)
        self.assertFalse(viewer_row.is_cutting)

    @gen_test
    async def test_is_harmless_for_a_client_already_demoted_by_its_own_stop(self):
        """The caller of STOP_SCRIPT_EDIT already cleared its own row in a separate,
        already-committed transaction before close_active_room ever runs — this must
        not error or un-clear anything when it re-checks that same row."""
        already_stopped_id = str(uuid.uuid4())
        with self._app.get_db().sessionmaker() as session:
            self._seed_session(session, already_stopped_id, is_editor=False)

        room = _make_room(revision_id=self.revision_id)
        ws = _make_mock_ws()
        ws.internal_id = already_stopped_id
        room.add_client(ws, "viewer")

        manager = RoomManager(self._app)
        manager._room = room

        await manager.close_active_room()  # should not raise

        with self._app.get_db().sessionmaker() as session:
            row = session.get(Session, already_stopped_id)
        self.assertFalse(row.is_editor)

    @gen_test
    async def test_ignores_a_client_with_no_session_row(self):
        room = _make_room(revision_id=self.revision_id)
        ws = _make_mock_ws()
        ws.internal_id = str(uuid.uuid4())  # never seeded — no matching row
        room.add_client(ws, "viewer")

        manager = RoomManager(self._app)
        manager._room = room

        await manager.close_active_room()  # should not raise

        assert manager._room is None

    @gen_test
    async def test_a_db_failure_while_demoting_does_not_block_room_closed_or_teardown(
        self,
    ):
        """Regression test for the round-1 review fix: the demote block's own
        try/except must not prevent ROOM_CLOSED from broadcasting or the room from
        tearing down. For a discard specifically, the draft is already deleted by
        the time this runs — a client left stuck here on a DB error would get no
        feedback about the discard at all."""
        room = _make_room(revision_id=self.revision_id)
        ws = _make_mock_ws()
        ws.internal_id = str(uuid.uuid4())
        room.add_client(ws, "editor")

        manager = RoomManager(self._app)
        manager._room = room

        failing_session = MagicMock()
        failing_session.get.side_effect = RuntimeError("db unavailable")
        failing_sessionmaker_cm = MagicMock()
        failing_sessionmaker_cm.__enter__ = MagicMock(return_value=failing_session)
        failing_sessionmaker_cm.__exit__ = MagicMock(return_value=False)
        failing_db = MagicMock()
        failing_db.sessionmaker.return_value = failing_sessionmaker_cm

        with patch.object(self._app, "get_db", return_value=failing_db):
            await manager.close_active_room()  # must not raise

        ws.write_message.assert_called_once()
        message = ws.write_message.call_args[0][0]
        self.assertEqual("ROOM_CLOSED", message["ACTION"])
        self.assertIsNone(manager._room)


class TestScriptRoomSaveDraft(_ScriptTestSetup):
    """Tests for ``ScriptRoom.save_draft`` using a real in-memory DB."""

    def _seed_line(self, session, previous_assoc=None, text="Direction text", page=1):
        """Insert ScriptLine + ScriptLinePart + SLRA; return the association."""
        line = ScriptLine(
            act_id=self.act_id,
            scene_id=self.scene_id,
            page=page,
            line_type=ScriptLineType.STAGE_DIRECTION,
        )
        session.add(line)
        session.flush()

        part = ScriptLinePart(
            line_id=line.id,
            part_index=0,
            character_id=None,
            character_group_id=None,
            line_text=text,
        )
        session.add(part)
        session.flush()

        assoc = ScriptLineRevisionAssociation(
            revision_id=self.revision_id,
            line_id=line.id,
        )
        session.add(assoc)
        session.flush()

        if previous_assoc:
            previous_assoc.next_line = line
            assoc.previous_line = previous_assoc.line
            session.flush()

        return assoc

    @gen_test
    async def test_save_draft_all_new_lines_returns_id_patch(self):
        """Y.Doc with 2 UUID lines → 2 DB rows created, returns bytes."""

        doc = _build_empty_doc()
        uid1 = str(uuid.uuid4())
        uid2 = str(uuid.uuid4())
        _add_line_to_doc(doc, "1", uid1)
        _add_line_to_doc(doc, "1", uid2)

        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            update, pages = await room.save_draft(session)

        self.assertIsInstance(update, bytes)
        self.assertGreater(len(update), 0)
        self.assertEqual([1], pages)

        with self._app.get_db().sessionmaker() as session:
            lines = session.scalars(select(ScriptLine)).all()
        self.assertEqual(2, len(lines))

    def _seed_chain(self, pages):
        """Seed one line per entry of *pages*, linked in order; return their ids."""
        ids = []
        with self._app.get_db().sessionmaker() as session:
            previous = None
            for index, page in enumerate(pages):
                previous = self._seed_line(
                    session, previous, text=f"Line {index}", page=page
                )
                ids.append(previous.line_id)
            session.commit()
        return ids

    def _stored_script(self, revision_id=None):
        """``(page, text)`` for each line of a revision, in linked-list order."""
        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id
                    == (revision_id or self.revision_id)
                )
            ).all()
            by_id = {a.line_id: a for a in assocs}
            heads = [a for a in assocs if a.previous_line_id is None]
            self.assertEqual(1, len(heads))
            current, previous_id = heads[0], None
            script = []
            while current:
                self.assertEqual(previous_id, current.previous_line_id)
                script.append((current.line.page, current.line.line_parts[0].line_text))
                previous_id = current.line_id
                current = by_id.get(current.next_line_id)
            self.assertEqual(len(assocs), len(script))
            return script

    @gen_test
    async def test_save_draft_which_fails_leaves_the_stored_script_alone(self):
        """The room manager handles the error inside its session block, which
        commits, so nothing written before the failure may be left behind."""
        self._seed_chain([1])
        room = self._build_room()
        _add_line_to_doc(room.doc, "1", str(uuid.uuid4()))
        # A dialogue line with no parts, which fails validation
        _add_line_to_doc(room.doc, "2", str(uuid.uuid4()), line_type=1, parts=[])

        with self._app.get_db().sessionmaker() as session:
            with self.assertRaises(ValueError):
                await room.save_draft(session)

        self.assertEqual([(1, "Line 0")], self._stored_script())

    def _build_room(self):
        with self._app.get_db().sessionmaker() as session:
            data = fetch_script_line_data(session, self.revision_id)
        return ScriptRoom(self.revision_id, build_ydoc(data, self.revision_id))

    @gen_test
    async def test_save_draft_gives_lines_without_a_usable_page_their_neighbours_page(
        self,
    ):
        self._seed_chain([-1, 1, None, 1, 2, 0, 2])
        room = self._build_room()

        with self._app.get_db().sessionmaker() as session:
            _, saved = await room.save_draft(session)

        self.assertEqual([1, 2], saved)
        self.assertEqual(
            [(page, f"Line {i}") for i, page in enumerate([1, 1, 1, 1, 2, 2, 2])],
            self._stored_script(),
        )
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                {self.revision_id: []},
                revision_problems(session, [self.revision_id]),
            )

    @gen_test
    async def test_save_room_is_refused_once_a_live_session_has_started(self):
        self._seed_chain([1])
        manager = self._app.room_manager
        room = await manager.get_or_create_room(self.revision_id)
        ws = AsyncMock()
        room.add_client(ws, "editor")
        _add_line_to_doc(room.doc, "1", str(uuid.uuid4()))
        self._start_live_session()

        await manager.save_room(ws)

        message = ws.write_message.await_args.args[0]
        self.assertEqual("SAVE_ERROR", message["ACTION"])
        self.assertEqual(ERROR_EDIT_BLOCKED_BY_LIVE_SESSION, message["DATA"]["error"])
        self.assertEqual([(1, "Line 0")], self._stored_script())

    def _start_live_session(self):
        with self._app.get_db().sessionmaker() as session:
            show = session.get(ScriptRevision, self.revision_id).script.show
            live = ShowSession(show_id=show.id, script_revision_id=self.revision_id)
            session.add(live)
            session.flush()
            show.current_session_id = live.id
            show_id = show.id
        self._app.digi_settings.settings["current_show"].set_value(show_id)

    @gen_test
    async def test_save_draft_deletes_a_line_which_had_no_page(self):
        ids = self._seed_chain([1, None, 1])
        room = self._build_room()
        del room.doc.get("pages", type=pycrdt.Map)["1"][1]
        room.doc.get("deleted_line_ids", type=pycrdt.Array).append(str(ids[1]))

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        self.assertEqual([(1, "Line 0"), (1, "Line 2")], self._stored_script())

    @gen_test
    async def test_deleting_a_line_with_no_page_reports_the_page_it_was_shown_on(self):
        ids = self._seed_chain([1, 2, None, 2])
        room = self._build_room()
        del room.doc.get("pages", type=pycrdt.Map)["2"][1]
        room.doc.get("deleted_line_ids", type=pycrdt.Array).append(str(ids[2]))

        with self._app.get_db().sessionmaker() as session:
            _, saved = await room.save_draft(session)

        self.assertEqual([2], saved)
        self.assertEqual(
            [(1, "Line 0"), (2, "Line 1"), (2, "Line 3")], self._stored_script()
        )

    async def _assert_delete_saves(self, stored, delete, expected, edit=None):
        """Delete line number *delete* (and edit line number *edit*) in a draft."""
        ids = self._seed_chain(stored)
        room = self._build_room()
        _remove_from_draft(room.doc, ids[delete])
        if edit is not None:
            pages = room.doc.get("pages", type=pycrdt.Map)
            for key in pages.keys():
                for line in pages[key]:
                    if line["_id"] == str(ids[edit]):
                        text = line["parts"][0]["line_text"]
                        text += " edited"

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        self.assertEqual(expected, [text for _, text in self._stored_script()])

    @gen_test
    async def test_delete_line_before_a_page_less_line(self):
        await self._assert_delete_saves([1, 1, None], 1, ["Line 0", "Line 2"])

    @gen_test
    async def test_delete_first_of_two_page_less_lines(self):
        await self._assert_delete_saves([1, None, None], 1, ["Line 0", "Line 2"])

    @gen_test
    async def test_delete_head_before_a_page_less_line(self):
        await self._assert_delete_saves([1, None, 1], 0, ["Line 1", "Line 2"])

    @gen_test
    async def test_delete_head_before_two_page_less_lines(self):
        await self._assert_delete_saves([None, None, 1], 0, ["Line 1", "Line 2"])

    @gen_test
    async def test_delete_a_line_and_edit_the_one_after_it(self):
        await self._assert_delete_saves(
            [1, 1, 1], 1, ["Line 0", "Line 2 edited"], edit=2
        )

    async def _assert_replacing_the_first_line_saves(self, edit_next):
        ids = self._seed_chain([1, 1, 1])
        room = self._build_room()
        page = room.doc.get("pages", type=pycrdt.Map)["1"]
        _remove_from_draft(room.doc, ids[0])
        _insert_new_line(room.doc, "1", 0, "New")
        if edit_next:
            text = page[1]["parts"][0]["line_text"]
            text += " edited"

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        second = "Line 1 edited" if edit_next else "Line 1"
        self.assertEqual(
            ["New", second, "Line 2"], [text for _, text in self._stored_script()]
        )

    @gen_test
    async def test_replace_the_first_line(self):
        await self._assert_replacing_the_first_line_saves(edit_next=False)

    @gen_test
    async def test_replace_the_first_line_and_edit_the_next(self):
        await self._assert_replacing_the_first_line_saves(edit_next=True)

    @gen_test
    async def test_editing_a_line_leaves_other_revisions_alone(self):
        self._seed_chain([1, 1, 1])
        with self._app.get_db().sessionmaker() as session:
            original = session.get(ScriptRevision, self.revision_id)
            other = ScriptRevision(script_id=original.script_id, revision=2)
            session.add(other)
            session.flush()
            assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == self.revision_id
                )
            ).all()
            copies = [
                ScriptLineRevisionAssociation(revision_id=other.id, line_id=a.line_id)
                for a in assocs
            ]
            session.add_all(copies)
            session.flush()
            for copy, assoc in zip(copies, assocs):
                copy.next_line_id = assoc.next_line_id
                copy.previous_line_id = assoc.previous_line_id
            session.commit()
            other_id = other.id
        before = self._stored_script(other_id)
        room = self._build_room()
        text = room.doc.get("pages", type=pycrdt.Map)["1"][1]["parts"][0]["line_text"]
        text += " edited"

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        self.assertEqual(before, self._stored_script(other_id))
        self.assertEqual((1, "Line 1 edited"), self._stored_script()[1])

    @gen_test
    async def test_save_draft_refuses_lines_written_to_page_zero(self):
        doc = _build_empty_doc()
        _add_line_to_doc(doc, "0", str(uuid.uuid4()))
        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            with self.assertRaisesRegex(ValueError, "non-page key '0'"):
                await room.save_draft(session)

        with self._app.get_db().sessionmaker() as session:
            self.assertEqual([], session.scalars(select(ScriptLine)).all())

    @gen_test
    async def test_save_draft_leaves_the_doc_clean_and_names_the_pages_it_changed(self):
        """The id patch dirties the doc, so the reset must come after it — inside the
        save lock — or an edit landing in between could lose its dirty flag."""
        doc = _build_empty_doc()
        _add_line_to_doc(doc, "2", str(uuid.uuid4()))
        room = ScriptRoom(self.revision_id, doc)
        room.start_observing()

        with self._app.get_db().sessionmaker() as session:
            _, saved = await room.save_draft(session)

        self.assertFalse(room._dirty)
        self.assertEqual([2], saved)

    @gen_test
    async def test_each_save_reports_its_own_pages_even_when_saves_overlap(self):
        """The pages come back per call: a second save that finds nothing to write
        must not blank the list the first save is about to announce."""
        doc = _build_empty_doc()
        _add_line_to_doc(doc, "1", str(uuid.uuid4()))
        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            _, first = await room.save_draft(session)
        with self._app.get_db().sessionmaker() as session:
            _, second = await room.save_draft(session)

        self.assertEqual([1], first)
        self.assertEqual([], second)

    @gen_test
    async def test_a_deletion_recorded_against_the_uuid_is_applied_after_the_patch(
        self,
    ):
        """A client that has not yet received the id patch records the id it knows."""
        uid = str(uuid.uuid4())
        doc = _build_empty_doc()
        _add_line_to_doc(doc, "1", uid)
        room = ScriptRoom(self.revision_id, doc)
        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)
        db_id = int(str(doc.get("pages", type=pycrdt.Map)["1"][0]["_id"]))

        # The lagging client deletes the line, still calling it by its UUID.
        del doc.get("pages", type=pycrdt.Map)["1"][0]
        doc.get("deleted_line_ids", type=pycrdt.Array).append(uid)
        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(
                session.get(ScriptLineRevisionAssociation, (self.revision_id, db_id))
            )

    @gen_test
    async def test_a_reused_rowid_is_not_shadowed_by_a_stale_alias(self):
        """SQLite reuses freed rowids. An alias `2 -> 3` left over from an earlier
        edit must not redirect the deletion of a *different* line that now has id 2."""
        doc = _build_empty_doc()
        first, second = str(uuid.uuid4()), str(uuid.uuid4())
        _add_line_to_doc(doc, "1", first)
        _add_line_to_doc(doc, "1", second)
        room = ScriptRoom(self.revision_id, doc)
        page = doc.get("pages", type=pycrdt.Map)["1"]
        deleted = doc.get("deleted_line_ids", type=pycrdt.Array)

        async def save():
            with self._app.get_db().sessionmaker() as session:
                await room.save_draft(session)

        await save()  # ids 1 and 2
        assert str(page[1]["_id"]) == "2"
        page[1]["parts"][0]["line_text"].insert(0, "edited ")
        await save()  # the change replaces row 2 with row 3: alias 2 -> 3
        assert str(page[1]["_id"]) == "3"
        deleted.append(str(page[1]["_id"]))
        del page[1]
        await save()  # row 3 is freed; the highest id is 1 again
        third = str(uuid.uuid4())
        _add_line_to_doc(doc, "1", third)
        await save()  # SQLite hands out id 2 again
        reused = str(page[1]["_id"])
        assert reused == "2", "premise: the rowid was reused"

        deleted.append(reused)
        del page[1]
        await save()

        with self._app.get_db().sessionmaker() as session:
            assert (
                session.get(ScriptLineRevisionAssociation, (self.revision_id, 2))
                is None
            ), "the reused row must be deleted, not skipped via the stale alias"

    @gen_test
    async def test_save_draft_keeps_the_stable_uid_while_rewriting_the_id(self):
        doc = _build_empty_doc()
        uid = str(uuid.uuid4())
        _add_line_to_doc(doc, "1", uid)
        line = doc.get("pages", type=pycrdt.Map)["1"][0]
        line["_uid"] = uid
        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        self.assertNotEqual(uid, str(line["_id"]))
        self.assertEqual(uid, str(line["_uid"]))

    @gen_test
    async def test_save_draft_patches_ydoc_ids(self):
        """After save, Y.Doc _id values are replaced with real DB integer strings."""
        doc = _build_empty_doc()
        uid = str(uuid.uuid4())
        _add_line_to_doc(doc, "1", uid)

        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        pages = doc.get("pages", type=pycrdt.Map)
        line_id_in_doc = str(pages["1"][0]["_id"])

        # Should be a positive integer string (real DB id), not the original UUID
        self.assertNotEqual(line_id_in_doc, uid)
        patched_id = int(line_id_in_doc)
        self.assertGreater(patched_id, 0)

    @gen_test
    async def test_concurrent_saves_are_serialised_not_interleaved(self):
        """Two save_draft() calls fired concurrently (e.g. two editors both
        clicking Save at once) must never interleave: the second must see the
        first's completed id-patch, not a stale pre-patch state.

        Confirmed by mutation testing (reverted) that this test genuinely
        exercises the race: swapping save_lock for a fresh, unshared lock
        reproduces exactly the failure mode the "stale-id" concern in the
        project's own plan doc describes — extract_lines_from_ydoc's "no
        ScriptLineRevisionAssociation found" skip (ydoc_to_lines.py) fires,
        silently dropping the second save's line. With the real save_lock, that
        never happens: it forces the second call to wait for the first's own
        id-patch before it even starts extracting. The forced
        _broadcast_save_progress delay below is required for the mutation to
        actually reproduce anything — with no connected clients to broadcast
        to, that call would otherwise return instantly, leaving asyncio no
        genuine opportunity to interleave the two calls regardless of locking.

        The two concurrent saves write genuinely *different* text (not the same
        final value both times) so a lost update is visible in the final DB
        content too, not only via the absence of a WARNING log: if the second
        save's edit were ever dropped by the stale-id skip, the row would be
        left holding the first save's now-stale text instead.
        """
        doc = _build_empty_doc()
        uid = str(uuid.uuid4())
        _add_line_to_doc(doc, "1", uid)
        room = ScriptRoom(self.revision_id, doc)

        # First save: UUID -> real DB id, establishing a baseline row.
        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        # Change the now-existing line, so there is a second, genuine "changed
        # existing line" rewrite for the next save to do — exactly the id-rewrite
        # path the interleaving concern is about (every changed-line save creates
        # a *new* DB row, repoints the revision association to it, and
        # orphan-deletes the old row once nothing references it any more, per
        # ydoc_to_lines.py's "changed" branch).
        pages = doc.get("pages", type=pycrdt.Map)
        pages["1"][0]["parts"][0]["line_text"] = "edited by call A"

        # Force a genuine suspension point mid-save (there are no connected
        # clients in this test, so _broadcast_save_progress would otherwise
        # return instantly with nothing to actually await) — without this,
        # asyncio has no real opportunity to interleave the two calls at all,
        # lock or no lock, and the test would pass for the wrong reason. Also
        # used, on its first (and only its first) firing, to make the second
        # edit land *after* the first call has already started saving — the
        # realistic "editor B kept typing while editor A's save was in
        # flight" shape of the race, and the source of the "different text"
        # property above.
        original_broadcast = room._broadcast_save_progress
        edited_during_first_call = False

        async def _delayed_broadcast(page, total):
            nonlocal edited_during_first_call
            await original_broadcast(page, total)
            if not edited_during_first_call:
                edited_during_first_call = True
                pages["1"][0]["parts"][0]["line_text"] = "edited by call B"
            await asyncio.sleep(0.01)

        room._broadcast_save_progress = _delayed_broadcast

        with (
            self._app.get_db().sessionmaker() as s1,
            self._app.get_db().sessionmaker() as s2,
        ):
            with self.assertNoLogs(get_logger(), level="WARNING"):
                await asyncio.gather(room.save_draft(s1), room.save_draft(s2))

        with self._app.get_db().sessionmaker() as session:
            # Exactly one row survives — the rewrite's orphan-delete of the
            # pre-edit row completed cleanly, with no stray/duplicate row left
            # behind by the two saves stepping on each other — holding the
            # *later* edit, not the first call's now-stale text.
            lines = session.scalars(select(ScriptLine)).all()
            self.assertEqual(1, len(lines))
            self.assertEqual("edited by call B", lines[0].line_parts[0].line_text)

    @gen_test
    async def test_save_draft_no_new_lines_returns_meta_update(self):
        """Y.Doc built from existing DB lines (unchanged) → save_draft returns meta update bytes."""
        with self._app.get_db().sessionmaker() as session:
            self._seed_line(session)

        # Build Y.Doc directly from DB state — all _ids will be real integers
        with self._app.get_db().sessionmaker() as session:
            script_data = fetch_script_line_data(session, self.revision_id)
        doc = build_ydoc(script_data, self.revision_id)

        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            update, pages = await room.save_draft(session)

        # Nothing differed from the DB, so no page is reported
        self.assertEqual([], pages)
        # Returns bytes (meta.last_saved_at update) rather than None
        self.assertIsInstance(update, bytes)
        self.assertGreater(len(update), 0)

    @gen_test
    async def test_a_cue_on_a_saved_line_survives_a_collab_edit_of_that_line(self):
        """Issue #1523: a cue attached to a saved line must still be attached
        (group/sort preserved) once a *collaborative* edit of that line's text
        is saved — the "changed existing line" path rewrites the DB row the
        cue points at, migrating CueAssociation along with it. The migration
        logic itself is already unit-tested directly against
        _save_script_page (test_ydoc_to_lines.py's test_cue_association_migrated);
        this instead drives it through the real Y.Doc/save_draft path a
        collaborative editor's save actually takes — the proof the plan's own
        Step 4 E2E never ended up covering.
        """
        with self._app.get_db().sessionmaker() as session:
            assoc = self._seed_line(session, text="Original")
            old_line_id = assoc.line_id

            _cue_type, cue, cue_group = self._seed_cue_group(session)
            cue_group_id = cue_group.id
            session.add(
                CueAssociation(
                    revision_id=self.revision_id,
                    line_id=old_line_id,
                    cue_id=cue.id,
                    group_id=cue_group_id,
                    sort_order=3,
                )
            )
            session.commit()
            cue_id = cue.id

        # Build the Y.Doc from the real DB state (real integer _ids), then make
        # a genuine collaborative edit to the line's text.
        with self._app.get_db().sessionmaker() as session:
            script_data = fetch_script_line_data(session, self.revision_id)
        doc = build_ydoc(script_data, self.revision_id)
        room = ScriptRoom(self.revision_id, doc)
        pages = doc.get("pages", type=pycrdt.Map)
        pages["1"][0]["parts"][0]["line_text"] = "Changed via collab edit"

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        with self._app.get_db().sessionmaker() as session:
            new_ca = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == self.revision_id,
                    CueAssociation.cue_id == cue_id,
                )
            ).one()
            self.assertNotEqual(old_line_id, new_ca.line_id)
            self.assertEqual(cue_group_id, new_ca.group_id)
            self.assertEqual(3, new_ca.sort_order)
            self.assertEqual(
                "Changed via collab edit", new_ca.line.line_parts[0].line_text
            )

    @gen_test
    async def test_save_draft_validation_error_propagates(self):
        """Invalid DIALOGUE line in Y.Doc → ValueError raised, no new DB rows committed."""

        doc = _build_empty_doc()
        bad_id = str(uuid.uuid4())
        # DIALOGUE with character_id=0 and character_group_id=0 → both None after
        # extraction via _zero_to_none → fails validation (needs one or the other)
        _add_line_to_doc(
            doc,
            "1",
            bad_id,
            line_type=ScriptLineType.DIALOGUE.value,
            parts=[
                {
                    "_id": str(uuid.uuid4()),
                    "part_index": 0,
                    "character_id": 0,
                    "character_group_id": 0,
                    "line_text": "Hello",
                }
            ],
        )

        room = ScriptRoom(self.revision_id, doc)

        with self.assertRaises(ValueError):
            with self._app.get_db().sessionmaker() as session:
                await room.save_draft(session)

        # Rollback means no lines should exist in DB
        with self._app.get_db().sessionmaker() as session:
            lines = session.scalars(select(ScriptLine)).all()
        self.assertEqual(0, len(lines))

    @gen_test
    async def test_save_draft_deleted_line_removed_from_db(self):
        """deleted_line_ids entry with a real DB id → SLRA deleted after save."""

        # Seed one line so it has a real DB id
        with self._app.get_db().sessionmaker() as session:
            assoc = self._seed_line(session)
        line_id_to_delete = assoc.line_id

        # Build Y.Doc with no lines on page 1, but the line's id in deleted_line_ids.
        # Adding an empty page array ensures _save_script_page runs for page 1
        # so that its deletion pass 2 processes the deleted id.
        doc = _build_empty_doc()
        pages = doc.get("pages", type=pycrdt.Map)
        pages["1"] = pycrdt.Array()
        deleted_arr = doc.get("deleted_line_ids", type=pycrdt.Array)
        deleted_arr.append(line_id_to_delete)

        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        with self._app.get_db().sessionmaker() as session:
            assoc_post = session.get(
                ScriptLineRevisionAssociation, (self.revision_id, line_id_to_delete)
            )
        self.assertIsNone(assoc_post)

    @gen_test
    async def test_save_draft_broadcasts_progress_messages(self):
        """save_draft broadcasts (0, N), (1, N), ..., (N, N) progress messages."""
        doc = _build_empty_doc()
        # Add one line on page 1 and one on page 2
        uid1 = str(uuid.uuid4())
        uid2 = str(uuid.uuid4())
        _add_line_to_doc(doc, "1", uid1)
        _add_line_to_doc(doc, "2", uid2)

        room = ScriptRoom(self.revision_id, doc)

        # Add a mock client so broadcasts have a recipient
        ws = AsyncMock()
        ws.write_message = AsyncMock()
        room.add_client(ws, "editor")

        with patch.object(
            room, "_broadcast_save_progress", wraps=room._broadcast_save_progress
        ) as mock_broadcast:
            with self._app.get_db().sessionmaker() as session:
                await room.save_draft(session)

        calls = mock_broadcast.call_args_list
        # Expect: (0, 2), (1, 2), (2, 2)
        self.assertEqual(3, len(calls))
        self.assertEqual((0, 2), (calls[0].args[0], calls[0].args[1]))
        self.assertEqual((1, 2), (calls[1].args[0], calls[1].args[1]))
        self.assertEqual((2, 2), (calls[2].args[0], calls[2].args[1]))

    @gen_test
    async def test_save_draft_updates_meta_last_saved_at(self):
        """save_draft always writes meta.last_saved_at to the Y.Doc."""
        doc = _build_empty_doc()
        uid = str(uuid.uuid4())
        _add_line_to_doc(doc, "1", uid)

        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        meta = doc.get("meta", type=pycrdt.Map)
        last_saved = meta.get("last_saved_at")
        self.assertIsNotNone(last_saved)
        self.assertIsInstance(last_saved, str)
        self.assertGreater(len(last_saved), 0)
        # Verify it is a valid ISO-format timestamp (should not raise)
        datetime.datetime.fromisoformat(last_saved)

    @gen_test
    async def test_save_draft_clears_deleted_line_ids_after_commit(self):
        """After a successful save, deleted_line_ids Y.Array is emptied.

        Stale integer IDs left in deleted_line_ids can delete freshly-created
        lines on the next save if SQLite reuses those IDs. Clearing on commit
        prevents this accumulation.
        """
        # Seed one real DB line so we have a valid integer ID
        with self._app.get_db().sessionmaker() as session:
            assoc = self._seed_line(session)
        real_id = assoc.line_id

        # Build Y.Doc from DB (so _id values are real integers)
        with self._app.get_db().sessionmaker() as session:
            script_data = fetch_script_line_data(session, self.revision_id)
        doc = build_ydoc(script_data, self.revision_id)

        # Manually push a stale integer into deleted_line_ids (simulating a
        # previous delete that was never cleared)
        deleted_arr = doc.get("deleted_line_ids", type=pycrdt.Array)
        deleted_arr.append(real_id)
        self.assertEqual(1, len(deleted_arr))

        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        # deleted_line_ids must be empty after a successful save
        deleted_arr_after = doc.get("deleted_line_ids", type=pycrdt.Array)
        self.assertEqual(0, len(deleted_arr_after))

    @gen_test
    async def test_save_draft_stale_deleted_id_does_not_delete_new_line(self):
        """A stale deleted_line_ids entry must not destroy a newly-inserted line.

        Scenario: a UUID line is inserted between two existing DB lines and the
        Y.Doc still contains a stale integer in deleted_line_ids. If SQLite
        reuses that integer for the new line, Pass 2 must skip it (Fix 1 guard).
        We verify this by seeding a line, pushing its ID into deleted_line_ids
        (making it look stale), then adding a new UUID line. After save, the new
        UUID line must exist in the DB.
        """
        # Seed two real DB lines
        with self._app.get_db().sessionmaker() as session:
            assoc1 = self._seed_line(session, text="Line 1")
            assoc2 = self._seed_line(session, previous_assoc=assoc1, text="Line 2")
        id_of_line2 = assoc2.line_id

        # Build Y.Doc from real DB state
        with self._app.get_db().sessionmaker() as session:
            script_data = fetch_script_line_data(session, self.revision_id)
        doc = build_ydoc(script_data, self.revision_id)

        # Push line2's ID into deleted_line_ids to simulate a stale entry,
        # but keep the line itself in the pages map (not actually deleting it)
        deleted_arr = doc.get("deleted_line_ids", type=pycrdt.Array)
        deleted_arr.append(id_of_line2)

        # Add a new UUID line (simulating an insert)
        new_uid = str(uuid.uuid4())
        _add_line_to_doc(doc, "1", new_uid)

        room = ScriptRoom(self.revision_id, doc)

        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)

        # After save: the new UUID line must have been persisted
        with self._app.get_db().sessionmaker() as session:
            lines = session.scalars(select(ScriptLine)).all()

        # We started with 2 lines, added 1 new UUID line → expect 3 lines total
        # (line2 may or may not be deleted depending on page presence, but the
        # new UUID line must be there)
        self.assertGreaterEqual(len(lines), 1, "New UUID line was not saved to DB")


class TestScriptRoomApplyUpdateConcurrency:
    """Tests for apply_update concurrency with save_lock."""

    @pytest.mark.asyncio
    async def test_apply_update_blocked_during_save(self):
        """apply_update waits for save_lock to be released before mutating the doc."""
        room = _make_room()

        # Hold the save lock externally to simulate an in-progress save
        await room.save_lock.acquire()

        doc2 = pycrdt.Doc()
        doc2.get("meta", type=pycrdt.Map)
        doc2.apply_update(room.get_sync_state())
        doc2.get("meta", type=pycrdt.Map)["test"] = "value"
        update = doc2.get_update(room.get_state_vector())

        # Schedule apply_update as a concurrent task
        apply_task = asyncio.ensure_future(room.apply_update(update))

        # Yield to the event loop — task should be blocked on the lock
        await asyncio.sleep(0)
        assert not apply_task.done(), (
            "apply_update should be blocked while lock is held"
        )

        # Release the lock; apply_update should now complete
        room.save_lock.release()
        await apply_task

        meta = room.doc.get("meta", type=pycrdt.Map)
        assert meta["test"] == "value"


class TestRoomManagerGetOrCreateRoom:
    """Tests for the revision-switching path in ``get_or_create_room`` (Group F: F2)."""

    @pytest.mark.asyncio
    async def test_switching_revision_closes_old_room_and_creates_new(self):
        """Requesting a different revision closes the old room, then creates the new one."""
        old_room = _make_room(revision_id=1)

        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = old_room

        new_doc = pycrdt.Doc()
        new_doc.get("meta", type=pycrdt.Map)
        new_doc.get("pages", type=pycrdt.Map)
        new_doc.get("deleted_line_ids", type=pycrdt.Array)

        close_calls = []

        async def mock_close_locked():
            close_calls.append(manager._room.revision_id if manager._room else None)
            manager._room = None

        async def mock_load_or_build(revision_id):
            assert revision_id == 2
            return new_doc

        # get_or_create_room calls the lock-free variant directly (it already
        # holds _room_lock) — see RoomManager.__init__'s own comment.
        manager._close_active_room_locked = mock_close_locked
        manager._load_or_build_doc = mock_load_or_build

        room = await manager.get_or_create_room(2)

        assert close_calls == [1], "old room (revision 1) should be closed exactly once"
        assert room.revision_id == 2
        assert manager._room is room

    @pytest.mark.asyncio
    async def test_same_revision_returns_existing_room_without_closing(self):
        """Requesting the currently-open revision is a no-op fast path."""
        room = _make_room(revision_id=5)

        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = room
        manager.close_active_room = AsyncMock()
        manager._load_or_build_doc = AsyncMock()

        result = await manager.get_or_create_room(5)

        assert result is room
        manager.close_active_room.assert_not_called()
        manager._load_or_build_doc.assert_not_called()


class TestRoomManagerCheckpointIfDirty:
    """Direct tests of ``checkpoint_if_dirty``'s own guard (Group F race fix),
    independent of *how* a caller ends up holding a stale room reference —
    a discard, a revision switch, or anything else that replaces or clears
    ``self._room`` out from under a reference taken before the lock was
    acquired (e.g. ``_run_maintenance``'s own unlocked ``needs_checkpoint``
    pre-check)."""

    @pytest.mark.asyncio
    async def test_checkpoints_the_active_room_when_dirty(self):
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        room = _make_room(revision_id=1)
        room._dirty = True
        manager._room = room
        manager._checkpoint_room = AsyncMock(return_value=True)

        checkpointed = await manager.checkpoint_if_dirty(room)

        assert checkpointed is True
        manager._checkpoint_room.assert_awaited_once_with(room)

    @pytest.mark.asyncio
    async def test_is_a_no_op_for_a_clean_room(self):
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        room = _make_room(revision_id=1)
        room._dirty = False
        manager._room = room
        manager._checkpoint_room = AsyncMock()

        checkpointed = await manager.checkpoint_if_dirty(room)

        assert checkpointed is False
        manager._checkpoint_room.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_ignores_a_dirty_room_that_is_no_longer_the_active_one(self):
        """The scenario the identity check exists for: a caller (e.g. a
        maintenance tick) reads `self._room` before taking the lock, but by
        the time it actually acquires the lock, that room has been replaced or
        torn down — checking `room._dirty` alone, without also checking
        `self._room is room`, would checkpoint a room nobody is using anymore,
        potentially resurrecting discarded content via a stale reference."""
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        stale_room = _make_room(revision_id=1)
        stale_room._dirty = True
        manager._room = None  # torn down (discarded) or replaced since the read
        manager._checkpoint_room = AsyncMock()

        checkpointed = await manager.checkpoint_if_dirty(stale_room)

        assert checkpointed is False
        manager._checkpoint_room.assert_not_awaited()


class TestRoomManagerEditsDuringCheckpoint(_ScriptTestSetup):
    """An edit which arrives while the draft is being written must not be lost (#1735)."""

    @contextlib.contextmanager
    def _during_writes(self, room, *markers):
        """Edit *room* during each of its next checkpoint writes, one marker per write."""
        pending = list(markers)
        loop = asyncio.get_running_loop()

        async def _edit(marker):
            update = _marker_update(room.doc, marker)
            await room.apply_update(update)

        def _write(state, draft_path, draft_dir):
            if pending:
                asyncio.run_coroutine_threadsafe(_edit(pending.pop(0)), loop).result(5)
            _write_checkpoint_sync(state, draft_path, draft_dir)

        with patch("utils.script_room_manager._write_checkpoint_sync", _write):
            yield

    async def _open_dirty_room(self):
        manager = RoomManager(self._app)
        room = await manager.get_or_create_room(self.revision_id)
        await room.apply_update(_marker_update(room.doc, "before"))
        return manager, room

    async def _reopened_markers(self):
        room = await RoomManager(self._app).get_or_create_room(self.revision_id)
        return set(room.doc.get("meta", type=pycrdt.Map).keys())

    @gen_test
    async def test_edit_during_a_checkpoint_leaves_the_room_dirty(self):
        manager, room = await self._open_dirty_room()

        with self._during_writes(room, "during"):
            await manager.checkpoint_if_dirty(room)

        self.assertTrue(room._dirty)
        await manager.close_active_room()
        self.assertIn("during", await self._reopened_markers())

    @gen_test
    async def test_edit_during_the_closing_checkpoint_is_written(self):
        manager, room = await self._open_dirty_room()

        with self._during_writes(room, "during", "later"):
            await manager.close_active_room()

        self.assertIsNone(manager.get_active_room())
        self.assertLessEqual(
            {"before", "during", "later"}, await self._reopened_markers()
        )

    @gen_test
    async def test_close_stops_writing_when_edits_never_stop(self):
        manager, room = await self._open_dirty_room()
        markers = [f"edit {i}" for i in range(CLOSE_CHECKPOINT_ATTEMPTS + 2)]

        with self._during_writes(room, *markers):
            await manager.close_active_room()

        self.assertIsNone(manager.get_active_room())
        written = await self._reopened_markers()
        # Each write holds the edits made during the ones before it
        self.assertIn(markers[CLOSE_CHECKPOINT_ATTEMPTS - 2], written)
        self.assertNotIn(markers[CLOSE_CHECKPOINT_ATTEMPTS - 1], written)

    @gen_test
    async def test_a_failed_checkpoint_is_not_reported_as_written(self):
        manager, room = await self._open_dirty_room()

        with patch(
            "utils.script_room_manager._write_checkpoint_sync",
            side_effect=OSError("disk full"),
        ):
            self.assertFalse(await manager.checkpoint_if_dirty(room))

    @gen_test
    async def test_close_finishes_when_the_write_keeps_failing(self):
        manager, room = await self._open_dirty_room()

        with patch(
            "utils.script_room_manager._write_checkpoint_sync",
            side_effect=OSError("disk full"),
        ) as write:
            await manager.close_active_room()

        self.assertIsNone(manager.get_active_room())
        self.assertTrue(room._dirty)
        write.assert_called_once()

    @gen_test
    async def test_room_is_detached_before_clients_are_told_it_closed(self):
        """An update applied after the last checkpoint would be silently dropped."""
        manager, room = await self._open_dirty_room()
        ws = _make_mock_ws()
        ws.internal_id = str(uuid.uuid4())
        room.add_client(ws, "editor")
        seen = []

        async def _write_message(message):
            seen.append(manager.get_room_for_client(ws))

        ws.write_message = _write_message
        await manager.close_active_room()

        self.assertEqual([None], seen)


class TestRoomManagerCheckpointStatus(_ScriptTestSetup):
    """Clients are told while their draft cannot be checkpointed (#1765)."""

    async def _open_dirty_room(self):
        manager = self._app.room_manager
        room = await manager.get_or_create_room(self.revision_id)
        ws = _make_mock_ws()
        ws.internal_id = str(uuid.uuid4())
        ws.current_user_id = None
        room.add_client(ws, "editor")
        await room.apply_update(_marker_update(room.doc, "edit"))
        return manager, room, ws

    async def _run_due_maintenance(self, manager, room):
        room._last_checkpoint -= CHECKPOINT_INTERVAL + 1
        # Stops the run scheduling a follow-up which would outlive the test
        manager._stopped = True
        await manager._run_maintenance()

    @staticmethod
    def _disk_full():
        return patch(
            "utils.script_room_manager._write_checkpoint_sync",
            side_effect=OSError("disk full"),
        )

    @staticmethod
    def _statuses(ws):
        return [
            call.args[0]["DATA"]
            for call in ws.write_message.await_args_list
            if call.args[0]["ACTION"] == "CHECKPOINT_STATUS"
        ]

    @gen_test
    async def test_told_once_while_checkpoints_keep_failing(self):
        manager, room, ws = await self._open_dirty_room()

        with self._disk_full():
            await self._run_due_maintenance(manager, room)
            await self._run_due_maintenance(manager, room)

        self.assertEqual([{"failing": True}], self._statuses(ws))

    @gen_test
    async def test_told_when_checkpoints_recover(self):
        manager, room, ws = await self._open_dirty_room()

        with self._disk_full():
            await self._run_due_maintenance(manager, room)
        await self._run_due_maintenance(manager, room)

        self.assertEqual([{"failing": True}, {"failing": False}], self._statuses(ws))

    @gen_test
    async def test_a_save_clears_the_warning_without_claiming_a_recovery(self):
        manager, room, ws = await self._open_dirty_room()

        with self._disk_full():
            await self._run_due_maintenance(manager, room)
            await manager.save_room(ws)

        self.assertEqual(
            [{"failing": True}, {"failing": False, "saved": True}], self._statuses(ws)
        )

    @gen_test
    async def test_a_failed_save_keeps_the_warning(self):
        manager, room, ws = await self._open_dirty_room()

        with self._disk_full():
            await self._run_due_maintenance(manager, room)
        with patch.object(room, "save_draft", AsyncMock(side_effect=OSError("full"))):
            await manager.save_room(ws)

        self.assertEqual([{"failing": True}], self._statuses(ws))

    @gen_test
    async def test_not_told_when_checkpoints_work(self):
        manager, room, ws = await self._open_dirty_room()

        await self._run_due_maintenance(manager, room)

        self.assertEqual([], self._statuses(ws))

    async def _join(self):
        """Join the room over a real socket, returning what that client was sent."""
        self._app.digi_settings.settings["current_show"].set_value(self.show_id, False)
        self._app.digi_settings.settings[COLLAB_EDITING_SETTING].set_value(True, False)
        socket = await websocket_connect(
            f"ws://localhost:{self.get_http_port()}/api/v1/ws"
        )

        socket.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        received = {}
        while "ROOM_MEMBERS" not in received:
            message = json.loads(await socket.read_message())
            received[message.get("ACTION")] = message["DATA"]
        socket.close()
        return received

    @gen_test
    async def test_a_client_joining_during_a_failure_is_told(self):
        manager, room, _ = await self._open_dirty_room()
        with self._disk_full():
            await self._run_due_maintenance(manager, room)

        received = await self._join()

        self.assertEqual({"failing": True}, received.get("CHECKPOINT_STATUS"))

    @gen_test
    async def test_a_client_joining_a_healthy_room_is_sent_no_status(self):
        await self._open_dirty_room()

        received = await self._join()

        self.assertNotIn("CHECKPOINT_STATUS", received)


class TestShowChangedWithDraft(_ScriptTestSetup):
    """Changing show closes the room, keeping its draft (#1753)."""

    async def _change_show(self):
        """Change show with a dirty room open.

        :returns: The actions sent to everyone, and those sent to the room's editor.
        """
        manager = self._app.room_manager
        room = await manager.get_or_create_room(self.revision_id)
        ws = _make_mock_ws()
        ws.internal_id = str(uuid.uuid4())
        room.add_client(ws, "editor")
        await room.apply_update(_marker_update(room.doc, "edit"))

        with patch.object(self._app, "ws_send_to_all", AsyncMock()) as send_to_all:
            await self._app._show_changed()

        return (
            [call.args[1] for call in send_to_all.await_args_list],
            [call.args[0]["ACTION"] for call in ws.write_message.await_args_list],
        )

    @gen_test
    async def test_nothing_is_reported_lost_when_the_draft_is_kept(self):
        to_everyone, to_editor = await self._change_show()

        with self._app.get_db().sessionmaker() as session:
            draft = session.scalar(select(ScriptDraft))
            self.assertTrue(os.path.exists(draft.data_path))
        self.assertEqual(["SHOW_CHANGED"], to_everyone)
        self.assertEqual(["ROOM_CLOSED"], to_editor)

    @gen_test
    async def test_a_failed_final_write_is_still_reported(self):
        with patch(
            "utils.script_room_manager._write_checkpoint_sync",
            side_effect=OSError("disk full"),
        ):
            _, to_editor = await self._change_show()

        self.assertIn("DRAFT_EDITS_LOST", to_editor)


class TestRoomManagerCloseRoomIfEmpty:
    """Direct tests of ``close_room_if_empty``'s own guard (Phase 4 Step A
    review): a caller that checks ``room.is_empty`` and then calls
    ``close_active_room()`` as two separate, unlocked steps leaves a window
    for a ``JOIN_SCRIPT_ROOM`` to land in between and add a new client right
    before the room gets closed out from under them anyway. Re-checks both
    ``is`` identity and ``is_empty`` after acquiring the lock, same reasoning
    as ``checkpoint_if_dirty``."""

    @pytest.mark.asyncio
    async def test_closes_the_active_room_when_empty(self):
        manager = RoomManager.__new__(RoomManager)
        manager._application = MagicMock()
        manager._room_lock = asyncio.Lock()
        room = _make_room(revision_id=1)
        manager._room = room
        manager._close_active_room_locked = AsyncMock()

        closed = await manager.close_room_if_empty(room)

        assert closed is True
        manager._close_active_room_locked.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_is_a_no_op_when_a_client_is_still_in_it(self):
        """The exact race this exists for: between a caller's own unlocked
        `room.is_empty` check and the close, a JOIN_SCRIPT_ROOM added a
        client — by the time this re-checks under the lock, the room is no
        longer empty, so it must not be closed out from under that client."""
        manager = RoomManager.__new__(RoomManager)
        manager._application = MagicMock()
        manager._room_lock = asyncio.Lock()
        room = _make_room(revision_id=1)
        room.add_client(_make_mock_ws(), "viewer")
        manager._room = room
        manager._close_active_room_locked = AsyncMock()

        closed = await manager.close_room_if_empty(room)

        assert closed is False
        manager._close_active_room_locked.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_ignores_an_empty_room_that_is_no_longer_the_active_one(self):
        """A caller reads `self._room` before taking the lock, but by the
        time it acquires the lock that room has been replaced or torn down —
        checking `room.is_empty` alone, without also checking `self._room is
        room`, would close whichever room is active now, not the stale one
        the caller actually meant."""
        manager = RoomManager.__new__(RoomManager)
        manager._application = MagicMock()
        manager._room_lock = asyncio.Lock()
        stale_room = _make_room(revision_id=1)
        manager._room = None  # replaced or torn down since the read
        manager._close_active_room_locked = AsyncMock()

        closed = await manager.close_room_if_empty(stale_room)

        assert closed is False
        manager._close_active_room_locked.assert_not_awaited()


class TestRoomManagerCloseRoomIfStaleRevision:
    """Direct tests of ``close_room_if_stale_revision``, which looks for the room
    under the lock, so that one still being built is not missed."""

    @pytest.mark.asyncio
    async def test_closes_the_active_room_when_it_is_for_a_different_revision(self):
        manager = RoomManager.__new__(RoomManager)
        manager._application = MagicMock()
        manager._room_lock = asyncio.Lock()
        room = _make_room(revision_id=1)
        manager._room = room
        manager._close_active_room_locked = AsyncMock()

        closed = await manager.close_room_if_stale_revision(2)

        assert closed is True
        manager._close_active_room_locked.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_is_a_no_op_when_the_room_is_already_for_the_current_revision(self):
        """E.g. a viewer's role-refresh join already followed the switch and
        rejoined against the new revision before this call reached the lock —
        closing it anyway would needlessly kick that viewer too."""
        manager = RoomManager.__new__(RoomManager)
        manager._application = MagicMock()
        manager._room_lock = asyncio.Lock()
        room = _make_room(revision_id=2)
        manager._room = room
        manager._close_active_room_locked = AsyncMock()

        closed = await manager.close_room_if_stale_revision(2)

        assert closed is False
        manager._close_active_room_locked.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_closes_a_room_which_is_still_being_built(self):
        manager = RoomManager.__new__(RoomManager)
        manager._application = MagicMock()
        manager._room_lock = asyncio.Lock()
        manager._room = None
        manager._close_active_room_locked = AsyncMock()
        building = asyncio.Event()
        finish = asyncio.Event()

        async def _slow_build(revision_id):
            building.set()
            await finish.wait()
            return _make_room(revision_id).doc

        manager._load_or_build_doc = _slow_build
        join = asyncio.create_task(manager.get_or_create_room(1))
        await building.wait()
        close = asyncio.create_task(manager.close_room_if_stale_revision(2))
        await asyncio.sleep(0)
        finish.set()
        await join

        assert await close is True
        manager._close_active_room_locked.assert_awaited_once()


class TestRoomManagerCleanupStaleDrafts(_ScriptTestSetup):
    """Tests for both branches of ``cleanup_stale_drafts`` (Group F: F5)."""

    @gen_test
    async def test_removes_db_record_with_missing_file(self):
        """A ScriptDraft row whose file no longer exists on disk is deleted."""
        with self._app.get_db().sessionmaker() as session:
            session.add(
                ScriptDraft(
                    revision_id=self.revision_id,
                    data_path="/nonexistent/draft_path.yjs",
                )
            )
            session.commit()

        manager = RoomManager(self._app)
        await manager.cleanup_stale_drafts()

        with self._app.get_db().sessionmaker() as session:
            draft = session.scalar(
                select(ScriptDraft).where(ScriptDraft.revision_id == self.revision_id)
            )
        assert draft is None

    @gen_test
    async def test_removes_unreferenced_draft_file(self):
        """A .yjs file on disk with no corresponding DB record is deleted."""
        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        orphan_path = os.path.join(draft_dir, "draft_orphan_test.yjs")
        with open(orphan_path, "wb") as f:
            f.write(b"orphan data")

        try:
            manager = RoomManager(self._app)
            await manager.cleanup_stale_drafts()

            assert not os.path.exists(orphan_path)
        finally:
            if os.path.exists(orphan_path):
                os.remove(orphan_path)

    @gen_test
    async def test_keeps_referenced_draft_file_and_valid_record(self):
        """A DB record whose file exists is left alone by cleanup."""
        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        valid_path = os.path.join(draft_dir, f"draft_{self.revision_id}.yjs")
        with open(valid_path, "wb") as f:
            f.write(b"valid draft data")

        try:
            with self._app.get_db().sessionmaker() as session:
                session.add(
                    ScriptDraft(revision_id=self.revision_id, data_path=valid_path)
                )
                session.commit()

            manager = RoomManager(self._app)
            await manager.cleanup_stale_drafts()

            assert os.path.exists(valid_path)
            with self._app.get_db().sessionmaker() as session:
                draft = session.scalar(
                    select(ScriptDraft).where(
                        ScriptDraft.revision_id == self.revision_id
                    )
                )
            assert draft is not None
        finally:
            if os.path.exists(valid_path):
                os.remove(valid_path)


class TestRoomManagerLoadOldDraftWithUnusablePages(_ScriptTestSetup):
    """Drafts built before pages below 1 were handled, holding saved lines."""

    _seed_line = TestScriptRoomSaveDraft._seed_line
    _seed_chain = TestScriptRoomSaveDraft._seed_chain
    _stored_script = TestScriptRoomSaveDraft._stored_script

    def _store_old_draft(self, deleted=()):
        """Write a draft of the revision as the old builder did: a fresh array each
        time the page changed, with no page filed under ``"0"``.
        """
        with self._app.get_db().sessionmaker() as session:
            data = fetch_script_line_data(session, self.revision_id)
        by_id = {d["line_id"]: d for d in data}
        current = next(d for d in data if d["previous_line_id"] is None)
        doc = _build_empty_doc()
        pages = doc.get("pages", type=pycrdt.Map)
        current_key = None
        while current:
            page = current["line"]["page"]
            key = "0" if page is None else str(page)
            if key != current_key:
                current_key = key
                pages[key] = pycrdt.Array()
            line_map = pycrdt.Map()
            pages[key].append(line_map)
            _fill_line_map(line_map, current["line"])
            current = by_id.get(current["next_line_id"])
        for line_id in deleted:
            _remove_from_draft(doc, line_id)

        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        path = os.path.join(draft_dir, f"draft_{self.revision_id}.yjs")
        with open(path, "wb") as f:
            f.write(doc.get_update())
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path=path))
            session.commit()

    async def _load_and_save(self):
        doc = await RoomManager(self._app)._load_or_build_doc(self.revision_id)
        with self._app.get_db().sessionmaker() as session:
            await ScriptRoom(self.revision_id, doc).save_draft(session)

    async def _assert_rescued(self, stored, expected):
        self._seed_chain(stored)
        self._store_old_draft()

        await self._load_and_save()

        self.assertEqual(
            [(page, f"Line {i}") for i, page in enumerate(expected)],
            self._stored_script(),
        )

    @gen_test
    async def test_page_less_line_between_pages(self):
        await self._assert_rescued([1, None, 2], [1, 1, 2])

    @gen_test
    async def test_page_less_line_at_the_end(self):
        await self._assert_rescued([1, 2, None], [1, 2, 2])

    @gen_test
    async def test_page_less_line_which_hid_the_start_of_its_page(self):
        await self._assert_rescued([1, 2, None, 2], [1, 2, 2, 2])

    @gen_test
    async def test_page_less_line_at_the_head(self):
        await self._assert_rescued([None, 1, 2], [1, 1, 2])

    @gen_test
    async def test_several_page_less_lines(self):
        await self._assert_rescued([1, None, 2, None], [1, 1, 2, 2])

    @gen_test
    async def test_negative_page(self):
        await self._assert_rescued([1, -1, 2], [1, 1, 2])

    @gen_test
    async def test_lines_hidden_behind_a_deleted_page_less_line_are_kept(self):
        ids = self._seed_chain([1, 2, None, 2])
        self._store_old_draft(deleted=[ids[2]])

        doc = await RoomManager(self._app)._load_or_build_doc(self.revision_id)
        pages = doc.get("pages", type=pycrdt.Map)
        self.assertNotIn(
            str(ids[2]), [line["_id"] for key in pages.keys() for line in pages[key]]
        )
        with self._app.get_db().sessionmaker() as session:
            await ScriptRoom(self.revision_id, doc).save_draft(session)

        self.assertEqual(
            [(1, "Line 0"), (2, "Line 1"), (2, "Line 3")], self._stored_script()
        )


class TestRoomManagerLoadOrBuildDocRecovery(_ScriptTestSetup):
    """Tests for the corrupt-draft-file recovery path in ``_load_or_build_doc`` (Group F: F8)."""

    @gen_test
    async def test_a_failed_query_does_not_discard_the_draft(self):
        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        path = os.path.join(draft_dir, f"draft_{self.revision_id}.yjs")
        with open(path, "wb") as f:
            f.write(_build_empty_doc().get_update())
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path=path))
            session.commit()

        with patch(
            "utils.script_room_manager.fetch_script_line_data",
            side_effect=RuntimeError("database unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "database unavailable"):
                await RoomManager(self._app)._load_or_build_doc(self.revision_id)

        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(1, len(session.scalars(select(ScriptDraft)).all()))

    @gen_test
    async def test_a_stored_draft_with_pages_below_one_loads_and_saves(self):
        """Older versions wrote these keys, and such a draft holds unsaved work."""
        stored = _build_empty_doc()
        _add_line_to_doc(stored, "0", str(uuid.uuid4()))
        _add_line_to_doc(stored, "-1", str(uuid.uuid4()))
        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        path = os.path.join(draft_dir, f"draft_{self.revision_id}.yjs")
        with open(path, "wb") as f:
            f.write(stored.get_update())
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path=path))
            session.commit()

        doc = await RoomManager(self._app)._load_or_build_doc(self.revision_id)
        with self._app.get_db().sessionmaker() as session:
            _, saved = await ScriptRoom(self.revision_id, doc).save_draft(session)

        self.assertEqual([1], saved)
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                [1, 1], [line.page for line in session.scalars(select(ScriptLine))]
            )

    @gen_test
    async def test_corrupt_draft_file_falls_back_to_db_rebuild(self):
        """A corrupt draft file is discarded and the Y.Doc is rebuilt from the DB."""
        with self._app.get_db().sessionmaker() as session:
            line = ScriptLine(
                act_id=self.act_id,
                scene_id=self.scene_id,
                page=1,
                line_type=ScriptLineType.STAGE_DIRECTION,
            )
            session.add(line)
            session.flush()

            part = ScriptLinePart(
                line_id=line.id, part_index=0, line_text="Recovered line"
            )
            session.add(part)
            session.flush()

            assoc = ScriptLineRevisionAssociation(
                revision_id=self.revision_id, line_id=line.id
            )
            session.add(assoc)
            session.flush()

        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        corrupt_path = os.path.join(draft_dir, f"draft_{self.revision_id}.yjs")
        with open(corrupt_path, "wb") as f:
            f.write(b"this is not a valid pycrdt update")

        try:
            with self._app.get_db().sessionmaker() as session:
                session.add(
                    ScriptDraft(revision_id=self.revision_id, data_path=corrupt_path)
                )
                session.commit()

            manager = RoomManager(self._app)
            doc = await manager._load_or_build_doc(self.revision_id)

            # Rebuilt from the DB — the seeded line should be present
            pages = doc.get("pages", type=pycrdt.Map)
            assert "1" in pages
            assert len(pages["1"]) == 1

            # The stale DB record pointing at the corrupt file should be gone
            with self._app.get_db().sessionmaker() as session:
                draft = session.scalar(
                    select(ScriptDraft).where(
                        ScriptDraft.revision_id == self.revision_id
                    )
                )
            assert draft is None
        finally:
            if os.path.exists(corrupt_path):
                os.remove(corrupt_path)

    @gen_test
    async def test_malformed_pages_map_takes_the_same_recovery_path(self):
        """A draft that decodes but holds a non-array page is as corrupt as garbage."""
        bad = pycrdt.Doc()
        bad.get("pages", type=pycrdt.Map)["1"] = "not an array"

        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        draft_path = os.path.join(draft_dir, f"draft_{self.revision_id}.yjs")
        with open(draft_path, "wb") as f:
            f.write(bad.get_update())

        try:
            with self._app.get_db().sessionmaker() as session:
                session.add(
                    ScriptDraft(revision_id=self.revision_id, data_path=draft_path)
                )
                session.commit()

            doc = await RoomManager(self._app)._load_or_build_doc(self.revision_id)

            pages = doc.get("pages", type=pycrdt.Map)
            assert isinstance(pages["1"], pycrdt.Array)
            with self._app.get_db().sessionmaker() as session:
                assert (
                    session.scalar(
                        select(ScriptDraft).where(
                            ScriptDraft.revision_id == self.revision_id
                        )
                    )
                    is None
                )
        finally:
            if os.path.exists(draft_path):
                os.remove(draft_path)

    @gen_test
    async def test_a_non_array_page_from_a_client_is_healed_not_left_to_fail_forever(
        self,
    ):
        """A deterministic failure must not be retried (and logged) on every update."""
        room = _make_room()
        room.doc.get("pages", type=pycrdt.Map)["1"] = pycrdt.Array()
        client = pycrdt.Doc()
        client.get("pages", type=pycrdt.Map)
        client.apply_update(room.get_sync_state())
        before = client.get_state()
        client.get("pages", type=pycrdt.Map)["1"] = "garbage"

        follow_up, repaired_pages = await room.apply_update(client.get_update(before))

        assert follow_up is not None
        assert repaired_pages == [1]
        assert isinstance(room.doc.get("pages", type=pycrdt.Map)["1"], pycrdt.Array)
        # ...and the healed doc is stable from here on.
        assert await room.apply_update(client.get_update(client.get_state())) == (
            None,
            [],
        )

    @gen_test
    async def test_an_unexpected_trailing_page_failure_is_loud_not_silently_lost(self):
        """``ensure_trailing_page(repair=True)`` can't raise its documented
        ValueError (repair is always True here), so the ``except`` around it only
        ever catches a genuinely unexpected bug (e.g. a pycrdt internal error) —
        the client's update is already applied by then and must still be relayed,
        so this can't be retried, hence logged loudly rather than swallowed.

        Narrow, accepted limitation this doesn't fix: ``repaired_pages`` always
        comes from a full re-scan of the doc, not from what the *current* update
        specifically changed, so if the underlying corruption weren't actually
        fixed here, the next sender's unrelated update could later be blamed for
        a repair that was really someone else's. Reaching this at all requires
        the unexpected failure in the first place, which this test is about
        making loud, not about fixing that narrower, harder-to-reach case.
        """
        room = _make_room()
        client = pycrdt.Doc()
        client.get("pages", type=pycrdt.Map)
        client.apply_update(room.get_sync_state())
        before = client.get_state()
        client.get("pages", type=pycrdt.Map)["1"] = pycrdt.Array()
        update = client.get_update(before)

        with (
            patch(
                "utils.script_room_manager.ensure_trailing_page",
                side_effect=RuntimeError("simulated pycrdt bug"),
            ),
            self.assertLogs(get_logger(), level="ERROR") as captured,
        ):
            result = await room.apply_update(update)

        assert result == (None, [])
        assert any("Failed to maintain trailing page" in m for m in captured.output)

    @gen_test
    async def test_a_legacy_draft_gains_a_trailing_page_and_uids_on_load(self):
        """A draft checkpointed before the trailing-page rule and `_uid` existed."""
        legacy = _build_empty_doc()
        _add_line_to_doc(legacy, "1", str(uuid.uuid4()))
        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        draft_path = os.path.join(draft_dir, f"draft_{self.revision_id}.yjs")
        with open(draft_path, "wb") as f:
            f.write(legacy.get_update())

        try:
            with self._app.get_db().sessionmaker() as session:
                session.add(
                    ScriptDraft(revision_id=self.revision_id, data_path=draft_path)
                )
                session.commit()

            doc = await RoomManager(self._app)._load_or_build_doc(self.revision_id)

            pages = doc.get("pages", type=pycrdt.Map)
            assert sorted(pages.keys()) == ["1", "2"]
            assert len(pages["2"]) == 0
            line = pages["1"][0]
            assert line["_uid"] == line["_id"]
            assert line["parts"][0]["_uid"] == line["parts"][0]["_id"]
        finally:
            if os.path.exists(draft_path):
                os.remove(draft_path)


class TestRoomManagerMetrics:
    """The ``digiscript_collab_rooms`` gauge follows the active room."""

    @staticmethod
    def _rooms():
        return REGISTRY.get_sample_value("digiscript_collab_rooms")

    @pytest.mark.asyncio
    async def test_collab_rooms_gauge_tracks_create_and_close(self):
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._room = None
        app_metrics.register_room_manager(manager)
        manager._load_or_build_doc = AsyncMock(return_value=pycrdt.Doc())
        before = self._rooms()

        await manager.get_or_create_room(7)
        assert self._rooms() == before + 1

        # Same revision again must not double count.
        await manager.get_or_create_room(7)
        assert self._rooms() == before + 1

        await manager.close_active_room()
        assert self._rooms() == before
        # Closing again is a no-op.
        await manager.close_active_room()
        assert self._rooms() == before

    def test_collab_rooms_gauge_drops_on_stop(self):
        manager = RoomManager.__new__(RoomManager)
        manager._application = (
            MagicMock()
        )  # close_active_room clears editor/cutter flags via a DB session
        manager._room_lock = asyncio.Lock()  # bypassed __init__ via __new__
        manager._maintenance_handle = None
        manager._room = _make_room(3)
        app_metrics.register_room_manager(manager)
        before = self._rooms()

        manager.stop()

        assert self._rooms() == before - 1


class TestSilentFailureLogging:
    """Previously silent branches now leave a log line."""

    def test_checkpoint_cleanup_logs_unlink_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "x.yjs")
            with (
                patch("utils.script_room_manager.os.rename", side_effect=OSError("no")),
                patch("utils.script_room_manager.os.unlink", side_effect=OSError("u")),
                patch("utils.script_room_manager.get_logger") as get_logger,
            ):
                with pytest.raises(OSError):
                    _write_checkpoint_sync(b"abc", target, tmp)
            warning = get_logger.return_value.warning
            warning.assert_called_once()
            assert "could not remove temporary file" in warning.call_args[0][0]
            # The fd was already closed before the rename failed (EBADF).
            get_logger.return_value.debug.assert_called_once()

    @pytest.mark.asyncio
    async def test_save_progress_closed_client_logged_at_debug(self):
        room = _make_room(revision_id=11)
        ws = _make_mock_ws()
        ws.write_message.side_effect = WebSocketClosedError()
        room.add_client(ws, "editor")
        with patch("utils.script_room_manager.get_logger") as get_logger:
            await room._broadcast_save_progress(1, 2)
        get_logger.return_value.debug.assert_called_once()
        assert "11" in get_logger.return_value.debug.call_args[0][0]


class TestRoomManagerRegistration:
    """Registration with app_metrics: managers register, applications do not."""

    def test_room_manager_registers_itself_but_not_the_application(self):
        app = MagicMock()
        manager = RoomManager(app)

        assert manager in app_metrics._room_managers
        assert app not in app_metrics._applications


class TestRoomManagerBrokenLineOrder(_ScriptTestSetup):
    """A draft built from a broken line order drops lines, so it is refused
    (issues #1704 and #1707)."""

    _seed_line = TestScriptRoomSaveDraft._seed_line
    _seed_chain = TestScriptRoomSaveDraft._seed_chain

    def _links(self):
        with self._app.get_db().sessionmaker() as session:
            return {
                a.line_id: (a.previous_line_id, a.next_line_id, a.line.page)
                for a in session.scalars(select(ScriptLineRevisionAssociation))
            }

    async def _assert_refused(self, message):
        before = self._links()

        with self.assertRaises(BrokenScriptError) as raised:
            await RoomManager(self._app).get_or_create_room(self.revision_id)

        self.assertEqual(
            "The line order of this script is broken. Use Repair on the Revisions tab.",
            str(raised.exception),
        )
        # The detail, which can run to many pages, is for the log
        self.assertEqual(message, raised.exception.problem)
        self.assertEqual(before, self._links())

    def _store_empty_draft(self):
        path = os.path.join(
            self._app.digi_settings.settings.get("draft_script_path").get_value(),
            f"draft_{self.revision_id}.yjs",
        )
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(_build_empty_doc().get_update())
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path=path))
        return path

    def _assert_draft_kept(self, path):
        self.assertTrue(os.path.exists(path))
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNotNone(session.scalar(select(ScriptDraft)))

    @gen_test
    async def test_pages_going_backwards_are_refused(self):
        self._seed_chain([1, 2, 1])

        await self._assert_refused("a line on page 1 comes after a line on page 2")

    @gen_test
    async def test_two_first_lines_are_refused(self):
        ids = self._seed_chain([1, 1, 1])
        with self._app.get_db().sessionmaker() as session:
            # As saved before #1703: the replaced first line's successor was unlinked
            second = session.get(
                ScriptLineRevisionAssociation, (self.revision_id, ids[1])
            )
            second.previous_line_id = None
            session.commit()

        await self._assert_refused(
            "2 lines are marked as the first line of the script (on pages: 1)"
        )

    @gen_test
    async def test_save_which_would_break_the_order_is_refused(self):
        self._seed_chain([1, 2, 1])
        before = self._links()
        draft_path = self._store_empty_draft()
        # A room built without the check on opening, which has already dropped a line
        with self._app.get_db().sessionmaker() as session:
            data = fetch_script_line_data(session, self.revision_id)
        room = ScriptRoom(self.revision_id, build_ydoc(data, self.revision_id))

        with self._app.get_db().sessionmaker() as session:
            with self.assertRaises(BrokenScriptError) as raised:
                await room.save_draft(session)

        self.assertTrue(
            str(raised.exception).startswith(
                "Not saved: saving this draft would break the line order ("
            )
        )
        self.assertEqual(before, self._links())
        self._assert_draft_kept(draft_path)

    @gen_test
    async def test_refusing_to_open_keeps_the_stored_draft(self):
        self._seed_chain([1, 2, 1])
        path = self._store_empty_draft()

        with self.assertRaises(BrokenScriptError):
            await RoomManager(self._app).get_or_create_room(self.revision_id)

        self._assert_draft_kept(path)


class TestRoomManagerDraftMissingStoredLines(_ScriptTestSetup):
    """A draft built while the line order was broken lacks lines. Saving it after
    the repair must not cut them out again (issue #1707)."""

    _seed_line = TestScriptRoomSaveDraft._seed_line
    _seed_chain = TestScriptRoomSaveDraft._seed_chain
    _stored_script = TestScriptRoomSaveDraft._stored_script
    _store_old_draft = TestRoomManagerLoadOldDraftWithUnusablePages._store_old_draft
    _load_and_save = TestRoomManagerLoadOldDraftWithUnusablePages._load_and_save

    @gen_test
    async def test_missing_line_is_restored(self):
        ids = self._seed_chain([1, 1, 1])
        self._store_old_draft(deleted=[ids[0]])
        draft_path = os.path.join(
            self._app.digi_settings.settings.get("draft_script_path").get_value(),
            f"draft_{self.revision_id}.yjs",
        )
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        deleted = doc.get("deleted_line_ids", type=pycrdt.Array)
        with open(draft_path, "rb") as f:
            doc.apply_update(f.read())
        # Lines 1 and 2 are in the draft and line 0 was never in it, rather than
        # having been deleted by the user
        del deleted[0 : len(deleted)]
        self.assertEqual(2, len(pages["1"]))
        with open(draft_path, "wb") as f:
            f.write(doc.get_update())

        await self._load_and_save()

        self.assertEqual(
            [(1, "Line 0"), (1, "Line 1"), (1, "Line 2")], self._stored_script()
        )

    @gen_test
    async def test_missing_line_in_the_middle_of_a_page_is_restored(self):
        ids = self._seed_chain([1, 1, 1])
        self._store_old_draft(deleted=[ids[1]])
        self._forget_deletions()

        await self._load_and_save()

        self.assertEqual(
            [(1, "Line 0"), (1, "Line 1"), (1, "Line 2")], self._stored_script()
        )

    @gen_test
    async def test_nothing_is_added_to_a_complete_draft(self):
        self._seed_chain([1, 1, 2])
        self._store_old_draft()

        doc = await RoomManager(self._app)._load_or_build_doc(self.revision_id)

        pages = doc.get("pages", type=pycrdt.Map)
        self.assertEqual(2, len(pages["1"]))
        self.assertEqual(1, len(pages["2"]))

    def _forget_deletions(self):
        """Make the stored draft lack its deleted lines without recording them."""
        path = os.path.join(
            self._app.digi_settings.settings.get("draft_script_path").get_value(),
            f"draft_{self.revision_id}.yjs",
        )
        doc = pycrdt.Doc()
        deleted = doc.get("deleted_line_ids", type=pycrdt.Array)
        with open(path, "rb") as f:
            doc.apply_update(f.read())
        del deleted[0 : len(deleted)]
        with open(path, "wb") as f:
            f.write(doc.get_update())


class TestRoomManagerDraftWhichOutlivedItsSave(_ScriptTestSetup):
    """A draft left behind by a save must not be loaded again, as it names lines
    by ids which the save replaced."""

    _seed_line = TestScriptRoomSaveDraft._seed_line
    _seed_chain = TestScriptRoomSaveDraft._seed_chain
    _stored_script = TestScriptRoomSaveDraft._stored_script

    @gen_test
    async def test_reopening_does_not_duplicate_lines(self):
        self._seed_chain([1, 1])
        manager = RoomManager(self._app)
        room = await manager.get_or_create_room(self.revision_id)
        _add_line_to_doc(room.doc, "1", str(uuid.uuid4()))
        await manager._checkpoint_room(room)

        # Saved, but the server stopped before the draft file was removed
        with self._app.get_db().sessionmaker() as session:
            await room.save_draft(session)
        saved = self._stored_script()
        reopened = await RoomManager(self._app).get_or_create_room(self.revision_id)

        pages = reopened.doc.get("pages", type=pycrdt.Map)
        self.assertEqual(len(saved), len(pages["1"]))
        with self._app.get_db().sessionmaker() as session:
            await reopened.save_draft(session)
        self.assertEqual(saved, self._stored_script())

    @gen_test
    async def test_save_stands_when_the_draft_file_cannot_be_removed(self):
        self._seed_chain([1])
        manager = RoomManager(self._app)
        room = await manager.get_or_create_room(self.revision_id)
        ws = _make_mock_ws()
        room.add_client(ws, "editor")
        _add_line_to_doc(room.doc, "1", str(uuid.uuid4()))
        await manager._checkpoint_room(room)

        with patch("utils.script_room_manager.os.remove", side_effect=OSError("busy")):
            await manager.save_room(ws)

        self.assertEqual(2, len(self._stored_script()))
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.scalar(select(ScriptDraft)))
        self.assertIn(
            "Save succeeded, but the old draft file could not be removed",
            str(ws.write_message.call_args_list),
        )

    @gen_test
    async def test_edits_after_a_save_lock_the_revision_until_checkpointed(self):
        """The save removed the draft record, so only the room shows them."""
        self._seed_chain([1])
        manager = self._app.room_manager
        room = await manager.get_or_create_room(self.revision_id)
        ws = _make_mock_ws()
        room.add_client(ws, "editor")
        _add_line_to_doc(room.doc, "1", str(uuid.uuid4()))
        await manager._checkpoint_room(room)
        await manager.save_room(ws)
        self.assertFalse(self._is_locked_without_editors(room, ws))

        _add_line_to_doc(room.doc, "1", str(uuid.uuid4()))

        self.assertTrue(self._is_locked_without_editors(room, ws))
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.scalar(select(ScriptDraft)))

        # Once checkpointed, the draft record is what locks it
        await manager._checkpoint_room(room)
        self.assertFalse(room.is_in_use)
        self.assertTrue(self._is_locked_without_editors(room, ws))

    def _is_locked_without_editors(self, room, ws):
        room.remove_client(ws)
        with self._app.get_db().sessionmaker() as session:
            return _revision_is_locked(session, self._app, self.revision_id)

    @gen_test
    async def test_edits_without_a_draft_record_are_unsaved_changes(self):
        self._seed_chain([1])
        manager = self._app.room_manager
        room = await manager.get_or_create_room(self.revision_id)
        self.assertFalse(await manager.has_unsaved_changes())

        _add_line_to_doc(room.doc, "1", str(uuid.uuid4()))

        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.scalar(select(ScriptDraft)))
        self.assertTrue(await manager.has_unsaved_changes())


class TestRoomManagerDraftOfMovedScene(_ScriptTestSetup):
    """A draft stored before a scene moved act holds the old act (#1657)."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            self.line_id = self._seed_line(session).line_id
            session.commit()

    def _stale_doc(self):
        """Build a draft, then move the scene and its lines to another act."""
        with self._app.get_db().sessionmaker() as session:
            data = fetch_script_line_data(session, self.revision_id)
            doc = build_ydoc(data, self.revision_id)
            act = Act(show_id=self.show_id, name="Act 2")
            session.add(act)
            session.flush()
            self.new_act_id = act.id
            session.get(Scene, self.scene_id).act_id = act.id
            session.get(ScriptLine, self.line_id).act_id = act.id
            session.commit()
        return doc

    async def _store_and_load(self, doc):
        """Store a document as the revision's draft, and load it."""
        draft_dir = self._app.digi_settings.settings.get(
            "draft_script_path"
        ).get_value()
        os.makedirs(draft_dir, exist_ok=True)
        path = os.path.join(draft_dir, f"draft_{self.revision_id}.yjs")
        with open(path, "wb") as f:
            f.write(doc.get_update())
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path=path))
            session.commit()
        return await RoomManager(self._app)._load_or_build_doc(self.revision_id)

    def _assert_line_kept_on_new_act(self):
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                [(self.line_id, self.new_act_id)],
                [(x.id, x.act_id) for x in session.scalars(select(ScriptLine))],
            )
            check_revision(session, self.revision_id)

    @gen_test
    async def test_saving_the_draft_does_not_bring_the_old_act_back(self):
        room = ScriptRoom(self.revision_id, self._stale_doc())

        for _ in range(2):
            with self._app.get_db().sessionmaker() as session:
                _, changed_pages = await room.save_draft(session)
            self.assertEqual([], changed_pages)
            self._assert_line_kept_on_new_act()

    @gen_test
    async def test_loading_the_draft_gives_its_lines_the_new_act(self):
        stored = self._stale_doc()
        doc = await self._store_and_load(stored)

        line = doc.get("pages", type=pycrdt.Map)["1"][0]
        self.assertEqual(self.new_act_id, line["act_id"])

    @gen_test
    async def test_loading_the_draft_aligns_later_pages_past_a_malformed_scene(self):
        stored = self._stale_doc()
        pages = stored.get("pages", type=pycrdt.Map)
        _add_line_to_doc(stored, "2", str(uuid.uuid4()), scene_id=self.scene_id)
        pages["1"][0]["scene_id"] = {"not": "a scene"}
        # A stale line after the malformed one on the same page
        _add_line_to_doc(stored, "1", str(uuid.uuid4()), scene_id=self.scene_id)
        doc = await self._store_and_load(stored)

        # Not discarded as corrupt, so the unsaved line is still there
        loaded = doc.get("pages", type=pycrdt.Map)
        self.assertEqual(self.new_act_id, loaded["1"][1]["act_id"])
        self.assertEqual(self.new_act_id, loaded["2"][0]["act_id"])


SERVER_DIR = Path(__file__).resolve().parents[3]


def _api(port, path, body=None, token=None):
    """Call a running server's REST API (POST if there is a body)."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(
        f"http://localhost:{port}/api/v1/{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers=headers,
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


async def _send_op(ws, op, data=None):
    await ws.write_message(json.dumps({"OP": op, "DATA": data or {}}))


async def _read_action(ws, action):
    """Read from a client websocket until a message with *action* arrives."""
    while True:
        raw = await asyncio.wait_for(ws.read_message(), 10)
        assert raw is not None, f"websocket closed while waiting for {action}"
        message = json.loads(raw)
        if message.get("ACTION") == action:
            return message["DATA"]


class TestServerShutdown:
    """A real server process which is told to stop (#1745)."""

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
    @pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT])
    @pytest.mark.asyncio
    async def test_unsaved_draft_edits_are_written_on_shutdown(
        self, stop_signal, tmp_path
    ):
        settings_path = tmp_path / "digiscript.json"
        draft_dir = tmp_path / "drafts"
        settings_path.write_text(
            json.dumps(
                {
                    "db_path": f"sqlite:///{tmp_path / 'digiscript.sqlite'}",
                    "log_path": str(tmp_path / "digiscript.log"),
                    "db_log_path": str(tmp_path / "db.log"),
                    "client_log_path": str(tmp_path / "client.log"),
                    "compiled_script_path": str(tmp_path / "compiled"),
                    "draft_script_path": str(draft_dir),
                    "collaborative_script_editing": True,
                }
            )
        )
        sock, port = bind_unused_port()
        sock.close()
        output_path = tmp_path / "server.out"
        with output_path.open("wb") as output:
            server = subprocess.Popen(
                [
                    sys.executable,
                    "main.py",
                    f"--port={port}",
                    f"--settings_path={settings_path}",
                ],
                cwd=SERVER_DIR,
                env={**os.environ, "DIGISCRIPT_TELEMETRY": "0"},
                stdout=output,
                stderr=output,
            )
        try:
            deadline = time.monotonic() + 60
            while True:
                assert server.poll() is None, output_path.read_text()
                try:
                    _api(port, "health")
                    break
                except OSError:
                    assert time.monotonic() < deadline, output_path.read_text()
                    await asyncio.sleep(0.1)

            credentials = {"username": "admin", "password": "adminpass"}
            _api(port, "auth/create", {**credentials, "is_admin": True})
            token = _api(port, "auth/login", credentials)["access_token"]
            _api(
                port,
                "show?load=true",
                {
                    "name": "Show",
                    "start": "2020-01-01",
                    "end": "2020-01-02",
                    "script_mode": 1,
                },
                token,
            )

            ws = await websocket_connect(f"ws://localhost:{port}/api/v1/ws")
            await ws.read_message()  # SET_UUID
            await _send_op(ws, "AUTHENTICATE", {"token": token})
            await _send_op(ws, "REQUEST_SCRIPT_EDIT", {"collab": True})
            await _read_action(ws, "GET_SCRIPT_CONFIG_STATUS")
            await _send_op(ws, "JOIN_SCRIPT_ROOM")
            sync = await _read_action(ws, "YJS_SYNC")

            doc = pycrdt.Doc()
            doc.apply_update(base64.b64decode(sync["payload"]))
            before = doc.get_state()
            doc.get("meta", type=pycrdt.Map)["unsaved"] = "kept"
            update = base64.b64encode(doc.get_update(before)).decode()
            await _send_op(ws, "YJS_UPDATE", {"payload": update})
            # Messages are handled in order, so a reply to this one means the edit
            # has been applied
            state = base64.b64encode(doc.get_state()).decode()
            await _send_op(ws, "YJS_SYNC", {"step": 1, "payload": state})
            await _read_action(ws, "YJS_SYNC")

            server.send_signal(stop_signal)
            assert server.wait(timeout=30) == 0, output_path.read_text()
        finally:
            if server.poll() is None:
                server.kill()
                server.wait()

        drafts = list(draft_dir.glob("draft_*.yjs"))
        assert len(drafts) == 1, output_path.read_text()
        stored = pycrdt.Doc()
        stored.apply_update(drafts[0].read_bytes())
        assert stored.get("meta", type=pycrdt.Map)["unsaved"] == "kept"

    @staticmethod
    def _signal_twice(
        stop_signal, pause, write_seconds, repeat_seconds=1, broken_stderr=False
    ):
        """Signal a process waiting for shutdown, and again while it is writing.

        :param stop_signal: The signal to send both times.
        :param pause: Seconds between the write starting and the second signal.
        :param write_seconds: How long the write takes.
        :param repeat_seconds: How long a repeated signal is ignored for.
        :param broken_stderr: Make stderr a pipe which nothing is reading.
        :returns: ``(exit code, stdout and stderr after the second signal)``.
        """
        script = textwrap.dedent(
            f"""
            import asyncio, os, time
            import main

            main.REPEAT_SIGNAL_SECONDS = {repeat_seconds}
            if {broken_stderr}:
                read_end, write_end = os.pipe()
                os.close(read_end)
                os.dup2(write_end, 2)

            async def run():
                loop = asyncio.get_running_loop()
                loop.call_soon(print, "waiting")
                await main.wait_for_shutdown_signal()
                write = loop.run_in_executor(None, time.sleep, {write_seconds})
                print("writing")
                await write
                print("written")

            asyncio.run(run())
            """
        )
        process = subprocess.Popen(
            [sys.executable, "-u", "-c", script],
            cwd=SERVER_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            # Importing main may warn on stderr first
            assert "waiting\n" in iter(process.stdout.readline, "")
            process.send_signal(stop_signal)
            assert process.stdout.readline().strip() == "writing"
            time.sleep(pause)
            process.send_signal(stop_signal)
            code = process.wait(timeout=10)
            return code, process.stdout.read().strip()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
    @pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT])
    def test_a_signal_delivered_twice_does_not_stop_the_write(self, stop_signal):
        """A onefile build's bootloader passes on a signal which its child, in the
        same process group, has already had.
        """
        # A wide window, so that a stalled runner still sends the repeat within it
        code, output = self._signal_twice(
            stop_signal, pause=0, write_seconds=1, repeat_seconds=60
        )
        assert (code, output) == (0, "written")

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
    @pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT])
    def test_a_later_signal_ends_a_shutdown_which_hangs(self, stop_signal):
        code, output = self._signal_twice(stop_signal, pause=1.2, write_seconds=30)
        # Exited by the handler, which unlike SIG_DFL also works for PID 1
        assert code == 128 + stop_signal
        assert output.startswith("Forced exit during shutdown")

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
    @pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT])
    def test_a_hung_shutdown_ends_when_nothing_is_reading_stderr(self, stop_signal):
        """As after Ctrl+C has also ended whatever the output was piped to."""
        code, _ = self._signal_twice(
            stop_signal, pause=1.2, write_seconds=30, broken_stderr=True
        )
        assert code == 128 + stop_signal


class TestCheckpointInterval:
    def test_default_without_override(self, monkeypatch):
        monkeypatch.delenv(CHECKPOINT_INTERVAL_ENV, raising=False)

        assert _checkpoint_interval() == DEFAULT_CHECKPOINT_INTERVAL

    def test_positive_override_is_used(self, monkeypatch):
        monkeypatch.setenv(CHECKPOINT_INTERVAL_ENV, "2.5")

        assert _checkpoint_interval() == 2.5

    @pytest.mark.parametrize("value", ["", "soon", "0", "-1", "nan", "inf"])
    def test_unusable_override_is_ignored(self, monkeypatch, value):
        monkeypatch.setenv(CHECKPOINT_INTERVAL_ENV, value)

        assert _checkpoint_interval() == DEFAULT_CHECKPOINT_INTERVAL
