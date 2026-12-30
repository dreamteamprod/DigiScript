from sqlalchemy import text

from models.script import (
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
    ScriptLineType,
)
from registry.schema import get_registry
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import create_show_script_revision
from utils.script.line_order import find_order_problem
from utils.script.readiness import describe, pages_to_save, revision_problems
from utils.script.repair import line_links


def seed_revision(session, spec):
    """Store lines given as ``(page, previous index, next index)``.

    :returns: ``(revision_id, line_ids)``.
    """
    _, _, revision = create_show_script_revision(session)
    lines = [
        ScriptLine(page=page, line_type=ScriptLineType.DIALOGUE) for page, _, _ in spec
    ]
    session.add_all(lines)
    session.flush()
    associations = [
        ScriptLineRevisionAssociation(revision_id=revision.id, line_id=line.id)
        for line in lines
    ]
    session.add_all(associations)
    session.flush()
    for association, (_, previous, following) in zip(associations, spec):
        association.previous_line_id = None if previous is None else lines[previous].id
        association.next_line_id = None if following is None else lines[following].id
    session.commit()
    return revision.id, [line.id for line in lines]


class TestRevisionProblems(DigiScriptTestCase):
    def _problems(self, spec):
        with self._app.get_db().sessionmaker() as session:
            revision_id, _ = seed_revision(session, spec)
            problems = revision_problems(session, [revision_id])[revision_id]
            session.rollback()
        return problems

    def _assert_pages(self, spec, pages):
        with self._app.get_db().sessionmaker() as session:
            revision_id, _ = seed_revision(session, spec)
            problems = revision_problems(session, [revision_id])[revision_id]
            self.assertEqual(pages, pages_to_save(problems), describe(problems))

    def test_sound_revisions(self):
        with self._app.get_db().sessionmaker() as session:
            empty, _ = seed_revision(session, [])
            self.assertEqual([], revision_problems(session, [empty])[empty])

    def test_sound_with_an_empty_page(self):
        self._assert_pages([(1, None, 1), (3, 0, None)], [])

    def test_two_first_lines_on_different_pages(self):
        self._assert_pages([(1, None, None), (2, None, None)], [1, 2])

    def test_two_first_lines_on_one_page(self):
        self._assert_pages([(1, None, None), (1, None, None)], [1])

    def test_loop(self):
        self._assert_pages([(1, None, 1), (1, 0, 0)], [1])

    def test_line_with_no_page(self):
        spec = [(1, None, 1), (None, 0, 2), (1, 1, None)]
        self._assert_pages(spec, [1])

    def test_pages_going_backwards(self):
        self._assert_pages([(1, None, 1), (2, 0, 2), (1, 1, None)], [1, 2])

    def test_one_way_link_between_pages(self):
        spec = [(1, None, 1), (1, 0, 2), (2, None, None)]
        self._assert_pages(spec, [1, 2])

    def test_one_way_link_inside_a_page(self):
        self._assert_pages([(1, None, 1), (1, None, None)], [1])

    def test_ready_matches_the_line_order_rules(self):
        spec = [(1, None, 1), (1, 0, 2), (2, 1, None)]
        with self._app.get_db().sessionmaker() as session:
            revision_id, _ = seed_revision(session, spec)
            self.assertEqual([], revision_problems(session, [revision_id])[revision_id])
            links = line_links(session, revision_id).values()
            self.assertIsNone(find_order_problem(links))

    def test_stored_values_match_what_a_page_read_accepts(self):
        """Readiness must refuse exactly the values the line schema can't dump."""
        schema = get_registry().get_schema_by_model(ScriptLine)()
        for name, statement, readable in (
            ("null part_index", "UPDATE script_line_parts SET part_index=NULL", True),
            ("text part_index", "UPDATE script_line_parts SET part_index='zz'", False),
            ("blob text", "UPDATE script_line_parts SET line_text=x'ff00'", False),
            ("unknown line_type", "UPDATE script_lines SET line_type=99", False),
            ("text page", "UPDATE script_lines SET page='abc'", False),
        ):
            with self.subTest(name), self._app.get_db().sessionmaker() as session:
                revision_id, (line_id,) = seed_revision(session, [(1, None, None)])
                session.add(ScriptLinePart(line_id=line_id, part_index=0))
                session.commit()
                session.execute(
                    text(
                        f"{statement} WHERE "
                        + ("line_id" if "parts" in statement else "id")
                        + f"={line_id}"
                    )
                )
                session.commit()

                problems = revision_problems(session, [revision_id])[revision_id]
                self.assertEqual(readable, not problems)
                self.assertEqual(
                    readable, not any(p.fixable is False for p in problems)
                )
                try:
                    schema.dump(session.get(ScriptLine, line_id))
                    dumped = True
                except ValueError:
                    dumped = False
                self.assertEqual(readable, dumped)
                session.rollback()
