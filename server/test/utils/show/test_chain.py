"""Unit tests for the act and scene chain helpers."""

from dataclasses import dataclass
from unittest import TestCase

from utils.show.chain import MAX_ID, forms_loop, parse_optional_id, walk_chain


@dataclass(eq=False)
class Node:
    id: int
    link: "Node | None" = None
    reads: int = 0

    @property
    def neighbour(self):
        # A walk which never stops is synchronous, so fail rather than hang
        self.reads += 1
        if self.reads > 100:
            raise AssertionError("the chain walk did not stop")
        return self.link


def _looped() -> list[Node]:
    first, second = Node(1), Node(2)
    first.link, second.link = second, first
    return [first, second]


class TestParseOptionalId(TestCase):
    def test_accepts_integers_and_strings_of_them(self):
        for value, expected in ((5, 5), ("5", 5), (MAX_ID, MAX_ID)):
            self.assertEqual(expected, parse_optional_id(value))

    def test_empty_values_are_none(self):
        for value in (None, "", 0, "0"):
            self.assertIsNone(parse_optional_id(value))

    def test_rejects_other_values(self):
        for value in ("abc", True, 1.5, [1], {}, MAX_ID + 1, str(-MAX_ID - 1)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_optional_id(value)


class TestWalkChain(TestCase):
    def test_yields_each_entry_in_order(self):
        chain = Node(1, Node(2, Node(3)))
        self.assertEqual([1, 2, 3], [n.id for n in walk_chain(chain, "neighbour")])

    def test_stops_on_a_loop(self):
        walked = walk_chain(_looped()[0], "neighbour")
        self.assertEqual([1, 2], [n.id for n in walked])


class TestFormsLoop(TestCase):
    def test_valid_chain(self):
        self.assertFalse(forms_loop(3, Node(2, Node(1)), "neighbour"))

    def test_chain_reaching_the_entry(self):
        self.assertTrue(forms_loop(1, Node(2, Node(1)), "neighbour"))

    def test_loop_which_excludes_the_entry(self):
        self.assertTrue(forms_loop(3, _looped()[0], "neighbour"))
