import asyncio
from unittest.mock import AsyncMock, patch

import tornado.escape
from sqlalchemy import select
from tornado.testing import gen_test

from models.script import ScriptLine
from models.script_draft import ScriptDraft
from models.show import Act, Scene, Show, ShowScriptType
from models.user import User
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import ScriptedShow
from utils.show.chain import walk_chain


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


class TestActChains(DigiScriptTestCase):
    """Act ordering checks."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            acts = []
            for name in ("A", "B", "C"):
                act = Act(show_id=show.id, name=name, interval_after=False)
                if acts:
                    act.previous_act_id = acts[-1].id
                session.add(act)
                session.flush()
                acts.append(act)
            self.acts = {act.name: act.id for act in acts}
            self.show_id = show.id
            show.first_act_id = acts[0].id
            admin = User(username="admin", password="x", is_admin=True)
            session.add(admin)
            session.commit()
            self.token = self._app.jwt_service.create_access_token(
                data={"user_id": admin.id}
            )
            self._app.digi_settings.settings["current_show"].set_value(show.id)

    def _request(self, method, body):
        return self.fetch(
            "/api/v1/show/act",
            method=method,
            body=tornado.escape.json_encode(
                {"name": "X", "interval_after": False, **body}
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def test_loop_rejected_with_string_id(self):
        response = self._request(
            "PATCH", {"id": str(self.acts["A"]), "previous_act_id": self.acts["C"]}
        )
        self.assertEqual(400, response.code)
        self.assertIn(b"circular", response.body)

    def test_stored_loop_does_not_hang(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Act, self.acts["A"]).previous_act_id = self.acts["B"]
            session.commit()

        response = self._request(
            "PATCH", {"id": self.acts["C"], "previous_act_id": self.acts["A"]}
        )
        self.assertEqual(400, response.code)
        self.assertIn(b"circular", response.body)

    def test_previous_act_of_another_show_rejected(self):
        with self._app.get_db().sessionmaker() as session:
            other = Show(name="Other", script_mode=ShowScriptType.FULL)
            session.add(other)
            session.flush()
            act = Act(show_id=other.id, name="Other", interval_after=False)
            session.add(act)
            session.commit()
            previous = {"previous_act_id": act.id}

        self.assertEqual(400, self._request("POST", previous).code)
        response = self._request("PATCH", {"id": self.acts["A"], **previous})
        self.assertEqual(400, response.code)

    def test_new_act_needs_existing_previous_act(self):
        response = self._request("POST", {"previous_act_id": 9999})
        self.assertEqual(400, response.code)

    def _previous_acts(self):
        with self._app.get_db().sessionmaker() as session:
            return {
                act.name: act.previous_act_id
                for act in session.scalars(select(Act)).all()
            }

    def _stored(self, act_id):
        with self._app.get_db().sessionmaker() as session:
            act = session.get(Act, act_id)
            return act.name, act.interval_after, act.previous_act_id

    def test_new_act_cannot_fork_chain(self):
        response = self._request("POST", {"previous_act_id": self.acts["A"]})
        self.assertEqual(400, response.code)
        self.assertIn(b"already followed", response.body)
        self.assertEqual(3, len(self._previous_acts()))

        response = self._request("POST", {"previous_act_id": self.acts["C"]})
        self.assertEqual(200, response.code)

    def test_edit_cannot_fork_chain(self):
        response = self._request(
            "PATCH",
            {
                "id": self.acts["C"],
                "previous_act_id": self.acts["A"],
                "interval_after": True,
            },
        )
        self.assertEqual(400, response.code)
        self.assertIn(b"already followed", response.body)
        # Nothing else from the rejected request is saved either
        self.assertEqual(("C", False, self.acts["B"]), self._stored(self.acts["C"]))

    def test_edit_keeping_previous_act_is_allowed(self):
        response = self._request(
            "PATCH",
            {
                "id": self.acts["B"],
                "previous_act_id": self.acts["A"],
                "interval_after": True,
            },
        )
        self.assertEqual(200, response.code)
        self.assertEqual(("X", True, self.acts["A"]), self._stored(self.acts["B"]))

    def test_forked_act_can_still_be_edited(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Act, self.acts["C"]).previous_act_id = self.acts["A"]
            session.commit()

        response = self._request(
            "PATCH", {"id": self.acts["C"], "previous_act_id": self.acts["A"]}
        )
        self.assertEqual(200, response.code)

    def _delete(self, name):
        return self.fetch(
            f"/api/v1/show/act?id={self.acts[name]}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _set_previous(self, name, previous):
        with self._app.get_db().sessionmaker() as session:
            session.get(Act, self.acts[name]).previous_act_id = self.acts.get(previous)
            session.commit()

    def _links(self):
        """
        :returns: ``(first act name, {act name: previous act name})``
        """
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            acts = session.scalars(select(Act)).all()
            names = {act.id: act.name for act in acts}
            return (
                names.get(show.first_act_id),
                {act.name: names.get(act.previous_act_id) for act in acts},
            )

    def _order(self):
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            return [act.name for act in walk_chain(show.first_act, "next_act")]

    def test_delete_first_act_promotes_next(self):
        self.assertEqual(200, self._delete("A").code)
        self.assertEqual(("B", {"B": None, "C": "B"}), self._links())
        self.assertEqual(["B", "C"], self._order())

    def test_delete_middle_act_closes_gap(self):
        self.assertEqual(200, self._delete("B").code)
        self.assertEqual(("A", {"A": None, "C": "A"}), self._links())
        self.assertEqual(["A", "C"], self._order())

    def test_delete_last_act(self):
        self.assertEqual(200, self._delete("C").code)
        self.assertEqual(("A", {"A": None, "B": "A"}), self._links())

    def test_delete_every_act_clears_first_act(self):
        for name in ("A", "B", "C"):
            self.assertEqual(200, self._delete(name).code)
        self.assertEqual((None, {}), self._links())

    def test_delete_act_followed_by_two_relinks_both(self):
        self._set_previous("C", "A")

        self.assertEqual(200, self._delete("A").code)
        # Neither follower is picked as the first act automatically
        self.assertEqual((None, {"B": None, "C": None}), self._links())

    def test_delete_forked_middle_act_relinks_all_followers(self):
        with self._app.get_db().sessionmaker() as session:
            extra = Act(
                show_id=self.show_id,
                name="D",
                interval_after=False,
                previous_act_id=self.acts["B"],
            )
            session.add(extra)
            session.commit()

        self.assertEqual(200, self._delete("B").code)
        self.assertEqual(("A", {"A": None, "C": "A", "D": "A"}), self._links())

    def test_delete_does_not_link_an_act_of_another_show_into_the_order(self):
        with self._app.get_db().sessionmaker() as session:
            other = Show(name="Other", script_mode=ShowScriptType.FULL)
            session.add(other)
            session.flush()
            session.add(
                Act(
                    show_id=other.id,
                    name="Foreign",
                    interval_after=False,
                    previous_act_id=self.acts["B"],
                )
            )
            session.commit()

        self.assertEqual(200, self._delete("B").code)
        self.assertEqual(("A", {"A": None, "C": "A", "Foreign": None}), self._links())

    def test_delete_from_stored_loop_does_not_link_an_act_to_itself(self):
        self._set_previous("A", "B")

        self.assertEqual(200, self._delete("A").code)
        self.assertEqual(("B", {"B": None, "C": "B"}), self._links())

    def test_delete_self_linked_first_act(self):
        self._set_previous("A", "A")

        self.assertEqual(200, self._delete("A").code)
        self.assertEqual(("B", {"B": None, "C": "B"}), self._links())

    def test_delete_first_act_which_has_a_previous_act(self):
        # Stored by an edit which made the first act follow another
        with self._app.get_db().sessionmaker() as session:
            session.get(Show, self.show_id).first_act_id = self.acts["B"]
            session.commit()

        self.assertEqual(200, self._delete("B").code)
        self.assertEqual(("A", {"A": None, "C": "A"}), self._links())
        self.assertEqual(["A", "C"], self._order())

    def test_delete_first_act_two_along_its_chain_returns_to_the_start(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Show, self.show_id).first_act_id = self.acts["C"]
            session.commit()

        self.assertEqual(200, self._delete("C").code)
        self.assertEqual(("A", {"A": None, "B": "A"}), self._links())

    def test_new_act_following_another_is_not_made_the_first_act(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Show, self.show_id).first_act_id = None
            session.commit()

        response = self._request("POST", {"previous_act_id": self.acts["C"]})
        self.assertEqual(200, response.code)
        self.assertIsNone(self._links()[0])

        self.assertEqual(200, self._request("POST", {}).code)
        self.assertEqual("X", self._links()[0])

    def test_delete_sends_show_only_when_first_act_changes(self):
        for name, expected in (
            ("C", ["GET_ACT_LIST", "GET_SCENE_LIST"]),
            ("A", ["GET_ACT_LIST", "GET_SCENE_LIST", "GET_SHOW_DETAILS"]),
        ):
            with patch.object(
                self._app, "ws_send_to_all", new_callable=AsyncMock
            ) as send:
                self.assertEqual(200, self._delete(name).code)
            sent = [call.args[1] for call in send.await_args_list]
            # Ignore the notice that setUp changed the current show
            self.assertEqual(expected, [a for a in sent if a != "SHOW_CHANGED"])

    def test_adding_the_first_act_sends_show(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Show, self.show_id).first_act_id = None

        for expected in (["GET_ACT_LIST", "GET_SHOW_DETAILS"], ["GET_ACT_LIST"]):
            with patch.object(
                self._app, "ws_send_to_all", new_callable=AsyncMock
            ) as send:
                self.assertEqual(200, self._request("POST", {}).code)
            sent = [call.args[1] for call in send.await_args_list]
            self.assertEqual(expected, [a for a in sent if a != "SHOW_CHANGED"])

    def test_first_act_cannot_be_given_a_previous_act(self):
        response = self._request("POST", {})
        loose_id = tornado.escape.json_decode(response.body)["id"]

        response = self._request(
            "PATCH", {"id": self.acts["A"], "previous_act_id": loose_id}
        )

        self.assertEqual(400, response.code)
        self.assertIn(b"first act", response.body)
        self.assertEqual(("A", False, None), self._stored(self.acts["A"]))

    def test_first_act_with_a_stored_previous_act_can_still_be_edited(self):
        response = self._request("POST", {})
        loose_id = tornado.escape.json_decode(response.body)["id"]
        with self._app.get_db().sessionmaker() as session:
            session.get(Act, self.acts["A"]).previous_act_id = loose_id

        response = self._request(
            "PATCH", {"id": self.acts["A"], "previous_act_id": loose_id}
        )

        self.assertEqual(200, response.code, response.body)


class TestActScriptLines(ScriptedShow, DigiScriptTestCase):
    """Acts which have script lines (#1657, #1668)."""

    def setUp(self):
        super().setUp()
        self.create_scripted_show()

    def _delete_act(self, name):
        return self.request("DELETE", f"/api/v1/show/act?id={self.acts[name]}")

    def _assert_refused_without_changes(self, fragment):
        before = self.stored_script()
        response = self._delete_act("1")
        self.assertEqual(409, response.code, response.body)
        self.assertIn(fragment, tornado.escape.json_decode(response.body)["message"])
        self.assertEqual(before, self.stored_script())

    def _set_line_act(self, act, scene):
        """Put every line on an act and scene which don't match, as moves once did."""
        with self._app.get_db().sessionmaker() as session:
            for line in session.scalars(select(ScriptLine)):
                line.act_id = self.acts[act]
                line.scene_id = self.scenes[scene]
            session.commit()

    def test_delete_refused_for_lines_shared_by_revisions(self):
        self.write_page(("1", "X"), ("1", "Y"), ("2", "Z"))
        self.add_cue(self.current_line_ids()[0])
        self.new_revision()

        self._assert_refused_without_changes("script revisions 1, 2")

    def test_delete_refused_for_line_in_a_scene_of_the_act(self):
        self.write_page(("1", "Y"))
        self._set_line_act("2", "Y")

        self._assert_refused_without_changes("script revision 1")

    def test_delete_refused_for_line_stored_on_the_act(self):
        self.write_page(("1", "Y"))
        self._set_line_act("1", "Z")

        self._assert_refused_without_changes("script revision 1")

    def test_delete_refused_while_the_script_has_a_draft(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path="x"))
            session.commit()

        self._assert_refused_without_changes("unsaved draft")

    def test_delete_of_act_without_lines_leaves_script_alone(self):
        self.write_page(("1", "X"), ("1", "Y"))
        self.new_revision()
        before = self.stored_script()

        self.assertEqual(200, self._delete_act("2").code)

        self.assertEqual(before, self.stored_script())

    @gen_test
    async def test_delete_waits_for_the_script_lock(self):
        async with self._app.room_manager.script_lock:
            pending = asyncio.ensure_future(
                self.http_client.fetch(
                    self.get_url(f"/api/v1/show/act?id={self.acts['2']}"),
                    method="DELETE",
                    headers={"Authorization": f"Bearer {self.token}"},
                    raise_error=False,
                )
            )
            done, _ = await asyncio.wait({pending}, timeout=0.5)
            self.assertFalse(done, "The request did not wait for the script lock")

        self.assertEqual(200, (await pending).code)


class TestActPatchLock(ScriptedShow, DigiScriptTestCase):
    """An act's order can't change while a draft is being opened or saved."""

    def setUp(self):
        super().setUp()
        self.create_scripted_show()

    @gen_test
    async def test_patch_waits_for_the_script_lock(self):
        async with self._app.room_manager.script_lock:
            pending = asyncio.ensure_future(
                self.http_client.fetch(
                    self.get_url("/api/v1/show/act"),
                    method="PATCH",
                    body=tornado.escape.json_encode(
                        {
                            "id": self.acts["2"],
                            "name": "Renamed",
                            "interval_after": False,
                            "previous_act_id": self.acts["1"],
                        }
                    ),
                    headers={"Authorization": f"Bearer {self.token}"},
                    raise_error=False,
                )
            )
            done, _ = await asyncio.wait({pending}, timeout=0.5)
            self.assertFalse(done, "The request did not wait for the script lock")

        self.assertEqual(200, (await pending).code)


class TestActReordering(ScriptedShow, DigiScriptTestCase):
    """Reordering acts which have script lines (#1757).

    The show's acts are "1", "2" and "3" in that order, with scene "V" in act "3".
    """

    def setUp(self):
        super().setUp()
        self.create_scripted_show()
        with self._app.get_db().sessionmaker() as session:
            act = Act(
                show_id=self.show_id,
                name="Act 3",
                interval_after=False,
                previous_act_id=self.acts["2"],
            )
            session.add(act)
            session.flush()
            scene = Scene(show_id=self.show_id, act_id=act.id, name="V")
            session.add(scene)
            session.flush()
            act.first_scene_id = scene.id
            self.acts["3"], self.scenes["V"] = act.id, scene.id

    def _follow(self, name, previous, new_name=None):
        return self.request(
            "PATCH",
            "/api/v1/show/act",
            {
                "id": self.acts[name],
                "name": new_name or f"Act {name}",
                "interval_after": False,
                "previous_act_id": self.acts[previous] if previous else None,
            },
        )

    def _assert_refused(self, response, fragment):
        self.assertEqual(409, response.code, response.body)
        self.assertIn(fragment, tornado.escape.json_decode(response.body)["message"])

    def test_order_cannot_be_reversed_against_the_script(self):
        self.write_page(("2", "Z"), ("3", "V"))
        self.assertEqual(200, self._follow("3", None).code)

        self._assert_refused(
            self._follow("2", "3"),
            "script revision 1 has lines in act Act 2 before lines in act Act 3",
        )

        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                self.acts["1"], session.get(Act, self.acts["2"]).previous_act_id
            )

    def test_reorder_of_acts_without_lines_is_allowed(self):
        self.write_page(("2", "Z"))
        self.assertEqual(200, self._follow("3", None).code)

        self.assertEqual(200, self._follow("2", "3").code)

    def test_rename_allowed_in_an_order_the_script_contradicts(self):
        self.write_page(("3", "V"), ("2", "Z"))

        self.assertEqual(200, self._follow("3", "2", "Renamed").code)

    def test_reorder_refused_while_the_script_has_a_draft(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path="x"))

        self._assert_refused(self._follow("3", None), "unsaved draft")
        self.assertEqual(200, self._follow("3", "2", "Renamed").code)

    def test_a_returning_act_does_not_free_the_others(self):
        self.write_page(("1", "X"), ("2", "Z"), ("3", "V"), ("1", "X"))
        self.assertEqual(200, self._follow("3", None).code)

        self._assert_refused(
            self._follow("2", "3"), "lines in act Act 2 before lines in act Act 3"
        )
