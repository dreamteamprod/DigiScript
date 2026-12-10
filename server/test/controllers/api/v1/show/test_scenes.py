import asyncio
import gzip
import json
from unittest import mock

import pycrdt
import tornado.escape
from tornado.ioloop import IOLoop

from models.cue import Cue, CueGroup
from models.mics import MicrophoneAllocation
from models.script import CompiledScript, ScriptLine, ScriptLineRevisionAssociation
from models.script_draft import ScriptDraft
from models.show import Act, Scene, Show, ShowScriptType
from models.stage import CrewAssignment, PropsAllocation, SceneryAllocation
from test.conftest import DigiScriptTestCase
from test.helpers.delete_fixtures import DeleteApiMixin
from test.helpers.order_fixtures import RunningOrderApiMixin
from test.helpers.stage_fixtures import create_scenery
from utils.script.line_to_ydoc import build_ydoc, fetch_script_line_data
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
            ("GET", f"/api/v1/show/scene/impact?id={other_scene}", None),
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


class SceneDeleteTestCase(DeleteApiMixin, DigiScriptTestCase):
    """Act 1 with scenes S1-S3 scripted on pages 1-3 (2, 3 and 2 lines)."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()
        self.act = self.add_act("Act 1")
        self.s1, self.s2, self.s3 = [
            self.add_scene(self.act, name) for name in ("Scene 1", "Scene 2", "Scene 3")
        ]
        for page, (scene, count) in enumerate(
            ((self.s1, 2), (self.s2, 3), (self.s3, 2)), start=1
        ):
            self.post_page(self.act, scene, page, count)


class TestSceneDeleteImpact(SceneDeleteTestCase):
    """The figures a scene delete dialog shows."""

    def test_nothing_depends_on_it(self):
        empty = self.add_scene(self.act, "Scene 4")
        impact = self.impact("scene", empty)
        self.assertEqual("scene", impact["kind"])
        self.assertEqual("Scene 4", impact["name"])
        self.assertEqual("Act 1", impact["act_name"])
        self.assertEqual([], impact["revisions"])
        self.assertEqual(
            {"mics": 0, "props": 0, "scenery": 0, "crew": 0}, impact["allocations"]
        )
        self.assertEqual([], impact["stranded_crew_assignments"])
        self.assertIsNone(impact["draft"])
        self.assertTrue(impact["fingerprint"])

    def test_allocations_without_lines(self):
        empty = self.add_scene(self.act, "Scene 4")
        self.allocate(empty, mics=4, props=2, crew=1)
        impact = self.impact("scene", empty)
        self.assertEqual([], impact["revisions"])
        self.assertEqual(
            {"mics": 4, "props": 2, "scenery": 0, "crew": 1}, impact["allocations"]
        )

    def test_lines_in_every_revision_current_first(self):
        cue_type = self.add_cue_type()
        s2_lines = self.line_ids(self.s2)
        self.add_cue(s2_lines[0], cue_type, "1")
        first_revision = self.revision_id
        second_revision = self.new_revision()
        self.add_cue(s2_lines[1], cue_type, "2")
        # Revision 2 gets an extra Scene 2 line on page 4.
        self.post_page(self.act, self.s2, 4, 1)

        impact = self.impact("scene", self.s2)
        self.assertEqual(second_revision, impact["current_revision_id"])
        self.assertEqual(
            [
                {
                    "revision_id": second_revision,
                    "revision": 2,
                    "current": True,
                    "lines": 4,
                    "first_page": 2,
                    "last_page": 4,
                    "cues": 2,
                },
                {
                    "revision_id": first_revision,
                    "revision": 1,
                    "current": False,
                    "lines": 3,
                    "first_page": 2,
                    "last_page": 2,
                    "cues": 1,
                },
            ],
            impact["revisions"],
        )

    def test_cut_lines_count(self):
        self.cut_lines(self.line_ids(self.s2))
        self.assertEqual(3, self.impact("scene", self.s2)["revisions"][0]["lines"])

    def test_lines_only_in_another_revision(self):
        first_revision = self.revision_id
        self.new_revision()
        self.delete_page_lines(3)  # Scene 3 leaves the current revision only
        impact = self.impact("scene", self.s3)
        self.assertEqual(
            [(first_revision, False, 2)],
            [(r["revision_id"], r["current"], r["lines"]) for r in impact["revisions"]],
        )

    def test_unknown_or_bad_id(self):
        self.impact("scene", 9999, expected=404)
        self.delete("scene", 9999, expected=404)
        for method, path in (
            ("GET", "/api/v1/show/scene/impact"),
            ("DELETE", "/api/v1/show/scene"),
        ):
            for query in ("", "?id=x", "?id=1.5", "?id=true"):
                with self.subTest(method, query=query):
                    code, body = self.api(method, path + query)
                    self.assertEqual(400, code, body)

    def test_fingerprint_is_stable_and_follows_the_figures(self):
        first = self.impact("scene", self.s2)["fingerprint"]
        self.assertEqual(first, self.impact("scene", self.s2)["fingerprint"])
        self.allocate(self.s2, mics=1)
        self.assertNotEqual(first, self.impact("scene", self.s2)["fingerprint"])


class TestSceneDelete(SceneDeleteTestCase):
    """Lines and cues go from every revision, all others stay."""

    def build_two_revisions(self):
        """Cues on S1 and S2, a cut on S2, then a second revision with more."""
        cue_type = self.add_cue_type()
        self.add_cue(self.line_ids(self.s1)[0], cue_type, "keep")
        self.add_cue(self.line_ids(self.s2)[0], cue_type, "go")
        self.cut_lines(self.line_ids(self.s2)[:1])
        self.rev1 = self.revision_id
        self.rev2 = self.new_revision()
        self.add_cue(self.line_ids(self.s2)[1], cue_type, "go too")
        self.post_page(self.act, self.s3, 4, 1)  # revision 2 only

    def test_deletes_lines_cues_and_cuts_from_every_revision(self):
        self.build_two_revisions()
        gone = set(self.line_ids(self.s2))
        kept = {*self.line_ids(self.s1), *self.line_ids(self.s3)}
        placements, _ = self.cue_rows()
        kept_placements = [p for p in placements if p[1] not in gone]
        before_rev1 = self.walk_revision(self.rev1)
        before_rev2 = self.walk_revision(self.rev2)

        fingerprint = self.impact("scene", self.s2)["fingerprint"]
        body = self.delete("scene", self.s2, fingerprint=fingerprint)

        self.assertEqual("Successfully deleted scene", body["message"])
        self.assertEqual(self.get_order()["token"], body["token"])
        self.assertEqual(
            [line for line in before_rev1 if line not in gone],
            self.walk_revision(self.rev1),
        )
        self.assertEqual(
            [line for line in before_rev2 if line not in gone],
            self.walk_revision(self.rev2),
        )
        self.assertEqual(kept, set(self.line_ids(self.s1) + self.line_ids(self.s3)))
        self.assertEqual(0, self.count_rows(ScriptLine, ScriptLine.id.in_(list(gone))))
        placements, cues = self.cue_rows()
        self.assertEqual(kept_placements, placements)
        self.assertEqual(sorted({p[2] for p in kept_placements}), cues)
        self.assertEqual([], self.cut_rows())
        self.assertEqual([(self.act, [self.s1, self.s3])], self.order_of())

    def test_script_pages_still_read_and_compile_after_a_gap(self):
        self.delete("scene", self.s2)
        code, body = self.api("GET", "/api/v1/show/script?page=3")
        self.assertEqual(200, code, body)
        self.assertEqual(2, len(body["lines"]))
        code, body = self.api("GET", "/api/v1/show/script?page=2")
        self.assertEqual(200, code, body)
        self.assertEqual([], body["lines"])
        self.run_compile(self.revision_id)
        self.assertEqual(2, len(self.load_compiled(self.revision_id)["3"]))

    def test_deleting_the_first_scripted_scene(self):
        """The script then starts after page 1; it must still read and compile."""
        body = self.delete("scene", self.s1)
        self.assertEqual([(self.act, [self.s2, self.s3])], self.order_of())
        self.assertEqual(5, len(self.walk_revision(self.revision_id)))
        code, body = self.api("GET", "/api/v1/show/script?page=2")
        self.assertEqual(200, code, body)
        self.assertEqual(3, len(body["lines"]))
        self.run_compile(self.revision_id)
        self.assertEqual(3, len(self.load_compiled(self.revision_id)["2"]))

    def test_collaborative_editor_builds_the_script_after_a_delete(self):
        """The collaborative editor's document starts at the new first page and
        holds exactly the remaining lines."""
        self.delete("scene", self.s1)
        self.delete("scene", self.s2)
        with self._app.get_db().sessionmaker() as session:
            data = fetch_script_line_data(session, self.revision_id)
        pages = build_ydoc(data, self.revision_id).get("pages", type=pycrdt.Map)
        lines = {
            key: [int(line["_id"]) for line in pages[key]]
            for key in pages.keys()
            if len(pages[key])
        }
        self.assertEqual({"3": self.line_ids(self.s3)}, lines)

    def test_deleting_the_last_scripted_scene(self):
        self.delete("scene", self.s3)
        self.assertEqual(5, len(self.walk_revision(self.revision_id)))
        self.assertEqual([(self.act, [self.s1, self.s2])], self.order_of())

    def test_partial_script_with_cues(self):
        """The reproduced 500s: first scene, partial script, lines with cues."""
        cue_type = self.add_cue_type()
        for line in self.line_ids(self.s1):
            self.add_cue(line, cue_type)
        self.delete("scene", self.s1)
        self.assertEqual(([], []), self.cue_rows())

    def test_fingerprint_mismatch_changes_nothing(self):
        fingerprint = self.impact("scene", self.s2)["fingerprint"]
        self.allocate(self.s2, mics=1)
        before = (self.db_chains(), self.walk_revision(self.revision_id))
        body = self.delete("scene", self.s2, fingerprint=fingerprint, expected=409)
        self.assertEqual("impact_changed", body["reason"])
        self.assertEqual(1, body["impact"]["allocations"]["mics"])
        self.assertNotEqual(fingerprint, body["impact"]["fingerprint"])
        self.assertEqual(
            before, (self.db_chains(), self.walk_revision(self.revision_id))
        )
        # The new fingerprint lets the delete through.
        self.delete("scene", self.s2, fingerprint=body["impact"]["fingerprint"])

    def test_response_reports_what_was_deleted_and_notifies(self):
        cue_type = self.add_cue_type()
        self.add_cue(self.line_ids(self.s2)[0], cue_type)
        self.allocate(self.s2, mics=1)
        sender = mock.AsyncMock()
        events = mock.AsyncMock()
        with (
            mock.patch.object(self._app, "ws_send_to_all", sender),
            mock.patch.object(self._app, "ws_send_event", events),
            mock.patch(
                "controllers.api.v1.show.order.CompiledScript.compile_script",
                mock.AsyncMock(),
            ),
        ):
            body = self.delete("scene", self.s2)
        self.assertEqual(3, body["deleted"]["revisions"][0]["lines"])
        self.assertEqual(1, body["deleted"]["revisions"][0]["cues"])
        actions = [(c.args[1], c.args[2]) for c in sender.await_args_list]
        self.assertIn(("SCRIPT_PAGE_CHANGED", {"page": 2}), actions)
        self.assertIn(("GET_MIC_ALLOCATIONS", {}), actions)
        self.assertIn(("GET_RUNNING_ORDER", {}), actions)
        self.assertEqual(
            ["LOAD_CUES"], [c.args[0].action for c in events.await_args_list]
        )

    def add_cue_group(self, line_id, cue_type_id):
        code, body = self.api(
            "POST",
            "/api/v1/show/cues/groups",
            {
                "cueTypeId": cue_type_id,
                "lineId": line_id,
                "cues": [
                    {"ident": "1", "sortOrder": 0},
                    {"ident": "2", "sortOrder": 1},
                ],
            },
        )
        self.assertEqual(200, code, body)

    def test_a_cue_group_goes_with_its_line(self):
        self.add_cue_group(self.line_ids(self.s2)[0], self.add_cue_type())
        self.delete("scene", self.s2)
        self.assertEqual(0, self.count_rows(CueGroup))
        self.assertEqual(0, self.count_rows(Cue))

    def test_cues_also_placed_on_a_surviving_line_are_kept(self):
        """A cue is shared by revisions; it only goes with its last placement."""
        self.add_cue_group(self.line_ids(self.s2)[-1], self.add_cue_type())
        _, cues = self.cue_rows()
        second = self.new_revision()
        # In revision 2 the line moves to Scene 3, taking the cue group with it.
        code, body = self.api("GET", "/api/v1/show/script?page=2")
        self.assertEqual(200, code, body)
        lines = body["lines"]
        lines[-1]["scene_id"] = self.s3
        code, body = self.api(
            "PATCH",
            "/api/v1/show/script?page=2",
            {
                "page": lines,
                "status": {
                    "added": [],
                    "updated": [len(lines) - 1],
                    "deleted": [],
                    "inserted": [],
                },
            },
        )
        self.assertEqual(200, code, body)

        self.delete("scene", self.s2)

        placements, remaining = self.cue_rows()
        self.assertEqual(cues, remaining)
        self.assertEqual({second}, {revision for revision, _l, _c in placements})
        self.assertEqual(1, self.count_rows(CueGroup))

    def snapshot_everything(self):
        return (
            self.db_chains(),
            self.walk_revision(self.revision_id),
            self.cue_rows(),
            self.count_rows(MicrophoneAllocation),
            self.count_rows(PropsAllocation),
            self.count_rows(CrewAssignment),
        )

    def test_a_failure_part_way_through_changes_nothing(self):
        self.add_cue(self.line_ids(self.s2)[0], self.add_cue_type())
        self.allocate(self.s2, mics=1, props=1, crew=1)
        before = self.snapshot_everything()
        with mock.patch(
            "controllers.api.v1.show.order.delete_interval_records",
            side_effect=RuntimeError("disk full"),
        ):
            self.delete_raw(self.s2, expected=500)
        self.assertEqual(before, self.snapshot_everything())

    def delete_raw(self, scene_id, expected):
        """DELETE without decoding the body (a 500 is not JSON)."""
        response = self.fetch(
            f"/api/v1/show/scene?id={scene_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(expected, response.code)

    def test_a_broken_line_list_is_reported_and_changes_nothing(self):
        first = self.line_ids(self.s1)[0]
        gone = self.line_ids(self.s2)[1]
        with self._app.get_db().sessionmaker() as session:
            # A link into the scene with no matching link back.
            session.get(
                ScriptLineRevisionAssociation, (self.revision_id, first)
            ).next_line_id = gone
            session.commit()
        before = (self.db_chains(), self.count_rows(ScriptLine))
        with self.assertLogs(level="ERROR") as logs:
            body = self.delete("scene", self.s2, expected=409)
        self.assertEqual("broken_script", body["reason"])
        self.assertEqual([self.revision_id], body["details"]["revision_ids"])
        self.assertIn("needs repair", body["message"])
        self.assertIn(str((self.revision_id, first)), "\n".join(logs.output))
        self.assertEqual(before, (self.db_chains(), self.count_rows(ScriptLine)))

    def delete_capturing_notifications(self, scene_id):
        """:returns: ``(broadcast (action, data) pairs, numbered events)``"""
        sender = mock.AsyncMock()
        events = mock.AsyncMock()
        with (
            mock.patch.object(self._app, "ws_send_to_all", sender),
            mock.patch.object(self._app, "ws_send_event", events),
            mock.patch(
                "controllers.api.v1.show.order.CompiledScript.compile_script",
                mock.AsyncMock(),
            ),
        ):
            self.delete("scene", scene_id)
        return (
            [(c.args[1], c.args[2]) for c in sender.await_args_list],
            [c.args[0] for c in events.await_args_list],
        )

    def test_cues_are_reloaded_for_each_revision_that_lost_some(self):
        self.build_two_revisions()
        _, events = self.delete_capturing_notifications(self.s2)
        self.assertEqual(["LOAD_CUES", "LOAD_CUES"], [e.action for e in events])
        self.assertEqual(
            [str(r) for r in sorted((self.rev1, self.rev2))], [e.scope for e in events]
        )

    def test_exactly_the_changed_pages_are_announced(self):
        """Page 2 loses its lines and page 3's first line gets a new predecessor."""
        actions, _ = self.delete_capturing_notifications(self.s2)
        self.assertEqual(
            [{"page": 2}, {"page": 3}],
            [data for action, data in actions if action == "SCRIPT_PAGE_CHANGED"],
        )

    def test_stage_items_are_reloaded_only_for_what_was_allocated(self):
        self.allocate(self.s2, props=1, crew=1)
        with self._app.get_db().sessionmaker() as session:
            _, scenery_id = create_scenery(session, self.show_id)
            session.add(SceneryAllocation(scenery_id=scenery_id, scene_id=self.s2))
            session.commit()
        actions, _ = self.delete_capturing_notifications(self.s2)
        names = {action for action, _data in actions}
        self.assertLessEqual(
            {"GET_PROPS_LIST", "GET_SCENERY_LIST", "GET_CREW_ASSIGNMENTS"}, names
        )
        self.assertNotIn("GET_MIC_ALLOCATIONS", names)

    def open_room(self):
        return self.io_loop.run_sync(
            lambda: self._app.room_manager.get_or_create_room(self.revision_id)
        )

    def room_line_ids(self, room):
        pages = room.doc.get("pages", type=pycrdt.Map)
        return sorted(int(line["_id"]) for key in pages.keys() for line in pages[key])

    def test_an_open_room_cannot_keep_the_deleted_lines(self):
        gone = set(self.line_ids(self.s2))
        room = self.open_room()
        self.assertTrue(gone <= set(self.room_line_ids(room)))
        self.delete("scene", self.s2)
        self.assertIsNot(room, self._app.room_manager.get_active_room())
        rebuilt = self.open_room()
        self.assertEqual(
            self.line_ids(self.s1) + self.line_ids(self.s3),
            self.room_line_ids(rebuilt),
        )
        # Nothing was checkpointed back into a draft on the way out.
        self.assertEqual(0, self.count_rows(ScriptDraft))

    def test_a_room_that_loses_no_lines_stays_open(self):
        empty = self.add_scene(self.act, "Scene 4")
        room = self.open_room()
        self.delete("scene", empty)
        self.assertIs(room, self._app.room_manager.get_active_room())

    def test_recompile_does_not_depend_on_the_broadcasts(self):
        compile_script = mock.AsyncMock()
        with (
            mock.patch.object(
                self._app,
                "ws_send_to_all",
                mock.AsyncMock(side_effect=TypeError("closed socket")),
            ),
            mock.patch(
                "controllers.api.v1.show.order.CompiledScript.compile_script",
                compile_script,
            ),
        ):
            self.delete("scene", self.s2)
            self.io_loop.run_sync(lambda: asyncio.sleep(0.05))
        compile_script.assert_awaited_once_with(self._app, self.revision_id)

    def run_compile(self, revision_id):
        IOLoop.current().run_sync(
            lambda: CompiledScript.compile_script(self._app, revision_id)
        )

    def load_compiled(self, revision_id):
        with self._app.get_db().sessionmaker() as session:
            path = session.get(CompiledScript, revision_id).data_path
        with open(path, "rb") as handle:
            return json.loads(gzip.decompress(handle.read()))
