import importlib.util
import os
import tempfile
from unittest import TestCase

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


VERSIONS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "alembic_config", "versions"
)


def _load_migration():
    name = next(f for f in os.listdir(VERSIONS_DIR) if f.startswith("d30f9a33d5a3"))
    spec = importlib.util.spec_from_file_location(
        "repair_cross_act_scene_chains", os.path.join(VERSIONS_DIR, name)
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRepairCrossActSceneChainsMigration(TestCase):
    def _upgrade(self, first_scenes, scenes):
        """
        :param first_scenes: ``{act_id: first_scene_id}``
        :param scenes: ``{scene_id: (act_id, previous_scene_id)}``
        :returns: The same two mappings after the migration
        """
        module = _load_migration()
        with tempfile.TemporaryDirectory() as tmp:
            engine = sa.create_engine(f"sqlite:///{os.path.join(tmp, 'db.sqlite')}")
            with engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "CREATE TABLE act (id INTEGER PRIMARY KEY, first_scene_id INTEGER)"
                    )
                )
                conn.execute(
                    sa.text(
                        "CREATE TABLE scene (id INTEGER PRIMARY KEY, act_id INTEGER, "
                        "previous_scene_id INTEGER)"
                    )
                )
                for act_id, first in first_scenes.items():
                    conn.execute(
                        sa.text("INSERT INTO act VALUES (:a, :f)"),
                        {"a": act_id, "f": first},
                    )
                for scene_id, (act_id, previous) in scenes.items():
                    conn.execute(
                        sa.text("INSERT INTO scene VALUES (:s, :a, :p)"),
                        {"s": scene_id, "a": act_id, "p": previous},
                    )
                with Operations.context(MigrationContext.configure(conn)):
                    module.upgrade()
                acts = conn.execute(sa.text("SELECT * FROM act")).all()
                rows = conn.execute(sa.text("SELECT * FROM scene")).all()
            engine.dispose()
        return (
            {row.id: row.first_scene_id for row in acts},
            {row.id: (row.act_id, row.previous_scene_id) for row in rows},
        )

    def test_moved_middle_scene_is_bridged(self):
        # 1 -> 2 -> 3, then 2 moved to act 2
        _, scenes = self._upgrade({1: 1, 2: 2}, {1: (1, None), 2: (2, None), 3: (1, 2)})
        self.assertEqual((1, 1), scenes[3])

    def test_moved_first_scene_promotes_next(self):
        # 1 -> 2 -> 3, then 1 moved to act 2
        acts, scenes = self._upgrade(
            {1: 1, 2: None}, {1: (2, None), 2: (1, 1), 3: (1, 2)}
        )
        self.assertEqual({1: 2, 2: None}, acts)
        self.assertEqual((1, None), scenes[2])
        self.assertEqual((1, 2), scenes[3])

    def test_moved_only_scene_clears_first_scene(self):
        acts, _ = self._upgrade({1: 1, 2: None}, {1: (2, None)})
        self.assertIsNone(acts[1])

    def test_ambiguous_order_is_detached(self):
        # 1 -> 2 -> 3 -> 4 -> 5, then 2 and 4 moved to act 2
        with self.assertLogs("alembic.runtime.migration", "WARNING"):
            acts, scenes = self._upgrade(
                {1: 1, 2: None},
                {1: (1, None), 2: (2, None), 3: (1, 2), 4: (2, None), 5: (1, 4)},
            )
        self.assertEqual(1, acts[1])
        self.assertEqual((1, None), scenes[3])
        self.assertEqual((1, None), scenes[5])

    def test_second_unlinked_scene_is_not_guessed_past(self):
        # 1 -> 2 -> 3 -> 4, 1 moved to act 2, 2 unlinked, then 3 moved to act 2
        with self.assertLogs("alembic.runtime.migration", "WARNING"):
            acts, scenes = self._upgrade(
                {1: 1, 2: None},
                {1: (2, None), 2: (1, None), 3: (2, None), 4: (1, 3)},
            )
        self.assertIsNone(acts[1])
        self.assertEqual((1, None), scenes[4])

    def test_cleared_first_scene_with_scenes_left_is_logged(self):
        with self.assertLogs("alembic.runtime.migration", "WARNING"):
            acts, _ = self._upgrade({1: 1, 2: None}, {1: (2, None), 2: (1, None)})
        self.assertIsNone(acts[1])

    def test_valid_chains_are_untouched(self):
        first = {1: 1, 2: 3}
        data = {1: (1, None), 2: (1, 1), 3: (2, None), 4: (2, None)}
        self.assertEqual((first, data), self._upgrade(first, data))
