import signal

import tornado.escape

from models.mics import Microphone
from models.script import Script, ScriptRevision
from models.show import Act, Scene, Show, ShowScriptType
from models.user import User
from test.conftest import DigiScriptTestCase


class TestMicrophoneController(DigiScriptTestCase):
    """Test suite for /api/v1/show/microphones endpoint."""

    def setUp(self):
        super().setUp()
        # Create a test show
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_microphones_empty(self):
        """Test GET /api/v1/show/microphones with no microphones.

        This tests the query at line 25-28 in controllers/api/show/microphones.py:
        session.scalars(select(Microphone).where(Microphone.show_id == show.id)).all()
        """
        response = self.fetch("/api/v1/show/microphones")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("microphones", response_body)
        self.assertEqual([], response_body["microphones"])

    def test_get_microphones_with_data(self):
        """Test GET /api/v1/show/microphones with existing microphones."""
        # Create test microphones
        with self._app.get_db().sessionmaker() as session:
            mic1 = Microphone(show_id=self.show_id, name="Mic 1", description="Test")
            mic2 = Microphone(show_id=self.show_id, name="Mic 2", description="Test")
            session.add(mic1)
            session.add(mic2)
            session.commit()

        response = self.fetch("/api/v1/show/microphones")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(2, len(response_body["microphones"]))
        mic_names = [m["name"] for m in response_body["microphones"]]
        self.assertIn("Mic 1", mic_names)
        self.assertIn("Mic 2", mic_names)


class TestMicrophoneAllocationsController(DigiScriptTestCase):
    """Test suite for /api/v1/show/microphones/allocations endpoint."""

    def setUp(self):
        super().setUp()
        # Create a test show
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_allocations_empty(self):
        """Test GET /api/v1/show/microphones/allocations with no microphones.

        This tests the query at line 192-195 in microphones.py:
        session.scalars(select(Microphone).where(Microphone.show_id == show.id)).all()
        """
        response = self.fetch("/api/v1/show/microphones/allocations")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("allocations", response_body)
        self.assertEqual({}, response_body["allocations"])

    def test_get_allocations_with_microphones(self):
        """Test GET allocations with existing microphones."""
        # Create test microphones
        with self._app.get_db().sessionmaker() as session:
            mic = Microphone(show_id=self.show_id, name="Mic 1", description="Test")
            session.add(mic)
            session.flush()
            mic_id = mic.id
            session.commit()

        response = self.fetch("/api/v1/show/microphones/allocations")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn(str(mic_id), response_body["allocations"])


class TestMicrophoneSuggestLoopedChain(DigiScriptTestCase):
    """A scene chain which loops must not hang mic suggestion."""

    def test_suggest_returns(self):
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            act = Act(show_id=show.id, name="Act 1", interval_after=False)
            session.add(act)
            session.flush()
            first = Scene(show_id=show.id, act_id=act.id, name="A")
            session.add(first)
            session.flush()
            second = Scene(
                show_id=show.id, act_id=act.id, name="B", previous_scene_id=first.id
            )
            session.add(second)
            session.flush()
            first.previous_scene_id = second.id
            act.first_scene_id = first.id
            show.first_act_id = act.id
            session.add(Microphone(show_id=show.id, name="Mic 1"))
            admin = User(username="admin", password="x", is_admin=True)
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            revision = ScriptRevision(script_id=script.id, revision=1)
            session.add(revision)
            session.flush()
            script.current_revision = revision.id
            session.add(admin)
            session.commit()
            token = self._app.jwt_service.create_access_token(
                data={"user_id": admin.id}
            )
            self._app.digi_settings.settings["current_show"].set_value(show.id)

        def timeout(*_):
            raise AssertionError("the chain walk did not stop")

        previous = signal.signal(signal.SIGALRM, timeout)
        signal.alarm(10)
        try:
            response = self.fetch(
                "/api/v1/show/microphones/suggest",
                method="POST",
                body=tornado.escape.json_encode(
                    {
                        "excluded_mics": [],
                        "static_characters": [],
                        "gap_mode": "leave_gaps",
                    }
                ),
                headers={"Authorization": f"Bearer {token}"},
            )
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
        self.assertEqual(200, response.code, response.body)
