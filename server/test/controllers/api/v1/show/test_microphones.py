import tornado.escape

from models.mics import Microphone
from models.show import Act, Scene, Show, ShowScriptType
from test.conftest import DigiScriptTestCase
from test.helpers.order_fixtures import RunningOrderApiMixin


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


class TestMicrophoneSuggestRunningOrder(RunningOrderApiMixin, DigiScriptTestCase):
    """Mic auto-populate walks the running order, so bad chains cannot hang it."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()
        self.act1 = self.add_act("Act 1", interval_after=True)
        self.act2 = self.add_act("Act 2")
        self.s1 = self.add_scene(self.act1, "Scene 1")
        self.s2 = self.add_scene(self.act1, "Scene 2")
        self.s3 = self.add_scene(self.act2, "Scene 3")
        self.post_page(self.act1, self.s1, 1)
        self.post_page(self.act1, self.s2, 2)
        self.post_page(self.act2, self.s3, 3)
        with self._app.get_db().sessionmaker() as session:
            session.add(Microphone(show_id=self.show_id, name="Mic 1", description=""))
            session.commit()

    def suggest(self):
        return self.api(
            "POST",
            "/api/v1/show/microphones/suggest",
            {"excluded_mics": [], "static_characters": [], "gap_mode": "no_gaps"},
        )

    def test_suggests_across_the_running_order(self):
        code, body = self.suggest()
        self.assertEqual(200, code, body)
        scenes = {int(s) for alloc in body["allocations"].values() for s in alloc}
        self.assertEqual({self.s1, self.s2, self.s3}, scenes)

    def test_follows_the_current_order_after_a_reorder(self):
        free = self.add_scene(self.act1, "Free")
        self.put_order([(self.act1, [self.s1, free, self.s2]), (self.act2, [self.s3])])
        code, body = self.suggest()
        self.assertEqual(200, code, body)
        scenes = {int(s) for alloc in body["allocations"].values() for s in alloc}
        # the suggestion covers every scene of the new order, including the new one
        self.assertEqual({self.s1, free, self.s2, self.s3}, scenes)

    def test_loops_in_the_stored_chains_do_not_hang(self):
        with self._app.get_db().sessionmaker() as session:
            # genuine loops in the stored pointers: s1 <-> s2 and act1 <-> act2
            session.get(Scene, self.s1).previous_scene_id = self.s2
            session.get(Scene, self.s2).previous_scene_id = self.s1
            session.get(Act, self.act1).previous_act_id = self.act2
            session.get(Act, self.act2).previous_act_id = self.act1
            session.get(Act, self.act1).first_scene_id = self.s1
            session.commit()

        # Before the fix this spins forever and blocks the event loop.
        with self.fails_if_hangs("auto-populate hung on a loop in the stored chains"):
            code, body = self.suggest()
        self.assertEqual(200, code, body)

    def test_a_scene_attached_to_its_act_but_not_to_the_show_is_used(self):
        # Old data: the walk reaches the scene through its act, so the lookup has to
        # find it there too.
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.s2).show_id = None
            session.commit()
        code, body = self.suggest()
        self.assertEqual(200, code, body)
        scenes = {int(s) for alloc in body["allocations"].values() for s in alloc}
        self.assertEqual({self.s1, self.s2, self.s3}, scenes)

    def test_a_show_with_no_act_in_the_order_is_refused(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Show, self.show_id).first_act_id = None
            session.commit()
        code, body = self.suggest()
        self.assertEqual(400, code)
        self.assertEqual("No acts in show", body["message"])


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
