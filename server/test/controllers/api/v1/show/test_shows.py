import json
import os

import tornado.escape
from sqlalchemy import select, text

from models.cue import CueType
from models.mics import Microphone
from models.script import (
    Script,
    ScriptCuts,
    ScriptLine,
    ScriptLinePart,
    ScriptRevision,
)
from models.session import ShowSession
from models.show import Act, Character, CharacterGroup, Scene, Show, ShowScriptType
from models.user import User
from rbac.role import Role
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import ScriptedShow, mock_active_room


class TestShowsController(DigiScriptTestCase):
    """Test suite for /api/v1/shows endpoint."""

    def setUp(self):
        super().setUp()
        # Create admin user and token for authenticated requests
        with self._app.get_db().sessionmaker() as session:
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            user_id = admin.id
            session.commit()

        self.token = self._app.jwt_service.create_access_token({"user_id": user_id})

    def test_get_shows_empty(self):
        """Test GET /api/v1/shows with no shows.

        This tests the query at line 214 in shows.py:
        session.scalars(select(Show)).all()
        """
        response = self.fetch("/api/v1/shows")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("shows", response_body)
        self.assertEqual([], response_body["shows"])

    def test_get_shows_with_data(self):
        """Test GET /api/v1/shows with existing shows."""
        # Create test shows
        with self._app.get_db().sessionmaker() as session:
            show1 = Show(name="Show 1", script_mode=ShowScriptType.FULL)
            show2 = Show(name="Show 2", script_mode=ShowScriptType.FULL)
            session.add(show1)
            session.add(show2)
            session.flush()

            # Add scripts for each show
            script1 = Script(show_id=show1.id)
            script2 = Script(show_id=show2.id)
            session.add(script1)
            session.add(script2)
            session.flush()

            revision1 = ScriptRevision(
                script_id=script1.id, revision=1, description="Initial"
            )
            revision2 = ScriptRevision(
                script_id=script2.id, revision=1, description="Initial"
            )
            session.add(revision1)
            session.add(revision2)
            session.flush()

            script1.current_revision = revision1.id
            script2.current_revision = revision2.id
            session.commit()

        response = self.fetch("/api/v1/shows")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(2, len(response_body["shows"]))
        self.assertEqual("Show 1", response_body["shows"][0]["name"])
        self.assertEqual("Show 2", response_body["shows"][1]["name"])

    def test_create_show_with_script_mode(self):
        """Test POST /api/v1/show with script_mode."""
        response = self.fetch(
            "/api/v1/show",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "name": "Test Show",
                    "start": "2025-01-01",
                    "end": "2025-12-31",
                    "script_mode": ShowScriptType.FULL.value,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Verify in database
        with self._app.get_db().sessionmaker() as session:
            show = session.scalar(select(Show).where(Show.name == "Test Show"))
            self.assertIsNotNone(show)
            self.assertEqual(ShowScriptType.FULL, show.script_mode)

    def test_create_show_missing_script_mode(self):
        """Test POST /api/v1/show fails without script_mode."""
        response = self.fetch(
            "/api/v1/show",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "name": "Test Show",
                    "start": "2025-01-01",
                    "end": "2025-12-31",
                    # script_mode intentionally missing
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("Script mode missing", response_body["message"])

    def test_create_show_invalid_script_mode(self):
        """Test POST /api/v1/show fails with invalid script_mode."""
        response = self.fetch(
            "/api/v1/show",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "name": "Test Show",
                    "start": "2025-01-01",
                    "end": "2025-12-31",
                    "script_mode": 999,  # Invalid value
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("Invalid script mode value", response_body["message"])

    def test_create_show_validation_messages_and_order(self):
        """Each invalid payload gets its own 400 message, and checks run in the
        order name, start, end, date order, script mode."""
        valid = {
            "name": "Test Show",
            "start": "2025-01-01",
            "end": "2025-12-31",
            "script_mode": ShowScriptType.FULL.value,
        }
        cases = [
            ({"name": ""}, "Show name missing"),
            ({"start": ""}, "Start date missing"),
            ({"start": "not a date"}, "Unable to parse start date value"),
            ({"end": ""}, "End date missing"),
            ({"end": "not a date"}, "Unable to parse end date value"),
            (
                {"start": "2025-12-31", "end": "2025-01-01"},
                "Start date must be before or the same as the end date",
            ),
            # Order: an earlier problem is reported even when later ones also exist.
            ({"name": "", "start": ""}, "Show name missing"),
            ({"start": "", "end": ""}, "Start date missing"),
            ({"start": "not a date", "end": ""}, "Unable to parse start date value"),
            (
                {"start": "2025-12-31", "end": "2025-01-01", "script_mode": 999},
                "Start date must be before or the same as the end date",
            ),
        ]
        for overrides, expected in cases:
            with self.subTest(overrides=overrides):
                response = self.fetch(
                    "/api/v1/show",
                    method="POST",
                    body=tornado.escape.json_encode({**valid, **overrides}),
                    headers={"Authorization": f"Bearer {self.token}"},
                )
                self.assertEqual(400, response.code)
                self.assertEqual(
                    expected, tornado.escape.json_decode(response.body)["message"]
                )

    def test_create_show_same_start_and_end_date_is_allowed(self):
        response = self.fetch(
            "/api/v1/show",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "name": "One Night Only",
                    "start": "2025-06-01",
                    "end": "2025-06-01",
                    "script_mode": ShowScriptType.FULL.value,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)


class TestShowCreateAndLoad(DigiScriptTestCase):
    """POST /api/v1/show?load=true must not abandon unsaved script edits."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            user_id = admin.id
        self.token = self._app.jwt_service.create_access_token({"user_id": user_id})

    def _start_live_session(self):
        """Load a show which has a live session, and return its ID."""
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Live", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision)
            session.flush()
            live = ShowSession(show_id=show.id, script_revision_id=revision.id)
            session.add(live)
            session.flush()
            show.current_session_id = live.id
            show_id = show.id
        self.io_loop.run_sync(
            lambda: self._app.digi_settings.set("current_show", show_id)
        )
        return show_id

    def _create_show(self, load):
        return self.fetch(
            f"/api/v1/show?load={load}",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "name": "New",
                    "start": "2026-01-01",
                    "end": "2026-01-02",
                    "script_mode": 1,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def test_a_live_session_refuses_the_load(self):
        live_show = self._start_live_session()

        response = self._create_show("true")

        self.assertEqual(409, response.code)
        self.assertEqual(
            "Current session in progress. Stop the show session, then try again",
            tornado.escape.json_decode(response.body)["message"],
        )
        self.assertEqual(
            live_show, self._app.digi_settings.settings["current_show"].get_value()
        )
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(1, len(session.scalars(select(Show)).all()))

    def test_a_live_session_refuses_loading_through_the_settings(self):
        live_show = self._start_live_session()

        response = self.fetch(
            "/api/v1/settings",
            method="PATCH",
            body=tornado.escape.json_encode({"current_show": None}),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(409, response.code)
        self.assertEqual(
            live_show, self._app.digi_settings.settings["current_show"].get_value()
        )

    def test_a_live_session_allows_a_plain_save(self):
        live_show = self._start_live_session()

        self.assertEqual(200, self._create_show("false").code)
        self.assertEqual(
            live_show, self._app.digi_settings.settings["current_show"].get_value()
        )

    def test_a_live_session_says_why_a_delete_is_refused(self):
        live_show = self._start_live_session()

        response = self.fetch(
            f"/api/v1/show?id={live_show}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(409, response.code)
        self.assertEqual(
            "Current session in progress. Stop the show session, then try again",
            tornado.escape.json_decode(response.body)["message"],
        )

    def test_edits_not_yet_checkpointed_refuse_the_load(self):
        current = self._app.digi_settings.settings["current_show"].get_value()
        with mock_active_room(self._app, has_editors=False) as room:
            self._app.room_manager.has_unsaved_changes.return_value = True

            response = self.fetch(
                "/api/v1/show?load=true",
                method="POST",
                body=tornado.escape.json_encode(
                    {
                        "name": "New",
                        "start": "2026-01-01",
                        "end": "2026-01-02",
                        "script_mode": 1,
                    }
                ),
                headers={"Authorization": f"Bearer {self.token}"},
            )

        self.assertFalse(room.has_editors)
        self.assertEqual(409, response.code)
        # Retrying must not leave a duplicate behind (#1736)
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual([], session.scalars(select(Show)).all())
        self.assertEqual(
            current, self._app.digi_settings.settings["current_show"].get_value()
        )

    def test_unsaved_edits_do_not_refuse_a_plain_save(self):
        with mock_active_room(self._app, has_editors=False):
            self._app.room_manager.has_unsaved_changes.return_value = True

            response = self.fetch(
                "/api/v1/show",
                method="POST",
                body=tornado.escape.json_encode(
                    {
                        "name": "New",
                        "start": "2026-01-01",
                        "end": "2026-01-02",
                        "script_mode": 1,
                    }
                ),
                headers={"Authorization": f"Bearer {self.token}"},
            )

        self.assertEqual(200, response.code, response.body)


class TestShowDeletionController(DigiScriptTestCase):
    """Test suite for DELETE /api/v1/show endpoint."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            user_id = admin.id

            show_a = Show(name="Loaded Show", script_mode=ShowScriptType.FULL)
            session.add(show_a)
            session.flush()
            self.show_a_id = show_a.id

            script_a = Script(show_id=show_a.id)
            session.add(script_a)
            session.flush()

            revision_a = ScriptRevision(
                script_id=script_a.id, revision=1, description="Initial"
            )
            session.add(revision_a)
            session.flush()
            self.revision_a_id = revision_a.id

            script_a.current_revision = revision_a.id
            session.commit()

        self.token = self._app.jwt_service.create_access_token({"user_id": user_id})
        self._app.digi_settings.settings["current_show"].set_value(self.show_a_id)

    def _create_show(self, name="Target Show"):
        """Create a minimal show and return its id."""
        with self._app.get_db().sessionmaker() as session:
            show = Show(name=name, script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            show_id = show.id
            session.commit()
        return show_id

    def _delete(self, show_id=None, token=None):
        """Issue DELETE /api/v1/show with optional id query param."""
        url = "/api/v1/show"
        if show_id is not None:
            url = f"{url}?id={show_id}"
        headers = {"Authorization": f"Bearer {token or self.token}"}
        return self.fetch(
            url, method="DELETE", headers=headers, allow_nonstandard_methods=True
        )

    def test_delete_show_success(self):
        """Deleting a non-loaded show returns 200 and removes it from the DB."""
        show_b_id = self._create_show()

        response = self._delete(show_b_id)
        self.assertEqual(200, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertIn("Successfully deleted show", body["message"])

        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Show, show_b_id))
            self.assertIsNotNone(session.get(Show, self.show_a_id))

    def test_delete_show_with_full_data(self):
        """Deleting a show with all associated data cascades correctly.

        Includes multiple acts/scenes with linked-list pointers (first_scene_id,
        previous_act_id, previous_scene_id) and a past show session, which exercise
        the circular-FK and post_update paths that single-act/scene setups miss.

        :raises AssertionError: if any related record survives the deletion.
        """
        with self._app.get_db().sessionmaker() as session:
            show_b = Show(name="Full Show", script_mode=ShowScriptType.FULL)
            session.add(show_b)
            session.flush()
            show_b_id = show_b.id

            script = Script(show_id=show_b_id)
            session.add(script)
            session.flush()
            script_id = script.id

            revision = ScriptRevision(
                script_id=script_id, revision=1, description="Initial"
            )
            session.add(revision)
            session.flush()
            revision_id = revision.id

            script.current_revision = revision_id

            # Two acts with a linked-list pointer (previous_act_id) — exercises the
            # CircularDependencyError path that a single act never triggers.
            act1 = Act(show_id=show_b_id, name="Act 1")
            session.add(act1)
            session.flush()
            act1_id = act1.id

            act2 = Act(show_id=show_b_id, name="Act 2", previous_act_id=act1_id)
            session.add(act2)
            session.flush()
            act2_id = act2.id

            show_b.first_act_id = act1_id

            # Two scenes per act with previous_scene_id linked-list pointers.
            scene1 = Scene(show_id=show_b_id, act_id=act1_id, name="Scene 1")
            session.add(scene1)
            session.flush()
            scene1_id = scene1.id

            scene2 = Scene(
                show_id=show_b_id,
                act_id=act1_id,
                name="Scene 2",
                previous_scene_id=scene1_id,
            )
            session.add(scene2)
            session.flush()
            scene2_id = scene2.id

            act1.first_scene_id = scene1_id

            character = Character(show_id=show_b_id, name="Character 1")
            session.add(character)
            session.flush()
            character_id = character.id

            char_group = CharacterGroup(show_id=show_b_id, name="Group 1")
            session.add(char_group)
            session.flush()
            char_group_id = char_group.id

            cue_type = CueType(show_id=show_b_id, prefix="LX", description="Lighting")
            session.add(cue_type)
            session.flush()
            cue_type_id = cue_type.id

            microphone = Microphone(show_id=show_b_id, name="Mic 1")
            session.add(microphone)
            session.flush()
            microphone_id = microphone.id

            # Past show session referencing the revision — exercises the ShowSession
            # cascade path that previously caused an IntegrityError.
            past_session = ShowSession(
                show_id=show_b_id, script_revision_id=revision_id
            )
            session.add(past_session)
            session.flush()
            past_session_id = past_session.id

            session.commit()

        response = self._delete(show_b_id)
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Show, show_b_id), "Show should be deleted")
            self.assertIsNone(
                session.get(Script, script_id), "Script should be cascade deleted"
            )
            self.assertIsNone(
                session.get(ScriptRevision, revision_id),
                "Revision should be cascade deleted",
            )
            self.assertIsNone(
                session.get(Act, act1_id), "Act 1 should be cascade deleted"
            )
            self.assertIsNone(
                session.get(Act, act2_id), "Act 2 should be cascade deleted"
            )
            self.assertIsNone(
                session.get(Scene, scene1_id), "Scene 1 should be cascade deleted"
            )
            self.assertIsNone(
                session.get(Scene, scene2_id), "Scene 2 should be cascade deleted"
            )
            self.assertIsNone(
                session.get(Character, character_id),
                "Character should be cascade deleted",
            )
            self.assertIsNone(
                session.get(CharacterGroup, char_group_id),
                "CharacterGroup should be cascade deleted",
            )
            self.assertIsNone(
                session.get(CueType, cue_type_id), "CueType should be cascade deleted"
            )
            self.assertIsNone(
                session.get(Microphone, microphone_id),
                "Microphone should be cascade deleted",
            )
            self.assertIsNone(
                session.get(ShowSession, past_session_id),
                "Past ShowSession should be cascade deleted",
            )
            self.assertIsNotNone(
                session.get(Show, self.show_a_id), "Loaded show must not be deleted"
            )

    def test_delete_show_cleans_up_rbac_mapping_rows(self):
        """Deleting a show removes RBAC grants on the show itself and on any
        cascade-deleted cue types/scripts.

        This is handled entirely by the ``DigiDBSession`` delete-hook mechanism
        (``check_object_deletion`` firing for both the show and every object
        cascade-deleted with it) -- ``ShowsController.delete()`` has no explicit
        RBAC cleanup call, deliberately, to verify the hook covers it.

        :raises AssertionError: if any ``rbac_user_*`` row survives the deletion.
        """
        with self._app.get_db().sessionmaker() as session:
            show_b = Show(name="RBAC Show", script_mode=ShowScriptType.FULL)
            session.add(show_b)
            session.flush()
            show_b_id = show_b.id

            script = Script(show_id=show_b_id)
            session.add(script)
            session.flush()
            script_id = script.id

            cue_type = CueType(show_id=show_b_id, prefix="LX", description="Lighting")
            session.add(cue_type)
            session.flush()
            cue_type_id = cue_type.id

            normal_user = User(
                username="rbac_probe_user", is_admin=False, password="test"
            )
            session.add(normal_user)
            session.flush()
            normal_user_id = normal_user.id
            session.commit()

        with self._app.get_db().sessionmaker() as session:
            show_b = session.get(Show, show_b_id)
            script = session.get(Script, script_id)
            cue_type = session.get(CueType, cue_type_id)
            normal_user = session.get(User, normal_user_id)
            self._app.rbac.give_role(normal_user, show_b, Role.READ)
            self._app.rbac.give_role(normal_user, cue_type, Role.READ)
            self._app.rbac.give_role(normal_user, script, Role.READ)

        response = self._delete(show_b_id)
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                0,
                session.execute(
                    text("SELECT COUNT(*) FROM rbac_user_shows WHERE shows_id = :v"),
                    {"v": show_b_id},
                ).scalar(),
                "rbac_user_shows row should be removed when the show is deleted",
            )
            self.assertEqual(
                0,
                session.execute(
                    text(
                        "SELECT COUNT(*) FROM rbac_user_cuetypes WHERE cuetypes_id = :v"
                    ),
                    {"v": cue_type_id},
                ).scalar(),
                "rbac_user_cuetypes row should be removed when its show cascade-deletes"
                " the cue type",
            )
            self.assertEqual(
                0,
                session.execute(
                    text("SELECT COUNT(*) FROM rbac_user_script WHERE script_id = :v"),
                    {"v": script_id},
                ).scalar(),
                "rbac_user_script row should be removed when its show cascade-deletes"
                " the script",
            )

    def test_delete_show_unauthenticated(self):
        """An unauthenticated request cannot delete a show."""
        show_b_id = self._create_show()
        response = self.fetch(
            f"/api/v1/show?id={show_b_id}",
            method="DELETE",
            allow_nonstandard_methods=True,
        )
        self.assertEqual(401, response.code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNotNone(session.get(Show, show_b_id))

    def test_delete_show_unauthenticated_nonexistent_show(self):
        """Auth is checked before the show lookup, so existence is not leaked."""
        response = self.fetch(
            "/api/v1/show?id=99999", method="DELETE", allow_nonstandard_methods=True
        )
        self.assertEqual(401, response.code)

    def test_delete_show_non_admin(self):
        """A logged-in non-admin cannot delete a show."""
        show_b_id = self._create_show()
        with self._app.get_db().sessionmaker() as session:
            user = User(username="regular", is_admin=False, password="test")
            session.add(user)
            session.flush()
            user_id = user.id
            session.commit()
        token = self._app.jwt_service.create_access_token({"user_id": user_id})
        response = self._delete(show_b_id, token=token)
        self.assertEqual(403, response.code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNotNone(session.get(Show, show_b_id))

    def test_delete_currently_loaded_show(self):
        """Attempting to delete the currently loaded show returns 400."""
        response = self._delete(self.show_a_id)
        self.assertEqual(400, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertIn("Cannot delete the currently loaded show", body["message"])

    def test_delete_show_missing_id(self):
        """Omitting the id query param returns 400."""
        response = self._delete()
        self.assertEqual(400, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertIn("ID missing", body["message"])

    def test_delete_show_invalid_id(self):
        """Passing a non-integer id returns 400."""
        response = self._delete("notanumber")
        self.assertEqual(400, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertIn("Invalid ID", body["message"])

    def test_delete_show_not_found(self):
        """Passing an id that does not exist returns 404."""
        response = self._delete(99999)
        self.assertEqual(404, response.code)

    def test_delete_show_no_show_loaded(self):
        """With no current show in settings, the endpoint returns 400."""
        self._app.digi_settings.settings["current_show"].set_value(None)
        show_b_id = self._create_show()
        response = self._delete(show_b_id)
        self.assertEqual(400, response.code)
        self.assertEqual(
            "No show loaded. Load a show in System Config, then try again",
            tornado.escape.json_decode(response.body)["message"],
        )

    def test_delete_show_with_live_session(self):
        """Deleting while a live session is active on the loaded show returns 409."""
        show_b_id = self._create_show()

        with self._app.get_db().sessionmaker() as session:
            show_session = ShowSession(
                show_id=self.show_a_id,
                script_revision_id=self.revision_a_id,
            )
            session.add(show_session)
            session.flush()
            show_session_id = show_session.id

            show_a = session.get(Show, self.show_a_id)
            show_a.current_session_id = show_session_id
            session.commit()

        response = self._delete(show_b_id)
        self.assertEqual(409, response.code)


class TestShowPatchFirstAct(DigiScriptTestCase):
    """Which first act PATCH /api/v1/show accepts."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            admin = User(username="admin", is_admin=True, password="test")
            show = Show(name="Show", script_mode=ShowScriptType.FULL)
            other = Show(name="Other", script_mode=ShowScriptType.FULL)
            session.add_all([admin, show, other])
            session.flush()

            first = Act(show_id=show.id, name="A", interval_after=False)
            loose = Act(show_id=show.id, name="C", interval_after=False)
            foreign = Act(show_id=other.id, name="Other", interval_after=False)
            session.add_all([first, loose, foreign])
            session.flush()
            second = Act(
                show_id=show.id,
                name="B",
                interval_after=False,
                previous_act_id=first.id,
            )
            session.add(second)
            session.flush()
            show.first_act_id = first.id

            self.show_id = show.id
            self.first_id, self.second_id = first.id, second.id
            self.loose_id, self.foreign_id = loose.id, foreign.id
            admin_id = admin.id
            session.commit()

        self.token = self._app.jwt_service.create_access_token({"user_id": admin_id})
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def _patch(self, first_act_id, name="Renamed"):
        return self.fetch(
            "/api/v1/show",
            method="PATCH",
            body=tornado.escape.json_encode(
                {
                    "name": name,
                    "start_date": "2026-01-01",
                    "end_date": "2026-01-02",
                    "first_act_id": first_act_id,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _stored(self):
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            return show.name, show.first_act_id

    def _assert_rejected(self, first_act_id, message):
        response = self._patch(first_act_id)
        self.assertEqual(400, response.code)
        self.assertEqual(message, tornado.escape.json_decode(response.body)["message"])
        self.assertEqual(("Show", self.first_id), self._stored())

    def test_rejected_edit_saves_nothing(self):
        valid = {
            "name": "Renamed",
            "start_date": "2026-01-01",
            "end_date": "2026-01-02",
            "first_act_id": None,
        }
        for field, value in (
            ("name", ""),
            ("start_date", None),
            ("start_date", "nonsense"),
            ("end_date", None),
            ("end_date", "nonsense"),
            ("end_date", "2025-01-01"),
        ):
            with self.subTest(field=field, value=value):
                response = self.fetch(
                    "/api/v1/show",
                    method="PATCH",
                    body=tornado.escape.json_encode({**valid, field: value}),
                    headers={"Authorization": f"Bearer {self.token}"},
                )

                self.assertEqual(400, response.code)
                self.assertEqual(("Show", self.first_id), self._stored())
                with self._app.get_db().sessionmaker() as session:
                    show = session.get(Show, self.show_id)
                    self.assertIsNone(show.start_date)
                    self.assertIsNone(show.end_date)

    def test_act_of_another_show_rejected(self):
        self._assert_rejected(self.foreign_id, "First act not found")

    def test_nonexistent_act_rejected(self):
        self._assert_rejected(9999, "First act not found")

    def test_malformed_id_rejected(self):
        self._assert_rejected("abc", "Invalid ID")

    def test_act_with_previous_act_rejected(self):
        self._assert_rejected(
            self.second_id, "First act cannot already have a previous act"
        )

    def test_act_without_previous_act_accepted(self):
        self.assertEqual(200, self._patch(self.loose_id).code)
        self.assertEqual(("Renamed", self.loose_id), self._stored())

    def test_first_act_can_be_cleared(self):
        self.assertEqual(200, self._patch(None).code)
        self.assertEqual(("Renamed", None), self._stored())

    def test_show_with_a_bad_stored_first_act_can_still_be_edited(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(Show, self.show_id).first_act_id = self.second_id
            session.commit()

        self.assertEqual(200, self._patch(self.second_id).code)
        self.assertEqual(("Renamed", self.second_id), self._stored())

    def test_rejected_during_live_session(self):
        with self._app.get_db().sessionmaker() as session:
            script = Script(show_id=self.show_id)
            session.add(script)
            session.flush()
            revision = ScriptRevision(script_id=script.id, revision=1)
            session.add(revision)
            session.flush()
            show_session = ShowSession(
                show_id=self.show_id, script_revision_id=revision.id
            )
            session.add(show_session)
            session.flush()
            session.get(Show, self.show_id).current_session_id = show_session.id
            session.commit()

        response = self._patch(self.first_id)
        self.assertEqual(409, response.code)
        self.assertEqual(("Show", self.first_id), self._stored())


class TestShowDeletionOnDisk(ScriptedShow, DigiScriptTestCase):
    """Deleting a used show, against a database file as a real server has.

    An in-memory database shares one connection between sessions, so it can't show
    one session being locked out by another's write (#1561).
    """

    def get_app(self):
        with open(self.settings_path, encoding="UTF-8") as file_pointer:
            settings = json.load(file_pointer)
        settings["db_path"] = "sqlite:///" + os.path.join(self._test_dir, "show.db")
        with open(self.settings_path, "w", encoding="UTF-8") as file_pointer:
            json.dump(settings, file_pointer)
        return super().get_app()

    def test_delete_show_with_script_cues_and_session(self):
        self.create_scripted_show()
        # Creating a cue type through the API grants its creator a role on it
        response = self.request(
            "POST",
            "/api/v1/show/cues/types",
            {"prefix": "SQ", "description": "Sound", "colour": "#000000"},
        )
        self.assertEqual(200, response.code, response.body)
        self.write_page(("1", "X"), ("1", "Y"), ("2", "Z"))
        self.add_cue(self.current_line_ids()[0])
        self.new_revision()

        deleted_show_id = self.show_id
        with self._app.get_db().sessionmaker() as session:
            line_part_id = session.scalars(select(ScriptLinePart.id)).first()
            session.add(
                ScriptCuts(revision_id=self.revision_id, line_part_id=line_part_id)
            )
            session.add(
                ShowSession(
                    show_id=deleted_show_id, script_revision_id=self.revision_id
                )
            )
            loaded = Show(name="Loaded Show", script_mode=ShowScriptType.FULL)
            session.add(loaded)
            session.flush()
            loaded_id = loaded.id
        self._app.digi_settings.settings["current_show"].set_value(loaded_id)

        response = self.request("DELETE", f"/api/v1/show?id={deleted_show_id}")

        self.assertEqual(200, response.code, response.body)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(Show, deleted_show_id))
            self.assertEqual([], session.scalars(select(ScriptLine)).all())
            for table in ("rbac_user_cuetypes", "script_cue_association", "cue"):
                count = session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
                self.assertEqual(0, count, table)
