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
    name = next(f for f in os.listdir(VERSIONS_DIR) if f.startswith("07ff1be0fc5d"))
    spec = importlib.util.spec_from_file_location(
        "align_script_line_acts_with_scenes", os.path.join(VERSIONS_DIR, name)
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TABLES = (
    "CREATE TABLE shows (id INTEGER PRIMARY KEY, name TEXT)",
    "CREATE TABLE scene (id INTEGER PRIMARY KEY, act_id INTEGER, name TEXT, "
    "show_id INTEGER)",
    "CREATE TABLE script_lines (id INTEGER PRIMARY KEY, act_id INTEGER, "
    "scene_id INTEGER)",
    "CREATE TABLE script_line_revision_association (revision_id INTEGER, "
    "line_id INTEGER)",
    "CREATE TABLE compiled_scripts (revision_id INTEGER PRIMARY KEY)",
)


class TestAlignScriptLineActsMigration(TestCase):
    def _upgrade(self, lines, revisions):
        """
        Run the migration on three scenes, 1 in act 1, 2 in act 2 and 3 in no act.

        :param lines: ``{line_id: (act_id, scene_id)}``
        :param revisions: ``{revision_id: [line_id]}``, each with a compiled script
        :returns: The lines, and the revisions which still have a compiled script
        """
        module = _load_migration()
        with tempfile.TemporaryDirectory() as tmp:
            engine = sa.create_engine(f"sqlite:///{os.path.join(tmp, 'db.sqlite')}")
            with engine.begin() as conn:
                for table in TABLES:
                    conn.execute(sa.text(table))
                conn.execute(sa.text("INSERT INTO shows VALUES (1, 'Show')"))
                conn.execute(
                    sa.text(
                        "INSERT INTO scene VALUES (1, 1, 'One', 1), (2, 2, 'Two', 1), "
                        "(3, NULL, 'Three', 1)"
                    )
                )
                for line_id, (act_id, scene_id) in lines.items():
                    conn.execute(
                        sa.text("INSERT INTO script_lines VALUES (:l, :a, :s)"),
                        {"l": line_id, "a": act_id, "s": scene_id},
                    )
                for revision_id, line_ids in revisions.items():
                    conn.execute(
                        sa.text("INSERT INTO compiled_scripts VALUES (:r)"),
                        {"r": revision_id},
                    )
                    for line_id in line_ids:
                        conn.execute(
                            sa.text(
                                "INSERT INTO script_line_revision_association "
                                "VALUES (:r, :l)"
                            ),
                            {"r": revision_id, "l": line_id},
                        )
                with Operations.context(MigrationContext.configure(conn)):
                    module.upgrade()
                rows = conn.execute(sa.text("SELECT * FROM script_lines")).all()
                compiled = conn.execute(
                    sa.text("SELECT revision_id FROM compiled_scripts")
                ).all()
            engine.dispose()
        return (
            {row.id: (row.act_id, row.scene_id) for row in rows},
            sorted(row.revision_id for row in compiled),
        )

    def test_lines_take_the_act_of_their_scene(self):
        lines, _ = self._upgrade({1: (1, 2), 2: (None, 1), 3: (2, 2)}, {})
        self.assertEqual({1: (2, 2), 2: (1, 1), 3: (2, 2)}, lines)

    def test_lines_without_a_scene_are_left_alone(self):
        lines, _ = self._upgrade({1: (1, None)}, {})
        self.assertEqual({1: (1, None)}, lines)

    def test_lines_of_a_scene_without_an_act_keep_theirs(self):
        lines, _ = self._upgrade({1: (1, 3)}, {})
        self.assertEqual({1: (1, 3)}, lines)

    def test_only_compiled_scripts_of_changed_revisions_are_dropped(self):
        # Revisions 1 and 2 share the moved line
        _, compiled = self._upgrade({1: (1, 2), 2: (1, 1)}, {1: [1, 2], 2: [1], 3: [2]})
        self.assertEqual([3], compiled)

    def test_changes_are_logged_by_name(self):
        with self.assertLogs("alembic.runtime.migration", "WARNING") as logs:
            self._upgrade({1: (1, 2), 2: (1, 2)}, {})
        self.assertIn(
            "Show 'Show', scene 'Two' (ID 2): moved 2 script line(s)", logs.output[0]
        )
