import importlib.util
import os
import tempfile
from unittest import TestCase

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from utils.script.line_order import find_order_problem


VERSIONS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "alembic_config", "versions"
)


def _load_migration():
    name = next(f for f in os.listdir(VERSIONS_DIR) if f.startswith("891bdeaab5bc"))
    spec = importlib.util.spec_from_file_location(
        "repair_script_line_order", os.path.join(VERSIONS_DIR, name)
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRepairScriptLineOrderMigration(TestCase):
    def _upgrade(self, lines, second_revision=None):
        """
        :param lines: ``{line_id: (page, previous_line_id, next_line_id)}``
        :param second_revision: The same for a second revision sharing those lines.
            The results are still those of the first.
        :returns: The same mapping after the migration, and whether the revision
            still has a compiled script
        """
        module = _load_migration()
        with tempfile.TemporaryDirectory() as tmp:
            engine = sa.create_engine(f"sqlite:///{os.path.join(tmp, 'db.sqlite')}")
            with engine.begin() as conn:
                for statement in (
                    "CREATE TABLE shows (id INTEGER PRIMARY KEY, name TEXT)",
                    "CREATE TABLE script (id INTEGER PRIMARY KEY, show_id INTEGER)",
                    "CREATE TABLE script_revisions (id INTEGER PRIMARY KEY, "
                    "script_id INTEGER, revision INTEGER)",
                    "CREATE TABLE script_lines (id INTEGER PRIMARY KEY, page INTEGER)",
                    "CREATE TABLE script_line_revision_association ("
                    "revision_id INTEGER, line_id INTEGER, next_line_id INTEGER, "
                    "previous_line_id INTEGER, PRIMARY KEY (revision_id, line_id))",
                    "CREATE TABLE compiled_scripts (revision_id INTEGER PRIMARY KEY)",
                    "INSERT INTO shows VALUES (1, 'Show')",
                    "INSERT INTO script VALUES (1, 1)",
                    "INSERT INTO script_revisions VALUES (1, 1, 3)",
                    "INSERT INTO compiled_scripts VALUES (1)",
                ):
                    conn.execute(sa.text(statement))
                for line_id, (page, previous, next_) in lines.items():
                    conn.execute(
                        sa.text("INSERT INTO script_lines VALUES (:i, :p)"),
                        {"i": line_id, "p": page},
                    )
                    conn.execute(
                        sa.text(
                            "INSERT INTO script_line_revision_association "
                            "VALUES (1, :i, :n, :p)"
                        ),
                        {"i": line_id, "n": next_, "p": previous},
                    )
                if second_revision:
                    conn.execute(
                        sa.text("INSERT INTO script_revisions VALUES (2, 1, 4)")
                    )
                    conn.execute(sa.text("INSERT INTO compiled_scripts VALUES (2)"))
                    for line_id, (_, previous, next_) in second_revision.items():
                        conn.execute(
                            sa.text(
                                "INSERT INTO script_line_revision_association "
                                "VALUES (2, :i, :n, :p)"
                            ),
                            {"i": line_id, "n": next_, "p": previous},
                        )
                with Operations.context(MigrationContext.configure(conn)):
                    module.upgrade()
                rows = conn.execute(
                    sa.text(
                        "SELECT a.line_id, l.page, a.previous_line_id, a.next_line_id "
                        "FROM script_line_revision_association a "
                        "JOIN script_lines l ON l.id = a.line_id "
                        "WHERE a.revision_id = 1"
                    )
                ).all()
                compiled = conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM compiled_scripts WHERE revision_id = 1"
                    )
                ).scalar()
            engine.dispose()
        return {r[0]: (r[1], r[2], r[3]) for r in rows}, bool(compiled)

    def _assert_repaired(self, lines, order):
        repaired, compiled = self._upgrade(lines)

        expected = {
            line_id: (
                lines[line_id][0],
                order[i - 1] if i else None,
                order[i + 1] if i + 1 < len(order) else None,
            )
            for i, line_id in enumerate(order)
        }
        self.assertEqual(expected, repaired)
        # The migration and the runtime check have to agree on what is sound
        self.assertIsNone(
            find_order_problem(
                (line_id, previous, next_, page)
                for line_id, (page, previous, next_) in repaired.items()
            )
        )
        self.assertFalse(compiled, "A compiled copy of the old order is stale")

    def _assert_reported(self, lines, pages):
        with self.assertLogs("alembic.runtime.migration", "WARNING") as logs:
            repaired, compiled = self._upgrade(lines)

        self.assertEqual(lines, repaired)
        self.assertTrue(compiled)
        self.assertEqual(1, len(logs.output))
        self.assertIn(f"Show 'Show', script revision 3 (pages {pages})", logs.output[0])

    def test_sound_revision_is_untouched(self):
        lines = {1: (1, None, 2), 2: (2, 1, None)}

        repaired, compiled = self._upgrade(lines)

        self.assertEqual(lines, repaired)
        self.assertTrue(compiled)

    def test_compiled_script_is_dropped_when_a_page_is_missing(self):
        """Compiling stored the pages after an emptied one as empty, or failed
        and left an older copy (#1677)."""
        for name, pages in {"first": (2, 3), "middle": (1, 3)}.items():
            with self.subTest(name):
                lines = {1: (pages[0], None, 2), 2: (pages[1], 1, None)}

                repaired, compiled = self._upgrade(lines)

                self.assertEqual(lines, repaired)
                self.assertFalse(compiled)

    def test_first_line_replaced_by_a_draft_save(self):
        """The #1707 shape: the new first line still points at its successor."""
        self._assert_repaired(
            {4: (1, None, 2), 2: (1, None, 3), 3: (1, 2, None)}, [4, 2, 3]
        )

    def test_replaced_first_line_whose_successor_was_edited_later(self):
        """The successor then has a higher id than the line before it."""
        self._assert_repaired(
            {4: (1, None, 5), 5: (1, None, 3), 3: (1, 5, None)}, [4, 5, 3]
        )

    def test_first_page_posted_again_after_being_emptied(self):
        self._assert_repaired(
            {3: (1, None, 4), 4: (1, 3, None), 1: (2, None, 2), 2: (3, 1, None)},
            [3, 4, 1, 2],
        )

    def test_unlinked_lines_on_different_pages(self):
        self._assert_repaired({2: (2, None, None), 1: (1, None, None)}, [1, 2])

    def test_two_unlinked_lines_on_one_page(self):
        self._assert_reported({1: (1, None, None), 2: (1, None, None)}, "1")

    def test_pages_going_backwards(self):
        self._assert_reported({1: (1, None, 2), 2: (2, 1, 3), 3: (1, 2, None)}, "1, 2")

    def test_two_lines_leading_to_the_same_line(self):
        self._assert_reported(
            {1: (1, None, 3), 2: (1, None, 3), 3: (2, 2, None)}, "1, 2"
        )

    def test_loop(self):
        self._assert_reported({1: (1, 2, 2), 2: (1, 1, 1)}, "1")

    def test_unlinked_line_with_no_page(self):
        self._assert_reported({1: (None, None, None), 2: (1, None, None)}, "1")

    def test_overlapping_runs(self):
        for name, lines in {
            "one inside another": {
                1: (1, None, 2),
                2: (3, 1, None),
                3: (2, None, None),
            },
            "sharing a boundary page": {
                1: (1, None, 2),
                2: (2, 1, None),
                3: (2, None, None),
            },
        }.items():
            with self.subTest(name):
                pages = "1, 2, 3" if name == "one inside another" else "1, 2"
                self._assert_reported(lines, pages)

    def test_another_revision_sharing_the_lines_is_untouched(self):
        # Revision 1 is sound; revision 2 shares its lines and has two first lines
        other = {1: (1, None, None), 3: (2, None, None)}
        sound = {1: (1, None, 2), 2: (1, 1, 3), 3: (2, 2, None)}

        repaired, compiled = self._upgrade(sound, other)

        self.assertEqual(sound, repaired)
        self.assertTrue(compiled)

    def test_repair_reads_only_its_own_revision(self):
        broken = {1: (1, None, None), 2: (2, None, None)}
        other = {1: (1, 2, None), 2: (2, None, 1)}

        repaired, _ = self._upgrade(broken, other)

        self.assertEqual({1: (1, None, 2), 2: (2, 1, None)}, repaired)
