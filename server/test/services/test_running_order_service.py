"""Tests for the database side of the running-order engine."""

from models.show import Show
from services.running_order_service import (
    ChainRewriteError,
    _revision_scene_order,
    _scene_pages,
    load_snapshot,
    write_chains,
)
from test.conftest import DigiScriptTestCase
from test.helpers.stage_fixtures import create_act_with_scenes, create_show
from utils.show.running_order import ActLink, ChainSnapshot


class TestRevisionSceneOrder(DigiScriptTestCase):
    """Corrupt line lists give an order and a warning, never a hang or an error."""

    LOGGER = "DigiScript"

    def test_clean_list_is_walked_without_a_warning(self):
        nodes = {1: (None, 2, 10, 1), 2: (1, 3, 11, 2), 3: (2, None, 10, 3)}
        with self.assertNoLogs(self.LOGGER, level="WARNING"):
            self.assertEqual([10, 11], _revision_scene_order(1, nodes))

    def test_corrupt_lists(self):
        rows = [
            (
                "loop back to the start",
                {1: (None, 2, 10, 1), 2: (1, 1, 11, 2)},
                [10, 11],
            ),
            (
                "two heads",
                {1: (None, None, 10, 1), 5: (None, None, 11, 2)},
                [10, 11],
            ),
            (
                "orphan head (previous line not in the revision)",
                {1: (None, 2, 10, 1), 2: (1, None, 11, 2), 7: (99, None, 12, 3)},
                [10, 11, 12],
            ),
            (
                "lines that no head reaches",
                {1: (None, None, 10, 1), 2: (3, 3, 11, 2), 3: (2, 2, 12, 3)},
                [10],
            ),
        ]
        for name, nodes, expected in rows:
            with self.subTest(name):
                with self.assertLogs(self.LOGGER, level="WARNING") as logs:
                    self.assertEqual(expected, _revision_scene_order(7, nodes))
                self.assertIn("revision 7", logs.output[0])

    def test_scene_pages_skip_lines_without_a_page(self):
        nodes = {
            1: (None, 2, 10, 4),
            2: (1, 3, 10, None),
            3: (2, 4, 10, 2),
            4: (3, None, 11, None),
        }
        self.assertEqual({10: (2, 4)}, _scene_pages(nodes))


class TestWriteChains(DigiScriptTestCase):
    def test_a_vanished_act_is_an_error_not_skipped(self):
        with self._app.get_db().sessionmaker() as session:
            show_id = create_show(session)
            act_id, _ = create_act_with_scenes(
                session, show_id, "Act 1", 1, link_to_show=True
            )
            session.commit()
            show = session.get(Show, show_id)
            snapshot = load_snapshot(session, show)
            ghost = ChainSnapshot(
                act_id,
                {**snapshot.acts, 9999: ActLink(act_id, None)},
                snapshot.scenes,
            )
            with self.assertRaises(ChainRewriteError):
                write_chains(session, show, ghost)
