"""Tests for the /api/v1/user/settings controller."""

from unittest.mock import AsyncMock, patch

from sqlalchemy import select
from tornado import escape

from models.user import User, UserSettings
from test.conftest import DigiScriptTestCase


class TestUserSettingsController(DigiScriptTestCase):
    def _patch(self, body, token):
        return self.fetch(
            "/api/v1/user/settings",
            method="PATCH",
            body=body if isinstance(body, str) else escape.json_encode(body),
            headers={"Authorization": f"Bearer {token}"},
            raise_error=False,
        )

    def test_patch_non_object_returns_400(self):
        token = self._create_and_login_admin()
        self.assertEqual(400, self._patch("[1]", token).code)

    def test_patch_invalid_json_returns_400(self):
        token = self._create_and_login_admin()
        self.assertEqual(400, self._patch("nope", token).code)

    def test_patch_sets_allowed_and_ignores_others(self):
        token = self._create_and_login_admin()
        # Create the settings row first so its constructor is not recorded below.
        self.fetch(
            "/api/v1/user/settings", headers={"Authorization": f"Bearer {token}"}
        )
        assigned = []
        original_setattr = UserSettings.__setattr__

        def recording_setattr(obj, name, value):
            assigned.append(name)
            original_setattr(obj, name, value)

        with patch.object(UserSettings, "__setattr__", recording_setattr):
            resp = self._patch(
                {
                    "cue_position_right": True,
                    "_user_id": 999,
                    "metadata": "x",
                    "registry": "x",
                    "nonexistent": 1,
                },
                token,
            )
        self.assertEqual(200, resp.code)

        # Only the allow-listed field is ever assigned; existing non-column
        # attributes (metadata, registry) and protected/unknown keys are skipped.
        for name in ("metadata", "registry", "_user_id", "nonexistent"):
            self.assertNotIn(name, assigned)
        self.assertIn("cue_position_right", assigned)

        with self._app.get_db().sessionmaker() as session:
            admin = session.scalars(select(User).where(User.username == "admin")).one()
            settings = session.get(UserSettings, admin.id)
            self.assertTrue(settings.cue_position_right)

    def test_patch_tells_clients_to_refetch_with_noop(self):
        token = self._create_and_login_admin()

        with patch.object(self._app, "ws_send_to_user", AsyncMock()) as send:
            self.assertEqual(200, self._patch({"cue_position_right": True}, token).code)

        send.assert_awaited_once()
        # The client only knows "NOOP"; anything else is logged as an unknown OP
        self.assertEqual(("NOOP", "GET_USER_SETTINGS", {}), send.await_args.args[1:])

    def _stored_page_sizes(self, token):
        response = self.fetch(
            "/api/v1/user/settings", headers={"Authorization": f"Bearer {token}"}
        )
        return escape.json_decode(response.body)["table_page_sizes"]

    def test_patch_merges_table_page_sizes(self):
        token = self._create_and_login_admin()

        for sizes in ({"config_cast": 50}, {"config_acts": 25}, {"config_cast": 10}):
            self.assertEqual(200, self._patch({"table_page_sizes": sizes}, token).code)

        self.assertEqual(
            {"config_cast": 10, "config_acts": 25}, self._stored_page_sizes(token)
        )

    def test_patch_null_table_page_sizes_keeps_the_saved_ones(self):
        token = self._create_and_login_admin()
        self._patch({"table_page_sizes": {"config_cast": 50}}, token)

        response = self._patch(
            {"table_page_sizes": None, "cue_position_right": True}, token
        )

        self.assertEqual(200, response.code)
        self.assertEqual({"config_cast": 50}, self._stored_page_sizes(token))
        with self._app.get_db().sessionmaker() as session:
            admin = session.scalars(select(User).where(User.username == "admin")).one()
            self.assertTrue(session.get(UserSettings, admin.id).cue_position_right)

    def test_patch_replaces_a_stored_non_object(self):
        token = self._create_and_login_admin()
        self._patch({"table_page_sizes": {"config_cast": 50}}, token)
        with self._app.get_db().sessionmaker() as session:
            admin = session.scalars(select(User).where(User.username == "admin")).one()
            session.get(UserSettings, admin.id).table_page_sizes = [1]
            session.commit()

        response = self._patch({"table_page_sizes": {"config_acts": 25}}, token)

        self.assertEqual(200, response.code)
        self.assertEqual({"config_acts": 25}, self._stored_page_sizes(token))

    def test_patch_non_object_table_page_sizes_saves_nothing(self):
        token = self._create_and_login_admin()
        self._patch({"table_page_sizes": {"config_cast": 50}}, token)

        for value in ([], "x", 0):
            response = self._patch(
                {"table_page_sizes": value, "cue_position_right": True}, token
            )
            self.assertEqual(400, response.code)

        self.assertEqual({"config_cast": 50}, self._stored_page_sizes(token))
        with self._app.get_db().sessionmaker() as session:
            admin = session.scalars(select(User).where(User.username == "admin")).one()
            self.assertFalse(session.get(UserSettings, admin.id).cue_position_right)
