import signal

import tornado.escape

from models.show import Act, Scene, Show, ShowScriptType
from test.conftest import DigiScriptTestCase
from test.helpers.order_fixtures import RunningOrderApiMixin


class TestActController(DigiScriptTestCase):
    """Test suite for /api/v1/show/act endpoint."""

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

    def test_get_acts_empty(self):
        """Test GET /api/v1/show/act with no acts.

        This tests the query at line 25-26 in acts.py:
        session.scalars(select(Act).where(Act.show_id == show.id)).all()
        """
        response = self.fetch("/api/v1/show/act")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("acts", response_body)
        self.assertEqual([], response_body["acts"])

    def test_get_acts_with_data(self):
        """Test GET /api/v1/show/act with existing acts."""
        # Create test acts
        with self._app.get_db().sessionmaker() as session:
            act1 = Act(show_id=self.show_id, name="Act 1", interval_after=False)
            act2 = Act(
                show_id=self.show_id,
                name="Act 2",
                interval_after=True,
                previous_act_id=None,
            )
            session.add(act1)
            session.add(act2)
            session.commit()

        response = self.fetch("/api/v1/show/act")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(2, len(response_body["acts"]))
        act_names = [act["name"] for act in response_body["acts"]]
        self.assertIn("Act 1", act_names)
        self.assertIn("Act 2", act_names)


class TestActRunningOrder(RunningOrderApiMixin, DigiScriptTestCase):
    """Acts can no longer corrupt the running order (hand-off section 4)."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()

    def test_adding_with_form_defaults_keeps_everything_in_order(self):
        a1 = self.add_act("A1", previous_act_id=None)
        a2 = self.add_act("A2", previous_act_id=None)
        self.assertEqual([(a1, []), (a2, [])], self.order_of())
        self.assertEqual({"acts": [], "scenes": []}, self.get_order()["not_in_order"])

    def test_client_supplied_previous_act_is_ignored(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        a3 = self.add_act("A3", previous_act_id=a1)  # would fork if honoured
        self.assertEqual([a1, a2, a3], [a for a, _ in self.order_of()])

    def test_patch_ignores_previous_act(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        for previous in (None, a2, a1):
            code, _ = self.api(
                "PATCH",
                "/api/v1/show/act",
                {
                    "id": a2,
                    "name": "A2",
                    "interval_after": False,
                    "previous_act_id": previous,
                },
            )
            self.assertEqual(200, code)
            self.assertEqual([a1, a2], [a for a, _ in self.order_of()])

    def test_patch_renames_and_sets_interval_without_touching_order(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        before = self.get_order()["token"]
        code, _ = self.api(
            "PATCH",
            "/api/v1/show/act",
            {"id": a1, "name": "Renamed", "interval_after": True},
        )
        self.assertEqual(200, code)
        self.assertEqual(before, self.get_order()["token"])
        code, body = self.api("GET", "/api/v1/show/act")
        acts = {a["id"]: a for a in body["acts"]}
        self.assertEqual(
            ("Renamed", True), (acts[a1]["name"], acts[a1]["interval_after"])
        )
        self.assertEqual([a1, a2], [a for a, _ in self.order_of()])

    def test_patch_on_a_loop_in_stored_data_does_not_hang(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        a3 = self.add_act("A3")
        a4 = self.add_act("A4")
        with self._app.get_db().sessionmaker() as session:
            # a genuine loop in the stored pointers: A1 <- A3 <- A2 <- A1
            session.get(Act, a1).previous_act_id = a3
            session.get(Act, a3).previous_act_id = a2
            session.get(Act, a2).previous_act_id = a1

            session.commit()

        def hang(*_):
            raise TimeoutError("request did not return: the loop check hangs")

        # Before the fix the handler spins forever and blocks the whole event loop, so
        # a signal is the only way to get the test out of it.
        signal.signal(signal.SIGALRM, hang)
        signal.alarm(10)
        try:
            code, _ = self.api(
                "PATCH",
                "/api/v1/show/act",
                {
                    "id": a4,
                    "name": "A4",
                    "interval_after": False,
                    "previous_act_id": a1,
                },
            )
            order = self.get_order()
        finally:
            signal.alarm(0)
        self.assertEqual(200, code)
        listed = [a["id"] for a in order["acts"]] + order["not_in_order"]["acts"]
        self.assertEqual(sorted([a1, a2, a3, a4]), sorted(listed))

    def test_deleting_the_first_act_promotes_the_next(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        a3 = self.add_act("A3")
        code, _ = self.api("DELETE", f"/api/v1/show/act?id={a1}")
        self.assertEqual(200, code)
        self.assertEqual([(a2, []), (a3, [])], self.order_of())
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(a2, session.get(Show, self.show_id).first_act_id)

    def test_deleting_the_middle_act_joins_up_and_takes_its_scenes(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        a3 = self.add_act("A3")
        s2 = self.add_scene(a2)
        self.api("DELETE", f"/api/v1/show/act?id={a2}")
        self.assertEqual([(a1, []), (a3, [])], self.order_of())
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Scene, s2))

    def test_deleting_the_last_act_empties_the_order(self):
        a1 = self.add_act("A1")
        self.api("DELETE", f"/api/v1/show/act?id={a1}")
        self.assertEqual([], self.get_order()["acts"])
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Show, self.show_id).first_act_id)

    def test_delete_of_unknown_act(self):
        code, _ = self.api("DELETE", "/api/v1/show/act?id=999")
        self.assertEqual(404, code)

    def test_first_scene_endpoint_moves_the_scene_to_the_front(self):
        a1 = self.add_act("A1")
        s1 = self.add_scene(a1)
        s2 = self.add_scene(a1)
        code, body = self.api(
            "POST", "/api/v1/show/act/first_scene", {"act_id": a1, "scene_id": s2}
        )
        self.assertEqual(200, code, body)
        self.assertEqual([(a1, [s2, s1])], self.order_of())

    def test_first_scene_endpoint_cannot_clear_the_first_scene(self):
        a1 = self.add_act("A1")
        s1 = self.add_scene(a1)
        code, _ = self.api(
            "POST", "/api/v1/show/act/first_scene", {"act_id": a1, "scene_id": None}
        )
        self.assertEqual(400, code)
        self.assertEqual([(a1, [s1])], self.order_of())

    def test_first_scene_endpoint_refuses_a_scene_from_another_act(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        s1 = self.add_scene(a1)
        code, _ = self.api(
            "POST", "/api/v1/show/act/first_scene", {"act_id": a2, "scene_id": s1}
        )
        self.assertEqual(400, code)
        self.assertEqual([(a1, [s1]), (a2, [])], self.order_of())
