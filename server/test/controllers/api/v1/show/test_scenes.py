from unittest import mock

import tornado.escape

from models.show import Act, Scene, Show, ShowScriptType
from test.conftest import DigiScriptTestCase
from test.helpers.order_fixtures import RunningOrderApiMixin
from utils.show.running_order import PositionError


class TestSceneController(DigiScriptTestCase):
    """Test suite for /api/v1/show/scene endpoint."""

    def setUp(self):
        super().setUp()
        # Create a test show and act
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            act = Act(show_id=show.id, name="Act 1", interval_after=False)
            session.add(act)
            session.flush()
            self.act_id = act.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_scenes_empty(self):
        """Test GET /api/v1/show/scene with no scenes.

        This tests the query at line 25-26 in scenes.py:
        session.scalars(select(Scene).where(Scene.show_id == show.id)).all()
        """
        response = self.fetch("/api/v1/show/scene")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("scenes", response_body)
        self.assertEqual([], response_body["scenes"])

    def test_get_scenes_with_data(self):
        """Test GET /api/v1/show/scene with existing scenes."""
        # Create test scenes
        with self._app.get_db().sessionmaker() as session:
            scene1 = Scene(
                show_id=self.show_id,
                act_id=self.act_id,
                name="Scene 1",
                previous_scene_id=None,
            )
            scene2 = Scene(
                show_id=self.show_id,
                act_id=self.act_id,
                name="Scene 2",
                previous_scene_id=None,
            )
            session.add(scene1)
            session.add(scene2)
            session.commit()

        response = self.fetch("/api/v1/show/scene")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(2, len(response_body["scenes"]))
        scene_names = [scene["name"] for scene in response_body["scenes"]]
        self.assertIn("Scene 1", scene_names)
        self.assertIn("Scene 2", scene_names)


class TestSceneRunningOrder(RunningOrderApiMixin, DigiScriptTestCase):
    """Adding, editing and deleting scenes keeps the running order intact."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()
        self.a1 = self.add_act("A1")
        self.a2 = self.add_act("A2")

    def test_adding_with_form_defaults_keeps_everything_in_order(self):
        s1 = self.add_scene(self.a1, previous_scene_id=None)
        s2 = self.add_scene(self.a1, previous_scene_id=None)
        self.assertEqual([(self.a1, [s1, s2]), (self.a2, [])], self.order_of())
        self.assertEqual({"acts": [], "scenes": []}, self.not_in_order())

    def test_client_supplied_previous_scene_is_ignored(self):
        s1 = self.add_scene(self.a1)
        s2 = self.add_scene(self.a1)
        s3 = self.add_scene(self.a1, previous_scene_id=s1)  # would fork if honoured
        self.assertEqual([s1, s2, s3], dict(self.order_of())[self.a1])

    def test_patch_ignores_previous_scene(self):
        s1 = self.add_scene(self.a1)
        s2 = self.add_scene(self.a1)
        for previous in (None, s2, s1):
            code, _ = self.api(
                "PATCH",
                "/api/v1/show/scene",
                {
                    "scene_id": s2,
                    "act_id": self.a1,
                    "name": "S2",
                    "previous_scene_id": previous,
                },
            )
            self.assertEqual(200, code)
            self.assertEqual([s1, s2], dict(self.order_of())[self.a1])

    def test_patch_renames_without_touching_order(self):
        s1 = self.add_scene(self.a1)
        before = self.chain_pointers()
        code, _ = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": s1, "act_id": self.a1, "name": "Renamed"},
        )
        self.assertEqual(200, code)
        self.assertEqual(before, self.chain_pointers())
        code, body = self.api("GET", "/api/v1/show/scene")
        self.assertEqual("Renamed", body["scenes"][0]["name"])

    def test_two_scenes_cannot_follow_the_same_scene(self):
        s1 = self.add_scene(self.a1)
        s2 = self.add_scene(self.a1, previous_scene_id=s1)
        s3 = self.add_scene(self.a1, previous_scene_id=s1)
        self.assertEqual([s1, s2, s3], dict(self.order_of())[self.a1])

    def test_moving_a_scene_to_another_act_keeps_both_chains(self):
        s1 = self.add_scene(self.a1)
        s2 = self.add_scene(self.a1)
        s3 = self.add_scene(self.a1)
        t1 = self.add_scene(self.a2)
        code, _ = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": s2, "act_id": self.a2, "name": "S2"},
        )
        self.assertEqual(200, code)
        self.assertEqual([(self.a1, [s1, s3]), (self.a2, [t1, s2])], self.order_of())
        code, body = self.api("GET", "/api/v1/show/scene")
        self.assertEqual(self.a2, {s["id"]: s for s in body["scenes"]}[s2]["act"])

    def test_patch_to_an_unknown_act_is_refused(self):
        s1 = self.add_scene(self.a1)
        code, _ = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": s1, "act_id": 999, "name": "S1"},
        )
        self.assertEqual(404, code)
        self.assertEqual([(self.a1, [s1]), (self.a2, [])], self.order_of())

    def test_deleting_the_first_scene_promotes_the_next(self):
        s1 = self.add_scene(self.a1)
        s2 = self.add_scene(self.a1)
        s3 = self.add_scene(self.a1)
        self.api("DELETE", f"/api/v1/show/scene?id={s1}")
        self.assertEqual([s2, s3], dict(self.order_of())[self.a1])
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(s2, session.get(Act, self.a1).first_scene_id)

    def test_deleting_a_middle_scene_joins_up(self):
        s1 = self.add_scene(self.a1)
        s2 = self.add_scene(self.a1)
        s3 = self.add_scene(self.a1)
        self.api("DELETE", f"/api/v1/show/scene?id={s2}")
        self.assertEqual([s1, s3], dict(self.order_of())[self.a1])

    def test_deleting_the_only_scene_leaves_an_empty_act(self):
        s1 = self.add_scene(self.a1)
        self.api("DELETE", f"/api/v1/show/scene?id={s1}")
        self.assertEqual([(self.a1, []), (self.a2, [])], self.order_of())
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Act, self.a1).first_scene_id)

    def test_delete_of_unknown_scene(self):
        code, _ = self.api("DELETE", "/api/v1/show/scene?id=999")
        self.assertEqual(404, code)


class TestAddSceneAtPosition(RunningOrderApiMixin, DigiScriptTestCase):
    """A new scene goes where it is asked, within its own act."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()

    def test_scene_at_index_and_after_another(self):
        a1 = self.add_act()
        s1 = self.add_scene(a1)
        s2 = self.add_scene(a1)
        top = self.add_scene(a1, "Top", index=0)
        between = self.add_scene(a1, "Between", after_scene_id=s1)
        self.assertEqual([top, s1, between, s2], dict(self.order_of())[a1])
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(top, session.get(Act, a1).first_scene_id)

    def test_scene_position_is_within_its_own_act(self):
        a1 = self.add_act()
        a2 = self.add_act()
        s1 = self.add_scene(a1)
        t1 = self.add_scene(a2)
        code, _ = self.api(
            "POST",
            "/api/v1/show/scene",
            {"act_id": a2, "name": "X", "after_scene_id": s1},
        )
        self.assertEqual(400, code)
        self.assertEqual([(a1, [s1]), (a2, [t1])], self.order_of())

    def test_ids_that_are_not_whole_numbers_are_refused(self):
        a1 = self.add_act()
        s1 = self.add_scene(a1)
        before = self.db_chains()
        for bad in (str(a1), True, 1.5):
            requests = [
                ("POST", {"act_id": bad, "name": "n"}),
                ("PATCH", {"scene_id": bad, "act_id": a1, "name": "n"}),
                ("PATCH", {"scene_id": s1, "act_id": bad, "name": "n"}),
            ]
            for method, body in requests:
                with self.subTest(method, body=body):
                    code, response = self.api(method, "/api/v1/show/scene", body)
                    self.assertEqual(400, code, response)
                    self.assertEqual(before, self.db_chains())

    def test_a_position_refused_after_the_row_is_flushed_saves_nothing(self):
        a1 = self.add_act()
        before = self.db_chains()
        with mock.patch(
            "services.running_order_service.insert_scene",
            side_effect=[None, PositionError("diverged")],
        ):
            code, _ = self.api(
                "POST", "/api/v1/show/scene", {"act_id": a1, "name": "n"}
            )
        self.assertEqual(400, code)
        self.assertEqual(before, self.db_chains())

    def test_scene_for_an_unknown_act_is_refused(self):
        code, _ = self.api("POST", "/api/v1/show/scene", {"act_id": 999, "name": "n"})
        self.assertEqual(404, code)

    def test_scene_added_to_an_act_that_is_not_in_the_order_stays_out_with_it(self):
        self.add_act()
        loose = self.add_loose_act()
        first = self.add_loose_scene(loose, "first")
        second = self.add_scene(loose, "second")
        order = self.not_in_order()
        self.assertIn(loose, order["acts"])
        self.assertEqual({first, second}, set(order["scenes"]))
        # the scene added through the API is the act's walked scene
        self.assertEqual([second], self.walked().detached_scene_walks[loose])


class TestSceneScriptRules(RunningOrderApiMixin, DigiScriptTestCase):
    """Changing a scene's act is judged by the running-order rules."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()

    def test_moving_a_scripted_scene_to_another_act_is_refused_by_patch(self):
        self.make_scripted_pair()
        before = self.db_chains()
        code, body = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": self.s2, "act_id": self.act2, "name": "Scene 2"},
        )
        self.assertEqual(409, code)
        self.assertEqual("change_of_act", body["reason"])
        self.assertEqual(before, self.db_chains())

    def test_change_of_act_is_refused_for_a_scripted_scene_not_in_the_order(self):
        self.make_scripted_pair()
        with self._app.get_db().sessionmaker() as session:
            # break the chain: scene 2 is no longer reachable
            session.get(Scene, self.s2).previous_scene_id = None
            session.get(Scene, self.s1).previous_scene_id = None
            session.commit()
        self.assertIn(self.s2, self.not_in_order()["scenes"])
        code, body = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": self.s2, "act_id": self.act2, "name": "Scene 2"},
        )
        self.assertEqual(409, code)
        self.assertEqual("change_of_act", body["reason"])

    def test_unscripted_scene_patch_to_another_act_goes_to_the_end(self):
        self.make_scripted_pair()
        free = self.add_scene(self.act1, "Free")
        code, body = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": free, "act_id": self.act2, "name": "Free"},
        )
        self.assertEqual(200, code, body)
        self.assertEqual(
            [(self.act1, [self.s1, self.s2]), (self.act2, [self.s3, free])],
            self.order_of(),
        )


class TestSceneResponses(RunningOrderApiMixin, DigiScriptTestCase):
    """Every response that can change the chains carries the new order token."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()

    def test_every_chain_change_returns_the_new_token(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        s1 = self.add_scene(a1, "S1")
        s2 = self.add_scene(a1, "S2")
        changes = {
            "PATCH with a change of act": (
                "PATCH",
                "/api/v1/show/scene",
                {"scene_id": s1, "act_id": a2, "name": "S1"},
            ),
            "PATCH of the name only": (
                "PATCH",
                "/api/v1/show/scene",
                {"scene_id": s1, "act_id": a2, "name": "Renamed"},
            ),
            "DELETE": ("DELETE", f"/api/v1/show/scene?id={s2}", None),
        }
        for name, (method, path, request) in changes.items():
            with self.subTest(name):
                code, body = self.api(method, path, request)
                self.assertEqual(200, code, body)
                self.assertEqual(self.get_order()["token"], body["token"])
                self.assertEqual([], body["removed_crew_assignments"])
        self.assertEqual([(a1, []), (a2, [s1])], self.order_of())


class TestSceneOrderEdges(RunningOrderApiMixin, DigiScriptTestCase):
    """Scenes outside the order, and other shows' scenes."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()

    def test_deleting_a_scene_that_is_not_in_the_order(self):
        built = self.build_broken_show()
        fork_scene = built["scenes"][-1]
        self.assertIn(fork_scene, self.not_in_order()["scenes"])
        before = self.order_of()
        code, body = self.api("DELETE", f"/api/v1/show/scene?id={fork_scene}")
        self.assertEqual(200, code, body)
        self.assertEqual(before, self.order_of())
        self.assertNotIn(fork_scene, self.chain_pointers().scenes)

    def test_scene_out_of_the_order_changes_act_and_stays_out(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        s1 = self.add_scene(a1)
        t1 = self.add_scene(a2)
        loose = self.add_loose_scene(a1, "Loose")
        code, body = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": loose, "act_id": a2, "name": "Loose"},
        )
        self.assertEqual(200, code, body)
        self.assertEqual([(a1, [s1]), (a2, [t1])], self.order_of())
        self.assertIn(loose, self.not_in_order()["scenes"])
        pointers = self.chain_pointers()
        self.assertEqual(a2, pointers.scenes[loose].act_id)
        self.assertIsNone(pointers.scenes[loose].previous_scene_id)

    def test_scene_moved_into_an_act_out_of_the_order_joins_its_chain(self):
        a1 = self.add_act("A1")
        s1 = self.add_scene(a1)
        s2 = self.add_scene(a1)
        loose_act = self.add_loose_act()
        first = self.add_scene(loose_act, "First")
        code, body = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": s2, "act_id": loose_act, "name": "S2"},
        )
        self.assertEqual(200, code, body)
        self.assertEqual([(a1, [s1])], self.order_of())
        self.assertEqual([first, s2], self.walked().detached_scene_walks[loose_act])

    def test_position_for_a_scene_in_an_act_out_of_the_order_is_refused(self):
        self.add_act("A1")
        loose_act = self.add_loose_act()
        first = self.add_scene(loose_act, "First")
        before = self.db_chains()
        for position in ({"index": 0}, {"after_scene_id": first}):
            with self.subTest(position=position):
                code, _ = self.api(
                    "POST",
                    "/api/v1/show/scene",
                    {"act_id": loose_act, "name": "n", **position},
                )
                self.assertEqual(400, code)
                self.assertEqual(before, self.db_chains())

    def test_another_shows_scenes_cannot_be_changed(self):
        mine = self.add_act("Mine")
        my_scene = self.add_scene(mine)
        other_show, other_act, other_scene = self.make_other_show()
        before = (self.db_chains(), self.db_chains(other_show))
        requests = [
            ("POST", "/api/v1/show/scene", {"act_id": other_act, "name": "n"}),
            ("DELETE", f"/api/v1/show/scene?id={other_scene}", None),
            (
                "PATCH",
                "/api/v1/show/scene",
                {"scene_id": other_scene, "act_id": mine, "name": "n"},
            ),
            (
                "PATCH",
                "/api/v1/show/scene",
                {"scene_id": my_scene, "act_id": other_act, "name": "n"},
            ),
        ]
        for method, path, body in requests:
            with self.subTest(method, body=body):
                code, _ = self.api(method, path, body)
                self.assertEqual(404, code)
                self.assertEqual(before, (self.db_chains(), self.db_chains(other_show)))
