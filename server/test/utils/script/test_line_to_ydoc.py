"""Tests for ScriptLine → Y.Doc conversion (build_ydoc).

Tests the Phase B (CPU-bound) conversion that takes plain dict data
and produces a pycrdt Y.Doc. No database needed — uses synthetic data.
"""

import base64
from unittest.mock import patch

import pycrdt
import pytest

from utils.script.line_to_ydoc import (
    _fill_line_map,
    backfill_uids,
    build_ydoc,
    ensure_trailing_page,
    fold_unusable_pages,
    numeric_page_keys,
)


def _make_line_data(
    line_id,
    next_line_id=None,
    previous_line_id=None,
    page=1,
    act_id=1,
    scene_id=1,
    line_type=1,
    stage_direction_style_id=None,
    parts=None,
):
    """Helper to build a single line data dict matching fetch_script_line_data output."""
    if parts is None:
        parts = [
            {
                "id": line_id * 10,
                "part_index": 0,
                "character_id": 1,
                "character_group_id": None,
                "line_text": f"Line {line_id} text",
            }
        ]
    return {
        "line_id": line_id,
        "next_line_id": next_line_id,
        "previous_line_id": previous_line_id,
        "line": {
            "id": line_id,
            "act_id": act_id,
            "scene_id": scene_id,
            "page": page,
            "line_type": line_type,
            "stage_direction_style_id": stage_direction_style_id,
            "line_parts": parts,
        },
    }


def _page_ids(doc):
    """The line ids on each page of a built doc."""
    pages = doc.get("pages", type=pycrdt.Map)
    return {key: [line["_id"] for line in pages[key]] for key in pages.keys()}


class TestBuildYdocEmpty:
    def test_empty_script_has_a_single_empty_page_one(self):
        doc = build_ydoc([], revision_id=42)

        meta = doc.get("meta", type=pycrdt.Map)
        pages = doc.get("pages", type=pycrdt.Map)

        assert meta["revision_id"] == 42
        # Clients never create pages, so even an empty script needs page 1 to exist.
        assert list(pages.keys()) == ["1"]
        assert len(pages["1"]) == 0

    def test_empty_script_has_deleted_line_ids_array(self):
        doc = build_ydoc([], revision_id=1)
        deleted = doc.get("deleted_line_ids", type=pycrdt.Array)
        assert len(deleted) == 0


class TestBuildYdocSingleLine:
    def test_single_line_creates_one_page(self):
        data = [_make_line_data(line_id=1, page=1)]
        doc = build_ydoc(data, revision_id=10)

        pages = doc.get("pages", type=pycrdt.Map)
        assert "1" in pages
        page_lines = pages["1"]
        assert len(page_lines) == 1

    def test_single_line_has_correct_fields(self):
        data = [
            _make_line_data(
                line_id=5,
                page=2,
                act_id=3,
                scene_id=4,
                line_type=2,
                stage_direction_style_id=7,
            )
        ]
        doc = build_ydoc(data, revision_id=1)

        pages = doc.get("pages", type=pycrdt.Map)
        line = pages["2"][0]

        assert line["_id"] == "5"
        assert line["act_id"] == 3
        assert line["scene_id"] == 4
        assert line["line_type"] == 2
        assert line["stage_direction_style_id"] == 7


class TestBuildYdocLinkedList:
    def test_three_lines_on_same_page_in_order(self):
        """Lines are linked: 1 → 2 → 3, all on page 1."""
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None, page=1),
            _make_line_data(line_id=2, next_line_id=3, previous_line_id=1, page=1),
            _make_line_data(line_id=3, next_line_id=None, previous_line_id=2, page=1),
        ]
        doc = build_ydoc(data, revision_id=1)

        pages = doc.get("pages", type=pycrdt.Map)
        page_lines = pages["1"]
        assert len(page_lines) == 3
        assert page_lines[0]["_id"] == "1"
        assert page_lines[1]["_id"] == "2"
        assert page_lines[2]["_id"] == "3"

    def test_lines_across_two_pages(self):
        """Lines span two pages: 1,2 on page 1; 3 on page 2."""
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None, page=1),
            _make_line_data(line_id=2, next_line_id=3, previous_line_id=1, page=1),
            _make_line_data(line_id=3, next_line_id=None, previous_line_id=2, page=2),
        ]
        doc = build_ydoc(data, revision_id=1)

        pages = doc.get("pages", type=pycrdt.Map)
        assert len(pages["1"]) == 2
        assert len(pages["2"]) == 1
        assert pages["2"][0]["_id"] == "3"

    def test_unordered_input_still_traverses_correctly(self):
        """Input order doesn't matter — linked list is traversed by next_line_id."""
        data = [
            _make_line_data(line_id=3, next_line_id=None, previous_line_id=2, page=1),
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None, page=1),
            _make_line_data(line_id=2, next_line_id=3, previous_line_id=1, page=1),
        ]
        doc = build_ydoc(data, revision_id=1)

        pages = doc.get("pages", type=pycrdt.Map)
        ids = [pages["1"][i]["_id"] for i in range(3)]
        assert ids == ["1", "2", "3"]


class TestBuildYdocLineParts:
    def test_line_with_multiple_parts(self):
        parts = [
            {
                "id": 10,
                "part_index": 0,
                "character_id": 1,
                "character_group_id": None,
                "line_text": "Hello",
            },
            {
                "id": 11,
                "part_index": 1,
                "character_id": 2,
                "character_group_id": None,
                "line_text": " World",
            },
        ]
        data = [_make_line_data(line_id=1, page=1, parts=parts)]
        doc = build_ydoc(data, revision_id=1)

        pages = doc.get("pages", type=pycrdt.Map)
        line_parts = pages["1"][0]["parts"]
        assert len(line_parts) == 2
        assert str(line_parts[0]["line_text"]) == "Hello"
        assert str(line_parts[1]["line_text"]) == " World"
        assert line_parts[0]["character_id"] == 1
        assert line_parts[1]["character_id"] == 2

    def test_line_text_is_ytext_type(self):
        data = [_make_line_data(line_id=1, page=1)]
        doc = build_ydoc(data, revision_id=1)

        pages = doc.get("pages", type=pycrdt.Map)
        line_text = pages["1"][0]["parts"][0]["line_text"]
        assert isinstance(line_text, pycrdt.Text)


class TestBuildYdocNullHandling:
    @pytest.mark.parametrize("page", [None, 0, -2])
    def test_leading_line_without_a_usable_page_goes_on_page_one(self, page):
        data = [
            _make_line_data(line_id=1, page=page, next_line_id=2),
            _make_line_data(line_id=2, page=1, previous_line_id=1),
        ]
        doc = build_ydoc(data, revision_id=1)

        assert _page_ids(doc) == {"1": ["1", "2"], "2": []}

    @pytest.mark.parametrize("page", [None, 0, -2])
    def test_line_without_a_usable_page_joins_the_previous_lines_page(self, page):
        data = [
            _make_line_data(line_id=1, page=1, next_line_id=2),
            _make_line_data(line_id=2, page=2, previous_line_id=1, next_line_id=3),
            _make_line_data(line_id=3, page=page, previous_line_id=2, next_line_id=4),
            _make_line_data(line_id=4, page=2, previous_line_id=3),
        ]
        doc = build_ydoc(data, revision_id=1)

        assert _page_ids(doc) == {"1": ["1"], "2": ["2", "3", "4"], "3": []}

    def test_null_act_id_becomes_zero(self):
        data = [_make_line_data(line_id=1, act_id=None)]
        doc = build_ydoc(data, revision_id=1)

        pages = doc.get("pages", type=pycrdt.Map)
        assert pages["1"][0]["act_id"] == 0


class TestBase64RoundTrip:
    """Test that Y.Doc updates survive base64 encoding/decoding."""

    def test_full_state_base64_round_trip(self):
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None, page=1),
            _make_line_data(line_id=2, next_line_id=None, previous_line_id=1, page=1),
        ]
        doc = build_ydoc(data, revision_id=99)

        # Encode to base64 (simulating WebSocket transport)
        state = doc.get_update()
        encoded = base64.b64encode(state).decode("ascii")

        # Decode and apply to fresh doc
        decoded = base64.b64decode(encoded)
        doc2 = pycrdt.Doc()
        doc2.get("meta", type=pycrdt.Map)
        doc2.get("pages", type=pycrdt.Map)
        doc2.get("deleted_line_ids", type=pycrdt.Array)
        doc2.apply_update(decoded)

        pages = doc2.get("pages", type=pycrdt.Map)
        assert pages["1"][0]["_id"] == "1"
        assert pages["1"][1]["_id"] == "2"
        assert doc2.get("meta", type=pycrdt.Map)["revision_id"] == 99

    def test_incremental_update_base64_round_trip(self):
        doc = build_ydoc([], revision_id=1)
        meta = doc.get("meta", type=pycrdt.Map)

        # Capture an incremental update
        updates = []
        sub = doc.observe(lambda e: updates.append(e.update))
        meta["last_saved_at"] = "2026-01-01T00:00:00Z"
        del sub

        assert len(updates) == 1
        encoded = base64.b64encode(updates[0]).decode("ascii")
        decoded = base64.b64decode(encoded)

        # Apply to a fresh synced doc
        doc2 = pycrdt.Doc()
        doc2.get("meta", type=pycrdt.Map)
        doc2.apply_update(doc.get_update())
        doc2.apply_update(decoded)

        meta2 = doc2.get("meta", type=pycrdt.Map)
        assert meta2["last_saved_at"] == "2026-01-01T00:00:00Z"


class TestBuildYdocBrokenChain:
    """Regression tests documenting build_ydoc traversal behaviour when the
    linked list has broken pointers.

    build_ydoc stops at the first missing pointer and omits all lines after
    the break.  These tests document this known behaviour so that any future
    change that silently skips broken pointers is detected.

    The Alembic migration c2f8d4a6e0b3 repairs all existing broken chains so
    that build_ydoc always receives a consistent linked list in production.
    """

    def test_broken_next_link_stops_traversal(self):
        """build_ydoc stops at a broken next_line_id and omits trailing lines."""
        # Line 1 → next=2, Line 2 → next=999 (missing), Line 3 has no link to it
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None, page=1),
            _make_line_data(
                line_id=2, next_line_id=999, previous_line_id=1, page=1
            ),  # broken pointer
            _make_line_data(line_id=3, next_line_id=None, previous_line_id=2, page=1),
        ]
        doc = build_ydoc(data, revision_id=1)
        pages = doc.get("pages", type=pycrdt.Map)
        page_lines = pages["1"]
        # Line 3 is unreachable — traversal halts when next_line_id=999 is not found
        assert len(page_lines) == 2
        assert page_lines[0]["_id"] == "1"
        assert page_lines[1]["_id"] == "2"

    def test_dangling_next_pointer_logs_warning(self):
        data = [
            _make_line_data(line_id=1, next_line_id=999, previous_line_id=None),
        ]
        with patch("utils.script.line_to_ydoc.get_logger") as mock_get_logger:
            build_ydoc(data, revision_id=7)

        warning = mock_get_logger.return_value.warning.call_args[0][0]
        assert "dangling next_line_id=999" in warning
        assert "revision 7" in warning

    def test_cycle_stops_traversal_and_logs_warning(self):
        """A pointer cycle must not loop forever; each line appears once."""
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None),
            _make_line_data(line_id=2, next_line_id=1, previous_line_id=1),
        ]
        with patch("utils.script.line_to_ydoc.get_logger") as mock_get_logger:
            doc = build_ydoc(data, revision_id=7)

        pages = doc.get("pages", type=pycrdt.Map)
        assert [line["_id"] for line in pages["1"]] == ["1", "2"]
        warning = mock_get_logger.return_value.warning.call_args[0][0]
        assert "cycle detected" in warning
        assert "line_id=1" in warning

    def test_no_head_line_builds_only_the_empty_trailing_page(self):
        """With no line lacking a previous_line_id there is nowhere to start."""
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=2),
            _make_line_data(line_id=2, next_line_id=1, previous_line_id=1),
        ]
        doc = build_ydoc(data, revision_id=1)

        pages = doc.get("pages", type=pycrdt.Map)
        assert numeric_page_keys(pages) == ["1"]
        assert len(pages["1"]) == 0

    def test_broken_cross_page_link_stops_traversal(self):
        """Pages after a broken cross-page pointer are entirely absent from Y.Doc."""
        # Page 1 has 2 lines; page 2's bridge line has prev_id pointing to a missing line
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None, page=1),
            _make_line_data(
                line_id=2, next_line_id=999, previous_line_id=1, page=1
            ),  # broken: next is missing
            _make_line_data(
                line_id=3, next_line_id=None, previous_line_id=2, page=2
            ),  # page 2 unreachable
        ]
        doc = build_ydoc(data, revision_id=1)
        pages = doc.get("pages", type=pycrdt.Map)
        assert "1" in pages
        # Page 2's lines are absent because its bridge line is unreachable from the
        # head — the only page 2 is the empty trailing page every doc ends with.
        assert len(pages["2"]) == 0
        assert "3" not in pages

    def test_complete_chain_reaches_all_lines(self):
        """When all pointers are intact, all lines across all pages are included."""
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None, page=1),
            _make_line_data(line_id=2, next_line_id=3, previous_line_id=1, page=1),
            _make_line_data(line_id=3, next_line_id=None, previous_line_id=2, page=2),
        ]
        doc = build_ydoc(data, revision_id=1)
        pages = doc.get("pages", type=pycrdt.Map)
        assert len(pages["1"]) == 2
        assert "2" in pages
        assert len(pages["2"]) == 1


class TestCrdtConvergence:
    """Test that concurrent edits on separate Y.Doc instances converge."""

    def test_concurrent_text_edits_converge(self):
        """Two docs edit different fields on the same line → both changes present."""
        data = [_make_line_data(line_id=1, page=1)]
        doc1 = build_ydoc(data, revision_id=1)

        # Sync doc1 → doc2
        doc2 = pycrdt.Doc()
        doc2.get("pages", type=pycrdt.Map)
        doc2.get("meta", type=pycrdt.Map)
        doc2.get("deleted_line_ids", type=pycrdt.Array)
        doc2.apply_update(doc1.get_update())

        # Doc1 changes act_id
        doc1.get("pages", type=pycrdt.Map)["1"][0]["act_id"] = 99

        # Doc2 changes scene_id
        doc2.get("pages", type=pycrdt.Map)["1"][0]["scene_id"] = 88

        # Cross-sync
        sv1 = doc1.get_state()
        sv2 = doc2.get_state()
        doc1.apply_update(doc2.get_update(sv1))
        doc2.apply_update(doc1.get_update(sv2))

        # Both should have both changes
        p1 = doc1.get("pages", type=pycrdt.Map)["1"][0]
        p2 = doc2.get("pages", type=pycrdt.Map)["1"][0]
        assert p1["act_id"] == 99
        assert p1["scene_id"] == 88
        assert p2["act_id"] == 99
        assert p2["scene_id"] == 88

    def test_concurrent_text_inserts_converge(self):
        """Two docs insert text at the same position → both texts present."""
        data = [
            _make_line_data(
                line_id=1,
                page=1,
                parts=[
                    {
                        "id": 10,
                        "part_index": 0,
                        "character_id": 1,
                        "character_group_id": None,
                        "line_text": "",
                    }
                ],
            )
        ]
        doc1 = build_ydoc(data, revision_id=1)

        doc2 = pycrdt.Doc()
        doc2.get("pages", type=pycrdt.Map)
        doc2.get("meta", type=pycrdt.Map)
        doc2.get("deleted_line_ids", type=pycrdt.Array)
        doc2.apply_update(doc1.get_update())

        # Both type at position 0
        text1 = doc1.get("pages", type=pycrdt.Map)["1"][0]["parts"][0]["line_text"]
        text2 = doc2.get("pages", type=pycrdt.Map)["1"][0]["parts"][0]["line_text"]

        text1 += "Hello"
        text2 += "World"

        # Cross-sync
        sv1 = doc1.get_state()
        sv2 = doc2.get_state()
        doc1.apply_update(doc2.get_update(sv1))
        doc2.apply_update(doc1.get_update(sv2))

        # Both should converge to same value (order may vary)
        result1 = str(
            doc1.get("pages", type=pycrdt.Map)["1"][0]["parts"][0]["line_text"]
        )
        result2 = str(
            doc2.get("pages", type=pycrdt.Map)["1"][0]["parts"][0]["line_text"]
        )
        assert result1 == result2
        assert "Hello" in result1
        assert "World" in result1

    def test_offline_edit_and_reconnect(self):
        """Doc1 goes offline, both make edits, then sync → convergence."""
        data = [_make_line_data(line_id=1, page=1)]
        doc1 = build_ydoc(data, revision_id=1)

        doc2 = pycrdt.Doc()
        doc2.get("pages", type=pycrdt.Map)
        doc2.get("meta", type=pycrdt.Map)
        doc2.get("deleted_line_ids", type=pycrdt.Array)
        doc2.apply_update(doc1.get_update())

        # "Offline" period — both make independent changes
        doc1.get("pages", type=pycrdt.Map)["1"][0]["act_id"] = 10
        doc2.get("pages", type=pycrdt.Map)["1"][0]["scene_id"] = 20

        # "Reconnect" — exchange state
        sv1 = doc1.get_state()
        sv2 = doc2.get_state()
        doc1.apply_update(doc2.get_update(sv1))
        doc2.apply_update(doc1.get_update(sv2))

        p1 = doc1.get("pages", type=pycrdt.Map)["1"][0]
        p2 = doc2.get("pages", type=pycrdt.Map)["1"][0]
        assert p1["act_id"] == p2["act_id"] == 10
        assert p1["scene_id"] == p2["scene_id"] == 20


class TestEnsureTrailingPage:
    """The doc always ends in one empty page; only the server creates page arrays."""

    def test_built_doc_ends_in_one_empty_page(self):
        data = [
            _make_line_data(line_id=1, next_line_id=2, previous_line_id=None, page=1),
            _make_line_data(line_id=2, next_line_id=None, previous_line_id=1, page=2),
        ]
        pages = build_ydoc(data, revision_id=1).get("pages", type=pycrdt.Map)

        assert sorted(pages.keys()) == ["1", "2", "3"]
        assert len(pages["2"]) == 1
        assert len(pages["3"]) == 0

    def test_no_op_when_the_last_page_is_already_empty(self):
        doc = build_ydoc([], revision_id=1)

        assert ensure_trailing_page(doc) == (None, [])
        assert list(doc.get("pages", type=pycrdt.Map).keys()) == ["1"]

    def test_adds_the_next_page_once_the_last_page_has_lines(self):
        doc = build_ydoc([], revision_id=1)
        pages = doc.get("pages", type=pycrdt.Map)
        line = pycrdt.Map()
        pages["1"].append(line)

        update, repaired_pages = ensure_trailing_page(doc)

        assert update is not None
        assert repaired_pages == []
        assert sorted(pages.keys()) == ["1", "2"]
        assert len(pages["2"]) == 0

    def test_follow_up_update_is_applicable_by_another_replica(self):
        doc = build_ydoc([], revision_id=1)
        replica = pycrdt.Doc()
        replica.get("pages", type=pycrdt.Map)
        replica.apply_update(doc.get_update())
        doc.get("pages", type=pycrdt.Map)["1"].append(pycrdt.Map())

        replica.apply_update(doc.get_update(replica.get_state()))
        update, _ = ensure_trailing_page(doc)
        replica.apply_update(update)

        assert sorted(replica.get("pages", type=pycrdt.Map).keys()) == ["1", "2"]

    def test_only_the_highest_numeric_page_decides_whether_to_add_a_new_one(self):
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        pages["1"] = pycrdt.Array()
        pages["1"].append(pycrdt.Map())
        pages["2"] = pycrdt.Array()  # empty, and highest → nothing to add
        pages["notes"] = pycrdt.Array()  # non-numeric keys are ignored

        assert ensure_trailing_page(doc) == (None, [])

    def test_a_non_array_last_page_is_rejected_not_indexed(self):
        """A corrupt draft can hold anything under a page key."""
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        pages["1"] = "not an array"

        with pytest.raises(ValueError, match="not a Y.Array"):
            ensure_trailing_page(doc)

    def test_a_non_array_lower_page_is_also_rejected_not_just_the_last(self):
        """A lower page's own equivalent corruption must not slip past unnoticed
        — without this, extract_lines_from_ydoc would be the only thing left to
        catch it, at save time, with no self-heal (unlike the last page's case)."""
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        pages["1"] = "not an array"
        pages["2"] = pycrdt.Array()

        with pytest.raises(ValueError, match="Page 1 is not a Y.Array"):
            ensure_trailing_page(doc)

    def test_reloading_a_draft_without_a_trailing_page_is_stable(self):
        """A server restart before the repair is checkpointed repairs it again.

        Each load makes the page under a fresh client id; since nobody else is in
        the room, the resulting state must be identical in shape either way.
        """
        original = build_ydoc([], revision_id=1)
        original.get("pages", type=pycrdt.Map)["1"].append(pycrdt.Map())
        stored = original.get_update()  # what a checkpoint holds: page 1 is full

        shapes = []
        for _ in range(2):
            doc = pycrdt.Doc()
            doc.get("pages", type=pycrdt.Map)
            doc.apply_update(stored)
            ensure_trailing_page(doc)
            assert ensure_trailing_page(doc) == (None, [])  # idempotent within a load
            pages = doc.get("pages", type=pycrdt.Map)
            shapes.append({key: len(pages[key]) for key in sorted(pages.keys())})

        assert shapes == [{"1": 1, "2": 0}, {"1": 1, "2": 0}]

    def test_built_lines_and_parts_get_a_stable_uid(self):
        data = [_make_line_data(line_id=7, next_line_id=None, previous_line_id=None)]
        line = build_ydoc(data, revision_id=1).get("pages", type=pycrdt.Map)["1"][0]

        assert line["_uid"] == line["_id"] == "7"
        part = line["parts"][0]
        assert part["_uid"] == part["_id"]


class TestNumericPageKeys:
    def test_keeps_only_ascii_page_numbers(self):
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        for key in ("1", "10", "notes", "²", "-1", "1.5", "", "01", "٣", "0"):
            pages[key] = pycrdt.Array()

        # "01" would read as page 1 beside a real "1"; "٣" is a digit int() accepts
        # but pages[str(3)] can never find; pages start at 1.
        assert sorted(numeric_page_keys(pages)) == ["1", "10"]

    def test_a_stray_key_does_not_confuse_the_trailing_page_check(self):
        doc = build_ydoc([], revision_id=1)
        doc.get("pages", type=pycrdt.Map)["notes"] = pycrdt.Array()

        assert ensure_trailing_page(doc) == (None, [])


class TestRepairAndBackfill:
    def test_repair_replaces_a_non_array_last_page_and_returns_the_update(self):
        doc = build_ydoc([], revision_id=1)
        pages = doc.get("pages", type=pycrdt.Map)
        pages["1"] = "garbage"

        update, repaired_pages = ensure_trailing_page(doc, repair=True)

        assert update is not None
        assert repaired_pages == [1]
        assert isinstance(pages["1"], pycrdt.Array)
        assert ensure_trailing_page(doc) == (None, [])  # now healthy

    def test_repair_also_heals_a_non_array_lower_page(self):
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        pages["1"] = "garbage"
        pages["2"] = pycrdt.Array()  # the (healthy, empty) trailing page

        update, repaired_pages = ensure_trailing_page(doc, repair=True)

        assert update is not None
        assert repaired_pages == [1]
        assert isinstance(pages["1"], pycrdt.Array)
        assert len(pages["1"]) == 0
        assert ensure_trailing_page(doc) == (None, [])  # now fully healthy

    def test_backfill_gives_old_drafts_a_uid_equal_to_their_id(self):
        doc = build_ydoc(
            [_make_line_data(line_id=7, next_line_id=None, previous_line_id=None)],
            revision_id=1,
        )
        line = doc.get("pages", type=pycrdt.Map)["1"][0]
        del line["_uid"]
        del line["parts"][0]["_uid"]

        backfill_uids(doc)

        assert line["_uid"] == "7"
        assert line["parts"][0]["_uid"] == line["parts"][0]["_id"]

    def test_backfill_skips_a_malformed_page_instead_of_raising(self):
        doc = build_ydoc([], revision_id=1)
        doc.get("pages", type=pycrdt.Map)["0"] = "garbage"

        backfill_uids(doc)  # must not raise

    def test_backfill_is_idempotent(self):
        doc = build_ydoc(
            [_make_line_data(line_id=7, next_line_id=None, previous_line_id=None)],
            revision_id=1,
        )
        backfill_uids(doc)
        state = doc.get_update()

        backfill_uids(doc)

        assert doc.get_update() == state

    def test_healing_a_non_array_page_is_logged(self, caplog):
        doc = build_ydoc([], revision_id=1)
        doc.get("pages", type=pycrdt.Map)["1"] = "garbage"

        with caplog.at_level("WARNING"):
            ensure_trailing_page(doc, repair=True)

        assert any("non-array page 1" in r.getMessage() for r in caplog.records)

    def test_backfill_never_overwrites_an_existing_uid(self):
        doc = build_ydoc(
            [_make_line_data(line_id=7, next_line_id=None, previous_line_id=None)],
            revision_id=1,
        )
        line = doc.get("pages", type=pycrdt.Map)["1"][0]
        line["_id"] = "501"  # a save has since rewritten _id

        backfill_uids(doc)

        assert line["_uid"] == "7"


class TestFoldUnusablePages:
    def test_lines_the_database_does_not_hold_go_to_the_start_of_page_one(self):
        doc = build_ydoc(
            [
                _make_line_data(line_id=1, page=1, next_line_id=2),
                _make_line_data(line_id=2, page=2, previous_line_id=1),
            ],
            revision_id=1,
        )
        pages = doc.get("pages", type=pycrdt.Map)
        for key, line_id in (("0", 3), ("-1", 4)):
            pages[key] = pycrdt.Array()
            pages[key].append(pycrdt.Map())
            _fill_line_map(pages[key][0], _make_line_data(line_id=line_id)["line"])

        fold_unusable_pages(doc, [], 1)

        assert _page_ids(doc) == {"1": ["4", "3", "1"], "2": ["2"], "3": []}
        moved = pages["1"][0]
        assert moved["_uid"] == "4"
        assert moved["parts"][0]["_id"] == "40"
        assert str(moved["parts"][0]["line_text"]) == "Line 4 text"

    def test_page_one_is_created_and_empty_stray_pages_are_dropped(self):
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        pages["-3"] = pycrdt.Array()
        pages["0"] = pycrdt.Array()
        pages["0"].append(pycrdt.Map())
        _fill_line_map(pages["0"][0], _make_line_data(line_id=1)["line"])

        fold_unusable_pages(doc, [], 1)

        assert _page_ids(doc) == {"1": ["1"]}

    @pytest.mark.parametrize("second_id", [None, "1"])
    def test_items_without_a_unique_id_are_left_for_save_to_refuse(self, second_id):
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        pages["0"] = pycrdt.Array()
        pages["0"].append(pycrdt.Map())
        _fill_line_map(pages["0"][0], _make_line_data(line_id=1)["line"])
        pages["0"].append(pycrdt.Map({"_id": second_id} if second_id else {}))

        fold_unusable_pages(doc, [], 1)

        assert list(pages.keys()) == ["0"]
        assert len(pages["0"]) == 2

    def test_content_which_is_not_a_page_array_is_left_for_save_to_refuse(self):
        doc = pycrdt.Doc()
        pages = doc.get("pages", type=pycrdt.Map)
        pages["0"] = pycrdt.Map({"junk": "value"})

        fold_unusable_pages(doc, [], 1)

        assert "0" in pages


class TestEnsureTrailingPageConcurrency:
    def test_concurrent_edits_to_the_trailing_page_both_survive(self):
        """The bug the trailing page exists to prevent: two editors, one new page.

        Because the server already created page 2, both inserts go into the same
        existing array and merge, instead of one editor's page array replacing the
        other's and silently discarding its lines.
        """
        data = [_make_line_data(line_id=1, next_line_id=None, previous_line_id=None)]
        server = build_ydoc(data, revision_id=1)

        def replica():
            doc = pycrdt.Doc()
            doc.get("meta", type=pycrdt.Map)
            doc.get("pages", type=pycrdt.Map)
            doc.get("deleted_line_ids", type=pycrdt.Array)
            doc.apply_update(server.get_update())
            return doc

        a, b = replica(), replica()
        for doc, text in ((a, "from A"), (b, "from B")):
            page = doc.get("pages", type=pycrdt.Map)["2"]
            line = pycrdt.Map()
            page.append(line)
            line["text"] = text

        a.apply_update(b.get_update())
        b.apply_update(a.get_update())

        for doc in (a, b):
            texts = sorted(m["text"] for m in doc.get("pages", type=pycrdt.Map)["2"])
            assert texts == ["from A", "from B"]
