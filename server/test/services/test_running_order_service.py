"""Tests for the database side of the running-order engine."""

from models.show import Show
from services.running_order_service import (
    ChainRewriteError,
    load_snapshot,
    write_chains,
)
from test.conftest import DigiScriptTestCase
from test.helpers.stage_fixtures import create_act_with_scenes, create_show
from utils.show.running_order import ActLink, ChainSnapshot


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
