"""Integration tests for WebSocket controller query patterns.

These tests connect to the WebSocket endpoint and send messages to trigger
the query patterns in ws_controller.py, following our endpoint-based testing approach.
"""

import ast
import asyncio
import base64
import inspect
import json
import math
import os
import re
import textwrap
import weakref
from datetime import timedelta
from unittest import mock
from unittest.mock import AsyncMock

import pycrdt
from prometheus_client import REGISTRY, generate_latest
from sqlalchemy import select
from tornado.httpclient import HTTPRequest
from tornado.testing import gen_test
from tornado.websocket import WebSocketClosedError, websocket_connect

from controllers.api.constants import (
    ERROR_EDIT_BLOCKED_BY_EDITOR,
    ERROR_INSUFFICIENT_PERMISSIONS,
    ERROR_REPAIR_BLOCKED_BY_OWN_EDIT,
)
from controllers.ws_controller import WebSocketController
from digi_server.logger import get_logger
from digi_server.settings import get_version
from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptLineType,
)
from models.script_draft import ScriptDraft
from models.session import Interval, Session, ShowSession
from models.show import Act, Show
from models.user import User
from rbac.role import Role
from services.password_service import PasswordService
from test.conftest import DigiScriptTestCase
from test.helpers.auth_fixtures import bump_token_version, craft_token, make_user
from test.helpers.script_fixtures import create_show_script_revision
from utils.event_log import EventLog
from utils.script_room_manager import ScriptRoom
from utils.web import app_metrics, ws_session_lifecycle
from utils.web.pending_disconnects import (
    disconnect_key,
    room_close_key,
)
from utils.web.request_size_metrics import ws_message_bytes
from utils.web.ws_session_lifecycle import (
    FINALISE_ATTEMPTS,
    schedule_disconnect_deadline,
)


class _WSTestHelpers:
    """Shared WS test helpers.

    NOT a DigiScriptTestCase subclass on purpose — mixed into test classes
    alongside DigiScriptTestCase so pytest/unittest never discovers this
    class itself as a test case, and so subclasses share these methods
    without inheriting each other's test_* methods (which plain TestCase
    inheritance would silently re-run under the subclass too).
    """

    async def _connect_and_auth(self, user_id=None):
        """Connect WS and authenticate.

        :param user_id: User ID to authenticate as. If None, no auth is done.
        :returns: Tuple of (ws, internal_uuid).
        """
        ws_url = self.get_url("/api/v1/ws").replace("http://", "ws://")
        ws = await websocket_connect(ws_url)
        msg = await ws.read_message()
        uuid = json.loads(msg)["DATA"]
        await ws.read_message()  # GET_SETTINGS
        if user_id:
            token = self._app.jwt_service.create_access_token(data={"user_id": user_id})
            await ws.write_message(
                json.dumps({"OP": "AUTHENTICATE", "DATA": {"token": token}})
            )
            await ws.read_message()  # WS_AUTH_SUCCESS
        return ws, uuid

    async def _read_until(self, ws, op=None, action=None, timeout=3.0):
        """Read messages until one matches *op* and/or *action*.

        :param ws: Client websocket connection.
        :param op: Required ``OP`` value, or None for any.
        :param action: Required ``ACTION`` value, or None for any.
        :param timeout: Overall time limit in seconds.
        :returns: Tuple of (matching message, list of messages skipped over).
        """
        skipped = []
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                self.fail(f"Timed out waiting for OP={op} ACTION={action}: {skipped}")
            try:
                raw = await asyncio.wait_for(ws.read_message(), remaining)
            except asyncio.TimeoutError:
                self.fail(f"Timed out waiting for OP={op} ACTION={action}: {skipped}")
            self.assertIsNotNone(raw, "websocket closed while waiting for a message")
            msg = json.loads(raw)
            if (op is None or msg.get("OP") == op) and (
                action is None or msg.get("ACTION") == action
            ):
                return msg, skipped
            skipped.append(msg)

    async def _become_editor(self, ws, observer):
        """Put *ws* into edit mode and consume the resulting broadcasts."""
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await self._read_until(ws, action="GET_SCRIPT_CONFIG_STATUS")
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")

    async def _join_room(self, ws):
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await self._read_until(ws, action="YJS_SYNC")

    async def _editor_viewer_in_room(self):
        """An admin editor connection plus a second admin connection, both in the room."""
        ws_e, uuid_e = await self._connect_and_auth(self.admin_id)
        ws_v, uuid_v = await self._connect_and_auth(self.admin_id)
        await self._become_editor(ws_e, ws_v)
        await self._join_room(ws_e)
        await self._join_room(ws_v)
        room = self._app.room_manager.get_active_room()
        self.assertIsNotNone(room)
        return ws_e, uuid_e, ws_v, uuid_v, room

    async def _close_and_wait(self, ws, handler, timeout=3.0):
        """Close *ws* client-side and wait until the server ran *handler*'s on_close.

        Waits on the exact handler object rather than on its uuid, because in
        the stale-handler race two handlers carry the same uuid.

        :param ws: Client websocket connection to close.
        :param handler: The server-side handler for *ws*, captured beforehand.
        :param timeout: Time limit in seconds.
        """
        ws.close()
        deadline = asyncio.get_running_loop().time() + timeout
        while handler in self._app.clients:
            if asyncio.get_running_loop().time() > deadline:
                self.fail("server did not process the websocket close in time")
            await asyncio.sleep(0.01)

    async def _wait_room_closed(self, timeout=3.0):
        """Poll until the active room is evicted.

        Phase 4 Step A: the room only closes once *everyone* — editor or
        viewer — has left it, so a test proving a deferred close actually ran
        can no longer rely on some still-present viewer receiving
        ``ROOM_CLOSED`` (nobody still in the room gets notified of anything —
        there's nobody left to notify). Polling server-side state directly
        works regardless of who, if anyone, was watching.

        :param timeout: Time limit in seconds.
        """
        deadline = asyncio.get_running_loop().time() + timeout
        while self._app.room_manager.get_active_room() is not None:
            if asyncio.get_running_loop().time() > deadline:
                self.fail("room was not closed in time")
            await asyncio.sleep(0.01)


class TestWSControllerIntegration(_WSTestHelpers, DigiScriptTestCase):
    """Test WebSocket controller query patterns via WebSocket connections."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            # Admin user for tests that should succeed
            admin = User(username="admin", password="hashed", is_admin=True)
            session.add(admin)
            session.flush()
            self.admin_id = admin.id

            # Regular user without WRITE role (for RBAC rejection tests)
            viewer = User(username="viewer", password="hashed", is_admin=False)
            session.add(viewer)
            session.flush()
            self.viewer_id = viewer.id

            # Legacy test user alias
            self.user_id = self.admin_id

            # Show + Script + Revision (needed for RBAC and draft checks)
            show, _script, revision = create_show_script_revision(session)
            self.show_id = show.id
            self.revision_id = revision.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        # These tests exercise the collaborative editor.
        self._app.digi_settings.settings["collaborative_script_editing"].set_value(True)

    # ------------------------------------------------------------------
    # REQUEST_SCRIPT_EDIT tests
    # ------------------------------------------------------------------

    @gen_test
    async def test_request_script_edit_no_editors(self):
        """Admin requests edit when no editors exist — should succeed."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", response_data["ACTION"])

        # Verify session marked as editor
        with self._app.get_db().sessionmaker() as db_session:
            editors = db_session.scalars(select(Session).where(Session.is_editor)).all()
            self.assertEqual(1, len(editors))
            self.assertTrue(editors[0].is_editor)

        ws.close()

    @gen_test
    async def test_request_script_edit_multi_editor_allowed(self):
        """Second editor request is now allowed (multi-editor mode).

        With CRDTs handling conflicts, multiple editors can co-exist.
        """
        # Create an existing editor session
        with self._app.get_db().sessionmaker() as session:
            editor_session = Session(
                internal_id="existing-editor",
                user_id=self.admin_id,
                is_editor=True,
            )
            session.add(editor_session)
            session.commit()

        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )

        # Multi-editor: should succeed with GET_SCRIPT_CONFIG_STATUS
        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", response_data["ACTION"])

        # Verify 2 editor sessions now exist
        with self._app.get_db().sessionmaker() as db_session:
            editors = db_session.scalars(select(Session).where(Session.is_editor)).all()
            self.assertEqual(2, len(editors))

        ws.close()

    @gen_test
    async def test_request_script_edit_blocked_by_cutter(self):
        """Edit request is blocked when another session is cutting."""
        with self._app.get_db().sessionmaker() as session:
            cutter_session = Session(
                internal_id="cutter-session",
                user_id=self.admin_id,
                is_cutting=True,
            )
            session.add(cutter_session)
            session.commit()

        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("REQUEST_EDIT_FAILURE", response_data["ACTION"])
        self.assertIn("cuts mode", response_data["DATA"]["reason"])

        ws.close()

    @gen_test
    async def test_request_edit_rbac_rejection(self):
        """Non-admin user without WRITE role is rejected."""
        ws, uuid = await self._connect_and_auth(self.viewer_id)

        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("REQUEST_EDIT_FAILURE", response_data["ACTION"])
        self.assertIn("permissions", response_data["DATA"]["reason"])

        ws.close()

    # ------------------------------------------------------------------
    # REQUEST_SCRIPT_CUTS tests
    # ------------------------------------------------------------------

    @gen_test
    async def test_request_script_cuts_success(self):
        """Cuts request succeeds when no editors and no draft exist."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", response_data["ACTION"])

        # Verify session marked as cutting
        with self._app.get_db().sessionmaker() as db_session:
            cutters = db_session.scalars(
                select(Session).where(Session.is_cutting)
            ).all()
            self.assertEqual(1, len(cutters))
            self.assertTrue(cutters[0].is_cutting)

        ws.close()

    @gen_test
    async def test_request_script_cuts_blocked_by_editor(self):
        """Cuts request is blocked when an editor session exists."""
        with self._app.get_db().sessionmaker() as session:
            editor_session = Session(
                internal_id="editor-session",
                user_id=self.admin_id,
                is_editor=True,
            )
            session.add(editor_session)
            session.commit()

        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("REQUEST_EDIT_FAILURE", response_data["ACTION"])
        self.assertIn("editing", response_data["DATA"]["reason"])

        ws.close()

    @gen_test
    async def test_request_script_cuts_blocked_by_draft(self):
        """Cuts request is blocked when an unsaved draft exists."""
        with self._app.get_db().sessionmaker() as session:
            draft = ScriptDraft(revision_id=self.revision_id, data_path="/tmp/test.yjs")
            session.add(draft)
            session.commit()

        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("REQUEST_EDIT_FAILURE", response_data["ACTION"])
        self.assertIn("draft", response_data["DATA"]["reason"])

        ws.close()

    @gen_test
    async def test_request_script_cuts_allowed_with_viewer_room(self):
        """Cuts request succeeds when room has only viewer clients (no editors)."""
        # Simulate a viewer-only room via the room manager
        doc = pycrdt.Doc()
        doc.get("meta", type=pycrdt.Map)
        doc.get("pages", type=pycrdt.Map)
        doc.get("deleted_line_ids", type=pycrdt.Array)
        room = ScriptRoom(self.revision_id, doc)

        mock_viewer_ws = AsyncMock()
        room.add_client(mock_viewer_ws, "viewer")

        # Inject room into room_manager
        self._app.room_manager._room = room

        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", response_data["ACTION"])

        # Verify session marked as cutting
        with self._app.get_db().sessionmaker() as db_session:
            cutters = db_session.scalars(
                select(Session).where(Session.is_cutting)
            ).all()
            self.assertEqual(1, len(cutters))

        # Clean up
        self._app.room_manager._room = None
        ws.close()

    # ------------------------------------------------------------------
    # STOP_SCRIPT_EDIT tests
    # ------------------------------------------------------------------

    @gen_test
    async def test_stop_script_edit_clears_both_flags(self):
        """STOP_SCRIPT_EDIT clears both is_editor and is_cutting flags."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Set both flags directly in DB
        with self._app.get_db().sessionmaker() as db_session:
            entry = db_session.get(Session, uuid)
            entry.is_editor = True
            entry.is_cutting = True
            db_session.commit()

        await ws.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", response_data["ACTION"])

        # Verify both flags cleared
        with self._app.get_db().sessionmaker() as db_session:
            entry = db_session.get(Session, uuid)
            self.assertFalse(entry.is_editor)
            self.assertFalse(entry.is_cutting)

        ws.close()

    # ------------------------------------------------------------------
    # Disconnect tests
    # ------------------------------------------------------------------

    @gen_test
    async def test_disconnect_clears_is_cutting(self):
        """Disconnecting while cutting triggers GET_SCRIPT_CONFIG_STATUS."""
        # Genuine disconnect: finalisation (cut lock release) is deferred by the reconnect
        # grace window, so shrink it to 0 to assert the post-window outcome.
        self._app.pending_disconnects.grace_seconds = 0
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter cuts mode
        await ws.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))
        await ws.read_message()  # Consume GET_SCRIPT_CONFIG_STATUS

        # Connect observer
        ws_observer, _ = await self._connect_and_auth()

        # Close the cutter
        ws.close()

        # Observer should receive GET_SCRIPT_CONFIG_STATUS
        response = await ws_observer.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", response_data["ACTION"])

        # Verify session deleted
        with self._app.get_db().sessionmaker() as db_session:
            entry = db_session.get(Session, uuid)
            self.assertIsNone(entry)

        ws_observer.close()

    # ------------------------------------------------------------------
    # Leader election tests (unchanged from original)
    # ------------------------------------------------------------------

    @gen_test
    async def test_websocket_close_elects_leader(self):
        """Test leader election when WebSocket closes during live session."""
        # Genuine disconnect: finalisation (leader election) is deferred by the reconnect
        # grace window, so shrink it to 0 to assert the post-window outcome.
        self._app.pending_disconnects.grace_seconds = 0
        # Two connections authenticated as the same user. Both must really
        # authenticate: under the ownership rule only a connection authenticated
        # as the show's user can be elected, so setting Session.user_id in the
        # database alone (as this test used to) no longer makes a candidate.
        ws1, ws1_uuid = await self._connect_and_auth(self.user_id)
        ws2, ws2_uuid = await self._connect_and_auth(self.user_id)

        with self._app.get_db().sessionmaker() as session:
            # Create the show session controlled by first WebSocket
            show_session = ShowSession(
                show_id=self.show_id,
                script_revision_id=self.revision_id,
                user_id=self.user_id,
                client_internal_id=ws1_uuid,
            )
            session.add(show_session)
            session.flush()

            show = session.get(Show, self.show_id)
            show.current_session_id = show_session.id
            session.commit()

        # Close the first WebSocket (leader) - this triggers leader election
        ws1.close()

        # Wait for and verify ELECTED_LEADER message sent to second WebSocket
        response = await ws2.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("ELECTED_LEADER", response_data["ACTION"])

        # Verify the show session now points to second WebSocket
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            show_session = session.get(ShowSession, show.current_session_id)
            self.assertEqual(ws2_uuid, show_session.client_internal_id)

        ws2.close()

    @gen_test
    async def test_websocket_close_no_next_leader(self):
        """Test leader election when no other session exists for user."""
        # Genuine disconnect: finalisation (NO_LEADER) is deferred by the reconnect
        # grace window, so shrink it to 0 to assert the post-window outcome.
        self._app.pending_disconnects.grace_seconds = 0
        # Connect WebSocket (will be the only session for this user)
        ws_url = self.get_url("/api/v1/ws").replace("http://", "ws://")
        ws1 = await websocket_connect(ws_url)

        # Get the UUID
        msg1 = await ws1.read_message()
        ws1_uuid = json.loads(msg1)["DATA"]
        await ws1.read_message()  # Consume GET_SETTINGS

        # Connect observer WebSocket (different user, to receive NO_LEADER)
        ws_observer = await websocket_connect(ws_url)
        await ws_observer.read_message()  # Consume SET_UUID
        await ws_observer.read_message()  # Consume GET_SETTINGS

        # Set up the live session
        with self._app.get_db().sessionmaker() as session:
            sess1 = session.get(Session, ws1_uuid)
            sess1.user_id = self.user_id
            session.flush()

            # Create show session
            show_session = ShowSession(
                show_id=self.show_id,
                script_revision_id=self.revision_id,
                user_id=self.user_id,
                client_internal_id=ws1_uuid,
            )
            session.add(show_session)
            session.flush()

            show = session.get(Show, self.show_id)
            show.current_session_id = show_session.id
            session.commit()

        # Close the WebSocket - should trigger NO_LEADER
        ws1.close()

        # Verify observer receives NO_LEADER message
        response = await ws_observer.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("NO_LEADER", response_data["ACTION"])

        ws_observer.close()

    # ------------------------------------------------------------------
    # REQUEST_SCRIPT_CUTS — blocked by other cutter
    # ------------------------------------------------------------------

    @gen_test
    async def test_request_script_cuts_blocked_by_other_cutter(self):
        """Cuts request is blocked when another session is already cutting."""
        with self._app.get_db().sessionmaker() as session:
            cutter_session = Session(
                internal_id="existing-cutter",
                user_id=self.admin_id,
                is_cutting=True,
            )
            session.add(cutter_session)
            session.commit()

        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("REQUEST_EDIT_FAILURE", response_data["ACTION"])
        self.assertIn("already cutting", response_data["DATA"]["reason"])

        ws.close()

    # ------------------------------------------------------------------
    # JOIN_SCRIPT_ROOM — server-side revision lookup, role from session
    # ------------------------------------------------------------------

    @gen_test
    async def test_join_script_room_no_show_rejected(self):
        """JOIN_SCRIPT_ROOM is rejected with COLLAB_ERROR when no show is loaded."""
        # Clear current show
        self._app.digi_settings.settings["current_show"].set_to_default()

        ws, uuid = await self._connect_and_auth(self.admin_id)
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("COLLAB_ERROR", response_data["ACTION"])
        self.assertIn("No show loaded", response_data["DATA"]["error"])

        ws.close()

    @gen_test
    async def test_join_script_room_no_active_revision_rejected(self):
        """JOIN_SCRIPT_ROOM is rejected with COLLAB_ERROR when no revision is active."""
        # Remove current_revision from the script
        with self._app.get_db().sessionmaker() as session:
            script = session.scalar(
                select(Script).where(Script.show_id == self.show_id)
            )
            script.current_revision = None
            session.commit()

        ws, uuid = await self._connect_and_auth(self.admin_id)
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("COLLAB_ERROR", response_data["ACTION"])
        self.assertIn("No active revision", response_data["DATA"]["error"])

        ws.close()

    @gen_test
    async def test_join_script_room_broken_line_order_rejected(self):
        """The client is told why a script with a broken line order won't open."""
        with self._app.get_db().sessionmaker() as session:
            for _ in range(2):
                line = ScriptLine(page=1, line_type=ScriptLineType.DIALOGUE)
                session.add(line)
                session.flush()
                session.add(
                    ScriptLineRevisionAssociation(
                        revision_id=self.revision_id, line_id=line.id
                    )
                )
            session.commit()

        ws, uuid = await self._connect_and_auth(self.admin_id)
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))

        response_data = json.loads(await ws.read_message())
        self.assertEqual("COLLAB_ERROR", response_data["ACTION"])
        self.assertEqual(
            "The line order of this script is broken: 2 lines are marked as the "
            "first line of the script (on pages: 1). Nothing has been changed, but "
            "it can't be edited collaboratively until this is fixed. Use Fix on the "
            "Revisions tab to repair it.",
            response_data["DATA"]["error"],
        )

        ws.close()

    @gen_test
    async def test_join_script_room_viewer_when_not_editing(self):
        """Admin who hasn't entered edit mode joins room as viewer."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Join room WITHOUT requesting edit first
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))

        # First message: YJS_SYNC (initial state)
        sync_msg = await ws.read_message()
        sync_data = json.loads(sync_msg)
        self.assertEqual("NOOP", sync_data["OP"])
        self.assertEqual("YJS_SYNC", sync_data["ACTION"])

        # Second message: ROOM_MEMBERS broadcast
        members_msg = await ws.read_message()
        members_data = json.loads(members_msg)
        self.assertEqual("NOOP", members_data["OP"])
        self.assertEqual("ROOM_MEMBERS", members_data["ACTION"])
        members = members_data["DATA"]["members"]
        self.assertEqual(1, len(members))
        self.assertEqual("viewer", members[0]["role"])
        self.assertTrue(members[0]["client_id"])

        ws.close()

    @gen_test
    async def test_leave_script_room_as_viewer_keeps_room_open_while_an_editor_remains(
        self,
    ):
        """A plain viewer leaving the room (Phase 4 Step A) is a no-op for the
        room's lifecycle as long as an editor is still in it — unlike the last
        editor stopping, which still checkpoints."""
        ws_editor, _, ws_viewer, _, room = await self._editor_viewer_in_room()

        # The viewer leaves — the editor is still there, so no checkpoint and
        # no close: just a membership update and a config status refresh.
        await ws_viewer.write_message(
            json.dumps({"OP": "LEAVE_SCRIPT_ROOM", "DATA": {}})
        )

        received_actions = set()
        for _ in range(2):
            msg = json.loads(await ws_editor.read_message())
            self.assertEqual("NOOP", msg["OP"])
            received_actions.add(msg.get("ACTION"))
        self.assertEqual({"ROOM_MEMBERS", "GET_SCRIPT_CONFIG_STATUS"}, received_actions)

        self.assertIs(room, self._app.room_manager.get_active_room())
        self.assertTrue(room.has_editors)

        ws_editor.close()
        ws_viewer.close()

    @gen_test
    async def test_leave_script_room_isolates_a_checkpoint_failure_from_the_close_attempt(
        self,
    ):
        """A checkpoint_if_dirty failure while the last viewer leaves an
        editorless, dirty room must not prevent the close attempt that follows
        it — mirroring close_room_if_editorless's own try/except/finally
        isolation (ws_session_lifecycle.py)."""
        ws_editor, uuid_e, ws_viewer, _, room = await self._editor_viewer_in_room()
        room._dirty = True

        # The editor disconnects cleanly, leaving the room open with just the
        # viewer in it (already covered elsewhere) — sets up an editorless,
        # dirty room with exactly one occupant left, so that occupant leaving
        # next makes the room genuinely empty.
        await self._close_and_wait(ws_editor, self._app.get_ws(uuid_e))
        self.assertIs(room, self._app.room_manager.get_active_room())
        self.assertFalse(room.has_editors)

        with mock.patch.object(
            self._app.room_manager,
            "checkpoint_if_dirty",
            side_effect=RuntimeError("database is locked"),
        ):
            with self.assertLogs(get_logger(), level="ERROR") as logs:
                await ws_viewer.write_message(
                    json.dumps({"OP": "LEAVE_SCRIPT_ROOM", "DATA": {}})
                )
                await self._wait_room_closed()

        checkpoint_errors = [
            line for line in logs.output if "Error checkpointing room" in line
        ]
        self.assertEqual(1, len(checkpoint_errors))

        ws_viewer.close()

    async def _edit_room(self, ws, room):
        """Send an edit to the draft from *ws*, and wait for it to be applied."""
        doc = pycrdt.Doc()
        doc.apply_update(room.get_sync_state())
        before = doc.get_state()
        doc.get("meta", type=pycrdt.Map)["edited"] = "value"
        update = base64.b64encode(doc.get_update(before)).decode()
        await ws.write_message(
            json.dumps({"OP": "YJS_UPDATE", "DATA": {"payload": update}})
        )
        state = base64.b64encode(doc.get_state()).decode()
        await ws.write_message(
            json.dumps({"OP": "YJS_SYNC", "DATA": {"step": 1, "payload": state}})
        )
        await self._read_until(ws, action="YJS_SYNC")

    def _failing_checkpoints(self):
        """Make every write of a draft file fail."""
        return mock.patch(
            "utils.script_room_manager._write_checkpoint_sync",
            side_effect=OSError("No space left on device"),
        )

    @gen_test
    async def test_editor_who_left_is_told_their_edits_were_lost(self):
        """The room empties as the editor leaves it, so there is nobody in it to
        tell by the time it closes (#1748)."""
        ws, _ = await self._connect_and_auth(self.admin_id)
        observer, _ = await self._connect_and_auth(self.admin_id)
        await self._become_editor(ws, observer)
        await self._join_room(ws)
        await self._edit_room(ws, self._app.room_manager.get_active_room())

        with self._failing_checkpoints():
            await ws.write_message(json.dumps({"OP": "LEAVE_SCRIPT_ROOM", "DATA": {}}))
            message, _ = await self._read_until(ws, action="DRAFT_EDITS_LOST")

        self.assertIn("lost", message["DATA"]["error"])
        ws.close()
        observer.close()

    @gen_test
    async def test_editor_who_left_before_the_viewer_is_told_of_the_loss(self):
        """The edits are only lost once the last viewer goes, after the editor."""
        ws_editor, _, ws_viewer, _, room = await self._editor_viewer_in_room()
        await self._edit_room(ws_editor, room)

        with self._failing_checkpoints():
            await ws_editor.write_message(
                json.dumps({"OP": "LEAVE_SCRIPT_ROOM", "DATA": {}})
            )
            await self._read_until(ws_viewer, action="ROOM_MEMBERS")
            await ws_viewer.write_message(
                json.dumps({"OP": "LEAVE_SCRIPT_ROOM", "DATA": {}})
            )
            await self._read_until(ws_editor, action="DRAFT_EDITS_LOST")

        ws_editor.close()
        ws_viewer.close()

    @gen_test
    async def test_room_members_are_told_of_lost_edits_before_it_closes(self):
        ws_editor, _, ws_viewer, _, room = await self._editor_viewer_in_room()
        await self._edit_room(ws_editor, room)

        with self._failing_checkpoints():
            with self.assertLogs(get_logger(), level="ERROR") as logs:
                await self._app.room_manager.close_active_room()

        self.assertIn(f"edits by users [{self.admin_id}]", "\n".join(logs.output))
        for ws in (ws_editor, ws_viewer):
            _, skipped = await self._read_until(ws, action="ROOM_CLOSED")
            actions = [message.get("ACTION") for message in skipped]
            self.assertEqual(1, actions.count("DRAFT_EDITS_LOST"), actions)
            ws.close()

    async def _edit_around_logout(self, send, log_out_first=False) -> set:
        """Send an edit while its author logs out.

        :param send: Called with the editor's socket and the room to send the edit.
        :param log_out_first: Log out before the edit is received, rather than while
            it waits to be applied (as it does while a save holds the lock).
        :returns: Who the room says has unsaved edits.
        """
        ws, uuid = await self._connect_and_auth(self.admin_id)
        observer, _ = await self._connect_and_auth(self.admin_id)
        await self._become_editor(ws, observer)
        await self._join_room(ws)
        room = self._app.room_manager.get_active_room()
        handler = self._app.get_ws(uuid)
        apply_update = room.apply_update
        applied = asyncio.Event()

        async def _log_out_meanwhile(update):
            result = await apply_update(update)
            handler.current_user_id = None
            applied.set()
            return result

        if log_out_first:
            handler.current_user_id = None
        with mock.patch.object(room, "apply_update", _log_out_meanwhile):
            await send(ws, room)
            await asyncio.wait_for(applied.wait(), timeout=5)
        await asyncio.sleep(0.05)

        ws.close()
        observer.close()
        return set(room.unsaved_user_ids)

    async def _send_sync_edit(self, ws, room):
        doc = pycrdt.Doc()
        doc.apply_update(room.get_sync_state())
        state = doc.get_state()
        doc.get("pages", type=pycrdt.Map)["99"] = pycrdt.Array([])
        payload = base64.b64encode(doc.get_update(state)).decode()
        ws.write_message(
            json.dumps({"OP": "YJS_SYNC", "DATA": {"step": 2, "payload": payload}})
        )

    @gen_test
    async def test_an_update_is_still_its_authors_after_a_logout_while_applying(self):
        authors = await self._edit_around_logout(self._edit_room)
        self.assertEqual({self.admin_id}, authors)

    @gen_test
    async def test_a_sync_edit_is_still_its_authors_after_a_logout_while_applying(self):
        authors = await self._edit_around_logout(self._send_sync_edit)
        self.assertEqual({self.admin_id}, authors)

    @gen_test
    async def test_an_edit_received_after_a_logout_records_no_author(self):
        authors = await self._edit_around_logout(self._edit_room, log_out_first=True)
        self.assertEqual(set(), authors)

    @gen_test
    async def test_edits_lost_at_shutdown_are_reported(self):
        ws_editor, _, ws_viewer, _, room = await self._editor_viewer_in_room()
        await self._edit_room(ws_editor, room)

        with self._failing_checkpoints():
            await self._app.room_manager.shutdown()

        await self._read_until(ws_editor, action="DRAFT_EDITS_LOST")
        self.assertIsNone(self._app.room_manager.get_active_room())
        ws_editor.close()
        ws_viewer.close()

    @gen_test
    async def test_no_loss_is_reported_when_the_edits_were_kept_or_discarded(self):
        ws_editor, _, ws_viewer, _, room = await self._editor_viewer_in_room()
        await self._edit_room(ws_editor, room)

        with self._failing_checkpoints():
            await ws_editor.write_message(
                json.dumps({"OP": "DISCARD_SCRIPT_DRAFT", "DATA": {}})
            )
            _, skipped = await self._read_until(ws_viewer, action="ROOM_CLOSED")

        self.assertNotIn("DRAFT_EDITS_LOST", [m.get("ACTION") for m in skipped])
        ws_editor.close()
        ws_viewer.close()

    @gen_test
    async def test_request_edit_upgrades_room_role(self):
        """Admin joins room as viewer, then requests edit — role upgrades to editor."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Join room first (as viewer, since not yet editing)
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        members_msg = await ws.read_message()
        members_data = json.loads(members_msg)
        self.assertEqual("viewer", members_data["DATA"]["members"][0]["role"])
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Now request edit — should upgrade role
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )

        # Should receive ROOM_MEMBERS with upgraded role
        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("ROOM_MEMBERS", response_data["ACTION"])
        self.assertEqual("editor", response_data["DATA"]["members"][0]["role"])

        # Also receive GET_SCRIPT_CONFIG_STATUS
        config_msg = await ws.read_message()
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", json.loads(config_msg)["ACTION"])

        ws.close()

    @gen_test
    async def test_stop_edit_downgrades_room_role(self):
        """Editor sends STOP_SCRIPT_EDIT — role downgrades to viewer, room stays
        open (Phase 4 Step A: they may still be watching it live)."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        # Join room (as editor)
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        members_msg = await ws.read_message()
        self.assertEqual(
            "editor", json.loads(members_msg)["DATA"]["members"][0]["role"]
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Stop editing — downgrades to viewer; the room stays open since this
        # caller (now a viewer) is still in it.
        await ws.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT", "DATA": {}}))

        # Should receive ROOM_MEMBERS with viewer role
        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("ROOM_MEMBERS", response_data["ACTION"])
        self.assertEqual("viewer", response_data["DATA"]["members"][0]["role"])

        # No ROOM_CLOSED — next message is GET_SCRIPT_CONFIG_STATUS directly.
        config_msg = await ws.read_message()
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", json.loads(config_msg)["ACTION"])
        self.assertIsNotNone(self._app.room_manager.get_active_room())

        ws.close()

    @gen_test
    async def test_stop_edit_triggers_checkpoint_when_last_editor(self):
        """Last editor stops editing — checkpoint is created, but the room stays
        open (Phase 4 Step A) since this caller, now a viewer, is still in it."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        # Join room (as editor)
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Make a modification to mark the doc dirty
        room = self._app.room_manager.get_active_room()
        meta = room.doc.get("meta", type=pycrdt.Map)
        meta["test_dirty"] = "value"

        # Stop editing (last editor) — should checkpoint, but not close the room.
        await ws.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT", "DATA": {}}))
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_REVISIONS (broadcast after checkpoint)
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        # Verify a ScriptDraft record was created (checkpoint happened)
        with self._app.get_db().sessionmaker() as db_session:
            draft = db_session.scalar(
                select(ScriptDraft).where(ScriptDraft.revision_id == self.revision_id)
            )
            self.assertIsNotNone(draft)
            self.assertIsNotNone(draft.data_path)

        # Room is still open — the caller, now a viewer, is still in it.
        self.assertIsNotNone(self._app.room_manager.get_active_room())

        ws.close()

    @gen_test
    async def test_join_script_room_editor_when_editing(self):
        """Admin who entered edit mode joins room as editor."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode first
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # Consume GET_SCRIPT_CONFIG_STATUS

        # Now join room
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))

        # First message: YJS_SYNC (initial state)
        sync_msg = await ws.read_message()
        sync_data = json.loads(sync_msg)
        self.assertEqual("NOOP", sync_data["OP"])
        self.assertEqual("YJS_SYNC", sync_data["ACTION"])

        # Second message: ROOM_MEMBERS broadcast
        members_msg = await ws.read_message()
        members_data = json.loads(members_msg)
        self.assertEqual("NOOP", members_data["OP"])
        self.assertEqual("ROOM_MEMBERS", members_data["ACTION"])
        members = members_data["DATA"]["members"]
        self.assertEqual(1, len(members))
        self.assertEqual("editor", members[0]["role"])

        ws.close()

    @gen_test
    async def test_stop_edit_closes_room_only_once_the_last_viewer_also_leaves(self):
        """Last editor stops editing (downgrades, room stays open per Phase 4 Step
        A — they may still be watching), then actually leaves — only then does
        the room close."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Verify room exists
        self.assertIsNotNone(self._app.room_manager.get_active_room())

        # Stop editing (last editor) — downgrades to viewer, room stays open.
        await ws.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT", "DATA": {}}))
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS
        self.assertIsNotNone(self._app.room_manager.get_active_room())

        # Now actually leave (e.g. navigating away) — only now does the room close.
        # ROOM_MEMBERS and ROOM_CLOSED are both scoped to room.clients, which no
        # longer includes this connection once it has removed itself — so the
        # only message *this* client gets from its own leave is the global
        # GET_SCRIPT_CONFIG_STATUS broadcast (there is nobody else left in the
        # room to notify of anything).
        await ws.write_message(json.dumps({"OP": "LEAVE_SCRIPT_ROOM", "DATA": {}}))

        config_msg = await ws.read_message()
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", json.loads(config_msg)["ACTION"])

        # Room should be evicted (closed as a side effect of the leave, since
        # nobody — editor or viewer — is left in it).
        self.assertIsNone(self._app.room_manager.get_active_room())

        ws.close()

    @gen_test
    async def test_stop_edit_keeps_room_when_other_editors(self):
        """Two editors in room, one stops — room stays open, no ROOM_CLOSED."""
        ws1, uuid1 = await self._connect_and_auth(self.admin_id)
        ws2, uuid2 = await self._connect_and_auth(self.admin_id)

        # Both enter edit mode
        await ws1.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws1.read_message()  # GET_SCRIPT_CONFIG_STATUS for ws1
        await ws2.read_message()  # GET_SCRIPT_CONFIG_STATUS for ws2 (broadcast)

        await ws2.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws1.read_message()  # GET_SCRIPT_CONFIG_STATUS for ws1 (broadcast)
        await ws2.read_message()  # GET_SCRIPT_CONFIG_STATUS for ws2

        # Both join room
        await ws1.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws1.read_message()  # YJS_SYNC
        await ws1.read_message()  # ROOM_MEMBERS
        await ws1.read_message()  # GET_SCRIPT_CONFIG_STATUS from join
        await ws2.read_message()  # GET_SCRIPT_CONFIG_STATUS from join (broadcast)

        await ws2.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws2.read_message()  # YJS_SYNC
        # Both get ROOM_MEMBERS (ws2 joined)
        await ws1.read_message()  # ROOM_MEMBERS for ws1
        await ws2.read_message()  # ROOM_MEMBERS for ws2
        await ws1.read_message()  # GET_SCRIPT_CONFIG_STATUS from join
        await ws2.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # ws1 stops editing — room should stay open (ws2 is still editor)
        await ws1.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT", "DATA": {}}))

        # Both receive ROOM_MEMBERS (ws1 downgraded to viewer)
        members_msg1 = await ws1.read_message()
        members_msg2 = await ws2.read_message()
        msg1 = json.loads(members_msg1)
        msg2 = json.loads(members_msg2)
        self.assertEqual("NOOP", msg1["OP"])
        self.assertEqual("ROOM_MEMBERS", msg1["ACTION"])
        self.assertEqual("NOOP", msg2["OP"])
        self.assertEqual("ROOM_MEMBERS", msg2["ACTION"])

        # Both receive GET_SCRIPT_CONFIG_STATUS
        await ws1.read_message()
        await ws2.read_message()

        # Room should still exist with the second editor
        room = self._app.room_manager.get_active_room()
        self.assertIsNotNone(room)
        self.assertTrue(room.has_editors)

        ws1.close()
        ws2.close()

    @gen_test
    async def test_disconnect_keeps_room_open_for_remaining_viewer_then_closes_once_they_leave_too(
        self,
    ):
        """Editor disconnects — the remaining viewer is NOT kicked out (Phase 4
        Step A: they may still be watching live); the room only closes once
        that viewer disconnects too, leaving it truly empty."""
        # Genuine disconnect: finalisation (room teardown) is deferred by the reconnect
        # grace window, so shrink it to 0 to assert the post-window outcome.
        self._app.pending_disconnects.grace_seconds = 0
        ws_editor, _ = await self._connect_and_auth(self.admin_id)
        ws_viewer, _ = await self._connect_and_auth(self.admin_id)

        # Editor enters edit mode
        await ws_editor.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws_editor.read_message()  # GET_SCRIPT_CONFIG_STATUS
        await ws_viewer.read_message()  # GET_SCRIPT_CONFIG_STATUS broadcast

        # Both join room
        await ws_editor.write_message(
            json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}})
        )
        await ws_editor.read_message()  # YJS_SYNC
        await ws_editor.read_message()  # ROOM_MEMBERS
        await ws_editor.read_message()  # GET_SCRIPT_CONFIG_STATUS from join
        await ws_viewer.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        await ws_viewer.write_message(
            json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}})
        )
        await ws_viewer.read_message()  # YJS_SYNC
        await ws_editor.read_message()  # ROOM_MEMBERS
        await ws_viewer.read_message()  # ROOM_MEMBERS
        await ws_editor.read_message()  # GET_SCRIPT_CONFIG_STATUS from join
        await ws_viewer.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Editor disconnects
        ws_editor.close()

        # Viewer receives messages in non-deterministic order due to
        # on_close being sync (sends GET_SCRIPT_CONFIG_STATUS immediately)
        # while the room's own members broadcast happens via add_callback.
        # Collect all messages and verify the expected set by ACTION — no
        # ROOM_CLOSED, since the viewer is still in the room.
        received_actions = set()
        for _ in range(2):
            msg = json.loads(await ws_viewer.read_message())
            self.assertEqual("NOOP", msg["OP"])
            received_actions.add(msg.get("ACTION"))

        self.assertEqual({"ROOM_MEMBERS", "GET_SCRIPT_CONFIG_STATUS"}, received_actions)

        # Room is still open, with only the viewer left in it.
        room = self._app.room_manager.get_active_room()
        self.assertIsNotNone(room)
        self.assertFalse(room.has_editors)
        self.assertFalse(room.is_empty)

        # The viewer disconnects too — now the room is truly empty. grace_seconds
        # is 0 (set above), so the deferred close-check fires on the next tick,
        # same as the editor's own disconnect above needed no explicit wait
        # beyond the read_message()s already awaited.
        ws_viewer.close()
        await asyncio.sleep(0.01)

        self.assertIsNone(self._app.room_manager.get_active_room())

    # ------------------------------------------------------------------
    # SAVE_SCRIPT_DRAFT tests
    # ------------------------------------------------------------------

    @gen_test
    async def test_save_script_draft_success(self):
        """SAVE_SCRIPT_DRAFT dispatches to save_room; editor receives SCRIPT_SAVED."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Send save request. The doc always ends in an empty trailing page, so there is
        # at least one page to report progress for. save_draft always updates
        # meta.last_saved_at in the Y.Doc, so save_room then broadcasts a YJS_UPDATE,
        # and only after that SCRIPT_SAVED (clients rely on that ordering).
        await ws.write_message(json.dumps({"OP": "SAVE_SCRIPT_DRAFT", "DATA": {}}))

        actions = []
        saved = None
        while saved is None:
            response_data = json.loads(await ws.read_message())
            self.assertEqual("NOOP", response_data["OP"])
            actions.append(response_data["ACTION"])
            if response_data["ACTION"] == "SCRIPT_SAVED":
                saved = response_data

        self.assertIn("last_saved_at", saved["DATA"])
        self.assertIn("YJS_UPDATE", actions)
        self.assertLess(actions.index("YJS_UPDATE"), actions.index("SCRIPT_SAVED"))
        self.assertTrue(set(actions) <= {"SAVE_PROGRESS", "YJS_UPDATE", "SCRIPT_SAVED"})

        ws.close()

    @gen_test
    async def test_save_script_draft_error_sent_to_requester(self):
        """If save_draft raises, the requesting editor receives SAVE_ERROR."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Patch the room's save_draft to raise
        room = self._app.room_manager.get_active_room()

        async def _raise_save_error(session):
            raise ValueError("Simulated save failure")

        room.save_draft = _raise_save_error

        await ws.write_message(json.dumps({"OP": "SAVE_SCRIPT_DRAFT", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("SAVE_ERROR", response_data["ACTION"])
        self.assertIn("Simulated save failure", response_data["DATA"]["error"])

        ws.close()

    @gen_test
    async def test_save_fails_loudly_on_content_under_a_non_page_key(self):
        """extract_lines_from_ydoc refuses to save (and silently drop) content
        under a non-page key — this is the real error path, not a mock, end to
        end through the WS stack to confirm it actually reaches the requester
        as SAVE_ERROR rather than crashing unhandled or, worse, saving
        successfully while quietly discarding that content."""
        ws, _ = await self._connect_and_auth(self.admin_id)
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        room = self._app.room_manager.get_active_room()
        pages = room.doc.get("pages", type=pycrdt.Map)
        pages["notes"] = pycrdt.Array()
        # Non-empty: an empty array under a non-page key is tolerated.
        pages["notes"].append(pycrdt.Map())

        await ws.write_message(json.dumps({"OP": "SAVE_SCRIPT_DRAFT", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("SAVE_ERROR", response_data["ACTION"])
        self.assertIn("non-page key", response_data["DATA"]["error"])

        ws.close()

    # ------------------------------------------------------------------
    # DISCARD_SCRIPT_DRAFT tests
    # ------------------------------------------------------------------

    @gen_test
    async def test_discard_script_draft_closes_room(self):
        """DISCARD_SCRIPT_DRAFT closes the room; editor receives ROOM_CLOSED."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        self.assertIsNotNone(self._app.room_manager.get_active_room())

        await ws.write_message(json.dumps({"OP": "DISCARD_SCRIPT_DRAFT", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("ROOM_CLOSED", response_data["ACTION"])
        self.assertEqual({}, response_data["DATA"])

        # Room should be evicted after discard
        self.assertIsNone(self._app.room_manager.get_active_room())

        ws.close()

    # ------------------------------------------------------------------
    # Checkpoint-on-close guard tests
    # ------------------------------------------------------------------

    @gen_test
    async def test_stop_edit_clean_room_does_not_checkpoint(self):
        """Last editor stops editing with a clean room — no checkpoint is written,
        and the room stays open (Phase 4 Step A: they may still be watching)."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Confirm the room starts clean (no Y.Doc mutations yet)
        room = self._app.room_manager.get_active_room()
        self.assertFalse(room._dirty)

        # Stop editing (last editor) with a clean room — no ROOM_CLOSED, since
        # this caller (now a viewer) is still in the room.
        await ws.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT", "DATA": {}}))
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        # No ScriptDraft record should exist
        with self._app.get_db().sessionmaker() as db_session:
            draft = db_session.scalar(
                select(ScriptDraft).where(ScriptDraft.revision_id == self.revision_id)
            )
            self.assertIsNone(draft)

        # Room is still open, with the caller still in it as a viewer.
        self.assertIsNotNone(self._app.room_manager.get_active_room())

        ws.close()

    @gen_test
    async def test_stop_edit_dirty_room_checkpoints_before_close(self):
        """Last editor stops editing with a dirty room — checkpoint IS written,
        but the room stays open (Phase 4 Step A: they may still be watching).

        Any Y.Doc mutation sets _dirty = True. STOP_SCRIPT_EDIT should
        checkpoint (creating a ScriptDraft) regardless.
        """
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Mutate the Y.Doc to mark it dirty
        room = self._app.room_manager.get_active_room()
        meta = room.doc.get("meta", type=pycrdt.Map)
        meta["dirty_marker"] = "unsaved"
        self.assertTrue(room._dirty)

        # Stop editing (last editor) with a dirty room — no ROOM_CLOSED, since
        # this caller (now a viewer) is still in the room.
        await ws.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT", "DATA": {}}))
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_REVISIONS (broadcast after checkpoint)
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        # A ScriptDraft record should have been created by the checkpoint
        with self._app.get_db().sessionmaker() as db_session:
            draft = db_session.scalar(
                select(ScriptDraft).where(ScriptDraft.revision_id == self.revision_id)
            )
            self.assertIsNotNone(draft)
            self.assertIsNotNone(draft.data_path)

        # Room is still open, with the caller still in it as a viewer.
        self.assertIsNotNone(self._app.room_manager.get_active_room())

        ws.close()

    # ------------------------------------------------------------------
    # Corrupt payload handling (Group F gap: F4)
    # ------------------------------------------------------------------

    @gen_test
    async def test_yjs_update_corrupt_payload_returns_collab_error(self):
        """A YJS_UPDATE whose apply_update raises returns COLLAB_ERROR, not a crash."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        room = self._app.room_manager.get_active_room()

        async def _raise_apply_update(_data):
            raise ValueError("Simulated corrupt Yjs payload")

        room.apply_update = _raise_apply_update

        await ws.write_message(
            json.dumps(
                {
                    "OP": "YJS_UPDATE",
                    "DATA": {"payload": base64.b64encode(b"garbage").decode("ascii")},
                }
            )
        )

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("COLLAB_ERROR", response_data["ACTION"])
        self.assertIn("error", response_data["DATA"])

        ws.close()

    @gen_test
    async def test_yjs_update_that_repairs_a_page_warns_only_the_sender(self):
        """A repaired page is broadcast to everyone (the Y.Doc fix itself), but
        the explanation of *why* goes only to whoever sent the corrupting update
        — a second, non-offending client must not see it at all, not even as a
        third message after the two it already expects."""
        ws = await self._join_collab_room()

        observer, _ = await self._connect_and_auth(self.admin_id)
        await observer.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await observer.read_message()  # YJS_SYNC
        await observer.read_message()  # ROOM_MEMBERS
        # Joining also fires ws_send_to_all(GET_SCRIPT_CONFIG_STATUS) (same as
        # _join_collab_room's own last read for an editor) — to every connected
        # client, observer included, since that broadcast isn't room-scoped.
        # Left undrained here, it would be the "extra" message the end of this
        # test looks for, a false positive unrelated to the warning it's testing.
        await observer.read_message()  # GET_SCRIPT_CONFIG_STATUS (from own join)
        await ws.read_message()  # ROOM_MEMBERS (observer joining)
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS (observer joining)

        room = self._app.room_manager.get_active_room()

        async def _fake_apply_update(_data):
            return b"fake-follow-up", [1]

        room.apply_update = _fake_apply_update

        await ws.write_message(
            json.dumps(
                {
                    "OP": "YJS_UPDATE",
                    "DATA": {
                        "payload": base64.b64encode(b"irrelevant").decode("ascii")
                    },
                }
            )
        )

        # The sender gets the explanation, naming the repaired page.
        msg, _ = await self._read_until(ws, action="COLLAB_WARNING")
        self.assertIn("page 1", msg["DATA"]["warning"])

        # The observer gets exactly the broadcast update (the YJS_UPDATE relay,
        # and the repair's own follow-up) — no COLLAB_WARNING about it, and
        # nothing else at all: a bug broadcasting the warning to everyone would
        # otherwise show up as a *third* message here, which asserting only on
        # the two expected ones would silently miss.
        for _ in range(2):
            msg, _ = await self._read_until(observer, op="NOOP")
            self.assertNotEqual("COLLAB_WARNING", msg["ACTION"])
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(observer.read_message(), timeout=0.5)

        ws.close()
        observer.close()

    async def _join_collab_room(self):
        ws, _ = await self._connect_and_auth(self.admin_id)
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join
        return ws

    @gen_test
    async def test_invalid_base64_is_logged_with_context(self):
        """Invalid base64 on YJS ops is logged with revision, never the payload."""
        ws = await self._join_collab_room()
        room = self._app.room_manager.get_active_room()
        bad = "not*base64*secret-marker"
        for op, level in (
            ("YJS_UPDATE", "WARNING"),
            ("YJS_SYNC", "WARNING"),
            ("YJS_AWARENESS", "DEBUG"),
        ):
            with self.assertLogs(get_logger(), level=level) as captured:
                await ws.write_message(
                    json.dumps({"OP": op, "DATA": {"payload": bad, "step": 1}})
                )
                for _ in range(100):
                    if any(f"Invalid base64 in {op}" in m for m in captured.output):
                        break
                    await asyncio.sleep(0.02)
            line = next(m for m in captured.output if f"Invalid base64 in {op}" in m)
            self.assertIn(f"revision {room.revision_id}", line)
            self.assertIn("127.0.0.1", line)
            self.assertNotIn("secret-marker", line)
        ws.close()

    @gen_test
    async def test_yjs_update_apply_failure_is_logged(self):
        """A failing YJS_UPDATE apply logs the exception with the revision."""
        ws = await self._join_collab_room()
        room = self._app.room_manager.get_active_room()

        async def _raise_apply_update(_data):
            raise ValueError("Simulated corrupt Yjs payload")

        room.apply_update = _raise_apply_update
        with self.assertLogs(get_logger(), level="ERROR") as captured:
            await ws.write_message(
                json.dumps(
                    {
                        "OP": "YJS_UPDATE",
                        "DATA": {"payload": base64.b64encode(b"x").decode("ascii")},
                    }
                )
            )
            await ws.read_message()  # COLLAB_ERROR
        self.assertTrue(
            any(
                f"YJS_UPDATE: Failed to apply update for revision {room.revision_id}"
                in m
                for m in captured.output
            )
        )
        ws.close()

    @gen_test
    async def test_yjs_sync_step2_corrupt_payload_returns_collab_error(self):
        """A YJS_SYNC step=2 whose apply_update raises returns COLLAB_ERROR."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        room = self._app.room_manager.get_active_room()

        async def _raise_apply_update(_data):
            raise ValueError("Simulated corrupt Yjs sync payload")

        room.apply_update = _raise_apply_update

        await ws.write_message(
            json.dumps(
                {
                    "OP": "YJS_SYNC",
                    "DATA": {
                        "step": 2,
                        "payload": base64.b64encode(b"garbage").decode("ascii"),
                    },
                }
            )
        )

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("COLLAB_ERROR", response_data["ACTION"])
        self.assertIn("error", response_data["DATA"])

        ws.close()

    @gen_test
    async def test_yjs_sync_step2_that_repairs_a_page_warns_the_sender(self):
        """Same warning as YJS_UPDATE's, on the step=2 path."""
        ws = await self._join_collab_room()

        room = self._app.room_manager.get_active_room()

        async def _fake_apply_update(_data):
            return b"fake-follow-up", [3]

        room.apply_update = _fake_apply_update

        await ws.write_message(
            json.dumps(
                {
                    "OP": "YJS_SYNC",
                    "DATA": {
                        "step": 2,
                        "payload": base64.b64encode(b"irrelevant").decode("ascii"),
                    },
                }
            )
        )

        msg, _ = await self._read_until(ws, action="COLLAB_WARNING")
        self.assertIn("page 3", msg["DATA"]["warning"])

        ws.close()

    @gen_test
    async def test_yjs_update_with_a_real_non_highest_page_corruption_warns_the_sender(
        self,
    ):
        """End-to-end with a genuine corrupting update (not a mocked apply_update
        return) — and specifically a *non-highest* page, the case the per-page
        generalization this warning depends on exists to cover. A client's own
        page is never the empty trailing one it never writes to, so corrupting a
        non-highest page is the realistic case, not an edge case."""
        ws = await self._join_collab_room()
        room = self._app.room_manager.get_active_room()
        pages = room.doc.get("pages", type=pycrdt.Map)
        pages["1"] = pycrdt.Array()
        pages["2"] = pycrdt.Array()  # the trailing page — stays untouched

        client = pycrdt.Doc()
        client.get("pages", type=pycrdt.Map)
        client.apply_update(room.get_sync_state())
        before = client.get_state()
        client.get("pages", type=pycrdt.Map)["1"] = "garbage"

        await ws.write_message(
            json.dumps(
                {
                    "OP": "YJS_UPDATE",
                    "DATA": {
                        "payload": base64.b64encode(client.get_update(before)).decode(
                            "ascii"
                        )
                    },
                }
            )
        )

        msg, _ = await self._read_until(ws, action="COLLAB_WARNING")
        self.assertIn("page 1", msg["DATA"]["warning"])
        self.assertIsInstance(room.doc.get("pages", type=pycrdt.Map)["1"], pycrdt.Array)
        # The real trailing page, never touched, is still exactly as it was.
        self.assertEqual(0, len(room.doc.get("pages", type=pycrdt.Map)["2"]))

        ws.close()


class TestLiveSessionGuards(_WSTestHelpers, DigiScriptTestCase):
    """Tests that live show sessions block collaborative editing operations."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            admin = User(username="admin", password="hashed", is_admin=True)
            session.add(admin)
            session.flush()
            self.admin_id = admin.id

            show, _script, revision = create_show_script_revision(session)
            self.show_id = show.id
            self.revision_id = revision.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        # These tests exercise the collaborative editor.
        self._app.digi_settings.settings["collaborative_script_editing"].set_value(True)

    def _set_live_session_active(self):
        """Create a ShowSession and mark show.current_session_id.

        :returns: The ShowSession ID created.
        """
        with self._app.get_db().sessionmaker() as session:
            show_session = ShowSession(
                show_id=self.show_id,
                script_revision_id=self.revision_id,
            )
            session.add(show_session)
            session.flush()
            show = session.get(Show, self.show_id)
            show.current_session_id = show_session.id
            session.commit()
            return show_session.id

    def test_show_session_active_gauge_follows_current_session(self):
        """``digiscript_show_session_active`` is 1 only while a session is live."""

        def active():
            return REGISTRY.get_sample_value("digiscript_show_session_active")

        # Apps from earlier tests may still be alive; look at this one only.
        with mock.patch.object(
            app_metrics, "_applications", weakref.WeakSet([self._app])
        ):
            self.assertEqual(0.0, active())
            self._set_live_session_active()
            self.assertEqual(1.0, active())
            with self._app.get_db().sessionmaker() as session:
                session.get(Show, self.show_id).current_session_id = None
                session.commit()
            self.assertEqual(0.0, active())

    @gen_test
    async def test_request_script_edit_blocked_by_live_session(self):
        """REQUEST_SCRIPT_EDIT is rejected while a live show session is running."""
        self._set_live_session_active()
        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("REQUEST_EDIT_FAILURE", response_data["ACTION"])
        self.assertIn("live session", response_data["DATA"]["reason"])

        ws.close()

    @gen_test
    async def test_request_script_cuts_blocked_by_live_session(self):
        """REQUEST_SCRIPT_CUTS is rejected while a live show session is running."""
        self._set_live_session_active()
        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("REQUEST_EDIT_FAILURE", response_data["ACTION"])
        self.assertIn("live session", response_data["DATA"]["reason"])

        ws.close()

    @gen_test
    async def test_join_script_room_blocked_by_live_session(self):
        """JOIN_SCRIPT_ROOM is rejected with COLLAB_ERROR while a live session is running."""
        self._set_live_session_active()
        ws, uuid = await self._connect_and_auth(self.admin_id)

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("COLLAB_ERROR", response_data["ACTION"])
        self.assertIn("live session", response_data["DATA"]["error"])

        ws.close()

    @gen_test
    async def test_save_script_draft_blocked_by_live_session(self):
        """SAVE_SCRIPT_DRAFT is rejected with SAVE_ERROR (not COLLAB_ERROR, #1483)
        while a live session is running."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room before activating the live session
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Activate live session now that we're in the room
        self._set_live_session_active()

        await ws.write_message(json.dumps({"OP": "SAVE_SCRIPT_DRAFT", "DATA": {}}))

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("SAVE_ERROR", response_data["ACTION"])
        self.assertIn("live session", response_data["DATA"]["error"])

        ws.close()

    @gen_test
    async def test_save_script_draft_rejects_with_save_error_not_collab_error(self):
        """_require_editor_write_access's rejection (#1483) is SAVE_ERROR for
        SAVE_SCRIPT_DRAFT specifically — DISCARD_SCRIPT_DRAFT, sharing the same
        helper, still gets the generic COLLAB_ERROR, confirming the
        differentiation is per-caller, not a change to the helper's default."""
        ws, uuid = await self._connect_and_auth(self.admin_id)
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # No longer an editor — the first check in _require_editor_write_access.
        with self._app.get_db().sessionmaker() as db_session:
            entry = db_session.get(Session, uuid)
            entry.is_editor = False
            db_session.commit()

        await ws.write_message(json.dumps({"OP": "SAVE_SCRIPT_DRAFT", "DATA": {}}))
        msg, _ = await self._read_until(ws, action="SAVE_ERROR")
        self.assertIn("permission", msg["DATA"]["error"].lower())

        await ws.write_message(json.dumps({"OP": "DISCARD_SCRIPT_DRAFT", "DATA": {}}))
        msg, _ = await self._read_until(ws, action="COLLAB_ERROR")
        self.assertIn("permission", msg["DATA"]["error"].lower())

        ws.close()

    @gen_test
    async def test_yjs_update_blocked_by_live_session(self):
        """YJS_UPDATE is rejected with COLLAB_ERROR while a live session is running."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room before activating the live session
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Activate live session now that we're in the room
        self._set_live_session_active()

        await ws.write_message(
            json.dumps(
                {
                    "OP": "YJS_UPDATE",
                    "DATA": {"payload": base64.b64encode(b"").decode("ascii")},
                }
            )
        )

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("COLLAB_ERROR", response_data["ACTION"])
        self.assertIn("live session", response_data["DATA"]["error"])

        ws.close()

    @gen_test
    async def test_yjs_sync_step2_blocked_by_live_session(self):
        """YJS_SYNC step=2 is rejected with COLLAB_ERROR while a live session is running."""
        ws, uuid = await self._connect_and_auth(self.admin_id)

        # Enter edit mode and join room before activating the live session
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS

        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await ws.read_message()  # YJS_SYNC
        await ws.read_message()  # ROOM_MEMBERS
        await ws.read_message()  # GET_SCRIPT_CONFIG_STATUS from join

        # Activate live session now that we're in the room
        self._set_live_session_active()

        await ws.write_message(
            json.dumps(
                {
                    "OP": "YJS_SYNC",
                    "DATA": {
                        "step": 2,
                        "payload": base64.b64encode(b"").decode("ascii"),
                    },
                }
            )
        )

        response = await ws.read_message()
        response_data = json.loads(response)
        self.assertEqual("NOOP", response_data["OP"])
        self.assertEqual("COLLAB_ERROR", response_data["ACTION"])
        self.assertIn("live session", response_data["DATA"]["error"])

        ws.close()


class _ReconnectTestBase(_WSTestHelpers, DigiScriptTestCase):
    """Reload / reconnect semantics for the WS session lifecycle (issue #1419, #1424).

    A browser reload closes the old socket and opens a new one that sends
    ``REFRESH_CLIENT`` with the old uuid. The two sides race: the old handler's
    ``on_close`` can run before *or* after the new handler's ``REFRESH_CLIENT``.
    Each test drives one ordering explicitly, using server-side sync points
    (waiting for the exact handler object to leave ``application.clients``)
    rather than relying on a message that ``on_close`` may or may not send.

    Reconnects mimic client's wire order: ``REFRESH_CLIENT`` then
    ``AUTHENTICATE`` then (after ``WS_AUTH_SUCCESS``) ``NEW_CLIENT``.

    Grace-window timers are stepped deterministically: the window is long
    (``LONG_GRACE``, never waited on) and a test that needs it to expire fires the
    timer through ``PendingDisconnects.fire``. Only the ``*_real_timer`` tests wait
    on wall-clock expiry, with ``SHORT_GRACE``.
    """

    LONG_GRACE = 30.0
    # Real-timer tests must finish a whole reconnect inside this window, so keep
    # it well clear of a slow CI runner's round-trip times.
    SHORT_GRACE = 3.0
    # Wall-clock waits for a SHORT_GRACE timer: the window plus generous headroom.
    TIMER_WAIT = SHORT_GRACE + 5.0

    def setUp(self):
        super().setUp()
        viewer_hash = self.io_loop.run_sync(
            lambda: PasswordService.hash_password("viewerpass")
        )
        with self._app.get_db().sessionmaker() as session:
            admin = User(username="admin", password="hashed", is_admin=True)
            session.add(admin)
            session.flush()
            self.admin_id = admin.id

            viewer = User(username="viewer", password=viewer_hash, is_admin=False)
            session.add(viewer)
            session.flush()
            self.viewer_id = viewer.id

            # A second write-capable user, for adopters that authenticate as
            # someone other than the uuid's owner.
            admin2 = User(username="admin2", password="hashed", is_admin=True)
            session.add(admin2)
            session.flush()
            self.admin2_id = admin2.id

            show, _script, revision = create_show_script_revision(session)
            self.show_id = show.id
            self.revision_id = revision.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self._app.digi_settings.settings["collaborative_script_editing"].set_value(True)
        self._set_grace(self.LONG_GRACE)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _holders(self, uuid):
        return [c for c in self._app.clients if c.internal_id == uuid]

    def _set_grace(self, seconds):
        """Set the reconnect grace window for this test's app instance.

        :param seconds: Grace window in seconds.
        """
        self._app.pending_disconnects.grace_seconds = seconds

    async def _fire(self, key):
        """Expire the grace-window timer under *key* now, asserting it was scheduled.

        :param key: Timer key (``disconnect_key`` /
            ``room_close_key``).
        """
        self.assertTrue(
            await self._app.pending_disconnects.fire(key),
            f"no grace-window timer was scheduled under {key}",
        )

    async def _drain(self, ws, timeout=0.3):
        """Collect every message that arrives on *ws* within *timeout*.

        Used for asserting that something was NOT sent. Only call it last on a
        connection, or accept that it consumes everything pending.

        :param ws: Client websocket connection.
        :param timeout: Quiet period in seconds that ends the drain.
        :returns: List of decoded messages.
        """
        messages = []
        while True:
            try:
                raw = await asyncio.wait_for(ws.read_message(), timeout)
            except asyncio.TimeoutError:
                return messages
            if raw is None:
                return messages
            messages.append(json.loads(raw))

    async def _actions(self, ws, timeout=0.3):
        """Return the ``ACTION`` of every message drained from *ws*."""
        return [m.get("ACTION") for m in await self._drain(ws, timeout)]

    def _token(self, user_id, **kwargs):
        return self._app.jwt_service.create_access_token(
            data={"user_id": user_id}, **kwargs
        )

    async def _authenticate(self, ws, token):
        """Send AUTHENTICATE with *token* and return the auth reply's ``OP``."""
        await ws.write_message(
            json.dumps({"OP": "AUTHENTICATE", "DATA": {"token": token}})
        )
        msg, _ = await self._read_until(ws, op=None, action=None)
        while msg["OP"] not in ("WS_AUTH_SUCCESS", "WS_AUTH_ERROR"):
            msg, _ = await self._read_until(ws)
        return msg["OP"]

    async def _barrier(self, ws, user_id):
        """Round-trip a message so every earlier message on *ws* is processed.

        Tornado runs a connection's ``on_message`` coroutines one at a time, so
        once the ``WS_AUTH_SUCCESS`` reply to a fresh ``AUTHENTICATE`` arrives,
        all previously sent messages on that connection have been handled.

        :param ws: Client websocket connection.
        :param user_id: User to (re-)authenticate as.
        """
        await ws.write_message(
            json.dumps({"OP": "AUTHENTICATE", "DATA": {"token": self._token(user_id)}})
        )
        await self._read_until(ws, op="WS_AUTH_SUCCESS")

    async def _refresh_only(self, old_uuid):
        """Open a connection and send REFRESH_CLIENT for *old_uuid*, without auth.

        :returns: Tuple of (websocket, placeholder uuid from SET_UUID).
        """
        ws, placeholder_uuid = await self._connect_and_auth()
        self.assertNotEqual(old_uuid, placeholder_uuid)
        handler = self._app.get_ws(placeholder_uuid)
        await ws.write_message(json.dumps({"OP": "REFRESH_CLIENT", "DATA": old_uuid}))
        # Wait until the server has processed the REFRESH_CLIENT (it resumed
        # old_uuid, or kept the placeholder because old_uuid's row had gone).
        deadline = asyncio.get_running_loop().time() + 3.0
        while not handler._resumed:
            if asyncio.get_running_loop().time() > deadline:
                self.fail("server did not process REFRESH_CLIENT in time")
            await asyncio.sleep(0.01)
        return ws, placeholder_uuid

    async def _reload(self, old_uuid, user_id, new_client=True):
        """Simulate the reloaded page reconnecting and resuming *old_uuid*.

        :param old_uuid: The uuid the page had before reloading.
        :param user_id: The user the page is logged in as.
        :param new_client: Send NEW_CLIENT after auth (the current client does;
            the retired Vue 2 client only did for a brand-new connection).
        :returns: The new client websocket connection.
        """
        ws, _ = await self._refresh_only(old_uuid)
        await ws.write_message(
            json.dumps({"OP": "AUTHENTICATE", "DATA": {"token": self._token(user_id)}})
        )
        await self._read_until(ws, op="WS_AUTH_SUCCESS")
        if new_client:
            await ws.write_message(json.dumps({"OP": "NEW_CLIENT", "DATA": {}}))
        await self._barrier(ws, user_id)
        return ws

    def _start_live_session(self, leader_uuid, user_id):
        """Create a live ShowSession led by *leader_uuid*.

        :param leader_uuid: Session internal_id that holds leadership.
        :param user_id: The user who started the show session.
        """
        with self._app.get_db().sessionmaker() as session:
            show_session = ShowSession(
                show_id=self.show_id,
                script_revision_id=self.revision_id,
                user_id=user_id,
                client_internal_id=leader_uuid,
            )
            session.add(show_session)
            session.flush()
            show = session.get(Show, self.show_id)
            show.current_session_id = show_session.id
            session.commit()

    def _live_session_state(self):
        """Return ``(client_internal_id, last_client_internal_id)`` of the live session."""
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            show_session = session.get(ShowSession, show.current_session_id)
            return (
                show_session.client_internal_id,
                show_session.last_client_internal_id,
            )

    def _session_row(self, uuid):
        """Return ``(is_editor, is_cutting, user_id)`` for *uuid*, or None if absent."""
        with self._app.get_db().sessionmaker() as session:
            row = session.get(Session, uuid)
            if row is None:
                return None
            return bool(row.is_editor), bool(row.is_cutting), row.user_id

    async def _editor_and_observer(self):
        """An admin editor connection plus a viewer observer connection."""
        ws, uuid = await self._connect_and_auth(self.admin_id)
        observer, _ = await self._connect_and_auth(self.viewer_id)
        await self._become_editor(ws, observer)
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid))
        return ws, uuid, observer

    async def _post(self, path, body, token=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return await self.http_client.fetch(
            HTTPRequest(
                self.get_url(path),
                method="POST",
                body=json.dumps(body),
                headers=headers,
            ),
            raise_error=False,
        )


class TestWSReconnectReclaim(_ReconnectTestBase):
    """Reload / reconnect semantics for the WS session lifecycle (issue #1419, #1424).

    See :class:`_ReconnectTestBase` for the sync points and timer handling.
    """

    # ------------------------------------------------------------------
    # Reload where the old socket's on_close runs first: edit/cut flags
    # ------------------------------------------------------------------

    @gen_test
    async def test_refresh_client_after_stale_close_keeps_is_editor(self):
        """on_close runs first, then REFRESH_CLIENT resumes the uuid as an editor.

        Originally ``test_refresh_client_after_stale_close_loses_is_editor``
        (expectedFailure, commit 4069c74). Adapted: it used on_close's immediate
        GET_SCRIPT_CONFIG_STATUS broadcast as the "on_close has run" signal, which
        a grace window deliberately no longer sends; it now waits on the handler.
        """
        ws1, uuid1, observer = await self._editor_and_observer()

        await self._close_and_wait(ws1, self._app.get_ws(uuid1))
        ws2 = await self._reload(uuid1, self.admin_id)

        row = self._session_row(uuid1)
        self.assertIsNotNone(row, "resumed row for uuid1 is missing")
        self.assertTrue(
            row[0],
            "is_editor did not survive a real reload -- on_close's "
            "unconditional delete raced ahead of REFRESH_CLIENT",
        )
        self.assertIsNotNone(self._app.get_ws(uuid1))
        self.assertFalse(
            self._app.pending_disconnects.is_pending(uuid1),
            "authenticating as the owner should have cancelled the grace deadline",
        )

        observer.close()
        ws2.close()

    @gen_test
    async def test_reload_keeps_is_cutting(self):
        """A reload while in cuts mode keeps is_cutting (on_close first)."""
        ws1, uuid1 = await self._connect_and_auth(self.admin_id)
        observer, _ = await self._connect_and_auth(self.viewer_id)
        await ws1.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))
        await self._read_until(ws1, action="GET_SCRIPT_CONFIG_STATUS")
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")

        await self._close_and_wait(ws1, self._app.get_ws(uuid1))
        ws2 = await self._reload(uuid1, self.admin_id)

        row = self._session_row(uuid1)
        self.assertIsNotNone(row, "resumed row for uuid1 is missing")
        self.assertTrue(row[1], "is_cutting did not survive a reload")
        # Nobody was told the cut lock was released, because it never was.
        self.assertNotIn("GET_SCRIPT_CONFIG_STATUS", await self._actions(observer))

        observer.close()
        ws2.close()

    # ------------------------------------------------------------------
    # Reload where REFRESH_CLIENT runs before the stale socket's on_close
    # ------------------------------------------------------------------

    @gen_test
    async def test_refresh_client_before_stale_close_keeps_is_editor(self):
        """REFRESH_CLIENT resumes uuid1 BEFORE the old socket's on_close runs.

        Originally ``test_refresh_client_before_stale_close_loses_is_editor``
        (expectedFailure, commit 4069c74). Adapted: the stale close is detected by
        waiting on the old handler object, since a correct fix sends no
        GET_SCRIPT_CONFIG_STATUS for it, and instead of relying on a zero grace
        window it asserts that the stale close scheduled no finalisation at all.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        stale_handler = self._app.get_ws(uuid1)

        # ws2 resumes uuid1 while ws1 is still open server-side.
        ws2 = await self._reload(uuid1, self.admin_id)
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))

        # Now the stale ws1 finally closes server-side.
        await self._close_and_wait(ws1, stale_handler)
        await self._barrier(ws2, self.admin_id)

        self.assertFalse(
            self._app.pending_disconnects.is_pending(uuid1),
            "the stale close scheduled finalisation of a row a live handler owns",
        )
        row = self._session_row(uuid1)
        self.assertIsNotNone(
            row,
            "stale ws1's on_close deleted the live, just-resumed uuid1 "
            "row instead of leaving it alone",
        )
        self.assertTrue(row[0])
        self.assertNotIn(
            "GET_SCRIPT_CONFIG_STATUS",
            await self._actions(observer),
            "the stale close announced an edit-lock release that did not happen",
        )

        observer.close()
        ws2.close()

    # ------------------------------------------------------------------
    # Live-show leader reloading a single tab
    # ------------------------------------------------------------------

    @gen_test
    async def test_leader_reload_keeps_leadership_close_first(self):
        """Leader's on_close runs first; the reload resumes leadership silently.

        On the pre-fix code the final holder is also correct (on_close records
        last_client_internal_id and REFRESH_CLIENT reclaims it), but only after
        broadcasting NO_LEADER to every follower mid-reload. The grace window
        must hold leadership instead, so followers never see NO_LEADER.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        # Held during the window.
        self.assertEqual(uuid_l, self._live_session_state()[0])

        ws_l2 = await self._reload(uuid_l, self.admin_id)

        self.assertEqual(uuid_l, self._live_session_state()[0])
        self.assertNotIn("NO_LEADER", await self._actions(follower))

        follower.close()
        ws_l2.close()

    @gen_test
    async def test_leader_reload_keeps_leadership_refresh_first(self):
        """REFRESH_CLIENT resumes the leader uuid before the stale on_close runs."""
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        stale_handler = self._app.get_ws(uuid_l)

        ws_l2 = await self._reload(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, stale_handler)
        await self._barrier(ws_l2, self.admin_id)

        self.assertFalse(self._app.pending_disconnects.is_pending(uuid_l))
        self.assertIsNotNone(self._session_row(uuid_l), "leader row was deleted")
        self.assertEqual(uuid_l, self._live_session_state()[0])
        self.assertNotIn("NO_LEADER", await self._actions(follower))

        follower.close()
        ws_l2.close()

    # ------------------------------------------------------------------
    # Two tabs of the leader's user, both reloading (#1424)
    # ------------------------------------------------------------------

    async def _two_tab_reload(self, leader_closes_first):
        """Run the #1424 two-tab reload scenario and assert the leader survives.

        Both tabs belong to the same user. The follower reconnects first, the
        adversarial order: its NEW_CLIENT / REFRESH_CLIENT gets the first chance
        to take leadership.

        :param leader_closes_first: Which old socket's on_close runs first.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_f, uuid_f = await self._connect_and_auth(self.admin_id)
        observer, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        h_l = self._app.get_ws(uuid_l)
        h_f = self._app.get_ws(uuid_f)

        if leader_closes_first:
            await self._close_and_wait(ws_l, h_l)
            await self._close_and_wait(ws_f, h_f)
        else:
            await self._close_and_wait(ws_f, h_f)
            await self._close_and_wait(ws_l, h_l)

        ws_f2 = await self._reload(uuid_f, self.admin_id)
        ws_l2 = await self._reload(uuid_l, self.admin_id)

        self.assertEqual(
            uuid_l,
            self._live_session_state()[0],
            "the original leader tab did not end up leader after both tabs reloaded",
        )
        self.assertNotIn(
            "ELECTED_LEADER",
            await self._actions(ws_f2),
            "the follower tab was told it was leader",
        )
        self.assertNotIn("NO_LEADER", await self._actions(observer))

        observer.close()
        ws_f2.close()
        ws_l2.close()

    @gen_test
    async def test_two_tab_reload_original_leader_wins_leader_closes_first(self):
        """#1424: leader's socket closes first, then the follower tab's."""
        await self._two_tab_reload(leader_closes_first=True)

    @gen_test
    async def test_two_tab_reload_original_leader_wins_follower_closes_first(self):
        """#1424: follower tab's socket closes first, then the leader's."""
        await self._two_tab_reload(leader_closes_first=False)

    # ------------------------------------------------------------------
    # Genuine disconnects (no reconnect): held through the window, then
    # released / re-elected
    # ------------------------------------------------------------------

    @gen_test(timeout=25)
    async def test_genuine_disconnect_holds_then_releases_edit_lock_real_timer(self):
        """The edit lock is held through the window, then released and announced.

        Runs on a real (wall-clock) timer, to cover the IOLoop scheduling path.
        """
        self._set_grace(self.SHORT_GRACE)
        ws1, uuid1, observer = await self._editor_and_observer()

        await self._close_and_wait(ws1, self._app.get_ws(uuid1))
        self.assertEqual(
            (True, False, self.admin_id),
            self._session_row(uuid1),
            "the edit lock was released before the reconnect grace window expired",
        )

        await self._read_until(
            observer, action="GET_SCRIPT_CONFIG_STATUS", timeout=self.TIMER_WAIT
        )
        self.assertIsNone(self._session_row(uuid1))
        self.assertFalse(self._app.pending_disconnects.is_pending(uuid1))

        observer.close()

    @gen_test
    async def test_genuine_disconnect_holds_then_elects_leader(self):
        """Leadership is held through the window, then passes to a live same-user tab."""
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_f, uuid_f = await self._connect_and_auth(self.admin_id)
        self._start_live_session(uuid_l, self.admin_id)

        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        self.assertEqual(
            uuid_l,
            self._live_session_state()[0],
            "leadership moved before the reconnect grace window expired",
        )

        await self._fire(disconnect_key(uuid_l))
        await self._read_until(ws_f, action="ELECTED_LEADER")
        self.assertEqual((uuid_f, None), self._live_session_state())
        self.assertIsNone(self._session_row(uuid_l))

        ws_f.close()

    @gen_test
    async def test_genuine_disconnect_holds_then_no_leader(self):
        """With no other same-user tab, NO_LEADER is sent once the window expires."""
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        self.assertEqual(
            uuid_l,
            self._live_session_state()[0],
            "leadership was dropped before the reconnect grace window expired",
        )

        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")
        self.assertEqual((None, uuid_l), self._live_session_state())

        follower.close()

    @gen_test
    async def test_election_skips_disconnected_same_user_tab(self):
        """Election never promotes a same-user tab that has itself disconnected.

        The leader's window expires while the other tab is closed and still
        inside its own window (possibly mid-reload). That tab is not a candidate:
        on_close removed it from ``application.clients`` before its uuid became
        pending. (The ``is_pending`` check inside election is only a defensive
        backstop for that invariant and is not what this test exercises.)
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_f, uuid_f = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        await self._close_and_wait(ws_f, self._app.get_ws(uuid_f))
        self.assertTrue(self._app.pending_disconnects.is_pending(uuid_f))

        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")
        self.assertEqual((None, uuid_l), self._live_session_state())

        follower.close()

    @gen_test
    async def test_election_prefers_earliest_connected_candidate(self):
        """With two eligible live same-user tabs, the earlier connection wins."""
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_a, uuid_a = await self._connect_and_auth(self.admin_id)
        ws_b, uuid_b = await self._connect_and_auth(self.admin_id)
        self._start_live_session(uuid_l, self.admin_id)

        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        await self._fire(disconnect_key(uuid_l))

        await self._read_until(ws_a, action="ELECTED_LEADER")
        self.assertEqual((uuid_a, None), self._live_session_state())
        self.assertNotIn("ELECTED_LEADER", await self._actions(ws_b))

        ws_a.close()
        ws_b.close()

    async def _departed_editor_leader(self):
        """An editor that also leads the show disconnects; returns (uuid, follower)."""
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        await self._become_editor(ws_l, follower)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        return uuid_l, follower

    @gen_test
    async def test_finalise_retries_when_commit_fails(self):
        """A failed row delete neither announces a release nor elects; it retries."""
        uuid_l, follower = await self._departed_editor_leader()

        with mock.patch(
            "utils.web.ws_session_lifecycle._delete_session_row",
            side_effect=RuntimeError("database is locked"),
        ):
            await self._fire(disconnect_key(uuid_l))

        self.assertEqual((True, False, self.admin_id), self._session_row(uuid_l))
        self.assertEqual(uuid_l, self._live_session_state()[0])
        self.assertTrue(
            self._app.pending_disconnects.is_pending(uuid_l), "no retry was scheduled"
        )

        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")
        self.assertIsNone(self._session_row(uuid_l))

        follower.close()

    @gen_test
    async def test_finalise_exhausted_releases_without_deleting_and_says_so(self):
        """When every delete attempt fails, the lock and leadership are still
        released (without deleting the row) and an explicit error is logged.
        """
        uuid_l, follower = await self._departed_editor_leader()

        with mock.patch(
            "utils.web.ws_session_lifecycle._delete_session_row",
            side_effect=RuntimeError("database is locked"),
        ):
            with self.assertLogs(get_logger(), level="ERROR") as logs:
                for _ in range(FINALISE_ATTEMPTS):
                    await self._fire(disconnect_key(uuid_l))

        self.assertFalse(self._app.pending_disconnects.is_pending(uuid_l))
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid_l))
        self.assertEqual((None, uuid_l), self._live_session_state())
        _, skipped = await self._read_until(follower, action="NO_LEADER")
        self.assertIn("GET_SCRIPT_CONFIG_STATUS", [m.get("ACTION") for m in skipped])
        giving_up = [line for line in logs.output if "Giving up" in line]
        self.assertEqual(1, len(giving_up))
        self.assertIn("edit=True", giving_up[0])
        self.assertIn("leader=True", giving_up[0])

        follower.close()

    @gen_test
    async def test_failed_election_commit_still_tells_followers(self):
        """If the election itself cannot commit, followers still get NO_LEADER."""
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))

        with mock.patch(
            "utils.web.ws_session_lifecycle._pick_next_leader",
            side_effect=RuntimeError("database is locked"),
        ):
            await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")
        await self._read_until(follower, action="GET_SHOW_SESSION_DATA")

        follower.close()

    # ------------------------------------------------------------------
    # Leadership coming back after the window has expired
    # ------------------------------------------------------------------

    async def _expired_leader(self):
        """Leader disconnects for good; returns (uuid, follower connection)."""
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")
        self.assertEqual((None, uuid_l), self._live_session_state())
        return uuid_l, follower

    @gen_test
    async def test_late_reload_by_leader_reclaims_leadership(self):
        """The departed leader reclaims leadership once it authenticates again.

        Its row was deleted at the deadline, so the reloaded tab keeps its own
        fresh uuid (REASSIGN_UUID) and reclaims leadership under that uuid, because
        it presented the departed leader's uuid.
        """
        uuid_l, follower = await self._expired_leader()

        ws_l2, placeholder = await self._refresh_only(uuid_l)
        msg, _ = await self._read_until(ws_l2, op="REASSIGN_UUID")
        self.assertEqual(placeholder, msg["DATA"])
        # Not before auth: REFRESH_CLIENT alone proves nothing.
        self.assertEqual((None, uuid_l), self._live_session_state())

        await ws_l2.write_message(
            json.dumps(
                {"OP": "AUTHENTICATE", "DATA": {"token": self._token(self.admin_id)}}
            )
        )
        await self._read_until(ws_l2, action="ELECTED_LEADER")
        self.assertEqual((placeholder, None), self._live_session_state())

        follower.close()
        ws_l2.close()

    @gen_test
    async def test_late_reload_legacy_order_reclaims_leadership(self):
        """The retired Vue 2 client never sent NEW_CLIENT on a refresh; reclaim still works."""
        uuid_l, follower = await self._expired_leader()
        ws_l2 = await self._reload(uuid_l, self.admin_id, new_client=False)
        leader = self._live_session_state()
        self.assertIsNotNone(leader[0])
        self.assertIsNone(leader[1])
        self.assertEqual(self.admin_id, self._session_row(leader[0])[2])
        follower.close()
        ws_l2.close()

    @gen_test
    async def test_late_reload_of_leader_uuid_by_other_user_does_not_reclaim(self):
        """Presenting the departed leader's uuid as a different user claims nothing."""
        uuid_l, follower = await self._expired_leader()
        ws_x = await self._reload(uuid_l, self.viewer_id)
        self.assertEqual((None, uuid_l), self._live_session_state())
        self.assertNotIn("ELECTED_LEADER", await self._actions(ws_x))
        follower.close()
        ws_x.close()

    @gen_test
    async def test_late_unauthenticated_reload_of_leader_uuid_does_not_reclaim(self):
        """An unauthenticated REFRESH_CLIENT of the departed leader's uuid claims nothing."""
        uuid_l, follower = await self._expired_leader()
        ws_x, _ = await self._refresh_only(uuid_l)
        self.assertNotIn("ELECTED_LEADER", await self._actions(ws_x))
        self.assertEqual((None, uuid_l), self._live_session_state())
        follower.close()
        ws_x.close()

    @gen_test
    async def test_late_reload_of_non_leader_uuid_does_not_reclaim(self):
        """A same-user tab that was never the leader does not take leadership back
        through the reclaim path (legacy wire order, so NEW_CLIENT plays no part).
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_f, uuid_f = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_f, self._app.get_ws(uuid_f))
        await self._fire(disconnect_key(uuid_f))
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")

        ws_f2 = await self._reload(uuid_f, self.admin_id, new_client=False)
        self.assertEqual((None, uuid_l), self._live_session_state())

        follower.close()
        ws_f2.close()

    @gen_test
    async def test_late_reload_reclaims_only_if_no_one_else_leads(self):
        """After the window expires, a returning leader cannot steal leadership
        from a tab that NEW_CLIENT legitimately promoted in the meantime.
        """
        uuid_l, follower = await self._expired_leader()

        # A brand-new tab of the same user connects and claims leadership.
        ws_new, uuid_new = await self._connect_and_auth(self.admin_id)
        await ws_new.write_message(json.dumps({"OP": "NEW_CLIENT", "DATA": {}}))
        await self._read_until(ws_new, action="ELECTED_LEADER")
        self.assertEqual((uuid_new, None), self._live_session_state())

        # The old leader's page finally comes back.
        ws_l2 = await self._reload(uuid_l, self.admin_id)
        self.assertEqual(uuid_new, self._live_session_state()[0])

        follower.close()
        ws_new.close()
        ws_l2.close()

    # ------------------------------------------------------------------
    # A resumed uuid's privileges wait for its owner; otherwise the
    # original deadline releases them
    # ------------------------------------------------------------------

    async def _expired_token_reload_releases_at_deadline(self, send_auth):
        """The owner's page reloads but can't authenticate: the lock holds until
        the original deadline and is then released, and the row is kept for the
        still-connected (unauthenticated) page.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))
        original = self._app.pending_disconnects.deadline(disconnect_key(uuid1))

        ws2, _ = await self._refresh_only(uuid1)
        await send_auth(ws2)

        # Nothing changes before the deadline, and the deadline is unchanged.
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))
        self.assertEqual(
            original, self._app.pending_disconnects.deadline(disconnect_key(uuid1))
        )

        await self._fire(disconnect_key(uuid1))
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid1))

        observer.close()
        ws2.close()

    @gen_test
    async def test_reload_with_expired_token_releases_lock_at_deadline(self):
        """Round-1 expired-token reload, now resolved by the original deadline."""

        async def _expired(ws):
            token = self._token(self.admin_id, expires_delta=timedelta(seconds=-10))
            self.assertEqual("WS_AUTH_ERROR", await self._authenticate(ws, token))

        await self._expired_token_reload_releases_at_deadline(_expired)

    @gen_test
    async def test_reload_authenticating_without_token_releases_lock_at_deadline(
        self,
    ):
        async def _no_token(ws):
            await ws.write_message(json.dumps({"OP": "AUTHENTICATE", "DATA": {}}))
            await self._read_until(ws, op="WS_AUTH_ERROR")

        await self._expired_token_reload_releases_at_deadline(_no_token)

    @gen_test
    async def test_reload_that_never_authenticates_releases_lock_at_deadline(self):
        """E.g. a logged-out page: it never sends AUTHENTICATE at all."""

        async def _nothing(ws):
            await asyncio.sleep(0.05)

        await self._expired_token_reload_releases_at_deadline(_nothing)

    @gen_test
    async def test_other_user_reload_in_window_is_moved_away_then_row_released(
        self,
    ):
        """A different user presenting a departed editor's uuid inside its window
        is moved to a fresh uuid and gets none of its privileges; the owner's
        lock is untouched until the deadline, which then releases it and deletes
        the row (nobody holds it any more). The row never changes owner.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))

        ws2 = await self._reload(uuid1, self.viewer_id)
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))
        self.assertEqual([], self._holders(uuid1))
        self.assertNotIn("GET_SCRIPT_CONFIG_STATUS", await self._actions(observer))

        await self._fire(disconnect_key(uuid1))
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")
        self.assertIsNone(self._session_row(uuid1))

        observer.close()
        ws2.close()

    @gen_test
    async def test_browser_switching_user_after_failed_logout_gets_fresh_uuid(self):
        """The real "browser switches user" case: logout 401s (expired token), so
        the row keeps its owner; REST login as someone else must not attach to it
        (it is owned); the same socket's WS AUTHENTICATE as the new user moves the
        tab to a fresh uuid of its own (REASSIGN_UUID), and the old owner's row
        goes through its normal grace deadline, which releases the lock.
        """
        ws1, uuid1, observer = await self._editor_and_observer()

        expired = self._token(self.admin_id, expires_delta=timedelta(seconds=-10))
        response = await self._post(
            "/api/v1/auth/logout", {"session_id": uuid1}, expired
        )
        self.assertEqual(401, response.code)
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))

        response = await self._post(
            "/api/v1/auth/login",
            {"username": "viewer", "password": "viewerpass", "session_id": uuid1},
        )
        self.assertEqual(200, response.code)
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))

        handler = self._app.get_ws(uuid1)
        await ws1.write_message(
            json.dumps(
                {"OP": "AUTHENTICATE", "DATA": {"token": self._token(self.viewer_id)}}
            )
        )
        _, seen = await self._read_until(ws1, op="WS_AUTH_SUCCESS")
        reassign = [m["DATA"] for m in seen if m.get("OP") == "REASSIGN_UUID"]
        self.assertEqual([handler.internal_id], reassign)
        self.assertEqual((False, False, self.viewer_id), self._session_row(reassign[0]))
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))

        await self._fire(disconnect_key(uuid1))
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")
        self.assertIsNone(self._session_row(uuid1))

        observer.close()
        ws1.close()

    @gen_test
    async def test_browser_switching_user_hands_leadership_on(self):
        """The leadership half of a user switch: the show's leader tab
        re-authenticates as a different user, so it moves to a fresh uuid and,
        at the old uuid's grace deadline, leadership moves on.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_a, uuid_a = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        self.assertEqual(
            "WS_AUTH_SUCCESS",
            await self._authenticate(ws_l, self._token(self.viewer_id)),
        )
        self.assertEqual([], self._holders(uuid_l))
        await self._fire(disconnect_key(uuid_l))
        await self._read_until(ws_a, action="ELECTED_LEADER")
        await self._read_until(follower, action="GET_SHOW_SESSION_DATA")
        self.assertEqual((uuid_a, None), self._live_session_state())

        follower.close()
        ws_a.close()
        ws_l.close()

    @gen_test
    async def test_other_user_resuming_leader_uuid_hands_leadership_on(self):
        """A different user who resumes the leader's uuid in the window does not
        lead. At the deadline, leadership passes to a live tab of the show's user.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_a, uuid_a = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))

        ws_x = await self._reload(uuid_l, self.viewer_id)
        self.assertEqual(uuid_l, self._live_session_state()[0])

        await self._fire(disconnect_key(uuid_l))
        await self._read_until(ws_a, action="ELECTED_LEADER")
        await self._read_until(follower, action="GET_SHOW_SESSION_DATA")
        self.assertEqual((uuid_a, None), self._live_session_state())

        follower.close()
        ws_a.close()
        ws_x.close()

    @gen_test
    async def test_unauthenticated_leader_uuid_cannot_drive_and_expires(self):
        """A socket that presents the departed leader's uuid can't drive the show;
        the original deadline then releases leadership (NO_LEADER here).
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))

        ws_x, _ = await self._refresh_only(uuid_l)
        await ws_x.write_message(
            json.dumps(
                {"OP": "SCRIPT_SCROLL", "DATA": {"current_line": "page_9_line_9"}}
            )
        )
        await asyncio.sleep(0.05)
        self.assertNotIn("SCRIPT_SCROLL", await self._actions(follower))

        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")
        await self._read_until(follower, action="GET_SHOW_SESSION_DATA")
        self.assertEqual((None, uuid_l), self._live_session_state())

        follower.close()
        ws_x.close()

    @gen_test
    async def test_owner_authenticating_after_deadline_reclaims_leadership_only(self):
        """The deadline passes while the owner's reloaded page is still
        unauthenticated: its lock and leadership are released. When it then
        authenticates it reclaims leadership (nobody else took it) but not the
        edit lock.
        """
        ws1, uuid1, follower = await self._editor_and_observer()
        self._start_live_session(uuid1, self.admin_id)
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))

        ws2, _ = await self._refresh_only(uuid1)
        await self._fire(disconnect_key(uuid1))
        await self._read_until(follower, action="NO_LEADER")
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid1))

        await ws2.write_message(
            json.dumps(
                {"OP": "AUTHENTICATE", "DATA": {"token": self._token(self.admin_id)}}
            )
        )
        _, skipped = await self._read_until(ws2, op="WS_AUTH_SUCCESS")
        self.assertIn("ELECTED_LEADER", [m.get("ACTION") for m in skipped])
        self.assertEqual((uuid1, None), self._live_session_state())
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid1))

        follower.close()
        ws2.close()

    @gen_test
    async def test_resumed_tab_closing_before_auth_keeps_original_deadline(self):
        """A reloaded page that closes before authenticating neither cancels nor
        restarts the deadline; the row is deleted when it expires.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))
        original = self._app.pending_disconnects.deadline(disconnect_key(uuid1))

        ws2, _ = await self._refresh_only(uuid1)
        await self._close_and_wait(ws2, self._app.get_ws(uuid1))
        self.assertEqual(
            original, self._app.pending_disconnects.deadline(disconnect_key(uuid1))
        )

        await self._fire(disconnect_key(uuid1))
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")
        self.assertIsNone(self._session_row(uuid1))

        observer.close()

    @gen_test
    async def test_refresh_on_authenticated_socket_as_owner_confirms_at_once(self):
        """REFRESH_CLIENT on a socket that already authenticated as the owner
        settles ownership immediately: the deadline is cancelled, the lock kept.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))

        ws2, _ = await self._connect_and_auth(self.admin_id)
        await ws2.write_message(json.dumps({"OP": "REFRESH_CLIENT", "DATA": uuid1}))
        await self._barrier(ws2, self.admin_id)

        self.assertFalse(self._app.pending_disconnects.is_pending(uuid1))
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))

        observer.close()
        ws2.close()

    @gen_test
    async def test_refresh_on_authenticated_socket_as_other_user_gets_nothing(self):
        """The same, authenticated as someone else: nothing is granted or released
        inside the window.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))

        ws2, _ = await self._connect_and_auth(self.admin2_id)
        await ws2.write_message(json.dumps({"OP": "REFRESH_CLIENT", "DATA": uuid1}))
        await asyncio.sleep(0.05)

        self.assertTrue(self._app.pending_disconnects.is_pending(uuid1))
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))
        await ws2.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT", "DATA": {}}))
        await self._read_until(ws2, action="GET_SCRIPT_CONFIG_STATUS")
        self.assertEqual(
            (True, False, self.admin_id),
            self._session_row(uuid1),
            "a non-owner was able to clear the owner's lock with STOP_SCRIPT_EDIT",
        )

        observer.close()
        ws2.close()

    # ------------------------------------------------------------------
    # Logout
    # ------------------------------------------------------------------

    @gen_test
    async def test_logout_releases_edit_lock_and_leadership(self):
        """Logging out releases the client's edit lock and leadership and says so."""
        ws1, uuid1, observer = await self._editor_and_observer()
        self._start_live_session(uuid1, self.admin_id)

        response = await self._post(
            "/api/v1/auth/logout", {"session_id": uuid1}, self._token(self.admin_id)
        )
        self.assertEqual(200, response.code)

        # Released; the row keeps its owner (a different user logging in on
        # this tab is moved to a fresh uuid rather than inheriting it).
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid1))
        _, skipped = await self._read_until(observer, action="NO_LEADER")
        self.assertIn("GET_SCRIPT_CONFIG_STATUS", [m.get("ACTION") for m in skipped])
        await self._read_until(observer, action="GET_SHOW_SESSION_DATA")
        self.assertEqual((None, uuid1), self._live_session_state())

        observer.close()
        ws1.close()

    @gen_test
    async def test_logout_ignores_another_users_session(self):
        """Logout can't be used to strip another user's lock."""
        ws1, uuid1, observer = await self._editor_and_observer()

        response = await self._post(
            "/api/v1/auth/logout", {"session_id": uuid1}, self._token(self.viewer_id)
        )
        self.assertEqual(200, response.code)
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))

        observer.close()
        ws1.close()

    # ------------------------------------------------------------------
    # REFRESH_CLIENT payload handling
    # ------------------------------------------------------------------

    @gen_test
    async def test_invalid_refresh_payloads_are_ignored(self):
        """``null``, ``""`` and ``123`` leave the connection on its own uuid."""
        ws, placeholder = await self._connect_and_auth(self.admin_id)
        for payload in (None, "", 123):
            await ws.write_message(
                json.dumps({"OP": "REFRESH_CLIENT", "DATA": payload})
            )
        await self._barrier(ws, self.admin_id)

        self.assertIsNotNone(self._session_row(placeholder))
        self.assertIsNotNone(self._app.get_ws(placeholder))
        ws.close()

    @gen_test
    async def test_second_refresh_on_a_connection_is_ignored(self):
        """A repeated REFRESH_CLIENT must not delete the resumed (leader) row."""
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        ws2 = await self._reload(uuid_l, self.admin_id)

        await ws2.write_message(
            json.dumps({"OP": "REFRESH_CLIENT", "DATA": "some-other-uuid"})
        )
        await self._barrier(ws2, self.admin_id)

        self.assertIsNotNone(self._session_row(uuid_l))
        self.assertIsNone(self._session_row("some-other-uuid"))
        self.assertEqual(uuid_l, self._live_session_state()[0])
        self.assertIsNotNone(self._app.get_ws(uuid_l))
        ws2.close()

    # ------------------------------------------------------------------
    # Collaborative editing room across a reload
    # ------------------------------------------------------------------

    @gen_test
    async def test_editor_reload_rejoin_within_grace_keeps_room_open(self):
        """The last editor reloading and rejoining in the window keeps the room.

        Viewers must not get ROOM_CLOSED and the room is not torn down and rebuilt.
        """
        ws_e, uuid_e, ws_v, uuid_v, room = await self._editor_viewer_in_room()

        await self._close_and_wait(ws_e, self._app.get_ws(uuid_e))
        self.assertIs(room, self._app.room_manager.get_active_room())

        ws_e2 = await self._reload(uuid_e, self.admin_id)
        await self._join_room(ws_e2)
        self.assertEqual("editor", room.clients.get(self._app.get_ws(uuid_e)))

        # Expire the (uncancelled) deferred room check.
        await self._fire(room_close_key(room.revision_id))

        self.assertIs(room, self._app.room_manager.get_active_room())
        self.assertNotIn("ROOM_CLOSED", await self._actions(ws_v))

        ws_v.close()
        ws_e2.close()

    @gen_test(timeout=25)
    async def test_second_reload_within_window_supersedes_room_close_timer_real_timer(
        self,
    ):
        """Reloading twice inside the window replaces the first room-close timer.

        On real timers: the first departure's timer would fire at t0 + grace, but
        the second departure (at about t0 + grace/2) replaced it, so at
        t0 + grace + margin the close has not run and the room is still open.
        It then closes at the second departure's deadline, exactly once.
        """
        grace = self.SHORT_GRACE
        self._set_grace(grace)
        ws_e, uuid_e, ws_v, uuid_v, room = await self._editor_viewer_in_room()
        # Phase 4 Step A: the room only closes once everyone has left it — this
        # test is about the editor's own grace-timer debounce mechanics, not
        # about a viewer's presence, so have the viewer leave up front (room.
        # is_empty must become true once the editor's final departure's grace
        # window expires, or nothing below would ever actually close).
        await self._close_and_wait(ws_v, self._app.get_ws(uuid_v))
        calls = []
        real_close = ws_session_lifecycle.close_room_if_editorless

        async def _spy(app, target_room):
            calls.append(asyncio.get_running_loop().time())
            await real_close(app, target_room)

        with mock.patch.object(ws_session_lifecycle, "close_room_if_editorless", _spy):
            await self._close_and_wait(ws_e, self._app.get_ws(uuid_e))
            first_departure = asyncio.get_running_loop().time()

            ws_e2 = await self._reload(uuid_e, self.admin_id)
            await self._join_room(ws_e2)
            await asyncio.sleep(
                max(
                    0.0, first_departure + grace / 2 - asyncio.get_running_loop().time()
                )
            )
            await self._close_and_wait(ws_e2, self._app.get_ws(uuid_e))

            await asyncio.sleep(
                max(
                    0.0,
                    first_departure + grace + 0.5 - asyncio.get_running_loop().time(),
                )
            )
            self.assertEqual(
                [], calls, "the first departure's room-close timer still fired"
            )
            self.assertIs(room, self._app.room_manager.get_active_room())

            await self._wait_room_closed(timeout=self.TIMER_WAIT)
            self.assertEqual(1, len(calls))

    @gen_test
    async def test_logout_downgrades_room_editor_to_viewer(self):
        """An editor in the collaborative room who logs out becomes a viewer
        there, and members are told.
        """
        ws_e, uuid_e, ws_v, uuid_v, room = await self._editor_viewer_in_room()
        handler = self._app.get_ws(uuid_e)
        self.assertEqual("editor", room.clients.get(handler))

        response = await self._post(
            "/api/v1/auth/logout", {"session_id": uuid_e}, self._token(self.admin_id)
        )
        self.assertEqual(200, response.code)

        self.assertEqual("viewer", room.clients.get(handler))
        # Earlier ROOM_MEMBERS (from the joins) may still be queued; the last
        # one after the logout must show the downgrade.
        roles = {}
        while roles.get(uuid_e) != "viewer":
            msg, _ = await self._read_until(ws_v, action="ROOM_MEMBERS")
            roles = {m["client_id"]: m["role"] for m in msg["DATA"]["members"]}

        ws_v.close()
        ws_e.close()

    @gen_test(timeout=25)
    async def test_editor_reload_without_rejoin_closes_room_after_grace_real_timer(
        self,
    ):
        """If the reloaded editor never rejoins, the room still closes at expiry
        — but only once the viewer has also left (Phase 4 Step A: the room
        stays open for as long as anyone, editor or viewer, is still in it).

        Runs on a real (wall-clock) timer.
        """
        self._set_grace(self.SHORT_GRACE)
        ws_e, uuid_e, ws_v, uuid_v, room = await self._editor_viewer_in_room()

        await self._close_and_wait(ws_e, self._app.get_ws(uuid_e))
        ws_e2 = await self._reload(uuid_e, self.admin_id)
        # The editor flag survived, but the page never rejoined the room.
        self.assertTrue(self._session_row(uuid_e)[0])

        # The grace window expires with no editor having rejoined — but the
        # viewer is still there, so the room must still be open.
        await asyncio.sleep(self.TIMER_WAIT)
        self.assertIsNotNone(self._app.room_manager.get_active_room())

        # The viewer leaves too — now the room is truly empty and closes.
        await self._close_and_wait(ws_v, self._app.get_ws(uuid_v))
        await self._wait_room_closed(timeout=self.TIMER_WAIT)

        ws_e2.close()

    @gen_test
    async def test_deferred_room_close_checkpoints_dirty_room(self):
        """A dirty room closed by the deferred check is checkpointed to a draft.

        Phase 4 Step A: the room only actually closes once the viewer has also
        left — have them leave before the editor's own departure too, so it's
        truly empty by the time the deferred check for the editor's departure
        fires below.
        """
        ws_e, uuid_e, ws_v, uuid_v, room = await self._editor_viewer_in_room()
        room._dirty = True

        await self._close_and_wait(ws_v, self._app.get_ws(uuid_v))
        await self._close_and_wait(ws_e, self._app.get_ws(uuid_e))
        await self._fire(room_close_key(room.revision_id))

        self.assertIsNone(self._app.room_manager.get_active_room())
        with self._app.get_db().sessionmaker() as session:
            draft = session.scalar(
                select(ScriptDraft).where(ScriptDraft.revision_id == self.revision_id)
            )
            self.assertIsNotNone(draft, "the dirty room was not checkpointed")

    @gen_test
    async def test_deferred_room_close_checkpoints_dirty_room_but_stays_open_for_a_remaining_viewer(
        self,
    ):
        """The last editor disconnecting from a dirty room checkpoints it once
        the deferred check fires — but unlike the sibling test above, a
        *different* viewer never leaves, so the room must stay open rather
        than close: checkpoint-on-losing-the-last-editor and close-on-truly-
        empty are distinct conditions, and this is the one case (editor gone,
        viewer still watching) that only exercises the former.
        """
        ws_e, uuid_e, ws_v, _, room = await self._editor_viewer_in_room()
        room._dirty = True

        await self._close_and_wait(ws_e, self._app.get_ws(uuid_e))
        self.assertIs(room, self._app.room_manager.get_active_room())
        await self._fire(room_close_key(room.revision_id))

        self.assertIs(room, self._app.room_manager.get_active_room())
        with self._app.get_db().sessionmaker() as session:
            draft = session.scalar(
                select(ScriptDraft).where(ScriptDraft.revision_id == self.revision_id)
            )
            self.assertIsNotNone(draft, "the dirty room was not checkpointed")

        ws_v.close()


class TestWSUuidIsNotOwnership(_ReconnectTestBase):
    """A client uuid is identity, not proof of ownership (review round 2, #1427).

    Uuids are public (``show/sessions``, ``show/script/config``), so a socket that
    presents one via ``REFRESH_CLIENT`` must never be able to *use* the edit/cut
    lock or live-show leadership recorded against it, nor hold them past the
    original grace deadline, nor take them away from the uuid's live owner.
    Privileges may be used only by a connection authenticated as the row's owner
    (and, for leader ops, as the show session's user).
    """

    def _handler_for_user(self, uuid, user_id):
        matches = [c for c in self._holders(uuid) if c.current_user_id == user_id]
        self.assertEqual(1, len(matches))
        return matches[0]

    def _deadline(self, uuid):
        return self._app.pending_disconnects.deadline(disconnect_key(uuid))

    def _latest_line_ref(self):
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            return session.get(ShowSession, show.current_session_id).latest_line_ref

    # -- 1. privileges promoted onto a uuid after an unauthenticated adoption --

    @gen_test
    async def test_adopter_of_uuid_later_elected_leader_cannot_drive(self):
        """An unauthenticated socket that adopted a same-user tab's uuid *before*
        that tab was elected leader cannot send leader ops once it is.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_f, uuid_f = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        ws_x, _ = await self._refresh_only(uuid_f)  # not privileged yet

        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        await self._fire(disconnect_key(uuid_l))
        await self._read_until(ws_f, action="ELECTED_LEADER")
        self.assertEqual(uuid_f, self._live_session_state()[0])
        await self._read_until(follower, action="GET_SHOW_SESSION_DATA")

        await ws_x.write_message(
            json.dumps(
                {"OP": "SCRIPT_SCROLL", "DATA": {"current_line": "page_9_line_9"}}
            )
        )
        await ws_x.write_message(json.dumps({"OP": "RELOAD_CLIENTS", "DATA": {}}))
        await asyncio.sleep(0.1)

        follower_msgs = await self._drain(follower)
        self.assertNotIn("SCRIPT_SCROLL", [m.get("ACTION") for m in follower_msgs])
        self.assertNotIn("RELOAD_CLIENT", [m.get("OP") for m in follower_msgs])
        self.assertNotEqual("page_9_line_9", self._latest_line_ref())

        follower.close()
        ws_f.close()
        ws_x.close()

    @gen_test
    async def test_jump_to_page_requires_show_execute_and_valid_page(self):
        """Jumping needs show EXECUTE (or admin), not leadership. Viewers,
        unauthenticated sockets and invalid pages are refused without moving the
        live position or reloading anyone.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_a2, _ = await self._connect_and_auth(self.admin2_id)  # non-leader admin
        viewer, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        ws_x, _ = await self._refresh_only(uuid_l)  # unauthenticated adopter
        await self._drain(viewer)

        def jump(page):
            return json.dumps({"OP": "LIVE_SHOW_JUMP_TO_PAGE", "DATA": {"page": page}})

        await ws_x.write_message(jump(9))
        await viewer.write_message(jump(9))
        for bad in (0, -1, "abc", 1.5, True, None):
            await ws_a2.write_message(jump(bad))
        await asyncio.sleep(0.1)

        msgs = await self._drain(viewer)
        self.assertNotIn("RELOAD_CLIENT", [m.get("OP") for m in msgs])
        self.assertNotEqual("page_9_line_0", self._latest_line_ref())

        # A non-leader admin may jump.
        await ws_a2.write_message(jump(4))
        await self._read_until(viewer, op="RELOAD_CLIENT")
        self.assertEqual("page_4_line_0", self._latest_line_ref())

        # A non-admin granted EXECUTE on the show may jump too.
        with self._app.get_db().sessionmaker() as session:
            self._app.rbac.give_role(
                session.get(User, self.viewer_id),
                session.get(Show, self.show_id),
                Role.EXECUTE,
            )
            session.commit()
        await viewer.write_message(jump(7))
        await self._read_until(viewer, op="RELOAD_CLIENT")
        self.assertEqual("page_7_line_0", self._latest_line_ref())

        for ws in (ws_l, ws_a2, viewer, ws_x):
            ws.close()

    @gen_test
    async def test_jump_to_page_without_live_session_is_ignored(self):
        ws_a, _ = await self._connect_and_auth(self.admin_id)
        viewer, _ = await self._connect_and_auth(self.viewer_id)
        await self._drain(viewer)
        await ws_a.write_message(
            json.dumps({"OP": "LIVE_SHOW_JUMP_TO_PAGE", "DATA": {"page": 3}})
        )
        await asyncio.sleep(0.1)
        msgs = await self._drain(viewer)
        self.assertNotIn("RELOAD_CLIENT", [m.get("OP") for m in msgs])
        ws_a.close()
        viewer.close()

    @gen_test
    async def test_other_user_adopter_of_uuid_later_made_editor_cannot_write(self):
        """A socket authenticated as a *different* user that adopted a tab's uuid
        before that tab began editing gets the viewer role and cannot write, and
        the tab's row stays with its owner.
        """
        ws_e, uuid_e = await self._connect_and_auth(self.admin_id)
        observer, _ = await self._connect_and_auth(self.viewer_id)

        ws_x, _ = await self._refresh_only(uuid_e)
        self.assertEqual(
            "WS_AUTH_SUCCESS",
            await self._authenticate(ws_x, self._token(self.admin2_id)),
        )
        self.assertEqual(self.admin_id, self._session_row(uuid_e)[2])
        handler_x = next(
            c for c in self._app.clients if c.current_user_id == self.admin2_id
        )
        self.assertNotEqual(uuid_e, handler_x.internal_id, "X kept the other uuid")

        await self._become_editor(ws_e, observer)
        await self._join_room(ws_e)
        await self._join_room(ws_x)
        room = self._app.room_manager.get_active_room()
        self.assertEqual("viewer", room.clients.get(handler_x))
        await ws_x.write_message(
            json.dumps({"OP": "YJS_UPDATE", "DATA": {"payload": ""}})
        )
        msg, _ = await self._read_until(ws_x, action="COLLAB_ERROR")
        self.assertIn("permission", msg["DATA"]["error"].lower())

        await ws_x.write_message(json.dumps({"OP": "SAVE_SCRIPT_DRAFT", "DATA": {}}))
        msg, _ = await self._read_until(ws_x, action="SAVE_ERROR")
        self.assertIn("permission", msg["DATA"]["error"].lower())

        self.assertEqual((True, False, self.admin_id), self._session_row(uuid_e))

        observer.close()
        ws_e.close()
        ws_x.close()

    # -- 2/3. the original deadline is never cancelled or re-armed by adopters --

    @gen_test
    async def test_two_adopters_do_not_hold_lock_past_original_deadline(self):
        """X1 and X2 both adopt a departed editor's uuid and X2 closes: the lock
        is still released at the original deadline.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))
        original = self._deadline(uuid1)
        self.assertIsNotNone(original)

        ws_x1, _ = await self._refresh_only(uuid1)
        ws_x2, _ = await self._refresh_only(uuid1)
        await self._close_and_wait(ws_x2, self._app.get_ws(uuid1))

        self.assertEqual(original, self._deadline(uuid1))
        await self._fire(disconnect_key(uuid1))
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")
        row = self._session_row(uuid1)
        self.assertFalse(row is not None and (row[0] or row[1]))

        observer.close()
        ws_x1.close()

    @gen_test
    async def test_reconnect_cycling_does_not_extend_lock(self):
        """A socket that keeps reconnecting with the uuid never pushes the
        deadline back.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))
        original = self._deadline(uuid1)
        self.assertIsNotNone(original)

        for _ in range(3):
            ws_x, _ = await self._refresh_only(uuid1)
            await self._close_and_wait(ws_x, self._app.get_ws(uuid1))
            self.assertEqual(original, self._deadline(uuid1))

        await self._fire(disconnect_key(uuid1))
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")
        self.assertIsNone(self._session_row(uuid1))

        observer.close()

    # -- 4. a failed adopter never touches the live owner's state --

    async def _failed_adopter_leaves_owner_alone(self, token):
        ws_o, uuid_o, follower = await self._editor_and_observer()
        self._start_live_session(uuid_o, self.admin_id)

        ws_x, _ = await self._refresh_only(uuid_o)
        if token is None:
            await ws_x.write_message(json.dumps({"OP": "AUTHENTICATE", "DATA": {}}))
            await self._read_until(ws_x, op="WS_AUTH_ERROR")
        else:
            self.assertEqual("WS_AUTH_ERROR", await self._authenticate(ws_x, token))

        self.assertEqual((True, False, self.admin_id), self._session_row(uuid_o))
        self.assertEqual(uuid_o, self._live_session_state()[0])
        actions = await self._actions(follower)
        self.assertNotIn("NO_LEADER", actions)
        self.assertNotIn("GET_SCRIPT_CONFIG_STATUS", actions)

        # The owner can still drive.
        await ws_o.write_message(
            json.dumps(
                {"OP": "SCRIPT_SCROLL", "DATA": {"current_line": "page_1_line_1"}}
            )
        )
        await self._read_until(follower, action="SCRIPT_SCROLL")

        follower.close()
        ws_o.close()
        ws_x.close()

    @gen_test
    async def test_adopter_without_token_does_not_strip_live_owner(self):
        await self._failed_adopter_leaves_owner_alone(None)

    @gen_test
    async def test_adopter_with_bad_token_does_not_strip_live_owner(self):
        await self._failed_adopter_leaves_owner_alone("not-a-jwt")

    @gen_test
    async def test_same_browser_tab_with_expired_token_does_not_strip_owner(self):
        """A second tab on the same uuid (e.g. a duplicated tab), same user, whose
        token is stale."""
        await self._failed_adopter_leaves_owner_alone(
            self._token(self.admin_id, expires_delta=timedelta(seconds=-10))
        )

    # -- 5. REST login with someone else's uuid --

    @gen_test
    async def test_rest_login_with_victims_uuid_neither_releases_nor_reassigns(self):
        ws_o, uuid_o, follower = await self._editor_and_observer()
        self._start_live_session(uuid_o, self.admin_id)

        response = await self._post(
            "/api/v1/auth/login",
            {"username": "viewer", "password": "viewerpass", "session_id": uuid_o},
        )
        self.assertEqual(200, response.code)

        self.assertEqual((True, False, self.admin_id), self._session_row(uuid_o))
        self.assertEqual(uuid_o, self._live_session_state()[0])
        actions = await self._actions(follower)
        self.assertNotIn("NO_LEADER", actions)
        self.assertNotIn("GET_SCRIPT_CONFIG_STATUS", actions)

        follower.close()
        ws_o.close()

    # -- 6. the legitimate owner still has full use of what it confirmed --

    @gen_test
    async def test_confirmed_reloaded_leader_can_drive(self):
        with self._app.get_db().sessionmaker() as session:
            act = Act(show_id=self.show_id, name="Act 1")
            session.add(act)
            session.commit()
            act_id = act.id
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        ws_l2 = await self._reload(uuid_l, self.admin_id)

        await ws_l2.write_message(
            json.dumps(
                {"OP": "SCRIPT_SCROLL", "DATA": {"current_line": "page_1_line_3"}}
            )
        )
        msg, _ = await self._read_until(follower, action="SCRIPT_SCROLL")
        self.assertEqual("page_1_line_3", msg["DATA"]["current_line"])
        self.assertEqual("page_1_line_3", self._latest_line_ref())

        await ws_l2.write_message(
            json.dumps(
                {"OP": "BEGIN_INTERVAL", "DATA": {"actId": act_id, "length": 15}}
            )
        )
        await self._read_until(follower, action="GET_SHOW_SESSION_DATA")
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            live = session.get(ShowSession, show.current_session_id)
            self.assertIsNotNone(live.current_interval_id)

        follower.close()
        ws_l2.close()

    @gen_test
    async def test_election_skips_unauthenticated_holder_of_candidate_uuid(self):
        """A same-user uuid held only by an unauthenticated socket is not a
        leader candidate: that socket could never drive.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_f, uuid_f = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        ws_x, _ = await self._refresh_only(uuid_f)
        await self._close_and_wait(ws_f, self._handler_for_user(uuid_f, self.admin_id))
        await self._fire(disconnect_key(uuid_f))  # F's owner never came back
        self.assertEqual(self.admin_id, self._session_row(uuid_f)[2])

        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")
        self.assertEqual((None, uuid_l), self._live_session_state())
        self.assertNotIn("ELECTED_LEADER", await self._actions(ws_x))

        follower.close()
        ws_x.close()

    @gen_test
    async def test_new_client_requires_an_owned_row(self):
        """NEW_CLIENT from the show's user whose row belongs to someone else does
        not make it leader (owned-row half, set up directly).
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")

        ws_x, uuid_x = await self._connect_and_auth(self.admin_id)
        self._give_row_to(uuid_x, self.admin2_id)
        await ws_x.write_message(json.dumps({"OP": "NEW_CLIENT", "DATA": {}}))
        await self._barrier(ws_x, self.admin_id)
        self.assertIsNone(self._live_session_state()[0])

        follower.close()
        ws_x.close()

    @gen_test
    async def test_presenting_another_users_uuid_then_new_client_leads_on_own_uuid(
        self,
    ):
        """The show's user who presented someone else's uuid is moved to its own
        fresh uuid; NEW_CLIENT then makes that new uuid the leader, and the other
        user's row is untouched.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        await self._fire(disconnect_key(uuid_l))
        await self._read_until(follower, action="NO_LEADER")

        ws_other, uuid_other = await self._connect_and_auth(self.admin2_id)
        ws_x, _ = await self._refresh_only(uuid_other)
        self.assertEqual(
            "WS_AUTH_SUCCESS",
            await self._authenticate(ws_x, self._token(self.admin_id)),
        )
        await ws_x.write_message(json.dumps({"OP": "NEW_CLIENT", "DATA": {}}))
        await self._barrier(ws_x, self.admin_id)

        leader = self._live_session_state()[0]
        self.assertNotIn(leader, (None, uuid_other))
        self.assertEqual(self.admin_id, self._session_row(leader)[2])
        self.assertEqual(self.admin2_id, self._session_row(uuid_other)[2])

        follower.close()
        ws_other.close()
        ws_x.close()

    @gen_test
    async def test_logout_logs_out_every_tab_sharing_the_uuid(self):
        """Tabs sharing one uuid (a duplicated tab) are all marked logged out."""
        ws1, uuid1 = await self._connect_and_auth(self.admin_id)
        ws2, _ = await self._refresh_only(uuid1)
        self.assertEqual(
            "WS_AUTH_SUCCESS", await self._authenticate(ws2, self._token(self.admin_id))
        )
        self.assertEqual(2, len(self._holders(uuid1)))

        response = await self._post(
            "/api/v1/auth/logout", {"session_id": uuid1}, self._token(self.admin_id)
        )
        self.assertEqual(200, response.code)
        self.assertEqual(
            [None, None], [h.current_user_id for h in self._holders(uuid1)]
        )

        ws1.close()
        ws2.close()

    @gen_test
    async def test_logout_that_cannot_read_the_client_says_nothing_changed(self):
        """If the ownership lookup itself fails, logout still revokes the token,
        leaves the client untouched, and its log says exactly that.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        token = self._token(self.admin_id)
        with mock.patch(
            "controllers.api.v1.auth.user.row_owner",
            side_effect=RuntimeError("database is locked"),
        ):
            with self.assertLogs(get_logger(), level="ERROR") as logs:
                response = await self._post(
                    "/api/v1/auth/logout", {"session_id": uuid1}, token
                )
        self.assertEqual(200, response.code)
        self.assertTrue(await self._app.jwt_service.is_token_revoked(token))
        self.assertTrue(any("nothing was changed" in line for line in logs.output))
        self.assertEqual(self.admin_id, self._app.get_ws(uuid1).current_user_id)
        self.assertFalse(self._app.pending_disconnects.is_pending(uuid1))
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid1))

        observer.close()
        ws1.close()

    @gen_test
    async def test_logout_revokes_token_even_if_release_fails(self):
        ws1, uuid1, observer = await self._editor_and_observer()
        token = self._token(self.admin_id)
        with mock.patch(
            "controllers.api.v1.auth.user.release_session_privileges",
            side_effect=RuntimeError("database is locked"),
        ):
            response = await self._post(
                "/api/v1/auth/logout", {"session_id": uuid1}, token
            )
        self.assertEqual(200, response.code)
        self.assertTrue(await self._app.jwt_service.is_token_revoked(token))
        # Its connections are logged out, and the release it could not do now
        # happens at the grace deadline instead.
        self.assertIsNone(self._app.get_ws(uuid1).current_user_id)
        self.assertTrue(self._app.pending_disconnects.is_pending(uuid1))
        await self._fire(disconnect_key(uuid1))
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid1))

        observer.close()
        ws1.close()

    def _give_row_to(self, uuid, user_id):
        """Make *user_id* the owner of row *uuid* directly in the database.

        Normal traffic can't produce a connection authenticated as one user on a
        row owned by another (reconcile moves it to a fresh uuid), so the
        owned-row halves of the privilege checks are exercised by setting that
        state up directly, as defence in depth.
        """
        with self._app.get_db().sessionmaker() as session:
            session.get(Session, uuid).user_id = user_id
            session.commit()

    @gen_test
    async def test_request_cuts_requires_an_owned_row(self):
        ws_x, uuid_x = await self._connect_and_auth(self.admin2_id)
        self._give_row_to(uuid_x, self.admin_id)
        await ws_x.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))
        msg, _ = await self._read_until(ws_x, action="REQUEST_EDIT_FAILURE")
        self.assertIn("permission", msg["DATA"]["reason"].lower())
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid_x))
        ws_x.close()

    @gen_test
    async def test_request_edit_requires_an_owned_row(self):
        ws_x, uuid_x = await self._connect_and_auth(self.admin2_id)
        self._give_row_to(uuid_x, self.admin_id)
        await ws_x.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        msg, _ = await self._read_until(ws_x, action="REQUEST_EDIT_FAILURE")
        self.assertIn("permission", msg["DATA"]["reason"].lower())
        ws_x.close()

    @gen_test
    async def test_presenting_another_users_uuid_moves_cuts_to_own_row(self):
        """A write-capable user who presented someone else's live uuid is moved
        to its own uuid, so any lock it takes lands there, not on the owner's row.
        """
        ws_o, uuid_o = await self._connect_and_auth(self.admin_id)
        ws_x, _ = await self._refresh_only(uuid_o)
        self.assertEqual(
            "WS_AUTH_SUCCESS",
            await self._authenticate(ws_x, self._token(self.admin2_id)),
        )
        await ws_x.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS", "DATA": {}}))
        await self._read_until(ws_x, action="GET_SCRIPT_CONFIG_STATUS")
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid_o))
        handler_x = next(
            c for c in self._app.clients if c.current_user_id == self.admin2_id
        )
        self.assertEqual(
            (False, True, self.admin2_id), self._session_row(handler_x.internal_id)
        )
        ws_o.close()
        ws_x.close()

    @gen_test
    async def test_finalise_does_nothing_while_owner_is_connected(self):
        """Defence in depth: even if a deadline fires while a connection
        authenticated as the owner holds the uuid, nothing is released.
        """
        ws_o, uuid_o, observer = await self._editor_and_observer()
        self._start_live_session(uuid_o, self.admin_id)

        ws_session_lifecycle.finalise_disconnect(self._app, uuid_o)

        self.assertEqual((True, False, self.admin_id), self._session_row(uuid_o))
        self.assertEqual(uuid_o, self._live_session_state()[0])
        self.assertNotIn("NO_LEADER", await self._actions(observer))

        observer.close()
        ws_o.close()


class TestWSUuidSquatting(_ReconnectTestBase):
    """A different user never inherits another user's client uuid (review round 3).

    Uuids are per tab and not secret, so a user who presents someone else's uuid
    is moved to a fresh uuid of their own instead of taking the other user's row,
    and the real owner's tab is never left stuck on a uuid it cannot use.
    """

    async def _tab(self, old_uuid=None, user_id=None):
        """Open a connection, optionally REFRESH to *old_uuid* and authenticate.

        :returns: Tuple of (websocket, server-side handler, messages seen while
            authenticating).
        """
        ws, placeholder = await self._connect_and_auth()
        handler = self._app.get_ws(placeholder)
        if old_uuid is not None:
            await ws.write_message(
                json.dumps({"OP": "REFRESH_CLIENT", "DATA": old_uuid})
            )
        seen = []
        if user_id is not None:
            await ws.write_message(
                json.dumps(
                    {"OP": "AUTHENTICATE", "DATA": {"token": self._token(user_id)}}
                )
            )
            _, seen = await self._read_until(ws, op="WS_AUTH_SUCCESS")
        else:
            await asyncio.sleep(0.05)
        return ws, handler, seen

    async def _owner_can_lead(self, handler):
        """Assert the connection got live-show leadership back."""
        self.assertEqual(
            handler.internal_id,
            self._live_session_state()[0],
            "the owner's tab did not get live-show leadership back",
        )

    async def _owner_can_edit(self, ws):
        """Assert the connection can take the edit lock."""
        await ws.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"collab": True}})
        )
        msg, _ = await self._read_until(ws, op="NOOP", action=None)
        while msg.get("ACTION") not in (
            "GET_SCRIPT_CONFIG_STATUS",
            "REQUEST_EDIT_FAILURE",
        ):
            msg, _ = await self._read_until(ws)
        self.assertEqual(
            "GET_SCRIPT_CONFIG_STATUS",
            msg.get("ACTION"),
            f"the owner's tab could not take the edit lock: {msg}",
        )

    @gen_test
    async def test_other_user_cannot_squat_uuid_after_its_row_was_deleted(self):
        """Owner offline past the window (row deleted); another user presents the
        uuid and authenticates; the owner's tab must still get a usable identity,
        its edit lock back on request, and leadership back.
        """
        ws_o, uuid_o = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_o, self.admin_id)
        await self._close_and_wait(ws_o, self._app.get_ws(uuid_o))
        await self._fire(disconnect_key(uuid_o))
        self.assertIsNone(self._session_row(uuid_o))

        ws_x, handler_x, _ = await self._tab(uuid_o, self.admin2_id)
        self.assertNotEqual(uuid_o, handler_x.internal_id, "another user took the uuid")

        ws_back, handler_back, _ = await self._tab(uuid_o, self.admin_id)
        await self._owner_can_lead(handler_back)

        follower.close()
        ws_x.close()
        ws_back.close()

    @gen_test
    async def test_other_user_cannot_squat_uuid_inside_its_window(self):
        """Another user presents the uuid inside its window; at the deadline the
        row must not be handed to them, and the owner's later tab can use it.
        """
        ws_o, uuid_o = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_o, self.admin_id)
        await self._close_and_wait(ws_o, self._app.get_ws(uuid_o))

        ws_x, handler_x, _ = await self._tab(uuid_o, self.admin2_id)
        await self._fire(disconnect_key(uuid_o))
        row = self._session_row(uuid_o)
        self.assertTrue(
            row is None or row[2] != self.admin2_id, "row handed to squatter"
        )

        ws_back, handler_back, _ = await self._tab(uuid_o, self.admin_id)
        await self._owner_can_lead(handler_back)

        follower.close()
        ws_x.close()
        ws_back.close()

    @gen_test
    async def test_refused_connection_is_moved_to_a_fresh_uuid_and_told(self):
        """A user who presents a uuid owned by someone else gets a fresh uuid of
        their own, and the client is told to store it (REASSIGN_UUID), so the tab
        is never stuck on a uuid it cannot use.
        """
        ws_o, uuid_o, observer = await self._editor_and_observer()

        ws_x, handler_x, seen = await self._tab(uuid_o, self.admin2_id)

        reassign = [m for m in seen if m.get("OP") == "REASSIGN_UUID"]
        self.assertEqual(1, len(reassign), f"client was not told its new uuid: {seen}")
        new_uuid = reassign[0]["DATA"]
        self.assertEqual(new_uuid, handler_x.internal_id)
        self.assertNotEqual(uuid_o, new_uuid)
        self.assertEqual((False, False, self.admin2_id), self._session_row(new_uuid))
        # The owner is untouched.
        self.assertEqual((True, False, self.admin_id), self._session_row(uuid_o))

        observer.close()
        ws_o.close()
        ws_x.close()

    @gen_test
    async def test_refresh_to_a_deleted_uuid_keeps_the_placeholder_and_says_so(self):
        """REFRESH_CLIENT for a uuid with no row does not recreate it: the
        connection keeps its own fresh uuid and the client is told to store it.
        """
        ws_o, uuid_o = await self._connect_and_auth(self.admin_id)
        await self._close_and_wait(ws_o, self._app.get_ws(uuid_o))
        await self._fire(disconnect_key(uuid_o))

        ws, placeholder = await self._connect_and_auth()
        handler = self._app.get_ws(placeholder)
        await ws.write_message(json.dumps({"OP": "REFRESH_CLIENT", "DATA": uuid_o}))
        msg, _ = await self._read_until(ws, op="REASSIGN_UUID")
        self.assertEqual(placeholder, msg["DATA"])
        self.assertEqual(placeholder, handler.internal_id)
        self.assertIsNone(self._session_row(uuid_o))

        ws.close()

    # -- show/sessions/start --------------------------------------------------

    async def _start_show(self, session_id, user_id):
        return await self._post(
            "/api/v1/show/sessions/start",
            {"session_id": session_id},
            self._token(user_id),
        )

    @gen_test
    async def test_start_session_with_someone_elses_client_is_forbidden(self):
        ws_v, uuid_v = await self._connect_and_auth(self.admin2_id)
        response = await self._start_show(uuid_v, self.admin_id)
        self.assertEqual(403, response.code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Show, self.show_id).current_session_id)
        ws_v.close()

    @gen_test
    async def test_start_session_with_unowned_client_is_forbidden_not_500(self):
        ws, placeholder = await self._connect_and_auth()
        response = await self._start_show(placeholder, self.admin_id)
        self.assertEqual(403, response.code)
        ws.close()

    @gen_test
    async def test_start_session_uses_the_requester_as_show_user(self):
        ws, uuid = await self._connect_and_auth(self.admin_id)
        response = await self._start_show(uuid, self.admin_id)
        self.assertEqual(200, response.code)
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            live = session.get(ShowSession, show.current_session_id)
            self.assertEqual(self.admin_id, live.user_id)
            self.assertEqual(uuid, live.client_internal_id)
        ws.close()

    async def _editor_squat(self, fire_before_squat):
        """The editor goes away; another user presents its uuid (after the row was
        deleted, or inside the window); the editor's later tab can still edit.
        """
        ws_o, uuid_o, observer = await self._editor_and_observer()
        await self._close_and_wait(ws_o, self._app.get_ws(uuid_o))
        if fire_before_squat:
            await self._fire(disconnect_key(uuid_o))
        ws_x, handler_x, _ = await self._tab(uuid_o, self.admin2_id)
        self.assertNotEqual(uuid_o, handler_x.internal_id)
        if not fire_before_squat:
            await self._fire(disconnect_key(uuid_o))

        ws_back, _, _ = await self._tab(uuid_o, self.admin_id)
        await self._owner_can_edit(ws_back)

        observer.close()
        ws_x.close()
        ws_back.close()

    @gen_test
    async def test_squatter_after_row_deleted_does_not_lock_editor_out(self):
        await self._editor_squat(fire_before_squat=True)

    @gen_test
    async def test_squatter_inside_window_does_not_lock_editor_out(self):
        await self._editor_squat(fire_before_squat=False)


class TestWSRobustness(_ReconnectTestBase):
    """Review round 3: a bad frame or a DB error must not kill a connection,
    leave half-applied state, or leave the show with a stale leader.
    """

    async def _still_responsive(self, ws, user_id):
        """The connection still processes frames (its read loop is alive)."""
        await ws.write_message(
            json.dumps({"OP": "AUTHENTICATE", "DATA": {"token": self._token(user_id)}})
        )
        await self._read_until(ws, op="WS_AUTH_SUCCESS")

    @gen_test
    async def test_authenticate_with_null_data_is_refused_and_connection_lives(self):
        ws, _ = await self._connect_and_auth()
        await ws.write_message(json.dumps({"OP": "AUTHENTICATE", "DATA": None}))
        await self._read_until(ws, op="WS_AUTH_ERROR")
        await self._still_responsive(ws, self.admin_id)
        ws.close()

    @gen_test
    async def test_begin_interval_with_unknown_act_does_not_kill_connection(self):
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        self._start_live_session(uuid_l, self.admin_id)
        await ws_l.write_message(
            json.dumps({"OP": "BEGIN_INTERVAL", "DATA": {"actId": 99999, "length": 5}})
        )
        await self._still_responsive(ws_l, self.admin_id)
        ws_l.close()

    @gen_test
    async def test_jump_to_page_without_page_does_not_kill_connection(self):
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        self._start_live_session(uuid_l, self.admin_id)
        await ws_l.write_message(
            json.dumps({"OP": "LIVE_SHOW_JUMP_TO_PAGE", "DATA": {}})
        )
        await self._still_responsive(ws_l, self.admin_id)
        ws_l.close()

    @gen_test
    async def test_leader_ops_with_malformed_data_are_ignored(self):
        """Non-object / wrong-typed DATA on leader ops is rejected without
        changing state or killing the connection.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        self._start_live_session(uuid_l, self.admin_id)

        def latest():
            with self._app.get_db().sessionmaker() as session:
                show = session.get(Show, self.show_id)
                live = session.get(ShowSession, show.current_session_id)
                return live.latest_line_ref

        before = latest()
        for op in ("SCRIPT_SCROLL", "BEGIN_INTERVAL", "END_INTERVAL"):
            for bad in (None, [], "x", 5):
                await ws_l.write_message(json.dumps({"OP": op, "DATA": bad}))
            await ws_l.write_message(json.dumps({"OP": op}))
        await ws_l.write_message(
            json.dumps({"OP": "SCRIPT_SCROLL", "DATA": {"current_line": ["x"]}})
        )
        for bad_interval in (
            {"actId": "a", "length": 1},
            {"actId": True, "length": 1},
            {"actId": 1, "length": True},
        ):
            await ws_l.write_message(
                json.dumps({"OP": "BEGIN_INTERVAL", "DATA": bad_interval})
            )
        await ws_l.write_message(json.dumps({"OP": "LIVE_SHOW_JUMP_TO_PAGE"}))
        await self._still_responsive(ws_l, self.admin_id)
        self.assertEqual(before, latest())
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual([], session.scalars(select(Interval)).all())
        ws_l.close()

    @gen_test
    async def test_malformed_frame_content_logging_follows_redaction_setting(self):
        ws, _ = await self._connect_and_auth(self.admin_id)
        for redaction, expect_raw in ((True, False), (False, True)):
            self._app.digi_settings.settings["log_redaction"].set_value(redaction)
            with self.assertLogs(get_logger(), level="WARNING") as captured:
                await ws.write_message('{"NOOP": "SENTINEL-FRAME"}')
                await self._still_responsive(ws, self.admin_id)
                get_logger().warning("marker")
            joined = "\n".join(captured.output)
            self.assertIn("Malformed WS message", joined)
            self.assertEqual(expect_raw, "SENTINEL-FRAME" in joined)
        ws.close()

    @gen_test
    async def test_non_object_and_non_string_op_frames_are_ignored(self):
        ws, _ = await self._connect_and_auth(self.admin_id)
        for frame in ("[]", '"abc"', "5", "null", '{"OP": ["x"]}', '{"OP": {}}'):
            await ws.write_message(frame)
        await self._still_responsive(ws, self.admin_id)
        ws.close()

    async def _auth_logs(self, redaction):
        self._app.digi_settings.settings["log_redaction"].set_value(redaction)
        ws, _ = await self._connect_and_auth()
        sentinel = self._app.jwt_service.create_access_token(
            data={"user_id": self.admin_id}
        )
        with self.assertLogs(get_logger(), level="DEBUG") as captured:
            await ws.write_message(
                json.dumps({"OP": "AUTHENTICATE", "DATA": {"token": sentinel}})
            )
            await self._read_until(ws, op="WS_AUTH_SUCCESS")
        ws.close()
        return sentinel, "\n".join(captured.output)

    @gen_test
    async def test_ws_payload_not_logged_when_redaction_on(self):
        """With redaction on only the op name and size are logged."""
        sentinel, joined = await self._auth_logs(True)
        self.assertIn("AUTHENTICATE", joined)
        self.assertNotIn(sentinel, joined)

    @gen_test
    async def test_ws_payload_logged_raw_when_redaction_off(self):
        sentinel, joined = await self._auth_logs(False)
        self.assertIn(sentinel, joined)

    async def _logs_for_raising_op(self, redaction):
        """Send a frame whose handler raises; return the captured log lines."""
        self._app.digi_settings.settings["log_redaction"].set_value(redaction)
        ws, _ = await self._connect_and_auth()
        frame = json.dumps({"OP": "BOOM_OP", "DATA": {"secret": "SENTINEL-PAYLOAD"}})
        with (
            mock.patch.object(
                WebSocketController,
                "_handle_session_op",
                AsyncMock(side_effect=RuntimeError("handler exploded")),
            ),
            self.assertLogs(get_logger(), level="DEBUG") as captured,
        ):
            await ws.write_message(frame)
            # Frames are processed in order, so once this round trip completes the
            # raising frame has been fully handled.
            await self._still_responsive(ws, self.admin_id)
        ws.close()
        return captured

    @gen_test
    async def test_ws_message_logged_with_timing_when_handler_raises(self):
        """The completion line is emitted from a ``finally`` so it survives errors."""
        captured = await self._logs_for_raising_op(False)
        self.assertTrue(
            any("Unhandled error in WS op BOOM_OP" in m for m in captured.output)
        )
        timing = [
            m
            for m in captured.output
            if "WebSocket message from" in m and "BOOM_OP (took " in m
        ]
        self.assertEqual(1, len(timing))
        self.assertRegex(timing[0], r"\(took \d+\.\d{2}ms\)")

    @gen_test
    async def test_ws_message_logged_before_dispatch(self):
        """A pre-op line carries the payload (redaction off) so a hung op leaves a
        record of what arrived.
        """
        captured = await self._logs_for_raising_op(False)
        pre_op = [m for m in captured.output if "SENTINEL-PAYLOAD" in m]
        self.assertEqual(1, len(pre_op))
        self.assertNotIn("(took", pre_op[0])
        error_idx = next(
            i for i, m in enumerate(captured.output) if "Unhandled error" in m
        )
        self.assertLess(captured.output.index(pre_op[0]), error_idx)

    @gen_test
    async def test_ws_message_payload_redacted_when_handler_raises(self):
        captured = await self._logs_for_raising_op(True)
        joined = "\n".join(captured.output)
        self.assertNotIn("SENTINEL-PAYLOAD", joined)
        # The redacted pre-dispatch summary itself, not the completion line (whose
        # "BOOM_OP (took ..." would also match a looser "BOOM_OP (" check).
        pre_op = [
            m
            for m in captured.output
            if re.search(r"WebSocket message from .*: BOOM_OP \(\d+ bytes\)", m)
        ]
        self.assertEqual(1, len(pre_op))
        error_idx = next(
            i for i, m in enumerate(captured.output) if "Unhandled error" in m
        )
        self.assertLess(captured.output.index(pre_op[0]), error_idx)
        self.assertIn("BOOM_OP (took ", joined)

    @gen_test
    async def test_update_session_survives_deleted_user(self):
        ws, uuid = await self._connect_and_auth(self.admin2_id)
        handler = self._app.get_ws(uuid)
        with self._app.get_db().sessionmaker() as session:
            session.get(Session, uuid).user_id = None
            session.delete(session.get(User, self.admin2_id))
            session.commit()
        handler.update_session()  # must not raise
        ws.close()

    @gen_test
    async def test_db_error_in_reconcile_leaves_connection_unauthenticated(self):
        """A failure while settling ownership must not leave the socket half
        authenticated (current_user_id set but no WS_AUTH_SUCCESS).
        """
        ws, placeholder = await self._connect_and_auth()
        handler = self._app.get_ws(placeholder)
        with mock.patch(
            "controllers.ws_controller.row_owner",
            side_effect=RuntimeError("database is locked"),
        ):
            await ws.write_message(
                json.dumps(
                    {
                        "OP": "AUTHENTICATE",
                        "DATA": {"token": self._token(self.admin_id)},
                    }
                )
            )
            await self._read_until(ws, op="WS_AUTH_ERROR")
        self.assertIsNone(handler.current_user_id)
        await self._still_responsive(ws, self.admin_id)
        self.assertEqual(self.admin_id, handler.current_user_id)
        ws.close()

    @gen_test
    async def test_end_interval_by_leader_ends_the_interval(self):
        with self._app.get_db().sessionmaker() as session:
            act = Act(show_id=self.show_id, name="Act 1")
            session.add(act)
            session.commit()
            act_id = act.id
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        self._start_live_session(uuid_l, self.admin_id)
        await ws_l.write_message(
            json.dumps({"OP": "BEGIN_INTERVAL", "DATA": {"actId": act_id, "length": 5}})
        )
        await self._read_until(ws_l, action="GET_SHOW_SESSION_DATA")
        await ws_l.write_message(json.dumps({"OP": "END_INTERVAL", "DATA": {}}))
        await self._read_until(ws_l, action="GET_SHOW_SESSION_DATA")
        with self._app.get_db().sessionmaker() as session:
            live = session.get(
                ShowSession, session.get(Show, self.show_id).current_session_id
            )
            self.assertIsNone(live.current_interval_id)
            interval = session.scalar(select(Interval))
            self.assertIsNotNone(interval.end_datetime)
        ws_l.close()

    # -- leader gate: each half on its own -----------------------------------

    @gen_test
    async def test_leader_gate_requires_the_show_user(self):
        """Even on its own row, a connection that is not the show's user can't
        drive (the show-user half of _is_leader, isolated).
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin2_id)  # show user differs
        await ws_l.write_message(
            json.dumps(
                {"OP": "SCRIPT_SCROLL", "DATA": {"current_line": "page_9_line_9"}}
            )
        )
        await self._still_responsive(ws_l, self.admin_id)
        self.assertNotIn("SCRIPT_SCROLL", await self._actions(follower))
        follower.close()
        ws_l.close()

    @gen_test
    async def test_leader_gate_requires_an_owned_row(self):
        """The show's user on a leader uuid whose row belongs to someone else
        can't drive (the owned-row half of _is_leader, isolated).
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        with self._app.get_db().sessionmaker() as session:
            session.get(Session, uuid_l).user_id = self.admin2_id
            session.commit()
        await ws_l.write_message(
            json.dumps(
                {"OP": "SCRIPT_SCROLL", "DATA": {"current_line": "page_9_line_9"}}
            )
        )
        await asyncio.sleep(0.1)
        self.assertNotIn("SCRIPT_SCROLL", await self._actions(follower))
        follower.close()
        ws_l.close()

    @gen_test
    async def test_other_user_presenting_leader_uuid_cannot_drive(self):
        """An authenticated different user who presented the leader's uuid sends
        leader ops: nothing is broadcast.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)
        await self._close_and_wait(ws_l, self._app.get_ws(uuid_l))
        ws_x = await self._reload(uuid_l, self.viewer_id)

        await ws_x.write_message(
            json.dumps(
                {"OP": "SCRIPT_SCROLL", "DATA": {"current_line": "page_9_line_9"}}
            )
        )
        await ws_x.write_message(json.dumps({"OP": "RELOAD_CLIENTS", "DATA": {}}))
        await self._barrier(ws_x, self.viewer_id)
        msgs = await self._drain(follower)
        self.assertNotIn("SCRIPT_SCROLL", [m.get("ACTION") for m in msgs])
        self.assertNotIn("RELOAD_CLIENT", [m.get("OP") for m in msgs])
        follower.close()
        ws_x.close()

    # -- DB failures in the release paths -------------------------------------

    @gen_test
    async def test_failed_election_on_logout_clears_leader_so_others_can_claim(self):
        """If the election commit fails when a leader logs out, the stale leader
        is still cleared, so followers stay leaderless and NEW_CLIENT can claim.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_a, uuid_a = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        with mock.patch(
            "utils.web.ws_session_lifecycle._pick_next_leader",
            side_effect=RuntimeError("database is locked"),
        ):
            response = await self._post(
                "/api/v1/auth/logout",
                {"session_id": uuid_l},
                self._token(self.admin_id),
            )
        self.assertEqual(200, response.code)
        await self._read_until(follower, action="NO_LEADER")
        self.assertIsNone(self._live_session_state()[0])

        await ws_a.write_message(json.dumps({"OP": "NEW_CLIENT", "DATA": {}}))
        await self._read_until(ws_a, action="ELECTED_LEADER")
        self.assertEqual(uuid_a, self._live_session_state()[0])

        follower.close()
        ws_a.close()
        ws_l.close()

    @gen_test
    async def test_holders_branch_failure_is_retried(self):
        """A DB error while releasing at the deadline (uuid still held by an
        unauthenticated socket) is retried rather than lost.
        """
        ws1, uuid1, observer = await self._editor_and_observer()
        await self._close_and_wait(ws1, self._app.get_ws(uuid1))
        ws2, _ = await self._refresh_only(uuid1)

        with mock.patch(
            "utils.web.ws_session_lifecycle.release_session_privileges",
            side_effect=RuntimeError("database is locked"),
        ):
            await self._fire(disconnect_key(uuid1))
        self.assertTrue(self._app.pending_disconnects.is_pending(uuid1))

        await self._fire(disconnect_key(uuid1))
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid1))

        observer.close()
        ws2.close()

    @gen_test
    async def test_force_logout_of_leader_hands_leadership_on(self):
        """A forced logout (password reset, user deletion) releases the leader's
        leadership, so followers are told there is no leader rather than
        waiting on a leader whose ops are now dropped.
        """
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        with self._app.get_db().sessionmaker() as session:
            user = session.get(User, self.admin_id)
            await self._app.user_service.force_logout_all_sessions(session, user)

        await self._read_until(follower, action="NO_LEADER")
        self.assertEqual((None, uuid_l), self._live_session_state())
        await self._read_until(ws_l, action="USER_LOGOUT")

        follower.close()
        ws_l.close()


class TestWSMessageSizeMetrics(DigiScriptTestCase):
    @staticmethod
    def _message_count():
        return next(
            sample.value
            for metric in ws_message_bytes.collect()
            for sample in metric.samples
            if sample.name.endswith("_count")
        )

    @gen_test
    async def test_inbound_message_size_observed(self):
        """Every inbound WebSocket message is recorded in the size histogram."""
        before = self._message_count()
        conn = await websocket_connect(
            f"ws://127.0.0.1:{self.get_http_port()}/api/v1/ws"
        )
        await conn.read_message()  # SET_UUID greeting
        await conn.write_message(json.dumps({"OP": "PING", "DATA": "x" * 100}))
        await conn.write_message("not json")
        for _ in range(50):
            if self._message_count() >= before + 2:
                break
            await asyncio.sleep(0.05)
        conn.close()
        self.assertGreaterEqual(self._message_count(), before + 2)


class TestWSAppMetrics(_WSTestHelpers, DigiScriptTestCase):
    """Connection gauge and per-OP counter. Series are process-wide: read deltas."""

    @staticmethod
    def _sample(name, labels=None):
        return REGISTRY.get_sample_value(name, labels or {}) or 0.0

    def _connections(self):
        return self._sample("digiscript_ws_connections")

    def _op_count(self, op):
        return self._sample("digiscript_ws_messages_total", {"op": op})

    async def _wait_for(self, predicate):
        for _ in range(100):
            if predicate():
                return
            await asyncio.sleep(0.02)
        self.fail("condition not reached")

    @gen_test
    async def test_connections_gauge_up_on_open_down_on_close(self):
        before = self._connections()
        ws, uuid = await self._connect_and_auth()
        self.assertEqual(before + 1, self._connections())
        ws2, _ = await self._connect_and_auth()
        self.assertEqual(before + 2, self._connections())

        ws.close()
        await self._wait_for(lambda: self._connections() == before + 1)
        ws2.close()
        await self._wait_for(lambda: self._connections() == before)

    @gen_test
    async def test_double_close_decrements_once(self):
        before = self._connections()
        ws, uuid = await self._connect_and_auth()
        handler = self._app.get_ws(uuid)
        self.assertEqual(before + 1, self._connections())

        handler.on_close()
        handler.on_close()
        self.assertEqual(before, self._connections())
        ws.close()
        await asyncio.sleep(0.1)
        self.assertEqual(before, self._connections())

    @gen_test
    async def test_close_without_open_does_not_decrement(self):
        before = self._connections()
        handler = WebSocketController.__new__(WebSocketController)
        handler._close_handled = False
        handler._counted_connection = False
        handler.application = self._app
        handler.request = mock.Mock(remote_ip="127.0.0.1")
        handler.current_username = None
        WebSocketController.on_close(handler)
        self.assertEqual(before, self._connections())

    @gen_test
    async def test_reconnect_does_not_double_count(self):
        """A resumed uuid is a new connection: +1 for it, -1 for the old one."""
        before = self._connections()
        ws, _ = await self._connect_and_auth()
        ws.close()
        await self._wait_for(lambda: self._connections() == before)
        ws2, _ = await self._connect_and_auth()
        self.assertEqual(before + 1, self._connections())
        ws2.close()
        await self._wait_for(lambda: self._connections() == before)

    @gen_test
    async def test_messages_counted_by_op_and_unknown_bounded(self):
        known_before = self._op_count("NEW_CLIENT")
        other_before = self._op_count("OTHER")
        ws, _ = await self._connect_and_auth()
        await ws.write_message(json.dumps({"OP": "NEW_CLIENT", "DATA": {}}))
        await ws.write_message(json.dumps({"OP": "ATTACKER_OP_1", "DATA": {}}))
        await ws.write_message(json.dumps({"OP": "ATTACKER_OP_2", "DATA": {}}))
        await ws.write_message("not json")
        await self._wait_for(lambda: self._op_count("OTHER") >= other_before + 3)
        self.assertEqual(known_before + 1, self._op_count("NEW_CLIENT"))
        self.assertEqual(other_before + 3, self._op_count("OTHER"))
        self.assertIsNone(
            REGISTRY.get_sample_value(
                "digiscript_ws_messages_total", {"op": "ATTACKER_OP_1"}
            )
        )
        ws.close()

    def test_known_ops_cover_every_op_the_handler_code_compares(self):
        """Every OP literal compared against ``ws_op`` in the controller is known.

        Parses the controller source, so adding an ``elif ws_op == "NEW_OP"``
        branch without updating ``_KNOWN_OPS`` fails here.
        """
        tree = ast.parse(textwrap.dedent(inspect.getsource(WebSocketController)))
        compared = set()
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Name)
                and node.left.id == "ws_op"
            ):
                continue
            for comparator in node.comparators:
                for const in ast.walk(comparator):
                    if isinstance(const, ast.Constant) and isinstance(const.value, str):
                        compared.add(const.value)
        self.assertIn("NEW_CLIENT", compared)  # the walk really finds literals
        self.assertIn("AUTHENTICATE", compared)
        self.assertFalse(compared - WebSocketController._KNOWN_OPS)
        for table in (
            WebSocketController._LEADER_OP_HANDLERS,
            WebSocketController._SCRIPT_ROOM_OP_HANDLERS,
        ):
            self.assertTrue(set(table) <= WebSocketController._KNOWN_OPS)

    def test_failing_gauge_callbacks_do_not_break_the_scrape(self):
        bad_manager = mock.Mock()
        bad_manager.get_active_room.side_effect = RuntimeError("boom")
        with (
            mock.patch.object(
                app_metrics, "_room_managers", weakref.WeakSet([bad_manager])
            ),
            mock.patch.object(
                app_metrics, "_app_has_live_session", side_effect=RuntimeError("x")
            ),
            mock.patch.object(
                app_metrics, "_applications", weakref.WeakSet([self._app])
            ),
            self.assertLogs(get_logger(), level="WARNING") as captured,
        ):
            output = generate_latest().decode()
        self.assertIn("digiscript_collab_rooms 0.0", output)
        self.assertIn("digiscript_show_session_active NaN", output)
        self.assertIn("digiscript_ws_connections", output)
        self.assertTrue(any("active room" in m for m in captured.output))
        self.assertTrue(any("live show session" in m for m in captured.output))

    def test_one_failing_app_does_not_hide_a_live_session_elsewhere(self):
        good, bad = mock.Mock(), mock.Mock()

        def fake(app):
            if app is bad:
                raise RuntimeError("x")
            return True

        # A WeakSet iterates in an address-dependent order, so check both orders
        # explicitly: the failing app must be logged and the live one still count.
        for apps in ([bad, good], [good, bad]):
            with (
                self.subTest(order=["bad" if a is bad else "good" for a in apps]),
                mock.patch.object(app_metrics, "_app_has_live_session", fake),
                mock.patch.object(app_metrics, "_applications", apps),
                self.assertLogs(get_logger(), level="WARNING") as captured,
            ):
                self.assertEqual(1.0, app_metrics._live_session_value())
            self.assertTrue(
                any("live show session" in m for m in captured.output),
                captured.output,
            )

    def test_live_session_value_rule_pinned(self):
        """1 if any app confirms active; else NaN if any failed; else 0."""
        false_app, true_app, bad_app = mock.Mock(), mock.Mock(), mock.Mock()

        def fake(app):
            if app is bad_app:
                raise RuntimeError("x")
            return app is true_app

        cases = (
            ([false_app, bad_app], "nan"),
            ([bad_app, false_app], "nan"),
            ([true_app, bad_app], 1.0),
            ([bad_app, true_app], 1.0),
            ([false_app, false_app], 0.0),
            ([], 0.0),
        )
        for apps, expected in cases:
            with (
                self.subTest(apps=[id(a) for a in apps]),
                mock.patch.object(app_metrics, "_app_has_live_session", fake),
                mock.patch.object(app_metrics, "_applications", apps),
                mock.patch.object(app_metrics, "get_logger"),
            ):
                value = app_metrics._live_session_value()
            if expected == "nan":
                self.assertTrue(math.isnan(value))
            else:
                self.assertEqual(expected, value)

    def test_info_gauge_carries_version(self):
        self.assertEqual(
            1.0,
            REGISTRY.get_sample_value("digiscript_info", {"version": get_version()}),
        )
        app_metrics.register_app_info()  # idempotent
        self.assertEqual(
            1.0,
            REGISTRY.get_sample_value("digiscript_info", {"version": get_version()}),
        )


class TestWSOversizedMessage(DigiScriptTestCase):
    @gen_test
    async def test_message_over_limit_closes_connection(self):
        """The server ends the connection when a message exceeds the size cap.

        The cap is Tornado's ``websocket_max_message_size`` (lowered here).
        Tornado sends a 1009 close frame and then drops the socket while the
        client is still uploading, so a client may observe 1009 or an abnormal
        close; only the termination is asserted.
        """
        limit = 1024 * 1024
        self._app.settings["websocket_max_message_size"] = limit
        conn = await websocket_connect(
            f"ws://127.0.0.1:{self.get_http_port()}/api/v1/ws"
        )
        # Control case: a message under the cap leaves the connection open.
        await conn.write_message("x" * (limit - 1024))
        await asyncio.sleep(0.2)
        conn.ping(b"")
        self.assertIsNone(conn.close_code)
        try:
            await conn.write_message("x" * (limit + 1024))
        except WebSocketClosedError:
            pass  # the server closed while the oversized frame was being sent
        message = await conn.read_message()
        while message is not None:
            message = await conn.read_message()
        self.assertIsNone(message)


class TestWSHandlerMaps(DigiScriptTestCase):
    """Every op in the dispatch maps resolves to a handler method."""

    def test_op_handler_names_resolve(self):
        names = {
            **WebSocketController._LEADER_OP_HANDLERS,
            **WebSocketController._SCRIPT_ROOM_OP_HANDLERS,
        }
        for op, name in names.items():
            self.assertTrue(
                callable(getattr(WebSocketController, name, None)),
                f"{op} maps to missing method {name}",
            )


class TestPasswordResetFanOut(_ReconnectTestBase):
    """Admin password reset: the password change is committed before the
    force-logout fan-out, so the fan-out must never fail the request (review
    round 5); the admin always gets the temporary password back.
    """

    async def _reset(self, target_id):
        return await self._post(
            "/api/v1/auth/reset-password",
            {"user_id": target_id},
            self._token(self.admin_id),
        )

    async def _locked_tab_of_admin2(self):
        ws, uuid = await self._connect_and_auth(self.admin2_id)
        with self._app.get_db().sessionmaker() as session:
            session.get(Session, uuid).is_editor = True
            session.commit()
        return ws, uuid

    @gen_test
    async def test_reset_returns_password_when_client_release_fails(self):
        ws, uuid = await self._locked_tab_of_admin2()
        handler = self._app.get_ws(uuid)
        with mock.patch(
            "services.user_service.release_session_privileges",
            side_effect=RuntimeError("database is locked"),
        ):
            response = await self._reset(self.admin2_id)
        self.assertEqual(200, response.code)
        self.assertIn("temporary_password", json.loads(response.body))
        self.assertIsNone(handler.current_user_id)
        self.assertTrue(self._app.pending_disconnects.is_pending(uuid))
        await self._read_until(ws, action="USER_LOGOUT")
        ws.close()

    @gen_test
    async def test_reset_returns_password_when_whole_fan_out_fails(self):
        """Even an unexpected failure in the fan-out itself falls back to
        logging the user's connections out and starting their deadlines.
        """
        ws, uuid = await self._locked_tab_of_admin2()
        handler = self._app.get_ws(uuid)
        with mock.patch(
            "services.user_service.holders",
            side_effect=RuntimeError("unexpected"),
        ):
            response = await self._reset(self.admin2_id)
        self.assertEqual(200, response.code)
        self.assertIn("temporary_password", json.loads(response.body))
        self.assertIsNone(handler.current_user_id)
        self.assertTrue(self._app.pending_disconnects.is_pending(uuid))
        await self._fire(disconnect_key(uuid))
        self.assertEqual((False, False, self.admin2_id), self._session_row(uuid))
        ws.close()


class TestFileDatabaseWrites(_ReconnectTestBase):
    """Paths that release a client's lock or leadership, on a real SQLite file.

    The in-memory test database shares one connection, so it can't show a caller
    holding an uncommitted write on one connection while the release writes on a
    second one: on a file database that second write blocks the IOLoop for the
    busy timeout and then fails with "database is locked" (review round 4).

    A release that fails doesn't raise: it only logs, and usually leaves the
    client to its grace deadline. So these tests assert that nothing was logged
    as an error and no deadline was needed, rather than timing the call, which
    depends on how fast the runner is.
    """

    def get_app(self):
        with open(self.settings_path, encoding="UTF-8") as file_pointer:
            settings = json.load(file_pointer)
        settings["db_path"] = "sqlite:///" + os.path.join(
            self._test_dir, "digiscript.sqlite"
        )
        with open(self.settings_path, "w", encoding="UTF-8") as file_pointer:
            json.dump(settings, file_pointer)
        return super().get_app()

    async def _editor_leader(self, user_id):
        ws, uuid = await self._connect_and_auth(user_id)
        observer, _ = await self._connect_and_auth(self.admin2_id)
        await self._become_editor(ws, observer)
        self._start_live_session(uuid, user_id)
        return ws, uuid, observer

    def _spy_on_release_fallback(self):
        return mock.patch(
            "services.user_service.schedule_disconnect_deadline",
            wraps=schedule_disconnect_deadline,
        )

    @gen_test(timeout=30)
    async def test_password_change_releases_promptly_on_a_file_database(self):
        """change_password (admin reset) must release straight away on the
        force-logout fan-out, not fall back to the grace deadline.
        """
        ws, uuid, observer = await self._editor_leader(self.admin_id)

        with (
            self._spy_on_release_fallback() as fallback,
            self.assertNoLogs("DigiScript", level="ERROR"),
            self._app.get_db().sessionmaker() as session,
        ):
            user = session.get(User, self.admin_id)
            await self._app.user_service.change_password(
                session, user, PasswordService.generate_temporary_password()
            )

        fallback.assert_not_called()
        self.assertEqual((False, False, self.admin_id), self._session_row(uuid))
        self.assertEqual((None, uuid), self._live_session_state())
        await self._read_until(observer, action="NO_LEADER")
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(1, session.get(User, self.admin_id).token_version)

        observer.close()
        ws.close()

    @gen_test(timeout=30)
    async def test_user_delete_releases_promptly_on_a_file_database(self):
        """Regression guard for the delete path (it holds no writes when it
        force-logs-out, so it was never affected).
        """
        ws, uuid = await self._connect_and_auth(self.viewer_id)
        with self._app.get_db().sessionmaker() as session:
            session.get(Session, uuid).is_cutting = True
            session.commit()
        observer, _ = await self._connect_and_auth(self.admin2_id)

        with (
            self._spy_on_release_fallback() as fallback,
            self.assertNoLogs("DigiScript", level="ERROR"),
        ):
            response = await self._post(
                "/api/v1/auth/delete",
                {"id": self.viewer_id},
                self._token(self.admin_id),
            )

        self.assertEqual(200, response.code)
        fallback.assert_not_called()
        await self._read_until(observer, action="GET_SCRIPT_CONFIG_STATUS")
        row = self._session_row(uuid)
        self.assertFalse(row is not None and row[1])

        observer.close()
        ws.close()


class TestForceLogoutOrdering(_ReconnectTestBase):
    """Force-logout logs every affected connection out before releasing any of
    them, so leadership never bounces through a tab that is about to be logged
    out, and the original leader keeps the claim to reclaim it.
    """

    @gen_test
    async def test_force_logout_does_not_bounce_leadership_and_leader_reclaims(self):
        ws_l, uuid_l = await self._connect_and_auth(self.admin_id)
        ws_t, uuid_t = await self._connect_and_auth(self.admin_id)
        follower, _ = await self._connect_and_auth(self.viewer_id)
        self._start_live_session(uuid_l, self.admin_id)

        with self._app.get_db().sessionmaker() as session:
            user = session.get(User, self.admin_id)
            await self._app.user_service.force_logout_all_sessions(session, user)

        await self._read_until(follower, action="NO_LEADER")
        self.assertNotIn("ELECTED_LEADER", await self._actions(ws_t))
        self.assertEqual((None, uuid_l), self._live_session_state())

        # The original leader tab logs back in and gets leadership back.
        ws_l2 = ws_l
        await ws_l2.write_message(
            json.dumps(
                {"OP": "AUTHENTICATE", "DATA": {"token": self._token(self.admin_id)}}
            )
        )
        _, seen = await self._read_until(ws_l2, op="WS_AUTH_SUCCESS")
        self.assertIn("ELECTED_LEADER", [m.get("ACTION") for m in seen])
        self.assertEqual((uuid_l, None), self._live_session_state())

        follower.close()
        ws_t.close()
        ws_l.close()


class TestWSTokenValidation(DigiScriptTestCase):
    async def _auth_reply(self, token: str) -> dict:
        ws = await websocket_connect(
            self.get_url("/api/v1/ws").replace("http://", "ws://")
        )
        await ws.read_message()  # internal uuid
        await ws.read_message()  # GET_SETTINGS
        await ws.write_message(
            json.dumps({"OP": "AUTHENTICATE", "DATA": {"token": token}})
        )
        reply = json.loads(await ws.read_message())
        ws.close()
        return reply

    @gen_test
    async def test_valid_token_authenticates(self):
        token = craft_token(self._app, make_user(self._app))
        self.assertEqual("WS_AUTH_SUCCESS", (await self._auth_reply(token))["OP"])

    @gen_test
    async def test_stale_token_version_is_rejected(self):
        user_id = make_user(self._app)
        token = craft_token(self._app, user_id)
        bump_token_version(self._app, user_id)
        self.assertEqual("WS_AUTH_ERROR", (await self._auth_reply(token))["OP"])

    @gen_test
    async def test_revoked_token_is_rejected(self):
        token = craft_token(self._app, make_user(self._app))
        await self._app.jwt_service.revoke_token(token)
        self.assertEqual("WS_AUTH_ERROR", (await self._auth_reply(token))["OP"])


class TestNumberedEvents(_WSTestHelpers, DigiScriptTestCase):
    """``ws_send_event`` envelope and the generic ``EVENTS_REPLAY`` op.

    Uses made-up channels only: the framework knows nothing about any resource.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            alice = User(username="alice", password="hashed", is_admin=False)
            bob = User(username="bob", password="hashed", is_admin=False)
            session.add_all([alice, bob])
            session.flush()
            self.alice_id = alice.id
            self.bob_id = bob.id
            session.commit()

    async def _replay(self, ws, channel, since, epoch=None, request_id="r1"):
        await ws.write_message(
            json.dumps(
                {
                    "OP": "EVENTS_REPLAY",
                    "DATA": {
                        "channel": channel,
                        "epoch": epoch or self._app.event_log.epoch,
                        "since": since,
                        "request_id": request_id,
                    },
                }
            )
        )
        msg, _ = await self._read_until(ws, op="EVENTS_REPLAY")
        self.assertEqual("NOOP", msg["ACTION"])
        self.assertEqual(request_id, msg["DATA"]["request_id"])
        return msg["DATA"]

    @gen_test
    async def test_event_envelope_sent_to_every_client_including_anonymous(self):
        ws_anon, _ = await self._connect_and_auth()
        ws_user, _ = await self._connect_and_auth(self.alice_id)
        event = self._app.event_log.record("demo", "DO_IT", {"a": 1}, scope="s1")
        await self._app.ws_send_event(event)
        for ws in (ws_anon, ws_user):
            msg, _ = await self._read_until(ws, action="DO_IT")
            self.assertEqual(
                {
                    "OP": "NOOP",
                    "ACTION": "DO_IT",
                    "DATA": {"a": 1},
                    "EVENT": {
                        "channel": "demo",
                        "epoch": self._app.event_log.epoch,
                        "version": 1,
                        "scope": "s1",
                    },
                },
                msg,
            )

    @gen_test
    async def test_invalid_since_is_answered_with_reset_and_logged(self):
        ws, _ = await self._connect_and_auth()
        self._app.event_log.record("demo", "DO_IT", {})
        for since in (True, "0"):
            with self.assertLogs("DigiScript", level="DEBUG") as logs:
                data = await self._replay(ws, "demo", since)
            self.assertTrue(data["reset"])
            self.assertEqual([], data["events"])
            self.assertIn("invalid channel or since", "".join(logs.output))

    @gen_test
    async def test_non_object_data_is_logged_and_not_answered(self):
        ws, _ = await self._connect_and_auth()
        with self.assertLogs("DigiScript", level="DEBUG") as logs:
            await ws.write_message(json.dumps({"OP": "EVENTS_REPLAY", "DATA": "x"}))
            # Anything sent next is answered first: the bad request got no reply.
            data = await self._replay(ws, "nope", 0, request_id="after")
        self.assertEqual("after", data["request_id"])
        self.assertIn("DATA must be an object", "".join(logs.output))

    @gen_test
    async def test_invalid_channel_is_not_answered(self):
        ws, _ = await self._connect_and_auth()
        await ws.write_message(
            json.dumps(
                {
                    "OP": "EVENTS_REPLAY",
                    "DATA": {"channel": 5, "since": 0, "request_id": "bad"},
                }
            )
        )
        data = await self._replay(ws, "nope", 0, request_id="after")
        self.assertEqual("after", data["request_id"])

    @gen_test
    async def test_logged_channel_names_are_truncated(self):
        ws, _ = await self._connect_and_auth()
        with self.assertLogs("DigiScript", level="DEBUG") as logs:
            await self._replay(ws, "x" * 5000, 0)
        line = next(o for o in logs.output if "EVENTS_REPLAY reset" in o)
        self.assertIn("x" * 64, line)
        self.assertNotIn("x" * 65, line)

    @gen_test
    async def test_client_controlled_failures_never_log_at_info(self):
        ws_anon, _ = await self._connect_and_auth()
        self._app.event_log.record("demo", "DO_IT", {})
        with self.assertNoLogs("DigiScript", level="INFO"):
            await ws_anon.write_message(
                json.dumps({"OP": "EVENTS_REPLAY", "DATA": "x"})
            )
            await self._replay(ws_anon, "demo", True)
            await self._replay(ws_anon, "unknown", 0)
            await self._replay(ws_anon, "demo", 0, epoch="other")
            await self._replay(ws_anon, "demo", -5)
        ws_user, _ = await self._connect_and_auth(self.alice_id)
        with self.assertNoLogs("DigiScript", level="INFO"):
            await self._replay(ws_user, "demo", -5)
            await self._replay(ws_user, "unknown", 0)
            await self._replay(ws_user, "demo", 2**53, epoch="other")

    @gen_test
    async def test_authenticated_reset_on_a_known_channel_logs_at_info(self):
        ws, _ = await self._connect_and_auth(self.alice_id)
        self._app.event_log.record("demo", "DO_IT", {})
        with self.assertLogs("DigiScript", level="INFO") as logs:
            data = await self._replay(ws, "demo", 0, epoch="other")
            # After a restart ``since`` is from the old epoch and may exceed the new
            # version: still a real client, still INFO.
            await self._replay(ws, "demo", 99, epoch="other")
        self.assertTrue(data["reset"])
        resets = [o for o in logs.output if "different epoch" in o]
        self.assertEqual(2, len(resets))
        self.assertTrue(all(o.startswith("INFO") for o in resets))
        self.assertIn("since 99:", resets[1])

    @gen_test
    async def test_huge_since_is_not_written_to_the_log(self):
        ws, _ = await self._connect_and_auth()
        self._app.event_log.record("demo", "DO_IT", {})
        with self.assertLogs("DigiScript", level="DEBUG") as logs:
            await self._replay(ws, "demo", -(10**1000))
            await self._replay(ws, "demo", 10**1000, epoch="other")
        lines = [o for o in logs.output if "EVENTS_REPLAY reset" in o]
        self.assertEqual(2, len(lines))
        for line in lines:
            self.assertIn("out of range", line)
            self.assertLess(len(line), 300)

    @gen_test
    async def test_broadcast_survives_a_client_leaving_during_it(self):
        sent = []

        class Client:
            def __init__(self, clients):
                self.clients = clients

            async def write_message(self, message):
                sent.append(self)
                self.clients.remove(self)

        clients = []
        clients.extend([Client(clients), Client(clients)])
        event = self._app.event_log.record("demo", "DO_IT", {})
        with mock.patch.object(self._app, "clients", clients):
            await self._app.ws_send_event(event)
        self.assertEqual(2, len(sent))

    @gen_test
    async def test_user_audience_event_only_reaches_that_user(self):
        ws_alice, _ = await self._connect_and_auth(self.alice_id)
        ws_bob, _ = await self._connect_and_auth(self.bob_id)
        ws_anon, _ = await self._connect_and_auth()
        private = self._app.event_log.record(
            "prefs", "PRIVATE", {}, audience_user=self.alice_id
        )
        self.assertEqual(f"prefs@user:{self.alice_id}", private.channel)
        await self._app.ws_send_event(private)
        marker = self._app.event_log.record("demo", "MARKER", {})
        await self._app.ws_send_event(marker)

        msg, _ = await self._read_until(ws_alice, action="PRIVATE")
        self.assertEqual(private.channel, msg["EVENT"]["channel"])
        for ws in (ws_bob, ws_anon):
            _, skipped = await self._read_until(ws, action="MARKER")
            self.assertNotIn("PRIVATE", [m.get("ACTION") for m in skipped])

    @gen_test
    async def test_replay_returns_events_after_since(self):
        for i in range(3):
            self._app.event_log.record("demo", "EV", {"i": i}, scope="s")
        ws, _ = await self._connect_and_auth()  # unauthenticated is fine

        reply = await self._replay(ws, "demo", 1)

        self.assertFalse(reply["reset"])
        self.assertEqual(3, reply["version"])
        self.assertEqual(self._app.event_log.epoch, reply["epoch"])
        self.assertEqual(
            [
                {"version": 2, "action": "EV", "data": {"i": 1}, "scope": "s"},
                {"version": 3, "action": "EV", "data": {"i": 2}, "scope": "s"},
            ],
            reply["events"],
        )
        caught_up = await self._replay(ws, "demo", 3, request_id="r2")
        self.assertFalse(caught_up["reset"])
        self.assertEqual([], caught_up["events"])

    @gen_test
    async def test_replay_reset_cases(self):
        for _ in range(5):
            self._app.event_log.record("demo", "EV", {})
        ws, _ = await self._connect_and_auth()

        unknown = await self._replay(ws, "nope", 0)
        self.assertEqual((True, []), (unknown["reset"], unknown["events"]))

        wrong_epoch = await self._replay(ws, "demo", 0, epoch="stale")
        self.assertEqual((True, []), (wrong_epoch["reset"], wrong_epoch["events"]))

        self._app.event_log = EventLog(retention=2)
        for _ in range(5):
            self._app.event_log.record("demo", "EV", {})
        aged = await self._replay(ws, "demo", 1)
        self.assertEqual((True, []), (aged["reset"], aged["events"]))

    @gen_test
    async def test_replay_oversize_is_reset_not_truncated(self):
        for _ in range(5):
            self._app.event_log.record("demo", "EV", {"pad": "x" * 100})
        ws, _ = await self._connect_and_auth()
        with mock.patch.object(WebSocketController, "REPLAY_MAX_BYTES", 100):
            reply = await self._replay(ws, "demo", 0)
        self.assertEqual((True, []), (reply["reset"], reply["events"]))

    @gen_test
    async def test_replay_malformed_requests_are_ignored(self):
        ws, _ = await self._connect_and_auth()
        for data in (None, "x", {"channel": 5, "since": 0}, {"channel": "a"}):
            await ws.write_message(json.dumps({"OP": "EVENTS_REPLAY", "DATA": data}))
        self._app.event_log.record("demo", "EV", {})
        reply = await self._replay(ws, "demo", 0)
        self.assertFalse(reply["reset"])

    @gen_test
    async def test_per_user_channel_authorization(self):
        self._app.event_log.record("prefs", "EV", {"n": 1}, audience_user=self.alice_id)
        channel = f"prefs@user:{self.alice_id}"
        ws_alice, _ = await self._connect_and_auth(self.alice_id)
        ws_bob, _ = await self._connect_and_auth(self.bob_id)
        ws_anon, _ = await self._connect_and_auth()

        own = await self._replay(ws_alice, channel, 0)
        self.assertFalse(own["reset"])
        self.assertEqual([1], [e["version"] for e in own["events"]])

        for ws in (ws_bob, ws_anon):
            denied = await self._replay(ws, channel, 0)
            self.assertEqual((True, []), (denied["reset"], denied["events"]))
            self.assertEqual(0, denied["version"])

        # A name that merely looks user-scoped but is not in the log.
        crafted = await self._replay(ws_bob, f"prefs@user:{self.bob_id}", 0)
        self.assertTrue(crafted["reset"])

    @gen_test
    async def test_replay_reply_goes_to_requester_only(self):
        self._app.event_log.record("demo", "EV", {})
        ws_a, _ = await self._connect_and_auth()
        ws_b, _ = await self._connect_and_auth()
        await self._replay(ws_a, "demo", 0)
        await self._app.ws_send_event(self._app.event_log.record("demo", "MARKER", {}))
        _, skipped = await self._read_until(ws_b, action="MARKER")
        self.assertNotIn("EVENTS_REPLAY", [m.get("OP") for m in skipped])

    def test_replay_op_is_a_known_metric_op(self):
        self.assertIn("EVENTS_REPLAY", WebSocketController._KNOWN_OPS)

    def test_deleting_a_user_clears_their_buffered_events(self):
        self._app.event_log.record("prefs", "EV", {}, audience_user=self.alice_id)
        with self._app.get_db().sessionmaker() as session:
            admin = User(username="root", password="hashed", is_admin=True)
            session.add(admin)
            session.flush()
            admin_id = admin.id
            session.commit()
        token = self._app.jwt_service.create_access_token(data={"user_id": admin_id})
        response = self.fetch(
            f"/api/v2/users?id={self.alice_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(200, response.code)
        channel = f"prefs@user:{self.alice_id}"
        self.assertIsNone(self._app.event_log.since(channel, 0))
        self.assertEqual(1, self._app.event_log.current(channel)[1])


class TestWSRepairLock(_ReconnectTestBase):
    """The lock a client holds while it repairs a revision (issue #1803)."""

    async def _request(self, ws, **data):
        await ws.write_message(json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": data}))
        return json.loads(await ws.read_message())

    async def _refusal(self, ws, **data):
        response = await self._request(ws, **data)
        self.assertEqual("REQUEST_EDIT_FAILURE", response["ACTION"])
        return response["DATA"]["reason"]

    async def _repairer(self):
        ws, uuid = await self._connect_and_auth(self.admin_id)
        response = await self._request(ws, repair=True)
        self.assertEqual("GET_SCRIPT_CONFIG_STATUS", response["ACTION"])
        return ws, uuid

    def _set_collab(self, enabled):
        self._app.digi_settings.settings["collaborative_script_editing"].set_value(
            enabled
        )

    @gen_test
    async def test_granted_in_either_mode_and_released_by_stop(self):
        for collab in (False, True):
            with self.subTest(collab=collab):
                self._set_collab(collab)
                ws, uuid = await self._repairer()
                self.assertTrue(self._session_row(uuid)[0])
                self.assertEqual({uuid}, self._app.repair_clients)
                # Asking again is fine
                response = await self._request(ws, repair=True)
                self.assertEqual("GET_SCRIPT_CONFIG_STATUS", response["ACTION"])

                await ws.write_message(json.dumps({"OP": "STOP_SCRIPT_EDIT"}))
                await self._read_until(ws, action="GET_SCRIPT_CONFIG_STATUS")

                self.assertFalse(self._session_row(uuid)[0])
                self.assertEqual(set(), self._app.repair_clients)
                ws.close()

    @gen_test
    async def test_others_are_refused_while_it_is_held(self):
        ws, _ = await self._repairer()
        other, _ = await self._connect_and_auth(self.admin_id)
        for collab in (False, True):
            with self.subTest(collab=collab):
                self._set_collab(collab)
                self.assertEqual(
                    ERROR_EDIT_BLOCKED_BY_EDITOR,
                    await self._refusal(other, collab=collab),
                )
                self.assertEqual(
                    ERROR_EDIT_BLOCKED_BY_EDITOR,
                    await self._refusal(other, repair=True),
                )
        await other.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS"}))
        response = json.loads(await other.read_message())
        self.assertEqual("REQUEST_EDIT_FAILURE", response["ACTION"])
        ws.close()
        other.close()

    @gen_test
    async def test_refused_to_a_client_which_is_already_editing(self):
        self._set_collab(True)
        ws, uuid = await self._connect_and_auth(self.admin_id)
        await self._request(ws, collab=True)

        self.assertEqual(
            ERROR_REPAIR_BLOCKED_BY_OWN_EDIT, await self._refusal(ws, repair=True)
        )
        self.assertEqual(set(), self._app.repair_clients)
        ws.close()

    @gen_test
    async def test_refused_while_someone_is_cutting(self):
        cutter, _ = await self._connect_and_auth(self.admin_id)
        await cutter.write_message(json.dumps({"OP": "REQUEST_SCRIPT_CUTS"}))
        await cutter.read_message()
        ws, _ = await self._connect_and_auth(self.admin_id)

        await self._refusal(ws, repair=True)

        self.assertEqual(set(), self._app.repair_clients)
        cutter.close()
        ws.close()

    @gen_test
    async def test_a_repairer_views_a_draft_and_cannot_save_or_discard_it(self):
        self._set_collab(True)
        ws, _ = await self._repairer()
        await self._join_room(ws)

        room = self._app.room_manager.get_active_room()
        self.assertEqual(["viewer"], list(room.clients.values()))
        for op, action in (
            ("SAVE_SCRIPT_DRAFT", "SAVE_ERROR"),
            ("DISCARD_SCRIPT_DRAFT", "COLLAB_ERROR"),
        ):
            await ws.write_message(json.dumps({"OP": op, "DATA": {}}))
            response, _ = await self._read_until(ws, action=action)
            self.assertEqual(
                ERROR_INSUFFICIENT_PERMISSIONS, response["DATA"]["error"], op
            )
        ws.close()

    @gen_test
    async def test_survives_a_reload(self):
        ws, uuid = await self._repairer()

        await self._close_and_wait(ws, self._app.get_ws(uuid))
        reloaded = await self._reload(uuid, self.admin_id)

        self.assertTrue(self._session_row(uuid)[0])
        self.assertIn(uuid, self._app.repair_clients)
        reloaded.close()

    @gen_test
    async def test_released_when_the_client_does_not_come_back(self):
        self._set_grace(self.LONG_GRACE)
        ws, uuid = await self._repairer()
        await self._close_and_wait(ws, self._app.get_ws(uuid))

        await self._fire(disconnect_key(uuid))

        self.assertIsNone(self._session_row(uuid))
        self.assertEqual(set(), self._app.repair_clients)

    @gen_test
    async def test_released_with_the_other_privileges(self):
        ws, uuid = await self._repairer()

        ws_session_lifecycle.release_session_privileges(self._app, uuid, "test")

        self.assertFalse(self._session_row(uuid)[0])
        self.assertEqual(set(), self._app.repair_clients)
        ws.close()
