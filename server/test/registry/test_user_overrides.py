from models.user import User, UserOverrides
from registry.user_overrides import UserOverridesRegistry
from test.conftest import DigiScriptTestCase


class TestCleanupOverrides(DigiScriptTestCase):
    def _add_override(self, session, username, settings):
        user = User(username=username, password="hashed")
        session.add(user)
        session.flush()
        override = UserOverrides(
            user_id=user.id, settings_type="cuetypes", settings=settings
        )
        session.add(override)
        session.flush()
        return override

    def test_returns_ids_of_affected_users(self):
        with self._app.get_db().sessionmaker() as session:
            first = self._add_override(session, "first", '{"id": 1}')
            second = self._add_override(session, "second", '{"id": 1}')
            self._add_override(session, "unaffected", '{"id": 2}')

            affected = UserOverridesRegistry.cleanup_overrides(session, "cuetypes", 1)

            self.assertEqual({first.user_id, second.user_id}, affected)

    def test_unregistered_type_returns_empty_set(self):
        with self._app.get_db().sessionmaker() as session:
            user = User(username="nope", password="hashed")
            session.add(user)
            session.flush()
            override = UserOverrides(
                user_id=user.id, settings_type="nope", settings='{"id": 1}'
            )
            session.add(override)
            session.flush()

            affected = UserOverridesRegistry.cleanup_overrides(session, "nope", 1)
            session.flush()

            self.assertEqual(set(), affected)
            self.assertIsNotNone(session.get(UserOverrides, override.id))

    def test_malformed_rows_are_skipped(self):
        with self._app.get_db().sessionmaker() as session:
            bad = [
                self._add_override(session, f"bad{index}", settings)
                for index, settings in enumerate(["{bad", "[1]", "null"])
            ]
            good = self._add_override(session, "good", '{"id": 1}')

            affected = UserOverridesRegistry.cleanup_overrides(session, "cuetypes", 1)
            session.flush()

            self.assertEqual({good.user_id}, affected)
            for override in bad:
                self.assertIsNotNone(session.get(UserOverrides, override.id))
            self.assertIsNone(session.get(UserOverrides, good.id))
