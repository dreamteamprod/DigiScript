"""Tests for the database side of the running-order engine."""

from unittest import mock

from models.show import Show
from services.running_order_service import (
    ChainRewriteError,
    _revision_scene_order,
    _scene_pages,
    commit_order,
    load_snapshot,
    move_scene_to_front,
    write_chains,
)
from test.conftest import DigiScriptTestCase
from test.helpers.stage_fixtures import create_act_with_scenes, create_show
from utils.show.running_order import (
    ActLink,
    ChainSnapshot,
    OrderedAct,
    OrderStructureError,
    PositionError,
    SceneLink,
    to_ordered,
    walk_order,
)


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


class OneActShowTestCase(DigiScriptTestCase):
    """A show with one act of two scenes in the running order."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            self.show_id = create_show(session)
            self.act_id, self.scene_ids = create_act_with_scenes(
                session, self.show_id, "Act 1", 2, link_to_show=True
            )
            session.commit()


class TestWriteChains(OneActShowTestCase):
    def assert_vanished(self, acts=None, scenes=None):
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            snapshot = load_snapshot(session, show)
            ghost = ChainSnapshot(
                self.act_id,
                {**snapshot.acts, **(acts or {})},
                {**snapshot.scenes, **(scenes or {})},
            )
            with self.assertRaisesRegex(ChainRewriteError, "vanished"):
                write_chains(session, show, ghost)
            session.rollback()

    def test_a_vanished_act_is_an_error_not_skipped(self):
        self.assert_vanished(acts={9999: ActLink(self.act_id, None)})

    def test_a_vanished_scene_is_an_error_not_skipped(self):
        self.assert_vanished(scenes={9999: SceneLink(self.act_id, None)})


class TestCommitOrderFailures(OneActShowTestCase):
    """A broken invariant is logged with the show id, and raised."""

    def assert_logged(self, error, ordered=None):
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            snapshot = load_snapshot(session, show)
            if ordered is None:
                ordered = to_ordered(walk_order(snapshot))
            with (
                self.assertLogs("DigiScript", "ERROR") as logs,
                self.assertRaises(error),
            ):
                commit_order(session, show, snapshot, ordered)
            session.rollback()
        self.assertIn(f"rewrite failed for show {self.show_id}", logs.output[0])

    def test_chains_that_do_not_walk_back_to_the_order(self):
        nothing = ChainSnapshot(None, {}, {})
        with mock.patch(
            "services.running_order_service.rebuild_snapshot", return_value=nothing
        ):
            self.assert_logged(ChainRewriteError)

    def test_an_order_the_engine_refuses(self):
        self.assert_logged(OrderStructureError, [OrderedAct(9999, [])])


class TestMoveSceneToFront(OneActShowTestCase):
    def assert_refused(self, act_id, scene_id, message):
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            with self.assertRaisesRegex(PositionError, message):
                move_scene_to_front(session, show, act_id, scene_id)

    def test_an_act_that_is_not_in_the_order(self):
        with self._app.get_db().sessionmaker() as session:
            loose_act, loose_scenes = create_act_with_scenes(
                session, self.show_id, "Loose", 1
            )
            session.commit()
        self.assert_refused(loose_act, loose_scenes[0], "Act is not in")

    def test_a_scene_that_is_not_in_the_order(self):
        self.assert_refused(self.act_id, 9999, "Scene is not in")
