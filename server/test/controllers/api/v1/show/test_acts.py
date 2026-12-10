from unittest import mock

import tornado.escape

from models.show import Act, Scene, Show, ShowScriptType
from test.conftest import DigiScriptTestCase
from test.helpers.order_fixtures import RunningOrderApiMixin
from utils.show.running_order import PositionError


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
    """Adding, editing and deleting acts keeps the running order intact."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()

    def test_adding_with_form_defaults_keeps_everything_in_order(self):
        a1 = self.add_act("A1", previous_act_id=None)
        a2 = self.add_act("A2", previous_act_id=None)
        self.assertEqual([(a1, []), (a2, [])], self.order_of())
        self.assertEqual({"acts": [], "scenes": []}, self.not_in_order())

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
        before = self.chain_pointers()
        code, _ = self.api(
            "PATCH",
            "/api/v1/show/act",
            {"id": a1, "name": "Renamed", "interval_after": True},
        )
        self.assertEqual(200, code)
        self.assertEqual(before, self.chain_pointers())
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

        # Before the fix the handler spins forever and blocks the whole event loop.
        with self.fails_if_hangs("request did not return: the loop check hangs"):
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
            order = self.not_in_order()
        self.assertEqual(200, code)
        listed = [a for a, _ in self.order_of()] + order["acts"]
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
        self.assertEqual([], self.order_of())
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

    def test_adding_items_to_a_broken_show_does_not_hang_or_fork(self):
        built = self.build_broken_show()
        walked_before = [a for a, _ in self.order_of()]
        new_act = self.add_act("New")
        self.assertEqual(walked_before + [new_act], [a for a, _ in self.order_of()])
        # the items that were out stay out
        self.assertIn(built["loose_act"], self.not_in_order()["acts"])
        # the stored pointers: the new act follows the last act, and nothing else does
        pointers = self.chain_pointers()
        self.assertEqual(walked_before[-1], pointers.acts[new_act].previous_act_id)
        followers = [
            a for a, link in pointers.acts.items() if link.previous_act_id == new_act
        ]
        self.assertEqual([], followers)

    def test_first_act_and_first_scene_are_set(self):
        a1 = self.add_act("A1")
        s1 = self.add_scene(a1)
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(a1, session.get(Show, self.show_id).first_act_id)
            self.assertEqual(s1, session.get(Act, a1).first_scene_id)

    def test_act_defaults_to_the_end(self):
        a1 = self.add_act()
        a2 = self.add_act()
        a3 = self.add_act()
        self.assertEqual([a1, a2, a3], [a for a, _ in self.order_of()])

    def test_act_at_index(self):
        a1 = self.add_act()
        a2 = self.add_act()
        top = self.add_act("Top", index=0)
        middle = self.add_act("Middle", index=2)
        beyond = self.add_act("Beyond", index=99)
        self.assertEqual([top, a1, middle, a2, beyond], [a for a, _ in self.order_of()])
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(top, session.get(Show, self.show_id).first_act_id)

    def test_act_after_another(self):
        a1 = self.add_act()
        a2 = self.add_act()
        between = self.add_act("Between", after_act_id=a1)
        self.assertEqual([a1, between, a2], [a for a, _ in self.order_of()])

    def test_invalid_positions_create_nothing(self):
        a1 = self.add_act()
        before = self.db_chains()
        cases = [
            ("act", {"index": -1}),
            ("act", {"after_act_id": 999}),
            ("act", {"index": 0, "after_act_id": a1}),
            ("act", {"index": "0"}),
            ("act", {"index": True}),
            ("scene", {"after_scene_id": 999}),
            ("scene", {"index": -3}),
        ]
        for kind, position in cases:
            with self.subTest(kind, position=position):
                if kind == "act":
                    path, body = (
                        "/api/v1/show/act",
                        {"name": "n", "interval_after": False},
                    )
                else:
                    path, body = "/api/v1/show/scene", {"act_id": a1, "name": "n"}
                code, _ = self.api("POST", path, {**body, **position})
                self.assertEqual(400, code)
                self.assertEqual(before, self.db_chains())

    def test_response_carries_the_new_token_and_id(self):
        code, body = self.api(
            "POST", "/api/v1/show/act", {"name": "n", "interval_after": False}
        )
        self.assertEqual(200, code)
        self.assertEqual(self.get_order()["token"], body["token"])
        self.assertEqual([], body["removed_crew_assignments"])

    def test_every_chain_change_returns_the_new_token(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        s1 = self.add_scene(a1, "S1")
        s2 = self.add_scene(a1, "S2")
        changes = {
            "first_scene": (
                "POST",
                "/api/v1/show/act/first_scene",
                {"act_id": a1, "scene_id": s2},
            ),
            "DELETE act": ("DELETE", f"/api/v1/show/act?id={a2}", None),
        }
        for name, (method, path, request) in changes.items():
            with self.subTest(name):
                code, body = self.api(method, path, request)
                self.assertEqual(200, code, body)
                self.assertEqual(self.get_order()["token"], body["token"])
                self.assertEqual([], body["removed_crew_assignments"])
        self.assertEqual([(a1, [s2, s1])], self.order_of())


class TestActOrderEdges(RunningOrderApiMixin, DigiScriptTestCase):
    """Deleting items outside the order, notifications, and other shows' acts."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()

    def test_deleting_an_act_that_is_not_in_the_order(self):
        built = self.build_broken_show()
        before = self.order_of()
        code, body = self.api("DELETE", f"/api/v1/show/act?id={built['loose_act']}")
        self.assertEqual(200, code, body)
        self.assertEqual(before, self.order_of())
        self.assertNotIn(built["loose_act"], self.chain_pointers().acts)

    def test_every_change_refreshes_acts_scenes_and_show_details(self):
        sender = mock.AsyncMock()
        with mock.patch.object(self._app, "ws_send_to_all", sender):
            a1 = self.add_act("A1")
            self.api("DELETE", f"/api/v1/show/act?id={a1}")
        actions = [call.args[1] for call in sender.await_args_list]
        for expected in ("GET_ACT_LIST", "GET_SCENE_LIST", "GET_SHOW_DETAILS"):
            self.assertEqual(2, actions.count(expected), actions)

    def test_another_shows_acts_cannot_be_changed(self):
        self.add_act("Mine")
        other_show, other_act, other_scene = self.make_other_show()
        before = (self.db_chains(), self.db_chains(other_show))
        requests = [
            (
                "PATCH",
                "/api/v1/show/act",
                {"id": other_act, "name": "Taken", "interval_after": True},
            ),
            ("DELETE", f"/api/v1/show/act?id={other_act}", None),
            (
                "POST",
                "/api/v1/show/act/first_scene",
                {"act_id": other_act, "scene_id": other_scene},
            ),
        ]
        for method, path, body in requests:
            with self.subTest(method, path=path):
                code, _ = self.api(method, path, body)
                self.assertEqual(404, code)
                self.assertEqual(before, (self.db_chains(), self.db_chains(other_show)))

    def test_ids_that_are_not_whole_numbers_are_refused(self):
        act = self.add_act("Act")
        scene = self.add_scene(act)
        before = self.db_chains()
        edit = {"name": "n", "interval_after": False}
        for bad in (str(act), True, 1.5):
            requests = [
                ("PATCH", "/api/v1/show/act", {**edit, "id": bad}),
                (
                    "POST",
                    "/api/v1/show/act/first_scene",
                    {"act_id": bad, "scene_id": scene},
                ),
                (
                    "POST",
                    "/api/v1/show/act/first_scene",
                    {"act_id": act, "scene_id": bad},
                ),
            ]
            for method, url, body in requests:
                with self.subTest(method, url=url, body=body):
                    code, response = self.api(method, url, body)
                    self.assertEqual(400, code, response)
                    self.assertEqual(before, self.db_chains())

    def test_a_position_refused_after_the_row_is_flushed_saves_nothing(self):
        self.add_act("Act")
        before = self.db_chains()
        # The first call is the check made before writing, the second one places the
        # new row, which has been flushed by then.
        with mock.patch(
            "services.running_order_service.insert_act",
            side_effect=[None, PositionError("diverged")],
        ):
            code, _ = self.api(
                "POST", "/api/v1/show/act", {"name": "n", "interval_after": False}
            )
        self.assertEqual(400, code)
        self.assertEqual(before, self.db_chains())
