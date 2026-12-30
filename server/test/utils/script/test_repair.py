import random

from sqlalchemy import select

from models.script import (
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptLineType,
)
from test.conftest import DigiScriptTestCase
from test.utils.script.test_readiness import seed_revision
from utils.script.line_order import find_order_problem
from utils.script.readiness import describe, pages_to_save, revision_problems
from utils.script.repair import (
    line_links,
    order_page,
    page_breaks,
    relink_page,
    shown_pages,
)


class TestOrderPage(DigiScriptTestCase):
    def _order(self, spec, page=1):
        with self._app.get_db().sessionmaker() as session:
            revision_id, ids = seed_revision(session, spec)
            lines = line_links(session, revision_id)
            order = order_page(lines, shown_pages(lines), page)
            breaks = page_breaks(lines, order)
        return [ids.index(line_id) for line_id in order], breaks

    def test_backward_links_fill_in_for_missing_forward_ones(self):
        order, breaks = self._order([(1, 2, None), (1, None, 2), (1, 1, None)])
        self.assertEqual([1, 2, 0], order)
        self.assertEqual([], breaks)

    def test_break_between_runs(self):
        order, breaks = self._order(
            [(1, None, 1), (1, 0, None), (1, None, 3), (1, 2, None)]
        )
        self.assertEqual([0, 1, 2, 3], order)
        self.assertEqual([2], breaks)

    def test_run_leading_to_a_later_page_comes_last(self):
        order, breaks = self._order([(1, None, 2), (1, None, None), (2, 0, None)])
        self.assertEqual([1, 0], order)
        self.assertEqual([1], breaks)

    def test_loop_loses_no_lines(self):
        order, _ = self._order([(1, 2, 1), (1, 0, 2), (1, 1, 0)])
        self.assertEqual([0, 1, 2], sorted(order))


class TestRelinkPage(DigiScriptTestCase):
    """Saving each page named by the problems puts any damaged script right."""

    def _save_page(self, session, revision_id, page, rng):
        """Save a page as a user might: reorder it, and delete or add lines."""
        lines = line_links(session, revision_id)
        order = order_page(lines, shown_pages(lines), page)
        associations = [
            session.get(ScriptLineRevisionAssociation, (revision_id, line_id))
            for line_id in order
        ]
        rng.shuffle(associations)
        removed = {}
        if associations and rng.random() < 0.3:
            association = associations.pop()
            removed[association.line_id] = None
            session.delete(association)
        if rng.random() < 0.3:
            line = ScriptLine(page=page, line_type=ScriptLineType.DIALOGUE)
            session.add(line)
            session.flush()
            added = ScriptLineRevisionAssociation(
                revision_id=revision_id, line_id=line.id
            )
            session.add(added)
            session.flush()
            associations.insert(rng.randint(0, len(associations)), added)
        for association in associations:
            association.line.page = page
        relink_page(session, revision_id, page, associations, removed)
        session.commit()
        return [association.line_id for association in associations]

    def test_random_damage(self):
        rng = random.Random(1803)
        for case in range(400):
            count = rng.randint(2, 9)
            numbers = sorted(rng.randint(1, 4) for _ in range(count))
            spec = []
            for index, number in enumerate(numbers):
                spec.append(
                    [
                        number,
                        index - 1 if index else None,
                        index + 1 if index + 1 < count else None,
                    ]
                )
            for _ in range(rng.randint(1, 5)):
                spec[rng.randrange(count)][rng.choice([1, 2])] = rng.choice(
                    [None, *range(count)]
                )
            if rng.random() < 0.3:
                spec[rng.randrange(count)][0] = None

            with self.subTest(case=case), self._app.get_db().sessionmaker() as session:
                revision_id, _ = seed_revision(session, spec)
                expected = set(line_links(session, revision_id))
                problems = revision_problems(session, [revision_id])[revision_id]
                saves = 0
                while problems and saves < 20:
                    for page in pages_to_save(problems):
                        before = set(line_links(session, revision_id))
                        saved = self._save_page(session, revision_id, page, rng)
                        after = set(line_links(session, revision_id))
                        expected = (expected - (before - after)) | set(saved)
                        saves += 1
                    problems = revision_problems(session, [revision_id])[revision_id]

                self.assertEqual([], problems, describe(problems))
                lines = line_links(session, revision_id)
                self.assertIsNone(find_order_problem(lines.values()))
                self.assertEqual(expected, set(lines))

    def test_saved_order_is_kept(self):
        with self._app.get_db().sessionmaker() as session:
            revision_id, ids = seed_revision(
                session, [(1, None, None), (1, None, None), (2, None, None)]
            )
            associations = [
                session.get(ScriptLineRevisionAssociation, (revision_id, ids[i]))
                for i in (1, 0)
            ]
            relink_page(session, revision_id, 1, associations, {})
            session.commit()

            rows = session.scalars(
                select(ScriptLineRevisionAssociation.next_line_id)
                .where(ScriptLineRevisionAssociation.line_id.in_(ids[:2]))
                .order_by(ScriptLineRevisionAssociation.line_id)
            ).all()
            self.assertEqual([ids[2], ids[0]], rows)
