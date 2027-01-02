import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pycrdt
import tornado.escape
from sqlalchemy import select
from tornado.testing import gen_test

from digi_server.logger import get_logger
from models.script import ScriptLine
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

    def _add_loose_scene(self):
        """A scene of act 1 which follows nothing, and isn't its first scene."""
        response = self._request(
            "POST", "/api/v1/show/scene", {"act_id": self.act_1, "name": "Loose"}
        )
        return tornado.escape.json_decode(response.body)["id"]

    def test_first_scene_cannot_be_given_a_previous_scene(self):
        loose_id = self._add_loose_scene()

        response = self._edit("A", self.act_1, loose_id)

        self.assertEqual(400, response.code)
        self.assertIn(b"first scene", response.body)
        self.assertEqual(["A", "B", "C"], self._chain(self.act_1))

    def test_first_scene_with_a_stored_previous_scene_can_still_be_edited(self):
        loose_id = self._add_loose_scene()
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["A"]).previous_scene_id = loose_id

        response = self._edit("A", self.act_1, loose_id)

        self.assertEqual(200, response.code, response.body)

    def test_first_scene_can_move_to_follow_a_scene_of_another_act(self):
        response = self._edit("A", self.act_2, "D")

        self.assertEqual(200, response.code, response.body)
        self.assertEqual(["D", "A"], self._chain(self.act_2))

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

    def test_move_into_looped_act_is_refused(self):
        self.assertEqual(200, self._edit("C", self.act_2, "D").code)
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.scenes["D"]).previous_scene_id = self.scenes["C"]
            session.commit()

        response = self._edit("B", self.act_2)

        self.assertEqual(409, response.code)
        self.assertIn(b"scene order of act", response.body)
        # A refused move must not have closed the gap it would have left behind
        self.assertEqual(["A", "B"], self._chain(self.act_1))
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(self.act_1, session.get(Scene, self.scenes["B"]).act_id)

    def test_move_into_forked_act(self):
        self.assertEqual(200, self._edit("C", self.act_2, "D").code)
        with self._app.get_db().sessionmaker() as session:
            session.add(
                Scene(
                    show_id=session.get(Act, self.act_2).show_id,
                    act_id=self.act_2,
                    name="F",
                    previous_scene_id=self.scenes["D"],
                )
            )

        response = self._edit("B", self.act_2)

        self.assertEqual(200, response.code, response.body)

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
        # As the UI does: a scene staying in its act keeps its Previous Scene
        with self._app.get_db().sessionmaker() as session:
            scene = session.get(Scene, self.scenes[name])
            stays = scene.act_id == self.acts[act]
            previous = scene.previous_scene_id if stays else None
        return self.request(
            "PATCH",
            "/api/v1/show/scene",
            {
                "scene_id": self.scenes[name],
                "name": scene_name or name,
                "act_id": self.acts[act],
                "previous_scene_id": previous,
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

    def test_move_refused_for_lines_shared_by_revisions(self):
        self.write_page(("1", "X"), ("1", "Y"), ("2", "Z"))
        self.add_cue(self.current_line_ids()[1])
        self.new_revision()
        before = self.stored_script()

        self._assert_refused(
            self._move("Y", "2"),
            "can't be moved to another act, as it has lines in script revisions 1, 2",
        )

        self.assertEqual(before, self.stored_script())
        with self._app.get_db().sessionmaker() as session:
            scene = session.get(Scene, self.scenes["Y"])
            self.assertEqual(self.acts["1"], scene.act_id)
            self.assertEqual(self.scenes["X"], scene.previous_scene_id)

    def test_move_refused_for_lines_only_in_an_older_revision(self):
        self.write_page(("1", "X"))
        self.new_revision()
        line_id = self.current_line_ids()[0]
        response = self.edit_page([self.line("1", "Y", line_id=line_id)], [0])
        self.assertEqual(200, response.code, response.body)

        self._assert_refused(self._move("X", "2"), "script revision 1")

    def test_rename_allowed_for_a_scene_with_lines(self):
        self.write_page(("1", "Y"))

        self.assertEqual(200, self._move("Y", "1", "Renamed").code)

    def test_scene_without_lines_can_change_act(self):
        self.write_page(("1", "X"), ("2", "Z"))
        before = self.stored_script()

        self.assertEqual(200, self._move("Y", "2").code)

        self.assertEqual(before, self.stored_script())
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                self.acts["2"], session.get(Scene, self.scenes["Y"]).act_id
            )

    def test_move_refused_while_the_script_has_a_draft(self):
        self._store_draft()

        self._assert_refused(self._move("Y", "2"), "unsaved draft")

        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                self.acts["1"], session.get(Scene, self.scenes["Y"]).act_id
            )

    def test_rename_allowed_while_the_script_has_a_draft(self):
        self._store_draft()

        self.assertEqual(200, self._move("Y", "1", "Renamed").code)

    def test_stale_classic_save_after_a_move_uses_the_new_act(self):
        self.assertEqual(200, self._move("Y", "2").code)

        # The editor still has the scene on its old act
        self.write_page(("1", "Y"))

        chain = self.stored_script()[0][self.revision_id]
        self.assertEqual([(self.acts["2"], self.scenes["Y"])], [c[1:] for c in chain])

    def _assert_save_refused(self, response, before):
        self.assertEqual(409, response.code, response.body)
        message = tornado.escape.json_decode(response.body)["message"]
        self.assertIn("Scene Y is now in Act 2", message)
        self.assertEqual(before, self.stored_script())

    def test_stale_classic_edit_cannot_put_the_acts_out_of_order(self):
        self.write_page(("1", "X"), ("1", "X"))
        first, second = self.current_line_ids()
        self.assertEqual(200, self._move("Y", "2").code)
        before = self.stored_script()

        # A new line between two of act 1, in the scene the editor had on that act
        response = self.edit_page(
            [
                self.line("1", "X", line_id=first),
                self.line("1", "Y"),
                self.line("1", "X", line_id=second),
            ],
            [1],
        )

        self._assert_save_refused(response, before)

    def test_stale_classic_edit_is_checked_against_the_next_page(self):
        self.write_page(("1", "X"))
        self.write_page(("1", "X"), page=2)
        first = self.current_line_ids()[0]
        self.assertEqual(200, self._move("Y", "2").code)
        before = self.stored_script()

        response = self.edit_page(
            [self.line("1", "X", line_id=first), self.line("1", "Y")], [1]
        )

        self._assert_save_refused(response, before)

    def test_stale_classic_new_page_cannot_put_the_acts_out_of_order(self):
        self.write_page(("1", "X"))
        self.assertEqual(200, self._move("Y", "2").code)
        before = self.stored_script()

        response = self.request(
            "POST",
            "/api/v1/show/script?page=2",
            [self.line("1", "Y", 2), self.line("1", "X", 2)],
        )

        self._assert_save_refused(response, before)

    def _add_scene_w(self):
        """A third scene of act 1, following "Y"."""
        with self._app.get_db().sessionmaker() as session:
            scene = Scene(
                show_id=self.show_id,
                act_id=self.acts["1"],
                name="W",
                previous_scene_id=self.scenes["Y"],
            )
            session.add(scene)
            session.flush()
            self.scenes["W"] = scene.id

    def test_stale_classic_save_cannot_put_the_acts_out_of_order_across_pages(self):
        self._add_scene_w()
        self.write_page(("1", "X"))
        first = self.current_line_ids()[0]
        self.assertEqual(200, self._move("Y", "2").code)
        # Nothing follows the corrected line yet, so this page is in order
        response = self.edit_page(
            [self.line("1", "X", line_id=first), self.line("1", "Y")], [1]
        )
        self.assertEqual(200, response.code, response.body)
        before = self.stored_script()

        response = self.request(
            "POST", "/api/v1/show/script?page=2", [self.line("1", "W", 2)]
        )

        self._assert_refused(response, "page 2 would start in Act 1")
        self.assertEqual(before, self.stored_script())

    def test_an_edit_cannot_start_a_page_in_an_earlier_act(self):
        self.write_page(("2", "Z"))
        self.write_page(("2", "Z"), page=2)
        second = self.current_line_ids()[1]
        before = self.stored_script()

        response = self.edit_page([self.line("1", "X", 2, line_id=second)], [0], page=2)

        self._assert_refused(response, "page 2 would start in Act 1")
        self.assertEqual(before, self.stored_script())

    def test_a_page_already_starting_in_an_earlier_act_can_still_be_edited(self):
        self.write_page(("2", "Z"))
        with self._app.get_db().sessionmaker() as session:
            line = session.scalar(select(ScriptLine))
            # Writing page 2 in act 1 would now be refused, so write it first
            line.act_id, line.scene_id = self.acts["1"], self.scenes["X"]
        self.write_page(("1", "X"), page=2)
        with self._app.get_db().sessionmaker() as session:
            line = session.get(ScriptLine, self.current_line_ids()[0])
            line.act_id, line.scene_id = self.acts["2"], self.scenes["Z"]
        second = self.current_line_ids()[1]

        response = self.edit_page(
            [self.line("1", "X", 2, text="Changed", line_id=second)], [0], page=2
        )

        self.assertEqual(200, response.code, response.body)

    def test_an_act_break_can_move_back_across_pages(self):
        self.write_page(("1", "X"), ("1", "X"))
        self.write_page(("1", "X"), page=2)
        first, second, third = self.current_line_ids()

        # Page 1 is saved while page 2 still holds the earlier act
        response = self.edit_page(
            [
                self.line("1", "X", line_id=first),
                self.line("2", "Z", line_id=second),
            ],
            [1],
        )
        self.assertEqual(200, response.code, response.body)
        response = self.edit_page([self.line("2", "Z", 2, line_id=third)], [0], page=2)
        self.assertEqual(200, response.code, response.body)

    def test_a_script_already_out_of_order_can_still_be_saved(self):
        self.write_page(("2", "Z"), ("1", "X"))
        first, second = self.current_line_ids()

        response = self.edit_page(
            [
                self.line("2", "Z", line_id=first),
                self.line("1", "X", line_id=second, text="Changed"),
            ],
            [1],
        )

        self.assertEqual(200, response.code, response.body)

    def test_deleting_a_page_s_first_line_is_not_refused(self):
        self.write_page(("2", "Z"))
        # The script already goes back an act in the middle of page 2
        self.write_page(("2", "Z"), ("1", "X"), page=2)
        second, third = self.current_line_ids()[1:]

        response = self.request(
            "PATCH",
            "/api/v1/show/script?page=2",
            {
                "page": [
                    self.line("2", "Z", 2, line_id=second),
                    self.line("1", "X", 2, line_id=third),
                ],
                "status": {
                    "added": [],
                    "updated": [],
                    "deleted": [0],
                    "inserted": [],
                },
            },
        )

        self.assertEqual(200, response.code, response.body)

    def test_an_edit_cannot_add_a_line_in_an_earlier_act_at_the_top_of_a_page(self):
        self.write_page(("2", "Z"))
        self.write_page(("2", "Z"), page=2)
        second = self.current_line_ids()[1]
        before = self.stored_script()

        # Sent with the right act, so only the page's start is wrong
        response = self.edit_page(
            [self.line("1", "X", 2), self.line("2", "Z", 2, line_id=second)],
            [],
            page=2,
        )

        self._assert_refused(response, "page 2 would start in Act 1")
        self.assertEqual(before, self.stored_script())

    def test_stale_classic_edit_after_a_move_to_an_earlier_act(self):
        with self._app.get_db().sessionmaker() as session:
            scene = Scene(
                show_id=self.show_id,
                act_id=self.acts["2"],
                name="V",
                previous_scene_id=self.scenes["Z"],
            )
            session.add(scene)
            session.flush()
            self.scenes["V"] = scene.id
        self.write_page(("2", "Z"))
        first = self.current_line_ids()[0]
        self.assertEqual(200, self._move("V", "1").code)
        before = self.stored_script()

        response = self.edit_page(
            [self.line("2", "Z", line_id=first), self.line("2", "V")], [1]
        )

        self._assert_refused(response, "Scene V is now in Act 1")
        self.assertEqual(before, self.stored_script())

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

    def test_move_refused_while_the_classic_editor_is_in_use(self):
        # Its unsaved lines are only in the browser, so all the server has is the lock
        with self._app.get_db().sessionmaker() as session:
            session.add(ClientSession(internal_id="editor", is_editor=True))

        self._assert_refused(self._move("Y", "2"), "being edited")

        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                self.acts["1"], session.get(Scene, self.scenes["Y"]).act_id
            )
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


class TestSceneReordering(ScriptedShow, DigiScriptTestCase):
    """Reordering scenes of an act which have script lines (#1757).

    Act "1" holds "X", "Y" and "W" in that order, and each test writes its own script.
    """

    def setUp(self):
        super().setUp()
        self.create_scripted_show()
        with self._app.get_db().sessionmaker() as session:
            scene = Scene(
                show_id=self.show_id,
                act_id=self.acts["1"],
                name="W",
                previous_scene_id=self.scenes["Y"],
            )
            session.add(scene)
            session.flush()
            self.scenes["W"] = scene.id

    def _follow(self, name, previous, new_name=None):
        return self.request(
            "PATCH",
            "/api/v1/show/scene",
            {
                "scene_id": self.scenes[name],
                "name": new_name or name,
                "act_id": self.acts["1"],
                "previous_scene_id": self.scenes[previous] if previous else None,
            },
        )

    def _previous(self, name):
        with self._app.get_db().sessionmaker() as session:
            return session.get(Scene, self.scenes[name]).previous_scene_id

    def _assert_refused(self, response, fragment):
        self.assertEqual(409, response.code, response.body)
        self.assertIn(fragment, tornado.escape.json_decode(response.body)["message"])

    def test_order_cannot_be_reversed_against_the_script(self):
        self.write_page(("1", "Y"), ("1", "W"))
        # Taking a scene out of the order says nothing about where it goes
        self.assertEqual(200, self._follow("W", None).code)

        self._assert_refused(
            self._follow("Y", "W"),
            "script revision 1 has lines in scene Y before lines in scene W",
        )

        self.assertEqual(self.scenes["X"], self._previous("Y"))

    def test_reorder_refused_for_an_older_revision(self):
        self.write_page(("1", "Y"), ("1", "W"))
        line_ids = self.current_line_ids()
        self.new_revision()
        response = self.edit_page(
            [
                self.line("1", "X", line_id=line_ids[0]),
                self.line("1", "X", line_id=line_ids[1]),
            ],
            [0, 1],
        )
        self.assertEqual(200, response.code, response.body)
        self.assertEqual(200, self._follow("W", None).code)

        self._assert_refused(self._follow("Y", "W"), "script revision 1 has lines")

    def test_reorder_of_scenes_without_lines_is_allowed(self):
        self.write_page(("1", "Y"))
        self.assertEqual(200, self._follow("W", None).code)

        self.assertEqual(200, self._follow("Y", "W").code)

    def test_moving_an_empty_scene_cannot_drag_later_scenes_backwards(self):
        with self._app.get_db().sessionmaker() as session:
            scene = Scene(show_id=self.show_id, act_id=self.acts["1"], name="V")
            session.add(scene)
            session.flush()
            self.scenes["V"] = scene.id
        # "Y" has no lines, but "W" follows it
        self.write_page(("1", "W"), ("1", "V"))

        self._assert_refused(self._follow("Y", "V"), "scene W before lines in scene V")

    def test_an_order_can_be_repaired(self):
        # The stored order has "Y" before "W", which the script contradicts
        self.write_page(("1", "W"), ("1", "Y"))

        self.assertEqual(200, self._follow("W", None).code)
        self.assertEqual(200, self._follow("Y", "W").code)

    def test_rename_allowed_in_an_order_the_script_contradicts(self):
        self.write_page(("1", "W"), ("1", "Y"))

        self.assertEqual(200, self._follow("W", "Y", "Renamed").code)

    def test_reorder_refused_while_the_script_has_a_draft(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path="x"))

        self._assert_refused(self._follow("W", None), "unsaved draft")

    def test_reorder_refused_while_the_classic_editor_is_in_use(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(ClientSession(internal_id="editor", is_editor=True))

        self._assert_refused(self._follow("W", None), "being edited")
        self.assertEqual(200, self._follow("W", "Y", "Renamed").code)

    def _add_loose_scene(self, name):
        with self._app.get_db().sessionmaker() as session:
            scene = Scene(show_id=self.show_id, act_id=self.acts["1"], name=name)
            session.add(scene)
            session.flush()
            self.scenes[name] = scene.id

    def _rewrite_in_new_revision(self, *scenes):
        """Branch the script, and move its lines to these scenes."""
        self.new_revision()
        response = self.edit_page(
            [
                self.line("1", scene, line_id=line_id)
                for scene, line_id in zip(scenes, self.current_line_ids())
            ],
            list(range(len(scenes))),
        )
        self.assertEqual(200, response.code, response.body)

    def _assert_can_be_taken_out_and_put_back(self):
        self.assertEqual(200, self._follow("Y", None).code)
        self.assertEqual(200, self._follow("Y", "X").code)

    def test_a_scene_can_be_put_back_when_the_script_goes_both_ways(self):
        self.write_page(("1", "X"), ("1", "Y"), ("1", "X"))

        self._assert_can_be_taken_out_and_put_back()

    def test_a_scene_can_be_put_back_when_revisions_disagree(self):
        self.write_page(("1", "X"), ("1", "Y"))
        self._rewrite_in_new_revision("Y", "X")

        self._assert_can_be_taken_out_and_put_back()

    def test_a_scene_can_be_put_back_when_revisions_disagree_in_a_circle(self):
        self.write_page(("1", "X"), ("1", "Y"))
        self._rewrite_in_new_revision("Y", "W")
        self._rewrite_in_new_revision("W", "X")

        self._assert_can_be_taken_out_and_put_back()

    def test_a_contradiction_already_there_does_not_block_another_change(self):
        self._add_loose_scene("V")
        self.write_page(("1", "W"), ("1", "Y"))

        self.assertEqual(200, self._follow("V", "W").code)

    def test_a_reversal_is_found_across_other_scenes(self):
        self._add_loose_scene("V")
        self.write_page(("1", "Y"), ("1", "V"), ("1", "W"))
        self.assertEqual(200, self._follow("W", None).code)

        self._assert_refused(self._follow("Y", "W"), "scene Y before lines in scene W")

    def test_a_returning_scene_does_not_free_the_others(self):
        self._add_loose_scene("V")
        # "X" comes back at the end, but "Y" only ever comes before "V"
        self.write_page(("1", "X"), ("1", "Y"), ("1", "V"), ("1", "X"))
        self.assertEqual(200, self._follow("Y", None).code)

        self._assert_refused(self._follow("Y", "V"), "scene Y before lines in scene V")

    def test_an_order_every_revision_agrees_on_is_still_enforced(self):
        self._add_loose_scene("V")
        self.write_page(("1", "Y"), ("1", "W"), ("1", "V"))
        self._rewrite_in_new_revision("V", "Y", "W")
        self.assertEqual(200, self._follow("W", None).code)

        self._assert_refused(
            self._follow("Y", "W"),
            "script revisions 1, 2 have lines in scene Y before lines in scene W. "
            "To allow it, load each of them",
        )
