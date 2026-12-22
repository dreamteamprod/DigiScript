"""Tests for /api/v1/user/settings/stage_direction_overrides endpoints."""

import itertools
import json

import tornado.escape
from sqlalchemy import select

from models.cue import CueType
from models.script import Script, StageDirectionStyle
from models.show import Show, ShowScriptType
from models.user import User, UserOverrides
from test.conftest import DigiScriptTestCase


class OverrideRequestMixin:
    """Request helpers and tests shared by both override endpoints.

    Subclasses set ``url`` and create ``user_id`` and ``override_id``.
    """

    def _send(self, method, body=None, query="", raw_body=None):
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )
        return self.fetch(
            f"{self.url}{query}",
            method=method,
            body=tornado.escape.json_encode(body) if body is not None else raw_body,
            headers={"Authorization": f"Bearer {token}"},
        )

    def _assert_bad_request(self, response, message):
        self.assertEqual(400, response.code)
        self.assertIn(message, tornado.escape.json_decode(response.body)["message"])

    def _stored_settings(self):
        with self._app.get_db().sessionmaker() as session:
            return session.get(UserOverrides, self.override_id).settings_dict

    def _store_settings(self, **changes):
        """Write values straight to the database, bypassing API validation."""
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            override.settings = json.dumps(override.settings_dict | changes)
            session.commit()

    def test_invalid_override_id(self):
        """Test PATCH and DELETE return 400 for a value which is not a valid row ID."""
        for bad_id in ("abc", str(self.override_id), [1], True, 2**63, 10**30, -1):
            with self.subTest(bad_id=bad_id):
                self._assert_bad_request(
                    self._send("PATCH", {"id": bad_id}),
                    "ID must be a positive 64-bit integer",
                )
        for bad_id in ("abc", str(2**63), str(10**30), "-1"):
            with self.subTest(bad_id=bad_id):
                self._assert_bad_request(
                    self._send("DELETE", query=f"?id={bad_id}"),
                    "ID must be a positive 64-bit integer",
                )

    def test_delete_largest_row_id(self):
        """Test the largest row ID SQLite can store is looked up, not rejected."""
        response = self._send("DELETE", query=f"?id={2**63 - 1}")
        self.assertEqual(404, response.code)


class TestStageDirectionOverridesController(OverrideRequestMixin, DigiScriptTestCase):
    """Test suite for /api/v1/user/settings/stage_direction_overrides endpoints."""

    url = "/api/v1/user/settings/stage_direction_overrides"

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            # Create user for authentication
            user = User(username="testuser", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            # Create show (required by some decorators)
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            # Create script
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            # Create stage direction style
            style = StageDirectionStyle(
                script_id=script.id,
                description="Test Style",
                bold=True,
                text_colour="#FF0000",
            )
            session.add(style)
            session.flush()
            self.style_id = style.id

            # Create user override for testing - must include all required fields
            override = UserOverrides(
                user_id=user.id,
                settings_type="stage_direction_styles",
                settings='{"id": '
                + str(self.style_id)
                + ', "bold": true, "italic": false, "underline": false, '
                + '"text_format": "upper", "text_colour": "#FF0000", '
                + '"enable_background_colour": true, "background_colour": "#FFFF00"}',
            )
            session.add(override)
            session.flush()
            self.override_id = override.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_stage_direction_overrides(self):
        """Test GET /api/v1/user/settings/stage_direction_overrides.

        This tests the query at lines 99-103 in models/user.py:
        session.scalars(
            select(UserOverrides)
            .where(UserOverrides.user_id == user_id)
            .where(UserOverrides.settings_type == settings_type)
        ).all()

        When a user has overrides for stage direction styles, the endpoint should
        return them.
        """
        # Create JWT token for authentication
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Get overrides - this triggers the query
        response = self.fetch(
            "/api/v1/user/settings/stage_direction_overrides",
            method="GET",
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify the response
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("overrides", response_body)
        self.assertEqual(1, len(response_body["overrides"]))
        self.assertEqual(self.override_id, response_body["overrides"][0]["id"])
        # Verify all override fields are present
        settings = response_body["overrides"][0]["settings"]
        self.assertEqual(True, settings["bold"])
        self.assertEqual(False, settings["italic"])
        self.assertEqual("upper", settings["text_format"])
        self.assertEqual("#FF0000", settings["text_colour"])

    def test_get_stage_direction_overrides_no_overrides(self):
        """Test GET when user has no overrides.

        This tests the same query but with an empty result set.
        """
        # Create a new user with no overrides
        with self._app.get_db().sessionmaker() as session:
            new_user = User(username="newuser", password="hashed", is_admin=False)
            session.add(new_user)
            session.commit()
            new_user_id = new_user.id

        # Create JWT token for the new user
        token = self._app.jwt_service.create_access_token(data={"user_id": new_user_id})

        # Get overrides - query should return empty list
        response = self.fetch(
            "/api/v1/user/settings/stage_direction_overrides",
            method="GET",
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify empty response
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("overrides", response_body)
        self.assertEqual(0, len(response_body["overrides"]))

    def test_post_stage_direction_override(self):
        """Test POST /api/v1/user/settings/stage_direction_overrides."""
        # Create another stage direction style
        with self._app.get_db().sessionmaker() as session:
            script = session.get(Script, session.scalars(select(Script)).first().id)
            style = StageDirectionStyle(
                script_id=script.id,
                description="Asides",
                bold=False,
                italic=True,
                underline=False,
                text_format="default",
                text_colour="#666666",
                enable_background_colour=False,
                background_colour="#FFFFFF",
            )
            session.add(style)
            session.commit()
            new_style_id = style.id

        # Create JWT token
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Create new override
        response = self.fetch(
            "/api/v1/user/settings/stage_direction_overrides",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {
                    "styleId": new_style_id,
                    "bold": True,
                    "italic": False,
                    "underline": True,
                    "textFormat": "lower",
                    "textColour": "#0000FF",
                    "enableBackgroundColour": True,
                    "backgroundColour": "#CCCCCC",
                }
            ),
        )

        # Verify response
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("id", response_body)
        self.assertIn("message", response_body)

        # Verify override was created in database
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, response_body["id"])
            self.assertIsNotNone(override)
            self.assertEqual(self.user_id, override.user_id)
            self.assertEqual("stage_direction_styles", override.settings_type)
            settings = override.settings_dict
            self.assertEqual(new_style_id, settings["id"])
            self.assertEqual(True, settings["bold"])
            self.assertEqual(False, settings["italic"])
            self.assertEqual(True, settings["underline"])
            self.assertEqual("lower", settings["text_format"])
            self.assertEqual("#0000FF", settings["text_colour"])
            self.assertEqual(True, settings["enable_background_colour"])
            self.assertEqual("#CCCCCC", settings["background_colour"])

    def test_post_stage_direction_override_disabled_background_colour(self):
        """Test a disabled background keeps a given colour, else gets the default."""
        payload = {
            "styleId": self.style_id,
            "textFormat": "default",
            "textColour": "#FF0000",
            "enableBackgroundColour": False,
        }
        for name, extra, expected in (
            ("omitted", {}, "#000000"),
            ("null", {"backgroundColour": None}, "#000000"),
            ("empty", {"backgroundColour": ""}, "#000000"),
            ("given", {"backgroundColour": "#123456"}, "#123456"),
        ):
            with self.subTest(background_colour=name):
                response = self._send("POST", payload | extra)

                self.assertEqual(200, response.code)
                self.override_id = tornado.escape.json_decode(response.body)["id"]
                self.assertEqual(expected, self._stored_settings()["background_colour"])

                # The stored colour must be enough to enable the background later
                response = self._send(
                    "PATCH",
                    {"id": self.override_id, "enable_background_colour": True},
                )
                self.assertEqual(200, response.code)

    def test_post_stage_direction_override_null_flags(self):
        """Test a null flag is stored as False, as if it had been left out."""
        flags = ("bold", "italic", "underline", "enableBackgroundColour")
        payload = {
            "styleId": self.style_id,
            "textFormat": "default",
            "textColour": "#000000",
        }

        response = self._send("POST", payload | dict.fromkeys(flags))

        self.assertEqual(200, response.code)
        self.override_id = tornado.escape.json_decode(response.body)["id"]
        settings = self._stored_settings()
        for field in ("bold", "italic", "underline", "enable_background_colour"):
            with self.subTest(field=field):
                self.assertIs(False, settings[field])

    def test_post_stage_direction_override_validation_errors(self):
        """Test POST with various invalid payloads returns appropriate errors."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Define test cases: (name, payload, expected_status, expected_message)
        test_cases = [
            (
                "missing_style_id",
                {
                    "bold": True,
                    "italic": False,
                    "underline": False,
                    "textFormat": "default",
                    "textColour": "#000000",
                    "enableBackgroundColour": False,
                },
                400,
                "missing",
            ),
            (
                "missing_text_format",
                {
                    "styleId": self.style_id,
                    "bold": True,
                    "italic": False,
                    "underline": False,
                    "textColour": "#000000",
                    "enableBackgroundColour": False,
                },
                400,
                "text format",
            ),
            (
                "invalid_text_format",
                {
                    "styleId": self.style_id,
                    "bold": True,
                    "italic": False,
                    "underline": False,
                    "textFormat": "invalid",
                    "textColour": "#000000",
                    "enableBackgroundColour": False,
                },
                400,
                "text format",
            ),
            (
                "missing_text_colour",
                {
                    "styleId": self.style_id,
                    "bold": True,
                    "italic": False,
                    "underline": False,
                    "textFormat": "default",
                    "enableBackgroundColour": False,
                },
                400,
                "text colour",
            ),
            (
                "missing_background_colour_when_enabled",
                {
                    "styleId": self.style_id,
                    "bold": True,
                    "italic": False,
                    "underline": False,
                    "textFormat": "default",
                    "textColour": "#000000",
                    "enableBackgroundColour": True,
                },
                400,
                "background colour",
            ),
            (
                "empty_background_colour_when_enabled",
                {
                    "styleId": self.style_id,
                    "bold": True,
                    "italic": False,
                    "underline": False,
                    "textFormat": "default",
                    "textColour": "#000000",
                    "enableBackgroundColour": True,
                    "backgroundColour": "",
                },
                400,
                "background colour",
            ),
        ]

        for name, payload, expected_status, expected_message in test_cases:
            with self.subTest(test_case=name):
                response = self.fetch(
                    "/api/v1/user/settings/stage_direction_overrides",
                    method="POST",
                    headers={"Authorization": f"Bearer {token}"},
                    body=tornado.escape.json_encode(payload),
                )

                self.assertEqual(expected_status, response.code)
                response_body = tornado.escape.json_decode(response.body)
                self.assertIn("message", response_body)
                self.assertIn(expected_message, response_body["message"].lower())

    def test_post_stage_direction_override_invalid_style_id(self):
        """Test POST with non-existent style ID returns 404."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        response = self.fetch(
            "/api/v1/user/settings/stage_direction_overrides",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {
                    "styleId": 99999,  # Non-existent
                    "bold": True,
                    "italic": False,
                    "underline": False,
                    "textFormat": "default",
                    "textColour": "#000000",
                    "enableBackgroundColour": False,
                }
            ),
        )

        self.assertEqual(404, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("message", response_body)
        self.assertIn("not found", response_body["message"].lower())

    def test_patch_stage_direction_override(self):
        """Test PATCH /api/v1/user/settings/stage_direction_overrides."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Update existing override - use snake_case field names
        response = self.fetch(
            "/api/v1/user/settings/stage_direction_overrides",
            method="PATCH",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {
                    "id": self.override_id,
                    "bold": False,
                    "italic": True,
                    "text_colour": "#00FF00",
                }
            ),
        )

        # Verify response
        self.assertEqual(200, response.code)

        # Verify override was updated in database
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            settings = override.settings_dict
            self.assertEqual(False, settings["bold"])
            self.assertEqual(True, settings["italic"])
            self.assertEqual("#00FF00", settings["text_colour"])

    def test_patch_stage_direction_override_not_owned(self):
        """Test PATCH for override owned by another user returns 403."""
        # Create another user
        with self._app.get_db().sessionmaker() as session:
            other_user = User(username="otheruser", password="hashed", is_admin=False)
            session.add(other_user)
            session.commit()
            other_user_id = other_user.id

        # Try to update original user's override
        token = self._app.jwt_service.create_access_token(
            data={"user_id": other_user_id}
        )

        response = self.fetch(
            "/api/v1/user/settings/stage_direction_overrides",
            method="PATCH",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {
                    "id": self.override_id,
                    "bold": False,
                    "text_colour": "#00FF00",
                }
            ),
        )

        self.assertEqual(403, response.code)

    def test_delete_stage_direction_override(self):
        """Test DELETE /api/v1/user/settings/stage_direction_overrides."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Delete override
        response = self.fetch(
            f"/api/v1/user/settings/stage_direction_overrides?id={self.override_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify response
        self.assertEqual(200, response.code)

        # Verify override was deleted from database
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            self.assertIsNone(override)

    def test_delete_stage_direction_override_not_owned(self):
        """Test DELETE for override owned by another user returns 403."""
        # Create another user
        with self._app.get_db().sessionmaker() as session:
            other_user = User(username="otheruser", password="hashed", is_admin=False)
            session.add(other_user)
            session.commit()
            other_user_id = other_user.id

        # Try to delete original user's override
        token = self._app.jwt_service.create_access_token(
            data={"user_id": other_user_id}
        )

        response = self.fetch(
            f"/api/v1/user/settings/stage_direction_overrides?id={self.override_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )

        self.assertEqual(403, response.code)

    def test_cascade_delete_stage_direction_style_deletes_overrides(self):
        """Test that deleting a stage direction style cascades to delete user overrides."""
        # Verify override exists
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            self.assertIsNotNone(override)

        # Delete the stage direction style
        with self._app.get_db().sessionmaker() as session:
            style = session.get(StageDirectionStyle, self.style_id)
            session.delete(style)
            session.commit()

        # Verify override was cascade deleted
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            self.assertIsNone(override)

    def test_post_stage_direction_override_wrong_field_types(self):
        """Test POST returns 400 naming the field which has the wrong type."""
        valid = {
            "styleId": self.style_id,
            "textFormat": "upper",
            "textColour": "#FF0000",
            "backgroundColour": "#000000",
        }
        for field, value, message in (
            (
                "styleId",
                str(self.style_id),
                "Style ID must be a positive 64-bit integer",
            ),
            ("styleId", [self.style_id], "Style ID must be a positive 64-bit integer"),
            ("styleId", True, "Style ID must be a positive 64-bit integer"),
            ("styleId", 10**30, "Style ID must be a positive 64-bit integer"),
            ("styleId", -1, "Style ID must be a positive 64-bit integer"),
            ("bold", "yes", "Field bold must be a boolean"),
            ("underline", "yes", "Field underline must be a boolean"),
            (
                "enableBackgroundColour",
                "yes",
                "Field enable_background_colour must be a boolean",
            ),
            # A falsy value of the wrong type is not treated as null
            ("italic", 0, "Field italic must be a boolean"),
            ("textColour", 5, "Field text_colour must be a string"),
            # Only a missing, null or empty colour is defaulted while the background is disabled
            ("backgroundColour", 0, "Field background_colour must be a string"),
        ):
            with self.subTest(field=field, value=value):
                response = self._send("POST", {**valid, field: value})
                self._assert_bad_request(response, message)

    def test_stage_direction_override_body_not_a_json_object(self):
        """Test POST and PATCH return 400 for a body which is not a JSON object."""
        for method in ("POST", "PATCH"):
            for body in ("[1]", "{not json", ""):
                with self.subTest(method=method, body=body):
                    response = self._send(method, raw_body=body)
                    self.assertEqual(400, response.code)

    def test_patch_stage_direction_override_wrong_field_type(self):
        """Test PATCH returns 400 and leaves the stored override unchanged."""
        with self._app.get_db().sessionmaker() as session:
            before = session.get(UserOverrides, self.override_id).settings

        response = self._send("PATCH", {"id": self.override_id, "bold": "yes"})

        self._assert_bad_request(response, "Field bold must be a")
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                before, session.get(UserOverrides, self.override_id).settings
            )

    def test_patch_stage_direction_override_invalid_values(self):
        """Test PATCH applies the same value checks as POST."""
        before = self._stored_settings()
        for changes, message in (
            ({"text_format": "shouting"}, "Text format missing or invalid"),
            ({"text_colour": ""}, "Text colour missing"),
            (
                {"enable_background_colour": True, "background_colour": ""},
                "Background colour missing",
            ),
        ):
            with self.subTest(changes=changes):
                response = self._send("PATCH", {"id": self.override_id, **changes})

                self._assert_bad_request(response, message)
                self.assertEqual(before, self._stored_settings())

    def test_patch_stage_direction_override_enable_without_stored_colour(self):
        """Test enabling a background is rejected if no colour is stored or sent."""
        self._store_settings(enable_background_colour=False, background_colour="")

        response = self._send(
            "PATCH", {"id": self.override_id, "enable_background_colour": True}
        )

        self._assert_bad_request(response, "Background colour missing")

    def test_patch_stage_direction_override_disabled_background_may_be_empty(self):
        """Test a disabled background does not need a colour."""
        response = self._send(
            "PATCH",
            {
                "id": self.override_id,
                "enable_background_colour": False,
                "background_colour": "",
            },
        )

        self.assertEqual(200, response.code)
        self.assertEqual("", self._stored_settings()["background_colour"])

    def test_patch_stage_direction_override_valid_changes(self):
        """Test acceptable changes are saved, using stored values where needed."""
        self._store_settings(
            enable_background_colour=False, background_colour="#123456"
        )

        response = self._send(
            "PATCH",
            {
                "id": self.override_id,
                "enable_background_colour": True,
                "text_format": "lower",
            },
        )

        self.assertEqual(200, response.code)
        self.assertEqual("lower", self._stored_settings()["text_format"])

    def test_patch_stage_direction_override_keeps_stored_invalid_values(self):
        """Test already stored invalid values do not block other edits."""
        self._store_settings(
            text_format="shouting",
            text_colour="",
            enable_background_colour=True,
            background_colour="",
        )
        # The client sends every field back, not only the ones which were edited
        form = self._stored_settings() | {"id": self.override_id, "bold": False}

        response = self._send("PATCH", form)

        self.assertEqual(200, response.code)
        self.assertFalse(self._stored_settings()["bold"])

    def test_patch_stage_direction_override_null_flags(self):
        """Test a null flag is stored as False, as on POST."""
        for field in ("bold", "italic", "underline", "enable_background_colour"):
            with self.subTest(field=field):
                self._store_settings(**{field: True})

                response = self._send("PATCH", {"id": self.override_id, field: None})

                self.assertEqual(200, response.code)
                self.assertIs(False, self._stored_settings()[field])

    def test_patch_stage_direction_override_omitted_fields_are_kept(self):
        """Test a field left out is not treated as null."""
        flags = ("bold", "italic", "underline", "enable_background_colour")
        self._store_settings(**dict.fromkeys(flags, True), background_colour="#123456")
        before = self._stored_settings()

        response = self._send("PATCH", {"id": self.override_id, "text_format": "lower"})

        self.assertEqual(200, response.code)
        self.assertEqual(before | {"text_format": "lower"}, self._stored_settings())

    def test_patch_stage_direction_override_null_disabled_background_colour(self):
        """Test a null colour gets the default if the background ends up disabled."""
        for name, stored_enabled, extra in (
            ("already disabled", False, {}),
            ("disabled by request", True, {"enable_background_colour": False}),
            ("null flag", True, {"enable_background_colour": None}),
        ):
            with self.subTest(name):
                self._store_settings(
                    enable_background_colour=stored_enabled,
                    background_colour="#123456",
                )

                response = self._send(
                    "PATCH",
                    {"id": self.override_id, "background_colour": None} | extra,
                )

                self.assertEqual(200, response.code)
                settings = self._stored_settings()
                self.assertIs(False, settings["enable_background_colour"])
                self.assertEqual("#000000", settings["background_colour"])

    def test_patch_stage_direction_override_omitted_disabled_colour_is_kept(self):
        """Test an omitted colour is kept while the background is disabled."""
        self._store_settings(
            enable_background_colour=False, background_colour="#123456"
        )

        response = self._send("PATCH", {"id": self.override_id, "text_format": "lower"})

        self.assertEqual(200, response.code)
        self.assertEqual("#123456", self._stored_settings()["background_colour"])

    def test_patch_stage_direction_override_null_enabled_background_colour(self):
        """Test a null colour is rejected if the background ends up enabled."""
        for name, stored_enabled, extra in (
            ("already enabled", True, {}),
            ("enabled by request", False, {"enable_background_colour": True}),
        ):
            with self.subTest(name):
                self._store_settings(
                    enable_background_colour=stored_enabled,
                    background_colour="#123456",
                )
                before = self._stored_settings()

                response = self._send(
                    "PATCH",
                    {"id": self.override_id, "background_colour": None} | extra,
                )

                self._assert_bad_request(response, "Background colour missing")
                self.assertEqual(before, self._stored_settings())

    def test_patch_stage_direction_override_null_text_fields(self):
        """Test fields which POST requires cannot be set to null."""
        before = self._stored_settings()
        for field, message in (
            ("text_format", "Text format missing or invalid"),
            ("text_colour", "Text colour missing"),
        ):
            with self.subTest(field=field):
                response = self._send("PATCH", {"id": self.override_id, field: None})

                self._assert_bad_request(response, message)
                self.assertEqual(before, self._stored_settings())

    def _add_style(self, show_id=None):
        """Add a stage direction style, to the current show unless one is given."""
        with self._app.get_db().sessionmaker() as session:
            script = session.scalars(
                select(Script).where(Script.show_id == (show_id or self.show_id))
            ).first()
            style = StageDirectionStyle(script_id=script.id, description="Other")
            session.add(style)
            session.commit()
            return style.id

    def _add_override(self, user_id, style_id):
        with self._app.get_db().sessionmaker() as session:
            override = UserOverrides(
                user_id=user_id,
                settings_type="stage_direction_styles",
                settings=tornado.escape.json_encode({"id": style_id}),
            )
            session.add(override)
            session.commit()
            return override.id

    def _delete_style(self, style_id):
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )
        response = self.fetch(
            f"/api/v1/show/script/stage_direction_styles?id={style_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(200, response.code)

    def _override_ids(self):
        with self._app.get_db().sessionmaker() as session:
            return set(session.scalars(select(UserOverrides.id)).all())

    def test_delete_style_keeps_overrides_for_other_styles(self):
        """Only the deleted style's overrides are removed, for every user."""
        with self._app.get_db().sessionmaker() as session:
            other_user = User(username="otheruser", password="hashed")
            session.add(other_user)
            session.commit()
            other_user_id = other_user.id
        other_style_id = self._add_style()
        self._add_override(other_user_id, self.style_id)
        kept_same_user = self._add_override(self.user_id, other_style_id)
        kept_other_user = self._add_override(other_user_id, other_style_id)

        self._delete_style(self.style_id)

        remaining = self._override_ids()
        self.assertEqual({kept_same_user, kept_other_user}, remaining)

    def test_delete_style_keeps_overrides_for_another_show(self):
        """Overrides belonging to another show's styles are untouched."""
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Other Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            session.add(Script(show_id=show.id))
            session.commit()
            other_show_id = show.id
        kept = self._add_override(self.user_id, self._add_style(other_show_id))

        self._delete_style(self.style_id)

        self.assertEqual({kept}, self._override_ids())


class TestCueColourOverridesController(OverrideRequestMixin, DigiScriptTestCase):
    """Test suite for /api/v1/user/settings/cue_colour_overrides endpoints."""

    url = "/api/v1/user/settings/cue_colour_overrides"

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            # Create user for authentication
            user = User(username="testuser", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            # Create show
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            # Create cue type
            cue_type = CueType(
                show_id=show.id,
                prefix="LX",
                description="Lighting",
                colour="#FF0000",
            )
            session.add(cue_type)
            session.flush()
            self.cue_type_id = cue_type.id

            # Create user override for testing
            override = UserOverrides(
                user_id=user.id,
                settings_type="cuetypes",
                settings='{"id": ' + str(self.cue_type_id) + ', "colour": "#0000FF"}',
            )
            session.add(override)
            session.flush()
            self.override_id = override.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_cue_colour_overrides(self):
        """Test GET /api/v1/user/settings/cue_colour_overrides.

        When a user has overrides for cue colours, the endpoint should return them.
        """
        # Create JWT token for authentication
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Get overrides
        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="GET",
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify the response
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("overrides", response_body)
        self.assertEqual(1, len(response_body["overrides"]))
        self.assertEqual(self.override_id, response_body["overrides"][0]["id"])
        self.assertEqual("#0000FF", response_body["overrides"][0]["settings"]["colour"])
        self.assertEqual(
            self.cue_type_id, response_body["overrides"][0]["settings"]["id"]
        )

    def test_get_cue_colour_overrides_no_overrides(self):
        """Test GET when user has no overrides."""
        # Create a new user with no overrides
        with self._app.get_db().sessionmaker() as session:
            new_user = User(username="newuser", password="hashed", is_admin=False)
            session.add(new_user)
            session.commit()
            new_user_id = new_user.id

        # Create JWT token for the new user
        token = self._app.jwt_service.create_access_token(data={"user_id": new_user_id})

        # Get overrides - should return empty list
        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="GET",
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify empty response
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("overrides", response_body)
        self.assertEqual(0, len(response_body["overrides"]))

    def test_post_cue_colour_override(self):
        """Test POST /api/v1/user/settings/cue_colour_overrides."""
        # Create another cue type
        with self._app.get_db().sessionmaker() as session:
            cue_type = CueType(
                show_id=self.show_id,
                prefix="SND",
                description="Sound",
                colour="#00FF00",
            )
            session.add(cue_type)
            session.commit()
            new_cue_type_id = cue_type.id

        # Create JWT token
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Create new override
        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {
                    "cueTypeId": new_cue_type_id,
                    "colour": "#FFFF00",
                }
            ),
        )

        # Verify response
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("id", response_body)
        self.assertIn("message", response_body)

        # Verify override was created in database
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, response_body["id"])
            self.assertIsNotNone(override)
            self.assertEqual(self.user_id, override.user_id)
            self.assertEqual("cuetypes", override.settings_type)
            settings = override.settings_dict
            self.assertEqual(new_cue_type_id, settings["id"])
            self.assertEqual("#FFFF00", settings["colour"])

    def test_post_cue_colour_override_duplicate(self):
        """Test POST for an already overridden cue type returns 409."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {"cueTypeId": self.cue_type_id, "colour": "#FFFF00"}
            ),
        )

        self.assertEqual(409, response.code)
        with self._app.get_db().sessionmaker() as session:
            overrides = UserOverrides.get_by_type(self.user_id, CueType, session)
            self.assertEqual([self.override_id], [o.id for o in overrides])

    def test_post_cue_colour_override_missing_cue_type_id(self):
        """Test POST with missing cueTypeId returns 400."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode({"colour": "#FFFF00"}),
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("message", response_body)
        self.assertIn("missing", response_body["message"].lower())

    def test_post_cue_colour_override_missing_colour(self):
        """Test POST with missing colour returns 400."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode({"cueTypeId": self.cue_type_id}),
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("message", response_body)
        self.assertIn("colour", response_body["message"].lower())

    def test_post_cue_colour_override_invalid_cue_type(self):
        """Test POST with non-existent cue type returns 404."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {
                    "cueTypeId": 99999,  # Non-existent
                    "colour": "#FFFF00",
                }
            ),
        )

        self.assertEqual(404, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("message", response_body)

    def test_patch_cue_colour_override(self):
        """Test PATCH /api/v1/user/settings/cue_colour_overrides."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Update existing override
        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="PATCH",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {
                    "id": self.override_id,
                    "colour": "#00FFFF",
                }
            ),
        )

        # Verify response
        self.assertEqual(200, response.code)

        # Verify override was updated in database
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            settings = override.settings_dict
            self.assertEqual("#00FFFF", settings["colour"])

    def test_patch_cue_colour_override_not_owned(self):
        """Test PATCH for override owned by another user returns 403."""
        # Create another user
        with self._app.get_db().sessionmaker() as session:
            other_user = User(username="otheruser", password="hashed", is_admin=False)
            session.add(other_user)
            session.commit()
            other_user_id = other_user.id

        # Try to update original user's override
        token = self._app.jwt_service.create_access_token(
            data={"user_id": other_user_id}
        )

        response = self.fetch(
            "/api/v1/user/settings/cue_colour_overrides",
            method="PATCH",
            headers={"Authorization": f"Bearer {token}"},
            body=tornado.escape.json_encode(
                {
                    "id": self.override_id,
                    "colour": "#00FFFF",
                }
            ),
        )

        self.assertEqual(403, response.code)

    def test_delete_cue_colour_override(self):
        """Test DELETE /api/v1/user/settings/cue_colour_overrides."""
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Delete override
        response = self.fetch(
            f"/api/v1/user/settings/cue_colour_overrides?id={self.override_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify response
        self.assertEqual(200, response.code)

        # Verify override was deleted from database
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            self.assertIsNone(override)

    def test_delete_cue_colour_override_removes_duplicates(self):
        """Test DELETE also removes the user's other overrides for that cue type."""
        with self._app.get_db().sessionmaker() as session:
            other_user = User(username="otheruser", password="hashed", is_admin=False)
            session.add(other_user)
            session.flush()
            rows = [
                UserOverrides(
                    user_id=user_id,
                    settings_type="cuetypes",
                    settings=tornado.escape.json_encode(
                        {"id": cue_type_id, "colour": "#00FF00"}
                    ),
                )
                for user_id, cue_type_id in (
                    (self.user_id, self.cue_type_id),
                    (self.user_id, self.cue_type_id + 1),
                    (other_user.id, self.cue_type_id),
                )
            ]
            session.add_all(rows)
            session.commit()
            duplicate_id, *kept_ids = [row.id for row in rows]

        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )
        response = self.fetch(
            f"/api/v1/user/settings/cue_colour_overrides?id={duplicate_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )

        self.assertEqual(200, response.code)
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(UserOverrides, self.override_id))
            self.assertIsNone(session.get(UserOverrides, duplicate_id))
            for kept_id in kept_ids:
                self.assertIsNotNone(session.get(UserOverrides, kept_id))

    def test_delete_cue_colour_override_not_owned(self):
        """Test DELETE for override owned by another user returns 403."""
        # Create another user
        with self._app.get_db().sessionmaker() as session:
            other_user = User(username="otheruser", password="hashed", is_admin=False)
            session.add(other_user)
            session.commit()
            other_user_id = other_user.id

        # Try to delete original user's override
        token = self._app.jwt_service.create_access_token(
            data={"user_id": other_user_id}
        )

        response = self.fetch(
            f"/api/v1/user/settings/cue_colour_overrides?id={self.override_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )

        self.assertEqual(403, response.code)

    def test_cascade_delete_cue_type_deletes_overrides(self):
        """Test that deleting a cue type cascades to delete user overrides."""
        # Verify override exists
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            self.assertIsNotNone(override)

        # Delete the cue type
        with self._app.get_db().sessionmaker() as session:
            cue_type = session.get(CueType, self.cue_type_id)
            session.delete(cue_type)
            session.commit()

        # Verify override was cascade deleted
        with self._app.get_db().sessionmaker() as session:
            override = session.get(UserOverrides, self.override_id)
            self.assertIsNone(override)

    def test_post_cue_colour_override_wrong_field_types(self):
        """Test POST returns 400 naming the field which has the wrong type."""
        valid = {"cueTypeId": self.cue_type_id, "colour": "#00FF00"}
        for field, value, message in (
            (
                "cueTypeId",
                str(self.cue_type_id),
                "Cue type ID must be a positive 64-bit integer",
            ),
            (
                "cueTypeId",
                [self.cue_type_id],
                "Cue type ID must be a positive 64-bit integer",
            ),
            ("cueTypeId", True, "Cue type ID must be a positive 64-bit integer"),
            ("cueTypeId", 10**30, "Cue type ID must be a positive 64-bit integer"),
            ("cueTypeId", -1, "Cue type ID must be a positive 64-bit integer"),
            ("colour", 5, "Field colour must be a string"),
        ):
            with self.subTest(field=field, value=value):
                response = self._send("POST", {**valid, field: value})
                self._assert_bad_request(response, message)

    def test_cue_colour_override_body_not_a_json_object(self):
        """Test POST and PATCH return 400 for a body which is not a JSON object."""
        for method in ("POST", "PATCH"):
            for body in ("[1]", "{not json", ""):
                with self.subTest(method=method, body=body):
                    response = self._send(method, raw_body=body)
                    self.assertEqual(400, response.code)

    def test_patch_cue_colour_override_wrong_field_type(self):
        """Test PATCH returns 400 and leaves the stored override unchanged."""
        with self._app.get_db().sessionmaker() as session:
            before = session.get(UserOverrides, self.override_id).settings

        response = self._send("PATCH", {"id": self.override_id, "colour": 5})

        self._assert_bad_request(response, "Field colour must be a")
        with self._app.get_db().sessionmaker() as session:
            self.assertEqual(
                before, session.get(UserOverrides, self.override_id).settings
            )

    def test_patch_cue_colour_override_empty_colour(self):
        """Test PATCH applies the same colour check as POST, on either endpoint."""
        with self._app.get_db().sessionmaker() as session:
            before = session.get(UserOverrides, self.override_id).settings

        cue_url = self.url
        self.addCleanup(setattr, self, "url", cue_url)
        for url, colour in itertools.product(
            (cue_url, TestStageDirectionOverridesController.url), ("", None)
        ):
            with self.subTest(url=url, colour=colour):
                self.url = url
                response = self._send(
                    "PATCH", {"id": self.override_id, "colour": colour}
                )

                self._assert_bad_request(response, "Colour missing")
                with self._app.get_db().sessionmaker() as session:
                    self.assertEqual(
                        before, session.get(UserOverrides, self.override_id).settings
                    )

    def test_patch_cue_colour_override_keeps_stored_empty_colour(self):
        """Test resending an already stored empty colour is not rejected."""
        self._store_settings(colour="")

        response = self._send("PATCH", {"id": self.override_id, "colour": ""})

        self.assertEqual(200, response.code)
        self.assertEqual("", self._stored_settings()["colour"])

    def _add_cue_type(self, show_id=None):
        """Add a cue type, to the current show unless one is given."""
        with self._app.get_db().sessionmaker() as session:
            cue_type = CueType(
                show_id=show_id or self.show_id, prefix="SND", description="Sound"
            )
            session.add(cue_type)
            session.commit()
            return cue_type.id

    def _add_override(self, user_id, cue_type_id):
        with self._app.get_db().sessionmaker() as session:
            override = UserOverrides(
                user_id=user_id,
                settings_type="cuetypes",
                settings=tornado.escape.json_encode({"id": cue_type_id}),
            )
            session.add(override)
            session.commit()
            return override.id

    def _delete_cue_type(self, cue_type_id):
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )
        response = self.fetch(
            f"/api/v1/show/cues/types?id={cue_type_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(200, response.code)

    def _override_ids(self):
        with self._app.get_db().sessionmaker() as session:
            return set(session.scalars(select(UserOverrides.id)).all())

    def test_delete_cue_type_keeps_overrides_for_other_cue_types(self):
        """Only the deleted cue type's overrides are removed, for every user."""
        with self._app.get_db().sessionmaker() as session:
            other_user = User(username="otheruser", password="hashed")
            session.add(other_user)
            session.commit()
            other_user_id = other_user.id
        other_cue_type_id = self._add_cue_type()
        self._add_override(other_user_id, self.cue_type_id)
        kept_same_user = self._add_override(self.user_id, other_cue_type_id)
        kept_other_user = self._add_override(other_user_id, other_cue_type_id)

        self._delete_cue_type(self.cue_type_id)

        remaining = self._override_ids()
        self.assertEqual({kept_same_user, kept_other_user}, remaining)

    def test_delete_cue_type_keeps_overrides_for_another_show(self):
        """Overrides belonging to another show's cue types are untouched."""
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Other Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.commit()
            other_show_id = show.id
        kept = self._add_override(self.user_id, self._add_cue_type(other_show_id))

        self._delete_cue_type(self.cue_type_id)

        self.assertEqual({kept}, self._override_ids())

    def test_delete_cue_type_keeps_style_override_with_same_id(self):
        """Cue type and style ids are numbered separately, so they can collide."""
        with self._app.get_db().sessionmaker() as session:
            override = UserOverrides(
                user_id=self.user_id,
                settings_type="stage_direction_styles",
                settings=tornado.escape.json_encode({"id": self.cue_type_id}),
            )
            session.add(override)
            session.commit()
            style_override_id = override.id

        self._delete_cue_type(self.cue_type_id)

        self.assertEqual({style_override_id}, self._override_ids())

    def test_delete_show_removes_only_that_shows_overrides(self):
        """Deleting a show removes the overrides for all of its objects."""
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Other Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.commit()
            other_show_id = show.id
        for _ in range(2):
            self._add_override(self.user_id, self._add_cue_type(other_show_id))

        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )
        response = self.fetch(
            f"/api/v1/show?id={other_show_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )

        self.assertEqual(200, response.code)
        self.assertEqual({self.override_id}, self._override_ids())
