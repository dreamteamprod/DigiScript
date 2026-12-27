from unittest import TestCase

from utils.script.line_order import find_order_problem


class TestFindOrderProblem(TestCase):
    """Lines are given as ``(line_id, previous_line_id, next_line_id, page)``."""

    def test_sound_orders(self):
        for name, lines in {
            "empty": [],
            "one page": [(1, None, 2, 1), (2, 1, None, 1)],
            "page missing": [(1, None, 2, 1), (2, 1, None, 3)],
            "line without a page": [
                (1, None, 2, 2),
                (2, 1, 3, None),
                (3, 2, None, 2),
            ],
        }.items():
            with self.subTest(name):
                self.assertIsNone(find_order_problem(lines))

    def test_broken_orders(self):
        for lines, problem in (
            (
                [(1, 2, 2, 1), (2, 1, 1, 1)],
                "no line is marked as the first line of the script",
            ),
            (
                [(1, None, 9, 1)],
                "the line order loops or breaks on page 1",
            ),
            (
                [(1, None, None, 1), (2, None, None, 2)],
                "2 lines are marked as the first line of the script (on pages: 1, 2)",
            ),
            (
                [(1, None, 2, 1), (2, 1, 1, 1)],
                "the line order loops or breaks on page 1",
            ),
            (
                [(1, None, 2, 1), (2, None, None, 1), (3, 2, None, 1)],
                "2 lines are marked as the first line of the script (on pages: 1)",
            ),
            (
                [(1, None, 2, 1), (2, 3, None, 2), (3, 1, None, 2)],
                "the lines on page 2 are not linked both ways",
            ),
            (
                [(1, None, None, 1), (2, 1, None, 3)],
                "1 lines are cut off from the rest of the script (on pages: 3)",
            ),
            (
                [(1, None, 2, 2), (2, 1, None, 1)],
                "a line on page 1 comes after a line on page 2",
            ),
        ):
            with self.subTest(problem):
                self.assertEqual(problem, find_order_problem(lines))
