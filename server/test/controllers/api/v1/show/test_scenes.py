import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pycrdt
import tornado.escape
from sqlalchemy import select
from tornado.testing import gen_test

from digi_server.logger import get_logger
from models.script import CompiledScript, ScriptLine
from models.script_draft import ScriptDraft
from models.session import Session as ClientSession
from models.session import ShowSession
from models.show import Act, Scene, Show, ShowScriptType
from models.user import User
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import ScriptedShow, create_show_script_revision
from utils.show.chain import walk_chain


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


class TestSceneChains(DigiScriptTestCase):
    """Scene ordering when scenes are edited."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            act_1 = Act(show_id=show.id, name="Act 1", interval_after=False)
            act_2 = Act(show_id=show.id, name="Act 2", interval_after=False)
            session.add_all([act_1, act_2])
            session.flush()
            act_2.previous_act_id = act_1.id
            show.first_act_id = act_1.id

            self.scenes = {}
            previous_id = None
            for name, act in (("A", act_1), ("B", act_1), ("C", act_1), ("D", act_2)):
                if name == "D":
                    previous_id = None
                scene = Scene(
                    show_id=show.id,
                    act_id=act.id,
                    name=name,
                    previous_scene_id=previous_id,
                )
                session.add(scene)
                session.flush()
                if not act.first_scene_id:
                    act.first_scene_id = scene.id
                self.scenes[name] = previous_id = scene.id

            self.act_1, self.act_2 = act_1.id, act_2.id
            admin = User(username="admin", password="x", is_admin=True)
            session.add(admin)
            session.commit()
            self.token = self._app.jwt_service.create_access_token(
                data={"user_id": admin.id}
            )
            self._app.digi_settings.settings["current_show"].set_value(show.id)

    def _request(self, method, path, body):
        return self.fetch(
            path,
            method=method,
            body=tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _edit(self, name, act_id, previous=None, scene_id=None):
        return self._request(
            "PATCH",
            "/api/v1/show/scene",
            {
                "scene_id": scene_id or self.scenes[name],
                "name": name,
                "act_id": act_id,
                "previous_scene_id": self.scenes.get(previous, previous),
            },
        )

    def _chain(self, act_id):
        with self._app.get_db().sessionmaker() as session:
            chain = walk_chain(session.get(Act, act_id).first_scene, "next_scene")
            return [scene.name for scene in chain]

    def test_move_middle_scene_closes_gap(self):
        self.assertEqual(200, self._edit("B", self.act_2, "D").code)
        self.assertEqual(["A", "C"], self._chain(self.act_1))
        self.assertEqual(["D", "B"], self._chain(self.act_2))

    def test_move_first_scene_promotes_next(self):
        self.assertEqual(200, self._edit("A", self.act_2, "D").code)
        self.assertEqual(["B", "C"], self._chain(self.act_1))

    def test_move_last_scene(self):
        self.assertEqual(200, self._edit("C", self.act_2, "D").code)
        self.assertEqual(["A", "B"], self._chain(self.act_1))

    def test_move_only_scene_clears_first_scene(self):
        self.assertEqual(200, self._edit("D", self.act_1, "C").code)
        self.assertEqual([], self._chain(self.act_2))
        self.assertEqual(["A", "B", "C", "D"], self._chain(self.act_1))

    def _delete(self, name):
        return self.fetch(
            f"/api/v1/show/scene?id={self.scenes[name]}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def test_delete_first_scene_promotes_next(self):
        self.assertEqual(200, self._delete("A").code)
        self.assertEqual(["B", "C"], self._chain(self.act_1))

    def test_delete_middle_scene_closes_gap(self):
        self.assertEqual(200, self._delete("B").code)
        self.assertEqual(["A", "C"], self._chain(self.act_1))

    def test_delete_last_scene(self):
        self.assertEqual(200, self._delete("C").code)
        self.assertEqual(["A", "B"], self._chain(self.act_1))

    def test_delete_only_scene_clears_first_scene(self):
        self.assertEqual(200, self._delete("D").code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Act, self.act_2).first_scene_id)

    def test_delete_forked_first_scene_promotes_neither(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["C"]).previous_scene_id = self.scenes["A"]
            session.commit()

        self.assertEqual(200, self._delete("A").code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Act, self.act_1).first_scene_id)

    def test_delete_forked_middle_scene_relinks_all_successors(self):
        with self._app.get_db().sessionmaker() as session:
            extra = Scene(
                show_id=session.get(Scene, self.scenes["A"]).show_id,
                act_id=self.act_1,
                name="X",
                previous_scene_id=self.scenes["B"],
            )
            session.add(extra)
            session.commit()
            extra_id = extra.id

        with patch.object(get_logger(), "warning") as warning:
            self.assertEqual(200, self._delete("B").code)

        warning.assert_called_once()
        with self._app.get_db().sessionmaker() as session:
            for scene_id in (self.scenes["C"], extra_id):
                self.assertEqual(
                    self.scenes["A"], session.get(Scene, scene_id).previous_scene_id
                )

    def test_delete_from_stored_loop_does_not_link_a_scene_to_itself(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["A"]).previous_scene_id = self.scenes["B"]
            session.commit()

        self.assertEqual(200, self._delete("A").code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Scene, self.scenes["B"]).previous_scene_id)
        self.assertEqual(["B", "C"], self._chain(self.act_1))
        self.assertEqual(200, self._delete("B").code)

    def _self_link(self, name):
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes[name]).previous_scene_id = self.scenes[name]
            session.commit()

    def test_delete_self_linked_first_scene(self):
        self._self_link("D")
        self.assertEqual(200, self._delete("D").code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Act, self.act_2).first_scene_id)

    def test_delete_self_linked_first_scene_promotes_follower(self):
        self._self_link("A")
        self.assertEqual(200, self._delete("A").code)
        self.assertEqual(["B", "C"], self._chain(self.act_1))

    def test_move_self_linked_first_scene_leaves_old_act(self):
        self._self_link("D")
        self.assertEqual(200, self._edit("D", self.act_1, "C").code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Act, self.act_2).first_scene_id)

    def test_delete_sends_scene_and_act_lists(self):
        with patch.object(self._app, "ws_send_to_all", new_callable=AsyncMock) as send:
            self.assertEqual(200, self._delete("A").code)
        sent = [call.args[1] for call in send.await_args_list]
        self.assertEqual(
            ["GET_SCENE_LIST", "GET_ACT_LIST"],
            [a for a in sent if a != "SHOW_CHANGED"],
        )

    def test_move_without_previous_goes_to_end_of_act(self):
        for previous in ((None, "B"), (None, "C")):
            self.assertEqual(200, self._edit(previous[1], self.act_2).code)
        self.assertEqual(["D", "B", "C"], self._chain(self.act_2))
        self.assertEqual(["A"], self._chain(self.act_1))

    def test_act_list_sent_only_when_the_act_changes(self):
        for act_id, previous, expected in (
            (self.act_1, "A", ["GET_SCENE_LIST"]),
            (self.act_2, "D", ["GET_SCENE_LIST", "GET_ACT_LIST"]),
        ):
            with patch.object(
                self._app, "ws_send_to_all", new_callable=AsyncMock
            ) as send:
                self.assertEqual(200, self._edit("B", act_id, previous).code)
            sent = [call.args[1] for call in send.await_args_list]
            # Ignore the notice that setUp changed the current show
            self.assertEqual(expected, [a for a in sent if a != "SHOW_CHANGED"])

    def test_delete_leaves_followers_in_other_acts_alone(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["D"]).previous_scene_id = self.scenes["B"]
            session.commit()

        self.assertEqual(200, self._delete("B").code)
        self.assertEqual(["A", "C"], self._chain(self.act_1))
        with self._app.get_db().sessionmaker() as session:
            # D belongs to act 2, so deleting B must not relink it to A
            self.assertIsNone(session.get(Scene, self.scenes["D"]).previous_scene_id)

    def test_adding_first_scene_of_act_sends_act_list(self):
        with self._app.get_db().sessionmaker() as session:
            show_id = session.get(Act, self.act_1).show_id
            act = Act(show_id=show_id, name="Act 3", interval_after=False)
            session.add(act)
            session.commit()
            act_id = act.id

        previous = None
        for name, expected in (
            ("E", ["GET_SCENE_LIST", "GET_ACT_LIST"]),
            ("F", ["GET_SCENE_LIST"]),
        ):
            with patch.object(
                self._app, "ws_send_to_all", new_callable=AsyncMock
            ) as send:
                response = self._request(
                    "POST",
                    "/api/v1/show/scene",
                    {"act_id": act_id, "name": name, "previous_scene_id": previous},
                )
            self.assertEqual(200, response.code)
            previous = tornado.escape.json_decode(response.body)["id"]
            sent = [call.args[1] for call in send.await_args_list]
            # Ignore the notice that setUp changed the current show
            self.assertEqual(expected, [a for a in sent if a != "SHOW_CHANGED"])

    def test_scene_added_after_another_is_not_made_the_first_scene(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Act, self.act_1).first_scene_id = None
            session.commit()

        with patch.object(self._app, "ws_send_to_all", new_callable=AsyncMock) as send:
            response = self._request(
                "POST",
                "/api/v1/show/scene",
                {
                    "act_id": self.act_1,
                    "name": "E",
                    "previous_scene_id": self.scenes["C"],
                },
            )
        self.assertEqual(200, response.code)
        self.assertNotIn(
            "GET_ACT_LIST", [call.args[1] for call in send.await_args_list]
        )
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Act, self.act_1).first_scene_id)

    def test_act_of_another_show_rejected(self):
        with self._app.get_db().sessionmaker() as session:
            other = Show(name="Other", script_mode=ShowScriptType.FULL)
            session.add(other)
            session.flush()
            act = Act(show_id=other.id, name="Other", interval_after=False)
            session.add(act)
            session.commit()
            other_act_id = act.id

        self.assertEqual(404, self._edit("B", other_act_id).code)
        response = self._request(
            "POST", "/api/v1/show/scene", {"act_id": other_act_id, "name": "E"}
        )
        self.assertEqual(404, response.code)
        self.assertEqual(["A", "B", "C"], self._chain(self.act_1))

    def test_entries_of_another_show_cannot_be_changed(self):
        with self._app.get_db().sessionmaker() as session:
            other = Show(name="Other", script_mode=ShowScriptType.FULL)
            session.add(other)
            session.flush()
            act = Act(show_id=other.id, name="Other", interval_after=False)
            session.add(act)
            session.flush()
            scene = Scene(show_id=other.id, act_id=act.id, name="Other")
            session.add(scene)
            session.commit()
            act_id, scene_id = act.id, scene.id

        auth = {"Authorization": f"Bearer {self.token}"}
        responses = [
            self._edit("B", self.act_1, scene_id=scene_id),
            self.fetch(
                f"/api/v1/show/scene?id={scene_id}", method="DELETE", headers=auth
            ),
            self._request(
                "PATCH",
                "/api/v1/show/act",
                {"id": act_id, "name": "X", "interval_after": False},
            ),
            self.fetch(f"/api/v1/show/act?id={act_id}", method="DELETE", headers=auth),
            self._request(
                "POST",
                "/api/v1/show/act/first_scene",
                {"act_id": act_id, "scene_id": scene_id},
            ),
        ]

        self.assertEqual([404] * 5, [r.code for r in responses])
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual("Other", session.get(Scene, scene_id).name)
            self.assertEqual("Other", session.get(Act, act_id).name)
            self.assertIsNone(session.get(Act, act_id).first_scene_id)

    def test_move_into_looped_act_is_logged(self):
        self.assertEqual(200, self._edit("C", self.act_2, "D").code)
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["D"]).previous_scene_id = self.scenes["C"]
            session.commit()

        with self.assertLogs("DigiScript", "WARNING") as logs:
            self.assertEqual(200, self._edit("B", self.act_2).code)
        self.assertIn("that order is broken", "\n".join(logs.output))

    def test_oversized_id_rejected(self):
        self.assertEqual(400, self._edit("B", 2**64).code)

    def test_move_into_empty_act_sets_first_scene(self):
        self.assertEqual(200, self._edit("D", self.act_1, "C").code)
        self.assertEqual(200, self._edit("B", self.act_2).code)
        self.assertEqual(["B"], self._chain(self.act_2))
        self.assertEqual(["A", "C", "D"], self._chain(self.act_1))

    def test_move_to_unknown_act_changes_nothing(self):
        self.assertEqual(404, self._edit("B", 9999).code)
        self.assertEqual(["A", "B", "C"], self._chain(self.act_1))

    def test_edit_within_act_keeps_chain(self):
        self.assertEqual(200, self._edit("B", str(self.act_1), "A").code)
        self.assertEqual(["A", "B", "C"], self._chain(self.act_1))

    def test_loop_rejected_with_string_id(self):
        response = self._edit("A", self.act_1, "C", scene_id=str(self.scenes["A"]))
        self.assertEqual(400, response.code)
        self.assertIn(b"circular", response.body)

    def test_stored_loop_does_not_hang(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["A"]).previous_scene_id = self.scenes["C"]
            session.commit()

        response = self._edit("D", self.act_1, "C")
        self.assertEqual(400, response.code)
        self.assertIn(b"circular", response.body)
        self.assertEqual(["A", "B", "C"], self._chain(self.act_1))

    def test_non_numeric_id_rejected(self):
        for value in ("abc", True, 1.5, [1]):
            with self.subTest(value=value):
                self.assertEqual(400, self._edit("B", value).code)

    def test_first_scene_must_belong_to_act(self):
        response = self._request(
            "POST",
            "/api/v1/show/act/first_scene",
            {"act_id": self.act_1, "scene_id": self.scenes["D"]},
        )
        self.assertEqual(400, response.code)
        self.assertEqual(["A", "B", "C"], self._chain(self.act_1))

    def test_new_scene_cannot_fork_chain(self):
        body = {"act_id": self.act_1, "name": "E"}
        response = self._request(
            "POST",
            "/api/v1/show/scene",
            {**body, "previous_scene_id": self.scenes["A"]},
        )
        self.assertEqual(400, response.code)
        self.assertIn(b"already followed", response.body)
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(4, len(session.scalars(select(Scene)).all()))

        response = self._request(
            "POST",
            "/api/v1/show/scene",
            {**body, "previous_scene_id": self.scenes["C"]},
        )
        self.assertEqual(200, response.code)
        self.assertEqual(["A", "B", "C", "E"], self._chain(self.act_1))

    def test_edit_cannot_fork_chain(self):
        response = self._edit("C", self.act_1, "A")
        self.assertEqual(400, response.code)
        self.assertIn(b"already followed", response.body)
        self.assertEqual(["A", "B", "C"], self._chain(self.act_1))

    def test_move_to_followed_scene_changes_nothing(self):
        self.assertEqual(200, self._edit("C", self.act_2, "D").code)
        self.assertEqual(400, self._edit("B", self.act_2, "D").code)
        self.assertEqual(["A", "B"], self._chain(self.act_1))
        self.assertEqual(["D", "C"], self._chain(self.act_2))

    def test_forked_scene_can_still_be_edited(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["C"]).previous_scene_id = self.scenes["A"]
            session.commit()

        for name in ("B", "C"):
            with self.subTest(name=name):
                self.assertEqual(200, self._edit(name, self.act_1, "A").code)
        self.assertEqual(200, self._edit("C", self.act_1, "B").code)
        self.assertEqual(["A", "B", "C"], self._chain(self.act_1))

    def test_moving_cross_act_scene_cannot_fork_chain(self):
        # A link left between acts: B follows D, and C follows B
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["B"]).previous_scene_id = self.scenes["D"]
            session.commit()

        response = self._edit("B", self.act_2, "D")
        self.assertEqual(400, response.code)
        self.assertIn(b"already followed", response.body)
        with self._app.get_db().sessionmaker() as session:
            scene = session.get(Scene, self.scenes["C"])
            self.assertEqual(self.scenes["B"], scene.previous_scene_id)

    def test_moving_cross_act_scene_without_successor_is_allowed(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["C"]).previous_scene_id = self.scenes["D"]
            session.commit()

        self.assertEqual(200, self._edit("C", self.act_2, "D").code)
        self.assertEqual(["D", "C"], self._chain(self.act_2))


class TestSceneScriptLines(ScriptedShow, DigiScriptTestCase):
    """Scenes which have script lines (#1657, #1668)."""

    def setUp(self):
        super().setUp()
        self.create_scripted_show()

    def _delete_scene(self, name):
        return self.request("DELETE", f"/api/v1/show/scene?id={self.scenes[name]}")

    def _move(self, name, act, scene_name=None):
        return self.request(
            "PATCH",
            "/api/v1/show/scene",
            {
                "scene_id": self.scenes[name],
                "name": scene_name or name,
                "act_id": self.acts[act],
                "previous_scene_id": None,
            },
        )

    def _assert_refused(self, response, fragment):
        self.assertEqual(409, response.code, response.body)
        self.assertIn(fragment, tornado.escape.json_decode(response.body)["message"])

    def _store_draft(self, revision_id=None):
        with self._app.get_db().sessionmaker() as session:
            session.add(
                ScriptDraft(revision_id=revision_id or self.revision_id, data_path="x")
            )
            session.commit()

    def test_delete_refused_for_lines_shared_by_revisions(self):
        self.write_page(("1", "X"), ("1", "Y"), ("1", "Y"))
        self.add_cue(self.current_line_ids()[1])
        self.new_revision()
        before = self.stored_script()

        self._assert_refused(self._delete_scene("Y"), "script revisions 1, 2")

        self.assertEqual(before, self.stored_script())

    def test_delete_refused_for_lines_only_in_an_older_revision(self):
        self.write_page(("1", "X"))
        self.add_cue(self.current_line_ids()[0])
        self.new_revision()
        line_id = self.current_line_ids()[0]
        response = self.edit_page([self.line("1", "Y", line_id=line_id)], [0])
        self.assertEqual(200, response.code, response.body)
        before = self.stored_script()

        self._assert_refused(self._delete_scene("X"), "script revision 1")

        self.assertEqual(before, self.stored_script())

    def test_delete_of_scene_without_lines_leaves_script_alone(self):
        self.write_page(("1", "X"), ("2", "Z"))
        self.new_revision()
        before = self.stored_script()

        self.assertEqual(200, self._delete_scene("Y").code)

        self.assertEqual(before, self.stored_script())

    def test_delete_refused_while_a_revision_has_a_draft(self):
        first_revision = self.revision_id
        self.new_revision()
        # The draft need not be of the current revision
        self._store_draft(first_revision)

        self._assert_refused(self._delete_scene("Y"), "unsaved draft")

    def test_move_puts_lines_of_every_revision_on_the_new_act(self):
        self.write_page(("1", "Y"), ("2", "Z"))
        self.add_cue(self.current_line_ids()[0])
        self.new_revision()
        # Give the branch its own copy of a line in the moved scene
        first, second = self.current_line_ids()
        response = self.edit_page(
            [
                self.line("1", "Y", text="Changed", line_id=first),
                self.line("2", "Z", line_id=second),
            ],
            [0],
        )
        self.assertEqual(200, response.code, response.body)
        revisions, cues = self.stored_script()

        self.assertEqual(200, self._move("Y", "2").code)

        moved_revisions, moved_cues = self.stored_script()
        self.assertEqual(cues, moved_cues)
        self.assertEqual(
            {
                revision_id: [
                    (line_id, self.acts["2"], scene_id)
                    for line_id, _, scene_id in chain
                ]
                for revision_id, chain in revisions.items()
            },
            moved_revisions,
        )

    def test_old_act_can_be_deleted_after_a_move_without_losing_lines(self):
        self.write_page(("1", "Y"), ("2", "Z"))
        self.add_cue(self.current_line_ids()[0])
        self.new_revision()
        self.assertEqual(200, self._move("Y", "2").code)
        before = self.stored_script()

        response = self.request("DELETE", f"/api/v1/show/act?id={self.acts['1']}")

        self.assertEqual(200, response.code, response.body)
        self.assertEqual(before, self.stored_script())

    def test_move_refused_while_the_script_has_a_draft(self):
        self.write_page(("1", "Y"))
        self._store_draft()
        before = self.stored_script()

        self._assert_refused(self._move("Y", "2"), "unsaved draft")

        self.assertEqual(before, self.stored_script())
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                self.acts["1"], session.get(Scene, self.scenes["Y"]).act_id
            )
            self.assertEqual(
                self.scenes["X"],
                session.get(Scene, self.scenes["Y"]).previous_scene_id,
            )

    def test_rename_allowed_while_the_script_has_a_draft(self):
        self._store_draft()

        self.assertEqual(200, self._move("Y", "1", "Renamed").code)

    def test_move_reloads_every_page_and_rebuilds_every_revision(self):
        self.write_page(("1", "Y"))
        self.write_page(("1", "Y"), page=2)
        first_revision = self.revision_id
        self.new_revision()
        revisions = {first_revision, self.revision_id}
        with (
            patch.object(self._app, "ws_send_to_all", new_callable=AsyncMock) as send,
            patch.object(
                CompiledScript, "compile_script", new_callable=AsyncMock
            ) as compile_script,
        ):
            with self._app.get_db().sessionmaker() as session:
                for revision_id in revisions:
                    compiled = session.get(CompiledScript, revision_id)
                    if not compiled:
                        session.add(CompiledScript(revision_id=revision_id))
                session.commit()

            self.assertEqual(200, self._move("Y", "2").code)

        pages = [
            call.args[2]
            for call in send.await_args_list
            if call.args[1] == "SCRIPT_PAGE_CHANGED"
        ]
        self.assertEqual([{"page": 1}, {"page": 2}], pages)
        self.assertEqual(
            revisions, {call.args[1] for call in compile_script.call_args_list}
        )
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual([], session.scalars(select(CompiledScript)).all())

    def test_move_announces_only_pages_of_the_current_revision(self):
        self.write_page(("1", "Y"))
        self.write_page(("1", "Y"), page=2)
        self.new_revision()
        # Only the earlier revision keeps a line on page 2
        response = self.request(
            "PATCH",
            "/api/v1/show/script?page=2",
            {
                "page": [self.line("1", "Y", 2, line_id=self.current_line_ids()[1])],
                "status": {
                    "added": [],
                    "updated": [],
                    "deleted": [0],
                    "inserted": [],
                },
            },
        )
        self.assertEqual(200, response.code, response.body)

        with patch.object(self._app, "ws_send_to_all", new_callable=AsyncMock) as send:
            self.assertEqual(200, self._move("Y", "2").code)

        pages = [
            call.args[2]
            for call in send.await_args_list
            if call.args[1] == "SCRIPT_PAGE_CHANGED"
        ]
        self.assertEqual([{"page": 1}], pages)

    def test_stale_classic_save_after_a_move_keeps_the_new_act(self):
        self.write_page(("1", "Y"))
        line_id = self.current_line_ids()[0]
        self.assertEqual(200, self._move("Y", "2").code)

        response = self.edit_page(
            [self.line("1", "Y", text="Edited", line_id=line_id)], [0]
        )

        self.assertEqual(200, response.code, response.body)
        chain = self.stored_script()[0][self.revision_id]
        self.assertEqual([(self.acts["2"], self.scenes["Y"])], [c[1:] for c in chain])
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(1, len(session.scalars(select(ScriptLine)).all()))

    def test_move_closes_a_room_nobody_is_editing(self):
        self.write_page(("1", "Y"))
        manager = self._app.room_manager
        room = self.io_loop.run_sync(
            lambda: manager.get_or_create_room(self.revision_id)
        )
        viewer = MagicMock(internal_id="viewer", write_message=AsyncMock())
        room.add_client(viewer, "viewer")

        self.assertEqual(200, self._move("Y", "2").code)

        # Its document was built with the old act
        self.assertIsNone(manager.get_active_room())

    def test_move_and_delete_refused_while_a_room_has_unsaved_edits(self):
        manager = self._app.room_manager
        room = self.io_loop.run_sync(
            lambda: manager.get_or_create_room(self.revision_id)
        )
        # An edit which no checkpoint has turned into a draft record yet
        room.doc.get("meta", type=pycrdt.Map)["edited"] = True

        self._assert_refused(self._move("Y", "2"), "unsaved draft")
        self._assert_refused(self._delete_scene("Y"), "unsaved draft")
        self.assertIs(room, manager.get_active_room())

    def test_refused_while_someone_is_editing_without_a_draft(self):
        manager = self._app.room_manager
        room = self.io_loop.run_sync(
            lambda: manager.get_or_create_room(self.revision_id)
        )
        room.add_client(MagicMock(), "editor")

        self._assert_refused(self._move("Y", "2"), "being edited")
        self._assert_refused(self._delete_scene("Y"), "being edited")

    def test_move_refused_while_someone_is_cutting(self):
        manager = self._app.room_manager
        room = self.io_loop.run_sync(
            lambda: manager.get_or_create_room(self.revision_id)
        )
        # A cutter is only a viewer of the room
        room.add_client(MagicMock(internal_id="cutter"), "viewer")
        with self._app.get_db().sessionmaker() as session:
            session.add(ClientSession(internal_id="cutter", is_cutting=True))
            session.commit()

        self._assert_refused(self._move("Y", "2"), "cutting")

        self.assertIs(room, manager.get_active_room())
        with self._app.get_db().sessionmaker() as session:
            self.assertTrue(session.get(ClientSession, "cutter").is_cutting)
        self.assertEqual(200, self._move("Y", "1", "Renamed").code)

    def test_another_shows_draft_does_not_block_changes(self):
        with self._app.get_db().sessionmaker() as session:
            _, _, revision = create_show_script_revision(session)
            session.add(ScriptDraft(revision_id=revision.id, data_path="x"))
            session.commit()

        self.assertEqual(200, self._move("Y", "2").code)
        self.assertEqual(200, self._delete_scene("X").code)

    async def _request_while_locked(self, method, path, body, while_waiting=None):
        """Send a request while the script lock is held, check that it waits for the
        lock, then release it.
        """
        async with self._app.room_manager.script_lock:
            pending = asyncio.ensure_future(
                self.http_client.fetch(
                    self.get_url(path),
                    method=method,
                    body=None if body is None else tornado.escape.json_encode(body),
                    headers={"Authorization": f"Bearer {self.token}"},
                    raise_error=False,
                )
            )
            done, _ = await asyncio.wait({pending}, timeout=0.5)
            self.assertFalse(done, "The request did not wait for the script lock")
            if while_waiting:
                while_waiting()
        return await pending

    def _move_body(self):
        return {
            "scene_id": self.scenes["Y"],
            "name": "Y",
            "act_id": self.acts["2"],
            "previous_scene_id": None,
        }

    @gen_test
    async def test_move_waits_for_the_script_lock(self):
        response = await self._request_while_locked(
            "PATCH", "/api/v1/show/scene", self._move_body()
        )
        self.assertEqual(200, response.code)

    @gen_test
    async def test_delete_waits_for_the_script_lock(self):
        response = await self._request_while_locked(
            "DELETE", f"/api/v1/show/scene?id={self.scenes['Y']}", None
        )
        self.assertEqual(200, response.code)

    @gen_test
    async def test_move_refused_if_a_live_session_starts_while_it_waits(self):
        def start_session():
            with self._app.get_db().sessionmaker() as session:
                live = ShowSession(
                    show_id=self.show_id, script_revision_id=self.revision_id
                )
                session.add(live)
                session.flush()
                session.get(Show, self.show_id).current_session_id = live.id
                session.commit()

        response = await self._request_while_locked(
            "PATCH", "/api/v1/show/scene", self._move_body(), start_session
        )

        self.assertEqual(409, response.code)
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                self.acts["1"], session.get(Scene, self.scenes["Y"]).act_id
            )
