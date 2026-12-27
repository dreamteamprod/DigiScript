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
    name = next(f for f in os.listdir(VERSIONS_DIR) if f.startswith("3465364196ed"))
    spec = importlib.util.spec_from_file_location(
        "repair_forked_act_and_scene_chains", os.path.join(VERSIONS_DIR, name)
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRepairForkedChainsMigration(TestCase):
    def _upgrade(self, acts, scenes=None):
        """
        :param acts: ``{act_id: (show_id, previous_act_id, first_scene_id)}``
        :param scenes: ``{scene_id: (act_id, previous_scene_id)}``
        :returns: The same two mappings after the migration
        """
        module = _load_migration()
        with tempfile.TemporaryDirectory() as tmp:
            engine = sa.create_engine(f"sqlite:///{os.path.join(tmp, 'db.sqlite')}")
            with engine.begin() as conn:
                conn.execute(
                    sa.text("CREATE TABLE shows (id INTEGER PRIMARY KEY, name TEXT)")
                )
                conn.execute(sa.text("INSERT INTO shows VALUES (1, 'Show')"))
                conn.execute(
                    sa.text(
                        "CREATE TABLE act (id INTEGER PRIMARY KEY, show_id INTEGER, "
                        "name TEXT, first_scene_id INTEGER, previous_act_id INTEGER)"
                    )
                )
                conn.execute(
                    sa.text(
                        "CREATE TABLE scene (id INTEGER PRIMARY KEY, act_id INTEGER, "
                        "name TEXT, previous_scene_id INTEGER)"
                    )
                )
                for act_id, (show_id, previous, first) in acts.items():
                    conn.execute(
                        sa.text(
                            "INSERT INTO act VALUES (:a, :s, 'Act ' || :a, :f, :p)"
                        ),
                        {"a": act_id, "s": show_id, "f": first, "p": previous},
                    )
                for scene_id, (act_id, previous) in (scenes or {}).items():
                    conn.execute(
                        sa.text(
                            "INSERT INTO scene VALUES (:s, :a, 'Scene ' || :s, :p)"
                        ),
                        {"s": scene_id, "a": act_id, "p": previous},
                    )
                with Operations.context(MigrationContext.configure(conn)):
                    module.upgrade()
                act_rows = conn.execute(sa.text("SELECT * FROM act")).all()
                scene_rows = conn.execute(sa.text("SELECT * FROM scene")).all()
            engine.dispose()
        return (
            {
                row.id: (row.show_id, row.previous_act_id, row.first_scene_id)
                for row in act_rows
            },
            {row.id: (row.act_id, row.previous_scene_id) for row in scene_rows},
        )

    def _scene_links(self, scenes, first_scene=1):
        """Previous scene of each scene, for scenes which are all in one act."""
        _, result = self._upgrade(
            {1: (1, None, first_scene)},
            {scene_id: (1, previous) for scene_id, previous in scenes.items()},
        )
        return {scene_id: previous for scene_id, (_, previous) in result.items()}

    def test_fork_is_joined_branch_by_branch(self):
        # 1 is followed by 2 -> 4 and by 3 -> 5
        self.assertEqual(
            {1: None, 2: 1, 4: 2, 3: 4, 5: 3},
            self._scene_links({1: None, 2: 1, 3: 1, 4: 2, 5: 3}),
        )

    def test_nested_forks_are_joined(self):
        # 2 and 5 follow 1, then 3 and 4 both follow 2
        self.assertEqual(
            {1: None, 2: 1, 3: 2, 4: 3, 5: 4},
            self._scene_links({1: None, 2: 1, 3: 2, 4: 2, 5: 1}),
        )

    def test_unforked_chains_are_untouched(self):
        scenes = {1: None, 3: 1, 2: 3, 4: None, 5: 4}
        self.assertEqual(scenes, self._scene_links(scenes))

    def test_self_link_is_removed(self):
        self.assertEqual({1: None, 2: 1}, self._scene_links({1: 1, 2: 1}))

    def test_loop_is_left_and_logged(self):
        scenes = {1: 2, 2: 1, 3: 1}
        with self.assertLogs("alembic.runtime.migration", "WARNING") as logs:
            self.assertEqual(scenes, self._scene_links(scenes))
        self.assertIn("loops back on itself at 'Scene 1' (ID 1)", logs.output[0])

    def test_links_between_acts_are_removed(self):
        acts = {1: (1, None, 1), 2: (1, 1, 2)}
        # 3 and 4 in act 2 both follow a scene in act 1, and 5 doesn't exist
        _, scenes = self._upgrade(
            acts, {1: (1, None), 2: (2, None), 3: (2, 1), 4: (2, 1), 6: (1, 5)}
        )
        self.assertEqual((2, None), scenes[3])
        self.assertEqual((2, None), scenes[4])
        self.assertEqual((1, None), scenes[6])

    def test_first_scene_of_another_act_is_cleared(self):
        acts, _ = self._upgrade({1: (1, None, 1), 2: (1, 1, 1)}, {1: (1, None)})
        self.assertEqual((1, None, 1), acts[1])
        self.assertEqual((1, 1, None), acts[2])

    def test_forked_acts_are_joined(self):
        acts, _ = self._upgrade(
            {1: (1, None, None), 2: (1, 1, None), 3: (1, 1, None), 4: (1, 3, None)}
        )
        self.assertEqual([None, 1, 2, 3], [acts[act_id][1] for act_id in (1, 2, 3, 4)])

    def test_link_to_an_act_of_another_show_is_removed(self):
        acts, _ = self._upgrade({1: (1, None, None), 2: (2, 1, None)})
        self.assertIsNone(acts[2][1])

    def test_fork_is_logged_with_the_new_order(self):
        with self.assertLogs("alembic.runtime.migration", "WARNING") as logs:
            self._scene_links({1: None, 2: 1, 3: 1})
        self.assertIn(
            "Show 'Show', act 'Act 1' (ID 1): the order was forked and is now "
            "'Scene 1' (ID 1), 'Scene 2' (ID 2), 'Scene 3' (ID 3)",
            logs.output[0],
        )
