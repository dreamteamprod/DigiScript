import asyncio

import tornado.escape
from sqlalchemy import select
from tornado.httpclient import HTTPRequest
from tornado.testing import gen_test

from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptLineType,
    ScriptRevision,
)
from models.session import Session, ShowSession
from models.show import Show, ShowScriptType
from models.user import User
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import create_show_script_revision


class TestSessionsController(DigiScriptTestCase):
    """Test suite for /api/v1/show/sessions endpoint."""

    def setUp(self):
        super().setUp()
        # Create a test show
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Test Revision"
            )
            session.add(revision)
            session.flush()
            self.revision_id = revision.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_sessions_empty(self):
        """Test GET /api/v1/show/sessions with no sessions.

        This tests the query at line 26-29 in controllers/api/show/sessions.py:
        session.scalars(select(ShowSession).where(ShowSession.show_id == show.id)).all()
        """
        response = self.fetch("/api/v1/show/sessions")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("sessions", response_body)
        self.assertEqual([], response_body["sessions"])

    def test_get_sessions_with_data(self):
        """Test GET /api/v1/show/sessions with existing sessions."""
        # Create test show sessions
        with self._app.get_db().sessionmaker() as session:
            show_session1 = ShowSession(
                show_id=self.show_id,
                script_revision_id=self.revision_id,
                user_id=None,
            )
            show_session2 = ShowSession(
                show_id=self.show_id,
                script_revision_id=self.revision_id,
                user_id=None,
            )
            session.add(show_session1)
            session.add(show_session2)
            session.commit()

        response = self.fetch("/api/v1/show/sessions")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(2, len(response_body["sessions"]))

    def test_start_session_invalid_json_returns_400(self):
        """A malformed body reaches the JSON helper (a show is loaded) and gets 400."""
        token = self._create_and_login_admin()
        for body in ("nope", "[1]"):
            with self.subTest(body=body):
                response = self.fetch(
                    "/api/v1/show/sessions/start",
                    method="POST",
                    body=body,
                    headers={"Authorization": f"Bearer {token}"},
                    raise_error=False,
                )
                self.assertEqual(400, response.code)

    def test_start_session_valid_json_reaches_handler(self):
        """Control for the test above: a valid body gets the handler's own error."""
        token = self._create_and_login_admin()
        response = self.fetch(
            "/api/v1/show/sessions/start",
            method="POST",
            body="{}",
            headers={"Authorization": f"Bearer {token}"},
            raise_error=False,
        )
        self.assertEqual(400, response.code)
        self.assertEqual(
            "session_id missing", tornado.escape.json_decode(response.body)["message"]
        )


class TestSessionStartReadiness(DigiScriptTestCase):
    """A session only starts on a script which is ready for a live show (#1803)."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show, _, revision = create_show_script_revision(session)
            user = User(username="admin", password="x", is_admin=True)
            session.add(user)
            session.flush()
            session.add(Session(internal_id="tab", user_id=user.id))
            self.show_id = show.id
            self.revision_id = revision.id
            self.token = self._app.jwt_service.create_access_token(
                data={"user_id": user.id}
            )
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def _request(self):
        return HTTPRequest(
            self.get_url("/api/v1/show/sessions/start"),
            method="POST",
            body=tornado.escape.json_encode({"session_id": "tab"}),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _start(self):
        return self.io_loop.run_sync(
            lambda: self.http_client.fetch(self._request(), raise_error=False)
        )

    def _add_line(self, page):
        with self._app.get_db().sessionmaker() as session:
            line = ScriptLine(page=page, line_type=ScriptLineType.DIALOGUE)
            session.add(line)
            session.flush()
            session.add(
                ScriptLineRevisionAssociation(
                    revision_id=self.revision_id, line_id=line.id
                )
            )

    def _current_session(self):
        with self._app.get_db().sessionmaker() as session:
            return session.get(Show, self.show_id).current_session_id

    def test_a_ready_script_starts(self):
        self._add_line(1)

        self.assertEqual(200, self._start().code)
        self.assertIsNotNone(self._current_session())

    def test_an_unready_script_is_refused(self):
        self._add_line(None)

        response = self._start()

        self.assertEqual(409, response.code)
        self.assertEqual(
            "Revision 1 isn't ready for a live show: 1 line(s) shown on page 1 have "
            "no page number. Fix it on the Revisions tab.",
            tornado.escape.json_decode(response.body)["message"],
        )
        self.assertIsNone(self._current_session())

    def test_no_current_revision_is_refused(self):
        with self._app.get_db().sessionmaker() as session:
            session.scalar(select(Script)).current_revision = None

        response = self._start()

        self.assertEqual(400, response.code)
        self.assertEqual(
            "Script does not have a current revision",
            tornado.escape.json_decode(response.body)["message"],
        )

    @gen_test
    async def test_start_waits_for_the_script_lock(self):
        async with self._app.room_manager.script_lock:
            pending = self.http_client.fetch(self._request(), raise_error=False)
            await asyncio.sleep(0.2)
            self.assertFalse(pending.done())
            # A save made while waiting is seen by the check
            self._add_line(None)

        self.assertEqual(409, (await pending).code)
