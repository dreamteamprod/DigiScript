"""Tests for the running-order endpoints (``controllers/api/v1/show/order.py``)."""

import contextlib
from unittest import mock

import pycrdt
import tornado.escape
from sqlalchemy import event

from controllers.api.v1.show.order import violations_response
from models.script_draft import ScriptDraft
from models.session import Session, ShowSession
from models.show import Act, Scene, Show
from models.stage import CrewAssignment, PropsAllocation
from models.user import User
from services import running_order_service
from test.conftest import DigiScriptTestCase
from test.helpers.delete_fixtures import DeleteApiMixin
from test.helpers.order_fixtures import RunningOrderApiMixin
from test.helpers.script_fixtures import create_show_script_revision
from test.helpers.stage_fixtures import create_crew, create_prop


class OrderTestCase(RunningOrderApiMixin, DigiScriptTestCase):
    """Base: a show with a script and an admin user."""

    def setUp(self):
        super().setUp()
        self.setup_order_show()


class TestGetOrder(OrderTestCase):
    def test_empty_show(self):
        body = self.get_order()
        self.assertEqual([], body["acts"])
        self.assertEqual({"acts": [], "scenes": []}, body["not_in_order"])
        self.assertEqual([], body["disagreements"])
        self.assertIsInstance(body["token"], str)

    def test_lists_acts_and_scenes_in_order(self):
        a1 = self.add_act("Act 1")
        a2 = self.add_act("Act 2")
        s1 = self.add_scene(a1)
        s2 = self.add_scene(a1)
        s3 = self.add_scene(a2)
        body = self.get_order()
        self.assertEqual(
            [{"id": a1, "scenes": [s1, s2]}, {"id": a2, "scenes": [s3]}], body["acts"]
        )

    def test_token_changes_with_order_not_with_names(self):
        a1 = self.add_act("Act 1")
        token = self.get_order()["token"]
        code, _ = self.api(
            "PATCH",
            "/api/v1/show/act",
            {"id": a1, "name": "Renamed", "interval_after": True},
        )
        self.assertEqual(200, code)
        self.assertEqual(token, self.get_order()["token"])
        self.add_act("Act 2")
        self.assertNotEqual(token, self.get_order()["token"])

    def test_no_show_loaded(self):
        self._app.digi_settings.settings["current_show"].set_value(None)
        code, _ = self.api("GET", "/api/v1/show/order")
        self.assertEqual(400, code)


class TestBrokenData(OrderTestCase):
    """Bad data loads, lists every item once, and can be repaired."""

    def test_every_item_is_listed_exactly_once(self):
        built = self.build_broken_show()
        body = self.get_order()
        listed_acts = [a["id"] for a in body["acts"]] + body["not_in_order"]["acts"]
        listed_scenes = [s for a in body["acts"] for s in a["scenes"]] + body[
            "not_in_order"
        ]["scenes"]
        self.assertEqual(sorted(built["acts"]), sorted(listed_acts))
        self.assertEqual(sorted(built["scenes"]), sorted(listed_scenes))
        self.assertEqual(len(set(listed_acts)), len(listed_acts))
        self.assertEqual(len(set(listed_scenes)), len(listed_scenes))
        # first act in the middle: the walk starts at Act 2
        self.assertEqual(built["a2"], body["acts"][0]["id"])
        self.assertIn(built["a1"], body["not_in_order"]["acts"])

    def test_suggestion_saves_nothing_and_can_be_saved(self):
        built = self.build_broken_show()
        before = self.db_chains()
        code, suggestion = self.api("GET", "/api/v1/show/order/suggestion")
        self.assertEqual(200, code, suggestion)
        self.assertEqual(before, self.db_chains())

        self.assertEqual(
            sorted(built["acts"]), sorted(a["id"] for a in suggestion["acts"])
        )
        self.assertEqual(
            sorted(built["scenes"]),
            sorted(s["id"] for a in suggestion["acts"] for s in a["scenes"]),
        )
        statuses = {a["id"]: a["status"] for a in suggestion["acts"]}
        self.assertEqual("in_order", statuses[built["a2"]])
        self.assertEqual("added_created", statuses[built["loose_act"]])

        code, body = self.api(
            "PUT",
            "/api/v1/show/order",
            {
                "token": suggestion["token"],
                "acts": [
                    {"id": a["id"], "scenes": [s["id"] for s in a["scenes"]]}
                    for a in suggestion["acts"]
                ],
            },
        )
        self.assertEqual(200, code, body)
        self.assertEqual({"acts": [], "scenes": []}, body["not_in_order"])
        self.assertEqual(
            [a["id"] for a in suggestion["acts"]], [a["id"] for a in body["acts"]]
        )

    def test_put_may_leave_out_items_that_are_not_in_the_order(self):
        built = self.build_broken_show()
        order = self.get_order()
        acts = [(a["id"], a["scenes"]) for a in order["acts"]]
        body = self.put_order(acts)
        self.assertEqual(order["not_in_order"]["acts"], body["not_in_order"]["acts"])
        self.assertEqual(built["a2"], body["acts"][0]["id"])

    def test_put_cannot_leave_out_an_item_that_is_in_the_order(self):
        built = self.build_broken_show()
        order = self.get_order()
        before = self.db_chains()
        acts = [(a["id"], a["scenes"]) for a in order["acts"]][1:]
        body = self.put_order(acts, expected=400)
        self.assertEqual("malformed", body["reason"])
        self.assertIn(built["a2"], body["details"]["missing"]["acts"])
        self.assertEqual(before, self.db_chains())


class TestPutOrder(OrderTestCase):
    def test_reorder_acts_and_scenes_unscripted(self):
        a1 = self.add_act("Act 1", interval_after=True)
        a2 = self.add_act("Act 2", interval_after=False)
        s1 = self.add_scene(a1)
        s2 = self.add_scene(a1)
        s3 = self.add_scene(a2)

        body = self.put_order([(a2, [s3, s1]), (a1, [s2])])
        self.assertEqual(
            [{"id": a2, "scenes": [s3, s1]}, {"id": a1, "scenes": [s2]}], body["acts"]
        )
        self.assertEqual([], body["removed_crew_assignments"])
        self.assertEqual("Successfully updated running order", body["message"])
        self.assertEqual([(a2, [s3, s1]), (a1, [s2])], self.order_of())

        # the first act follows the top of the order
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(a2, session.get(Show, self.show_id).first_act_id)
            # scene s1 changed act (it is not in the script)
            self.assertEqual(a2, session.get(Scene, s1).act_id)

    def test_intervals_move_with_their_act(self):
        a1 = self.add_act("Act 1", interval_after=True)
        a2 = self.add_act("Act 2", interval_after=False)
        a3 = self.add_act("Act 3", interval_after=True)
        self.put_order([(a3, []), (a1, []), (a2, [])])
        code, body = self.api("GET", "/api/v1/show/act")
        flags = {a["id"]: a["interval_after"] for a in body["acts"]}
        self.assertEqual({a1: True, a2: False, a3: True}, flags)
        self.assertEqual([a3, a1, a2], [a for a, _ in self.order_of()])

    def test_response_token_is_the_new_token(self):
        a1 = self.add_act()
        a2 = self.add_act()
        body = self.put_order([(a2, []), (a1, [])])
        self.assertEqual(body["token"], self.get_order()["token"])

    def test_stale_token_changes_nothing_and_returns_latest(self):
        a1 = self.add_act("Act 1")
        a2 = self.add_act("Act 2")
        stale = self.get_order()["token"]
        self.put_order([(a2, []), (a1, [])])
        before = self.db_chains()

        code, body = self.api(
            "PUT",
            "/api/v1/show/order",
            {
                "token": stale,
                "acts": [{"id": a1, "scenes": []}, {"id": a2, "scenes": []}],
            },
        )
        self.assertEqual(409, code)
        self.assertEqual("stale", body["reason"])
        self.assertEqual([a2, a1], [a["id"] for a in body["latest"]["acts"]])
        self.assertEqual(self.get_order()["token"], body["latest"]["token"])
        self.assertEqual(before, self.db_chains())

    def test_stale_after_someone_adds_an_item(self):
        a1 = self.add_act()
        token = self.get_order()["token"]
        self.add_act()
        code, body = self.api(
            "PUT",
            "/api/v1/show/order",
            {"token": token, "acts": [{"id": a1, "scenes": []}]},
        )
        self.assertEqual(409, code)
        self.assertEqual("stale", body["reason"])

    def test_malformed_bodies_change_nothing(self):
        a1 = self.add_act()
        s1 = self.add_scene(a1)
        token = self.get_order()["token"]
        before = self.db_chains()
        bodies = {
            "no token": {"acts": [{"id": a1, "scenes": [s1]}]},
            "no acts": {"token": token},
            "acts not a list": {"token": token, "acts": {"id": a1}},
            "act not an object": {"token": token, "acts": [a1]},
            "scenes not a list": {"token": token, "acts": [{"id": a1, "scenes": s1}]},
            "string ids": {"token": token, "acts": [{"id": "1", "scenes": []}]},
            "boolean ids": {"token": token, "acts": [{"id": True, "scenes": []}]},
            "unknown act": {"token": token, "acts": [{"id": 999, "scenes": []}]},
            "unknown scene": {
                "token": token,
                "acts": [{"id": a1, "scenes": [s1, 999]}],
            },
            "duplicate scene": {
                "token": token,
                "acts": [{"id": a1, "scenes": [s1, s1]}],
            },
            "duplicate act": {
                "token": token,
                "acts": [{"id": a1, "scenes": [s1]}, {"id": a1, "scenes": []}],
            },
            "omits a scene": {"token": token, "acts": [{"id": a1, "scenes": []}]},
        }
        for name, body in bodies.items():
            with self.subTest(name):
                with self.assertNoLogs("DigiScript", "ERROR"):
                    code, response = self.api("PUT", "/api/v1/show/order", body)
                self.assertEqual(400, code, response)
                self.assertEqual("malformed", response["reason"])
                self.assertEqual(before, self.db_chains())
        self.assertEqual(token, self.get_order()["token"])

    def test_body_that_is_not_json(self):
        self.add_act()
        before = self.db_chains()
        for body in ("not json", "[1, 2]"):
            with self.subTest(body):
                response = self.fetch(
                    "/api/v1/show/order",
                    method="PUT",
                    body=body,
                    headers={"Authorization": f"Bearer {self.token}"},
                    raise_error=False,
                )
                self.assertEqual(400, response.code)
                self.assertEqual(
                    "malformed", tornado.escape.json_decode(response.body)["reason"]
                )
        self.assertEqual(before, self.db_chains())

    def test_violations_response_needs_a_violation(self):
        with self.assertRaises(ValueError):
            violations_response([])

    def test_sends_websocket_notifications(self):
        a1 = self.add_act()
        a2 = self.add_act()
        sender = mock.AsyncMock()
        with mock.patch.object(self._app, "ws_send_to_all", sender):
            self.put_order([(a2, []), (a1, [])])
        actions = {call.args[1] for call in sender.await_args_list}
        self.assertTrue(
            {
                "GET_ACT_LIST",
                "GET_SCENE_LIST",
                "GET_RUNNING_ORDER",
                "GET_SHOW_DETAILS",
            }
            <= actions
        )
        # nothing was removed, so the crew list is not refreshed
        self.assertNotIn("GET_CREW_ASSIGNMENTS", actions)

    def test_registered_draft_check_blocks_moves_and_deletes_but_not_adds(self):
        a1 = self.add_act("A1")
        a2 = self.add_act("A2")
        s1 = self.add_scene(a1)
        before = self.db_chains()
        blocking = [lambda _session, _show: {"kind": "unsaved_draft"}]
        with mock.patch.object(running_order_service, "DRAFT_CHECKS", blocking):
            body = self.put_order([(a2, []), (a1, [s1])], expected=409)
            self.assertEqual("draft", body["reason"])
            self.assertEqual({"kind": "unsaved_draft"}, body["details"])
            refused = {
                "PATCH scene": (
                    "PATCH",
                    "/api/v1/show/scene",
                    {"scene_id": s1, "act_id": a2, "name": "S1"},
                ),
                "DELETE scene": ("DELETE", f"/api/v1/show/scene?id={s1}", None),
                "DELETE act": ("DELETE", f"/api/v1/show/act?id={a2}", None),
                "POST first_scene": (
                    "POST",
                    "/api/v1/show/act/first_scene",
                    {"act_id": a1, "scene_id": s1},
                ),
            }
            for name, (method, path, request) in refused.items():
                with self.subTest(name):
                    code, body = self.api(method, path, request)
                    self.assertEqual(409, code, body)
                    self.assertEqual("draft", body["reason"])
            self.assertEqual(before, self.db_chains())
            # adding and renaming stay allowed
            self.add_scene(a1, "Added during a draft")
            code, _ = self.api(
                "PATCH",
                "/api/v1/show/act",
                {"id": a1, "name": "Renamed", "interval_after": True},
            )
            self.assertEqual(200, code)

    def test_refused_put_sends_nothing(self):
        self.make_scripted_pair()
        sender = mock.AsyncMock()
        with mock.patch.object(self._app, "ws_send_to_all", sender):
            self.put_order(
                [(self.act1, [self.s2, self.s1]), (self.act2, [self.s3])], expected=409
            )
        sender.assert_not_awaited()


class TestScriptRules(OrderTestCase):
    """Rules 1-5 against real script data (``POST /show/script`` across pages)."""

    def test_swapping_scripted_scenes_is_refused_and_changes_nothing(self):
        self.make_scripted_pair()
        before = self.db_chains()
        token = self.get_order()["token"]
        body = self.put_order(
            [(self.act1, [self.s2, self.s1]), (self.act2, [self.s3])], expected=409
        )
        self.assertEqual("script_order", body["reason"])
        details = body["details"]
        self.assertEqual("script_order", details["kind"])
        self.assertEqual({self.s1, self.s2}, set(details["scene_ids"]))
        self.assertEqual(self.s1, details["required_earlier"])
        self.assertEqual(self.s2, details["required_later"])
        self.assertEqual(1, details["pages"][str(self.s1)]["first"])
        self.assertEqual(2, details["pages"][str(self.s2)]["first"])
        self.assertEqual(before, self.db_chains())
        self.assertEqual(token, self.get_order()["token"])

    def test_a_rule_breach_is_reported_even_while_a_draft_blocks(self):
        self.make_scripted_pair()
        blocking = [lambda _session, _show: {"kind": "unsaved_draft"}]
        with mock.patch.object(running_order_service, "DRAFT_CHECKS", blocking):
            body = self.put_order(
                [(self.act1, [self.s2, self.s1]), (self.act2, [self.s3])],
                expected=409,
            )
        self.assertEqual("script_order", body["reason"])

    def test_first_scene_against_the_script_is_refused(self):
        self.make_scripted_pair()
        before = self.db_chains()
        code, body = self.api(
            "POST",
            "/api/v1/show/act/first_scene",
            {"act_id": self.act1, "scene_id": self.s2},
        )
        self.assertEqual(409, code, body)
        self.assertEqual("script_order", body["reason"])
        self.assertEqual(before, self.db_chains())

    def test_moving_acts_against_the_script_is_refused(self):
        self.make_scripted_pair()
        body = self.put_order(
            [(self.act2, [self.s3]), (self.act1, [self.s1, self.s2])], expected=409
        )
        self.assertEqual("script_order", body["reason"])

    def test_moving_a_scripted_scene_to_another_act_is_refused_by_put(self):
        self.make_scripted_pair()
        before = self.db_chains()
        body = self.put_order(
            [(self.act1, [self.s1]), (self.act2, [self.s2, self.s3])], expected=409
        )
        self.assertEqual("change_of_act", body["reason"])
        self.assertEqual(self.act1, body["details"]["from_act_id"])
        self.assertEqual(self.act2, body["details"]["to_act_id"])
        self.assertEqual(before, self.db_chains())

    def test_unscripted_scenes_move_freely_between_acts(self):
        self.make_scripted_pair()
        free = self.add_scene(self.act1, "Free")
        body = self.put_order(
            [(self.act1, [self.s1, self.s2]), (self.act2, [free, self.s3])]
        )
        self.assertEqual([free, self.s3], body["acts"][1]["scenes"])

    def test_unscripted_scene_can_be_dropped_in_between_scripted_ones(self):
        self.make_scripted_pair()
        free = self.add_scene(self.act1, "Free")
        body = self.put_order(
            [(self.act1, [self.s1, free, self.s2]), (self.act2, [self.s3])]
        )
        self.assertEqual([self.s1, free, self.s2], body["acts"][0]["scenes"])

    def test_act_with_only_unscripted_scenes_moves_to_the_top(self):
        """It becomes the first act, and saving Edit Show keeps it."""
        self.make_scripted_pair()
        free_act = self.add_act("Free")
        self.add_scene(free_act, "Free scene")
        body = self.put_order(
            [
                (free_act, body_scenes(self, free_act)),
                (self.act1, [self.s1, self.s2]),
                (self.act2, [self.s3]),
            ]
        )
        self.assertEqual(free_act, body["acts"][0]["id"])
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(free_act, session.get(Show, self.show_id).first_act_id)

        code, _ = self.api(
            "PATCH",
            "/api/v1/show",
            {"name": "Renamed", "start_date": "2026-01-01", "end_date": "2026-01-02"},
        )
        self.assertEqual(200, code)
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(free_act, session.get(Show, self.show_id).first_act_id)
        self.assertEqual(free_act, self.get_order()["acts"][0]["id"])

    def test_existing_disagreement_is_reported_and_can_be_fixed(self):
        self.make_scripted_pair()
        # Persist an order that already disagrees with the script (old data).
        with self._app.get_db().sessionmaker() as session:
            session.get(Scene, self.s1).previous_scene_id = self.s2
            session.get(Scene, self.s2).previous_scene_id = None
            session.get(Act, self.act1).first_scene_id = self.s2
            session.commit()
        body = self.get_order()
        self.assertEqual([self.s2, self.s1], body["acts"][0]["scenes"])
        self.assertEqual(
            [(self.s2, self.s1, "current")],
            [
                (d["first_scene_id"], d["second_scene_id"], d["source"])
                for d in body["disagreements"]
            ],
        )
        # unrelated change is allowed while the old disagreement stays
        extra = self.add_scene(self.act1, "Extra")
        self.put_order([(self.act1, [self.s2, self.s1, extra]), (self.act2, [self.s3])])
        # and fixing it is allowed
        fixed = self.put_order(
            [(self.act1, [self.s1, self.s2, extra]), (self.act2, [self.s3])]
        )
        self.assertEqual([], fixed["disagreements"])

    def test_another_revision_decides_when_the_current_one_lacks_the_scene(self):
        self.make_scripted_pair()
        self.new_revision()
        # The current revision (2) loses Scene 2; revision 1 still has it after Scene 1.
        self.delete_page_lines(2)
        before = self.db_chains()
        body = self.put_order(
            [(self.act1, [self.s2, self.s1]), (self.act2, [self.s3])], expected=409
        )
        self.assertEqual("other_revision", body["reason"])
        self.assertEqual(self.s1, body["details"]["required_earlier"])
        self.assertEqual(
            [{"id": self.revision_id, "revision": 1}], body["details"]["revisions"]
        )
        self.assertEqual(before, self.db_chains())

    def test_a_scene_only_in_an_old_revision_still_cannot_change_act(self):
        self.make_scripted_pair()
        self.new_revision()
        self.delete_page_lines(2)
        code, body = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": self.s2, "act_id": self.act2, "name": "Scene 2"},
        )
        self.assertEqual(409, code)
        self.assertEqual("change_of_act", body["reason"])


def body_scenes(test, act_id):
    """Return the scene ids currently listed under an act."""
    return dict(test.order_of())[act_id]


class TestPermissionsAndLock(OrderTestCase):
    def setUp(self):
        super().setUp()
        self.act = self.add_act("Act 1")
        self.scene = self.add_scene(self.act, "Scene 1")
        with self._app.get_db().sessionmaker() as session:
            user = User(username="regular", is_admin=False, password="test")
            session.add(user)
            session.flush()
            user_id = user.id
            session.commit()
        self.user_token = self._app.jwt_service.create_access_token(
            {"user_id": user_id}
        )

    def requests(self):
        token = self.get_order()["token"]
        return {
            "PUT order": (
                "PUT",
                "/api/v1/show/order",
                {"token": token, "acts": [{"id": self.act, "scenes": [self.scene]}]},
            ),
            "POST act": (
                "POST",
                "/api/v1/show/act",
                {"name": "n", "interval_after": False},
            ),
            "POST scene": (
                "POST",
                "/api/v1/show/scene",
                {"act_id": self.act, "name": "n"},
            ),
            "PATCH act": (
                "PATCH",
                "/api/v1/show/act",
                {"id": self.act, "name": "n", "interval_after": False},
            ),
            "PATCH scene": (
                "PATCH",
                "/api/v1/show/scene",
                {"scene_id": self.scene, "act_id": self.act, "name": "n"},
            ),
            "POST first_scene": (
                "POST",
                "/api/v1/show/act/first_scene",
                {"act_id": self.act, "scene_id": self.scene},
            ),
            "DELETE scene": ("DELETE", f"/api/v1/show/scene?id={self.scene}", None),
            "DELETE act": ("DELETE", f"/api/v1/show/act?id={self.act}", None),
        }

    def test_user_without_write_role_is_refused_everywhere(self):
        before = self.db_chains()
        for name, (method, path, body) in self.requests().items():
            with self.subTest(name):
                code, _ = self.api(method, path, body, token=self.user_token)
                self.assertEqual(403, code)
        self.assertEqual(before, self.db_chains())

    def test_anonymous_user_is_refused(self):
        response = self.fetch(
            "/api/v1/show/order",
            method="PUT",
            body='{"token": "x", "acts": []}',
            raise_error=False,
        )
        self.assertEqual(401, response.code)

    def test_anyone_may_read_the_order(self):
        code, _ = self.api("GET", "/api/v1/show/order", token=self.user_token)
        self.assertEqual(200, code)

    def test_nothing_changes_during_a_live_session(self):
        requests = self.requests()
        with self._app.get_db().sessionmaker() as session:
            show_session = ShowSession(
                show_id=self.show_id, script_revision_id=self.revision_id
            )
            session.add(show_session)
            session.flush()
            session.get(Show, self.show_id).current_session_id = show_session.id
            session.commit()
        # the show settings cache the live session id; refresh it like a real request
        before = self.db_chains()
        for name, (method, path, body) in requests.items():
            with self.subTest(name):
                code, _ = self.api(method, path, body)
                self.assertEqual(409, code)
        self.assertEqual(before, self.db_chains())
        code, _ = self.api("GET", "/api/v1/show/order")
        self.assertEqual(200, code)


class TestCrewStranding(OrderTestCase):
    """Crew assignments stranded by a change of order are removed and reported."""

    def setUp(self):
        super().setUp()
        self.act = self.add_act("Act 1")
        self.sa, self.sb, self.sep, self.sc, self.sd = [
            self.add_scene(self.act, name) for name in ("A", "B", "Separator", "C", "D")
        ]
        with self._app.get_db().sessionmaker() as session:
            _, self.prop_id = create_prop(session, self.show_id, name="Kitchen table")
            self.crew_id = create_crew(session, self.show_id, "Pat", "Smith")
            for scene_id in (self.sa, self.sb, self.sc, self.sd):
                session.add(PropsAllocation(props_id=self.prop_id, scene_id=scene_id))
            for scene_id, kind in (
                (self.sa, "set"),
                (self.sb, "strike"),
                (self.sc, "set"),
                (self.sd, "strike"),
            ):
                session.add(
                    CrewAssignment(
                        crew_id=self.crew_id,
                        scene_id=scene_id,
                        assignment_type=kind,
                        prop_id=self.prop_id,
                    )
                )
            session.commit()

    def assignment_count(self):
        with self._app.get_db().sessionmaker() as session:
            return len(session.query(CrewAssignment).all())

    def removed(self, body):
        return {
            (r["assignment_type"], r["scene_id"], r["reason"])
            for r in body["removed_crew_assignments"]
        }

    def all_assignments(self, reason, skip=()):
        return {
            (kind, scene_id, reason)
            for scene_id, kind in (
                (self.sa, "set"),
                (self.sb, "strike"),
                (self.sc, "set"),
                (self.sd, "strike"),
            )
            if scene_id not in skip
        }

    def test_moving_the_separator_removes_every_assignment_of_the_item(self):
        sender = mock.AsyncMock()
        with mock.patch.object(self._app, "ws_send_to_all", sender):
            body = self.put_order(
                [(self.act, [self.sa, self.sb, self.sc, self.sd, self.sep])]
            )
        actions = [call.args[1] for call in sender.await_args_list]
        self.assertIn("GET_CREW_ASSIGNMENTS", actions)
        self.assertEqual(self.all_assignments("block_changed"), self.removed(body))
        first = next(
            r for r in body["removed_crew_assignments"] if r["scene_id"] == self.sc
        )
        self.assertEqual("prop", first["item_type"])
        self.assertEqual("Kitchen table", first["item_name"])
        self.assertEqual("C", first["scene_name"])
        self.assertEqual("Act 1", first["act_name"])
        self.assertEqual("Pat Smith", first["crew_name"])
        self.assertEqual(0, self.assignment_count())

    @contextlib.contextmanager
    def assert_crew_list_refreshed(self):
        sender = mock.AsyncMock()
        with mock.patch.object(self._app, "ws_send_to_all", sender):
            yield
        actions = [call.args[1] for call in sender.await_args_list]
        self.assertIn("GET_CREW_ASSIGNMENTS", actions)

    def test_deleting_an_act_removes_the_rest_of_an_item_it_used(self):
        other, scene = self.add_second_act_using_the_prop()
        with (
            self.assert_crew_list_refreshed(),
            self.assertLogs("DigiScript", "INFO") as logs,
        ):
            code, body = self.api("DELETE", f"/api/v1/show/act?id={other}")
        self.assertEqual(200, code, body)
        # set@E goes with its scene and is not reported
        self.assert_whole_item_removed(body, self.all_assignments("block_changed"))
        removal = next(
            line for line in logs.output if "Removing crew assignment" in line
        )
        self.assertIn(f"of prop {self.prop_id} by crew {self.crew_id}", removal)

    def test_changing_the_act_of_an_allocated_scene_removes_the_item(self):
        other = self.add_act("Act 2")
        with self.assert_crew_list_refreshed():
            code, body = self.api(
                "PATCH",
                "/api/v1/show/scene",
                {"scene_id": self.sb, "act_id": other, "name": "B"},
            )
        self.assertEqual(200, code, body)
        self.assert_whole_item_removed(body, self.all_assignments("scene_moved"))

    def assert_whole_item_removed(self, body, expected):
        self.assertEqual(expected, self.removed(body))
        self.assertEqual(self.get_order()["token"], body["token"])
        self.assertEqual(0, self.assignment_count())

    def test_moving_an_allocated_scene_removes_every_assignment_of_the_item(self):
        body = self.put_order(
            [(self.act, [self.sa, self.sep, self.sc, self.sd, self.sb])]
        )
        self.assert_whole_item_removed(body, self.all_assignments("scene_moved"))

    def test_deleting_the_separator_removes_every_assignment_of_the_item(self):
        with self.assert_crew_list_refreshed():
            code, body = self.api("DELETE", f"/api/v1/show/scene?id={self.sep}")
        self.assertEqual(200, code, body)
        self.assert_whole_item_removed(body, self.all_assignments("block_changed"))

    def test_deleting_an_allocated_scene_takes_its_own_assignment_silently(self):
        # set@A goes with A and is not reported; the rest of the item is removed
        code, body = self.api("DELETE", f"/api/v1/show/scene?id={self.sa}")
        self.assertEqual(200, code, body)
        self.assert_whole_item_removed(
            body, self.all_assignments("block_changed", skip=(self.sa,))
        )

    def test_first_scene_removes_every_assignment_of_the_item(self):
        # the separator goes to the front, so A-B and C-D become one block
        with self.assert_crew_list_refreshed():
            code, body = self.api(
                "POST",
                "/api/v1/show/act/first_scene",
                {"act_id": self.act, "scene_id": self.sep},
            )
        self.assertEqual(200, code, body)
        self.assert_whole_item_removed(body, self.all_assignments("block_changed"))

    def test_moving_a_whole_act_removes_nothing(self):
        other = self.add_act("Act 2")
        sender = mock.AsyncMock()
        with mock.patch.object(self._app, "ws_send_to_all", sender):
            body = self.put_order(
                [
                    (other, []),
                    (self.act, [self.sa, self.sb, self.sep, self.sc, self.sd]),
                ]
            )
        actions = [call.args[1] for call in sender.await_args_list]
        self.assertNotIn("GET_CREW_ASSIGNMENTS", actions)
        self.assertEqual([], body["removed_crew_assignments"])
        self.assertEqual(4, self.assignment_count())

    def add_second_act_using_the_prop(self):
        """Add Act 2 with one scene the prop is allocated to, set in it."""
        act = self.add_act("Act 2")
        scene = self.add_scene(act, "E")
        with self._app.get_db().sessionmaker() as session:
            session.add(PropsAllocation(props_id=self.prop_id, scene_id=scene))
            session.add(
                CrewAssignment(
                    crew_id=self.crew_id,
                    scene_id=scene,
                    assignment_type="set",
                    prop_id=self.prop_id,
                )
            )
            session.commit()
        return act, scene

    def test_swapping_acts_that_both_use_the_item_removes_nothing(self):
        other, scene = self.add_second_act_using_the_prop()
        body = self.put_order(
            [
                (other, [scene]),
                (self.act, [self.sa, self.sb, self.sep, self.sc, self.sd]),
            ]
        )
        self.assertEqual([], body["removed_crew_assignments"])
        self.assertEqual(5, self.assignment_count())

    def test_unrelated_assignments_survive_a_move(self):
        self.api("POST", "/api/v1/show/scene", {"act_id": self.act, "name": "Free"})
        free = self.order_of()[0][1][-1]
        # drag the unallocated trailing scene to the front: no block changes
        body = self.put_order(
            [(self.act, [free, self.sa, self.sb, self.sep, self.sc, self.sd])]
        )
        self.assertEqual([], body["removed_crew_assignments"])
        self.assertEqual(4, self.assignment_count())

    def test_a_refused_change_removes_no_assignments(self):
        self.post_page(self.act, self.sa, 1)
        self.post_page(self.act, self.sb, 2)
        before = self.assignment_count()
        self.put_order(
            [(self.act, [self.sb, self.sa, self.sep, self.sc, self.sd])], expected=409
        )
        self.assertEqual(before, self.assignment_count())

    def test_adding_never_strands_anything(self):
        for position in ({"index": 1}, {"after_scene_id": self.sb}, {}):
            with self.subTest(position):
                code, body = self.api(
                    "POST",
                    "/api/v1/show/scene",
                    {"act_id": self.act, "name": "New", **position},
                )
                self.assertEqual(200, code, body)
                self.assertEqual([], body["removed_crew_assignments"])
        self.assertEqual(4, self.assignment_count())


class TestSuggestionIsCleanOrAbsent(OrderTestCase):
    def test_scenes_of_an_act_out_of_the_order_follow_its_walk(self):
        self.add_act()
        loose = self.add_loose_act()
        first = self.add_loose_scene(loose, "first")
        second = self.add_scene(loose, "second")
        # the scene added through the API is the act's walked scene; the unlinked one
        # follows
        suggestion = self.api("GET", "/api/v1/show/order/suggestion")[1]
        suggested = {
            a["id"]: [s["id"] for s in a["scenes"]] for a in suggestion["acts"]
        }
        self.assertEqual([second, first], suggested[loose])

    def test_clean_suggestion_keeps_the_documented_shape(self):
        self.make_scripted_pair()
        loose = self.add_loose_act("Loose")
        code, body = self.api("GET", "/api/v1/show/order/suggestion")
        self.assertEqual(200, code)
        self.assertEqual({"token", "acts"}, set(body))
        self.assertEqual(loose, body["acts"][-1]["id"])
        self.assertEqual({"id", "status", "page", "scenes"}, set(body["acts"][0]))

    def test_interleaved_acts_give_no_suggestion_and_name_the_conflict(self):
        act_a = self.add_act("Act A")
        act_b = self.add_act("Act B")
        s1 = self.add_scene(act_a, "S1")
        s2 = self.add_scene(act_b, "S2")
        s3 = self.add_scene(act_a, "S3")
        self.post_page(act_a, s1, 1)
        self.post_page(act_b, s2, 2)
        self.post_page(act_a, s3, 3)
        before = self.db_chains()
        code, body = self.api("GET", "/api/v1/show/order/suggestion")
        self.assertEqual(200, code, body)
        self.assertIsNone(body["suggestion"])
        self.assertEqual("no_clean_order", body["reason"])
        self.assertEqual(self.get_order()["token"], body["token"])
        self.assertNotIn("acts", body)
        conflict = body["conflicts"][0]
        self.assertEqual({act_a, act_b}, set(conflict["act_ids"]))
        self.assertEqual("current", conflict["source"])
        self.assertEqual(
            [{"id": self.revision_id, "revision": 1}], conflict["revisions"]
        )
        self.assertTrue({s1, s2, s3} >= set(conflict["scene_ids"]))
        self.assertEqual(before, self.db_chains())


class TestAddToOrderEndpoint(OrderTestCase):
    def add(self, expected=200, token=None, **target):
        code, body = self.api(
            "POST",
            "/api/v1/show/order/add",
            {"token": token or self.get_order()["token"], **target},
        )
        self.assertEqual(expected, code, body)
        return body

    def test_unscripted_act_goes_last_and_brings_its_scenes(self):
        a1 = self.add_act("Act 1")
        loose = self.add_loose_act()
        first = self.add_loose_scene(loose, "first")
        second = self.add_loose_scene(loose, "second", previous=first)
        with self._app.get_db().sessionmaker() as session:
            session.get(Act, loose).first_scene_id = first
            session.commit()
        body = self.add(act_id=loose)
        self.assertEqual([a1, loose], [a["id"] for a in body["acts"]])
        self.assertEqual([first, second], body["acts"][1]["scenes"])
        self.assertEqual({"acts": [], "scenes": []}, body["not_in_order"])
        self.assertEqual([], body["removed_crew_assignments"])
        self.assertEqual("Successfully added to the running order", body["message"])
        self.assertEqual(body["token"], self.get_order()["token"])

    def test_scripted_act_is_placed_by_the_script(self):
        a1 = self.add_act("Act 1")
        a3 = self.add_act("Act 3")
        s1 = self.add_scene(a1, "S1")
        s3 = self.add_scene(a3, "S3")
        loose = self.add_loose_act("Act 2")
        s2 = self.add_loose_scene(loose, "S2")
        with self._app.get_db().sessionmaker() as session:
            session.get(Act, loose).first_scene_id = s2
            session.commit()
        self.post_page(a1, s1, 1)
        self.post_page(loose, s2, 2)
        self.post_page(a3, s3, 3)
        body = self.add(act_id=loose)
        self.assertEqual([a1, loose, a3], [a["id"] for a in body["acts"]])
        self.assertEqual([], body["disagreements"])

    def test_scripted_scene_is_placed_by_the_script(self):
        act = self.add_act("Act")
        s1 = self.add_scene(act, "S1")
        s3 = self.add_scene(act, "S3")
        s2 = self.add_loose_scene(act, "S2")
        self.post_page(act, s1, 1)
        self.post_page(act, s2, 2)
        self.post_page(act, s3, 3)
        body = self.add(scene_id=s2)
        self.assertEqual([s1, s2, s3], body["acts"][0]["scenes"])

    def test_unscripted_scene_goes_last_in_its_act(self):
        act = self.add_act("Act")
        s1 = self.add_scene(act, "S1")
        loose = self.add_loose_scene(act, "Loose")
        body = self.add(scene_id=loose)
        self.assertEqual([s1, loose], body["acts"][0]["scenes"])

    def test_other_items_stay_out(self):
        self.add_act("Act 1")
        one = self.add_loose_act("One")
        two = self.add_loose_act("Two")
        body = self.add(act_id=one)
        self.assertEqual([two], body["not_in_order"]["acts"])

    def test_no_clean_position_changes_nothing(self):
        a1 = self.add_act("Act 1")
        a2 = self.add_act("Act 2")
        s1 = self.add_scene(a1, "S1")
        s2 = self.add_scene(a2, "S2")
        loose = self.add_loose_scene(a1, "Needs to follow S2")
        self.post_page(a1, s1, 1)
        self.post_page(a2, s2, 2)
        self.post_page(a1, loose, 3)
        before = self.db_chains()
        body = self.add(expected=409, scene_id=loose)
        self.assertEqual("no_clean_position", body["reason"])
        (conflict,) = body["details"]["conflicts"]
        self.assertEqual([loose, s2], conflict["scene_ids"])
        self.assertEqual([a1, a2], conflict["act_ids"])
        self.assertEqual(s2, conflict["required_earlier"])
        self.assertEqual(before, self.db_chains())

    def test_stale_token(self):
        a1 = self.add_act()
        loose = self.add_loose_act()
        token = self.get_order()["token"]
        self.add_act("Another")
        before = self.db_chains()
        body = self.add(expected=409, token=token, act_id=loose)
        self.assertEqual("stale", body["reason"])
        self.assertEqual(a1, body["latest"]["acts"][0]["id"])
        self.assertEqual(before, self.db_chains())

    def test_bad_requests(self):
        act = self.add_act()
        scene = self.add_scene(act)
        loose_act = self.add_loose_act()
        orphan = self.add_loose_scene(loose_act, "in an act that is out")
        token = self.get_order()["token"]
        before = self.db_chains()
        malformed = [
            {"act_id": act},
            {"token": token},
            {"token": token, "act_id": act, "scene_id": scene},
            {"token": token, "act_id": "1"},
            {"token": token, "act_id": True},
        ]
        for body in malformed:
            with self.subTest(body):
                code, response = self.api("POST", "/api/v1/show/order/add", body)
                self.assertEqual(400, code)
                self.assertEqual("malformed", response["reason"])
        for raw_body in ("not json", "[1, 2]"):
            with self.subTest(raw_body):
                response = self.fetch(
                    "/api/v1/show/order/add",
                    method="POST",
                    body=raw_body,
                    headers={"Authorization": f"Bearer {self.token}"},
                    raise_error=False,
                )
                self.assertEqual(400, response.code)
                self.assertEqual(
                    "malformed", tornado.escape.json_decode(response.body)["reason"]
                )
        invalid = [
            {"act_id": 999},
            {"scene_id": 999},
            {"act_id": act},
            {"scene_id": scene},
            {"scene_id": orphan},
        ]
        for target in invalid:
            with self.subTest(target):
                response = self.add(expected=400, token=token, **target)
                self.assertEqual("invalid_item", response["reason"])
        self.assertEqual(before, self.db_chains())

    def test_permissions_draft_hook_and_live_session(self):
        loose = self.add_loose_act()
        self.add_act()
        token = self.get_order()["token"]
        with self._app.get_db().sessionmaker() as session:
            user = User(username="regular", is_admin=False, password="test")
            session.add(user)
            session.flush()
            user_id = user.id
            session.commit()
        user_token = self._app.jwt_service.create_access_token({"user_id": user_id})
        before = self.db_chains()
        code, _ = self.api(
            "POST",
            "/api/v1/show/order/add",
            {"token": token, "act_id": loose},
            token=user_token,
        )
        self.assertEqual(403, code)
        self.assertEqual(before, self.db_chains())

        blocking = [lambda _session, _show: {"kind": "unsaved_draft"}]
        with mock.patch.object(running_order_service, "DRAFT_CHECKS", blocking):
            body = self.add(expected=409, token=token, act_id=loose)
        self.assertEqual("draft", body["reason"])
        self.assertEqual(before, self.db_chains())

        with self._app.get_db().sessionmaker() as session:
            show_session = ShowSession(
                show_id=self.show_id, script_revision_id=self.revision_id
            )
            session.add(show_session)
            session.flush()
            session.get(Show, self.show_id).current_session_id = show_session.id
            session.commit()
        body = self.add(expected=409, token=token, act_id=loose)
        # refused by the live-session guard before the endpoint runs: the guard
        # answers with a plain HTTP 409, not one of the endpoint's JSON reasons
        self.assertNotIsInstance(body, dict)
        self.assertEqual(before, self.db_chains())

    def test_sends_websocket_notifications(self):
        self.add_act()
        loose = self.add_loose_act()
        sender = mock.AsyncMock()
        with mock.patch.object(self._app, "ws_send_to_all", sender):
            self.add(act_id=loose)
        actions = {call.args[1] for call in sender.await_args_list}
        self.assertLessEqual(
            {"GET_ACT_LIST", "GET_SCENE_LIST", "GET_RUNNING_ORDER", "GET_SHOW_DETAILS"},
            actions,
        )
        self.assertNotIn("GET_CREW_ASSIGNMENTS", actions)


class DeleteOrderTestCase(DeleteApiMixin, DigiScriptTestCase):
    def setUp(self):
        super().setUp()
        self.setup_order_show()


class TestOrderStats(DeleteOrderTestCase):
    """``GET /api/v1/show/order/stats``."""

    def stats(self):
        code, body = self.api("GET", "/api/v1/show/order/stats")
        self.assertEqual(200, code, body)
        return body

    def scene_stats(self, body, scene_id):
        return next(s for s in body["scenes"] if s["id"] == scene_id)

    def test_empty_show(self):
        body = self.stats()
        self.assertEqual(self.revision_id, body["current_revision_id"])
        self.assertEqual(
            [
                {
                    "id": self.revision_id,
                    "revision": 1,
                    "description": "Initial",
                    "current": True,
                }
            ],
            body["revisions"],
        )
        self.assertEqual([], body["scenes"])
        self.assertEqual([], body["acts"])

    def test_counts_per_scene_and_revision(self):
        act = self.add_act("Act 1")
        s1 = self.add_scene(act, "S1")
        s2 = self.add_scene(act, "S2")
        unscripted = self.add_scene(act, "S3")
        self.post_page(act, s1, 1, 2)
        self.post_page(act, s1, 2, 1)
        self.post_page(act, s2, 3, 2)
        cue_type = self.add_cue_type()
        self.add_cue(self.line_ids(s1)[0], cue_type)
        self.cut_lines(self.line_ids(s2))  # cut lines still count
        rev1 = self.revision_id
        rev2 = self.new_revision()
        self.delete_page_lines(3)  # S2 leaves the current revision
        self.allocate(s1, mics=2, props=1, crew=1)
        self.add_interval_records(act, 3)

        body = self.stats()
        self.assertEqual(rev2, body["current_revision_id"])
        self.assertEqual([rev2, rev1], [r["id"] for r in body["revisions"]])
        self.assertEqual(
            [
                {
                    "revision_id": rev2,
                    "revision": 2,
                    "current": True,
                    "lines": 3,
                    "first_page": 1,
                    "last_page": 2,
                    "cues": 1,
                },
                {
                    "revision_id": rev1,
                    "revision": 1,
                    "current": False,
                    "lines": 3,
                    "first_page": 1,
                    "last_page": 2,
                    "cues": 1,
                },
            ],
            self.scene_stats(body, s1)["revisions"],
        )
        self.assertEqual(
            {"mics": 2, "props": 1, "scenery": 0, "crew": 1},
            self.scene_stats(body, s1)["allocations"],
        )
        # "No lines in this revision": only another revision has lines.
        self.assertEqual(
            [(rev1, False, 2)],
            [
                (r["revision_id"], r["current"], r["lines"])
                for r in self.scene_stats(body, s2)["revisions"]
            ],
        )
        # "No script lines yet".
        self.assertEqual([], self.scene_stats(body, unscripted)["revisions"])
        self.assertEqual(act, self.scene_stats(body, unscripted)["act_id"])
        self.assertEqual([{"id": act, "interval_records": 3}], body["acts"])

    def test_query_count_does_not_grow_with_the_show(self):
        def build(acts, scenes_per_act, pages_per_scene):
            for a in range(acts):
                act = self.add_act(f"Act {a}")
                for _ in range(scenes_per_act):
                    scene = self.add_scene(act)
                    for _ in range(pages_per_scene):
                        build.page += 1
                        self.post_page(act, scene, build.page, 3)

        build.page = 0
        build(1, 2, 1)
        small = self.count_queries(self.stats)
        build(2, 3, 2)
        self.assertEqual(small, self.count_queries(self.stats))
        self.assertLessEqual(small, 15)

    def count_queries(self, call):
        statements = []

        def listener(*_args, **_kwargs):
            statements.append(1)

        engine = self._app.get_db().engine
        event.listen(engine, "before_cursor_execute", listener)
        try:
            call()
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        return len(statements)

    def test_readable_during_a_live_session_and_without_write_rights(self):
        self.start_live_session()
        code, _ = self.api("GET", "/api/v1/show/order/stats")
        self.assertEqual(200, code)


class TestScriptDraftBlocksChanges(DeleteOrderTestCase):
    """The script draft check, on any revision, blocks order changes and deletes."""

    def setUp(self):
        super().setUp()
        self.a1 = self.add_act("A1")
        self.a2 = self.add_act("A2")
        self.s1 = self.add_scene(self.a1, "S1")
        self.s2 = self.add_scene(self.a1, "S2")
        self.loose = self.add_loose_act("Loose")

    def add_draft(self, revision_id):
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=revision_id, data_path="/nowhere"))
            session.commit()

    def add_editor(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(Session(internal_id="editor-1", is_editor=True))
            session.commit()

    def blocked_requests(self):
        token = self.get_order()["token"]
        return {
            "PUT order": (
                "PUT",
                "/api/v1/show/order",
                {
                    "token": token,
                    "acts": [
                        {"id": self.a2, "scenes": []},
                        {"id": self.a1, "scenes": [self.s1, self.s2]},
                    ],
                },
            ),
            "Add to Order": (
                "POST",
                "/api/v1/show/order/add",
                {"token": token, "act_id": self.loose},
            ),
            "scene act change": (
                "PATCH",
                "/api/v1/show/scene",
                {"scene_id": self.s2, "act_id": self.a2, "name": "S2"},
            ),
            "first scene": (
                "POST",
                "/api/v1/show/act/first_scene",
                {"act_id": self.a1, "scene_id": self.s2},
            ),
            "DELETE scene": ("DELETE", f"/api/v1/show/scene?id={self.s1}", None),
            "DELETE act": ("DELETE", f"/api/v1/show/act?id={self.a1}", None),
        }

    def assert_blocked(self, details):
        before = self.db_chains()
        for name, (method, path, body) in self.blocked_requests().items():
            with self.subTest(name):
                code, response = self.api(method, path, body)
                self.assertEqual(409, code, response)
                self.assertEqual("draft", response["reason"])
                self.assertEqual(details, response["details"])
        self.assertEqual(before, self.db_chains())

    def test_unsaved_draft_on_an_older_revision_blocks_moves_and_deletes(self):
        old_revision = self.revision_id
        self.new_revision()
        self.add_draft(old_revision)
        self.assert_blocked({"state": "draft", "revision_ids": [old_revision]})
        impact = self.impact("scene", self.s1)
        self.assertEqual("draft", impact["draft"]["state"])

    def test_editor_open_without_changes_blocks(self):
        self.add_editor()
        self.assert_blocked({"state": "editing", "revision_ids": [self.revision_id]})

    def test_cut_mode_blocks(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(Session(internal_id="cutter", is_cutting=True))
            session.commit()
        self.assert_blocked({"state": "editing", "revision_ids": [self.revision_id]})

    def test_unsaved_changes_held_only_in_an_open_room_block(self):
        manager = self._app.room_manager
        room = self.io_loop.run_sync(
            lambda: manager.get_or_create_room(self.revision_id)
        )
        room.doc.get("meta", type=pycrdt.Map)["edited"] = "yes"
        self.assert_blocked({"state": "draft", "revision_ids": [self.revision_id]})

    def test_another_shows_draft_does_not_block(self):
        with self._app.get_db().sessionmaker() as session:
            _show, _script, other = create_show_script_revision(session)
            session.add(ScriptDraft(revision_id=other.id, data_path="/x"))
            session.commit()
        self.delete("scene", self.s1)

    def test_adds_renames_and_interval_changes_stay_allowed(self):
        self.add_draft(self.revision_id)
        self.add_editor()
        self.add_act("Added")
        self.add_scene(self.a1, "Added")
        code, body = self.api(
            "PATCH",
            "/api/v1/show/act",
            {"id": self.a1, "name": "Renamed", "interval_after": True},
        )
        self.assertEqual(200, code, body)
        code, body = self.api(
            "PATCH",
            "/api/v1/show/scene",
            {"scene_id": self.s1, "act_id": self.a1, "name": "Renamed"},
        )
        self.assertEqual(200, code, body)

    def test_draft_is_reported_before_a_stale_fingerprint(self):
        self.add_draft(self.revision_id)
        body = self.delete("scene", self.s1, fingerprint="stale", expected=409)
        self.assertEqual("draft", body["reason"])

    def test_nothing_blocks_once_the_draft_is_gone(self):
        self.add_draft(self.revision_id)
        with self._app.get_db().sessionmaker() as session:
            session.query(ScriptDraft).delete()
            session.commit()
        self.delete("scene", self.s1)


class TestDeletePermissionsAndLock(DeleteOrderTestCase):
    def setUp(self):
        super().setUp()
        self.act = self.add_act("Act 1")
        self.scene = self.add_scene(self.act, "Scene 1")
        with self._app.get_db().sessionmaker() as session:
            user = User(username="regular", is_admin=False, password="test")
            session.add(user)
            session.flush()
            user_id = user.id
            session.commit()
        self.user_token = self._app.jwt_service.create_access_token(
            {"user_id": user_id}
        )

    def test_delete_with_fingerprint_needs_write_rights(self):
        for kind, item in (("scene", self.scene), ("act", self.act)):
            with self.subTest(kind):
                fingerprint = self.impact(kind, item)["fingerprint"]
                code, _ = self.api(
                    "DELETE",
                    f"/api/v1/show/{kind}?id={item}&fingerprint={fingerprint}",
                    token=self.user_token,
                )
                self.assertEqual(403, code)
        self.assertEqual([(self.act, [self.scene])], self.order_of())

    def test_live_session_refuses_delete_but_not_impact(self):
        self.start_live_session()
        for kind, item in (("scene", self.scene), ("act", self.act)):
            with self.subTest(kind):
                self.impact(kind, item)
                fingerprint = self.impact(kind, item)["fingerprint"]
                self.delete(kind, item, fingerprint, expected=409)
        self.assertEqual([(self.act, [self.scene])], self.order_of())


class TestDeleteStrandsCrew(DeleteOrderTestCase):
    """The impact names the crew assignments a delete strands on other scenes, and
    the delete removes exactly those."""

    def setUp(self):
        super().setUp()
        self.act = self.add_act("Act 1")
        self.sa, self.sb, self.sep, self.sc = [
            self.add_scene(self.act, name) for name in ("A", "B", "Separator", "C")
        ]
        with self._app.get_db().sessionmaker() as session:
            _, prop_id = create_prop(session, self.show_id, name="Kitchen table")
            crew_id = create_crew(session, self.show_id, "Pat", "Smith")
            for scene_id in (self.sa, self.sb, self.sc):
                session.add(PropsAllocation(props_id=prop_id, scene_id=scene_id))
            for scene_id, kind in (
                (self.sa, "set"),
                (self.sb, "strike"),
                (self.sc, "set"),
                (self.sc, "strike"),
            ):
                session.add(
                    CrewAssignment(
                        crew_id=crew_id,
                        scene_id=scene_id,
                        assignment_type=kind,
                        prop_id=prop_id,
                    )
                )
            session.commit()

    def test_impact_lists_and_delete_removes_the_same_assignments(self):
        impact = self.impact("scene", self.sep)
        stranded = impact["stranded_crew_assignments"]
        self.assertTrue(stranded)
        body = self.delete("scene", self.sep, impact["fingerprint"])
        self.assertEqual(
            sorted(stranded, key=lambda r: r["id"]),
            sorted(body["removed_crew_assignments"], key=lambda r: r["id"]),
        )
        self.assertEqual({"Kitchen table"}, {r["item_name"] for r in stranded})
        self.assertEqual({"Pat Smith"}, {r["crew_name"] for r in stranded})
        with self._app.get_db().sessionmaker() as session:
            remaining = {a.id for a in session.query(CrewAssignment).all()}
        self.assertFalse(remaining & {r["id"] for r in stranded})

    def test_deleting_a_scene_an_item_is_allocated_to_unsets_the_whole_item(self):
        """The deleted scene leaves the item's block (``block_changed``), so the item
        loses every crew assignment; an item the delete does not touch keeps its."""
        with self._app.get_db().sessionmaker() as session:
            _, lamp_id = create_prop(session, self.show_id, name="Lamp")
            crew_id = create_crew(session, self.show_id, "Sam", "Jones")
            session.add(PropsAllocation(props_id=lamp_id, scene_id=self.sc))
            lamp_assignments = []
            for kind in ("set", "strike"):
                assignment = CrewAssignment(
                    crew_id=crew_id,
                    scene_id=self.sc,
                    assignment_type=kind,
                    prop_id=lamp_id,
                )
                session.add(assignment)
                session.flush()
                lamp_assignments.append(assignment.id)
            table = {
                a.id: a.scene_id
                for a in session.query(CrewAssignment).filter(
                    CrewAssignment.prop_id != lamp_id
                )
            }
            session.commit()

        impact = self.impact("scene", self.sb)
        on_surviving = {i for i, scene in table.items() if scene != self.sb}
        self.assertEqual(
            on_surviving, {r["id"] for r in impact["stranded_crew_assignments"]}
        )
        self.assertEqual(
            {"block_changed"},
            {r["reason"] for r in impact["stranded_crew_assignments"]},
        )
        body = self.delete("scene", self.sb, impact["fingerprint"])
        self.assertEqual(
            on_surviving, {r["id"] for r in body["removed_crew_assignments"]}
        )
        with self._app.get_db().sessionmaker() as session:
            remaining = {a.id for a in session.query(CrewAssignment).all()}
        self.assertEqual(set(lamp_assignments), remaining)
