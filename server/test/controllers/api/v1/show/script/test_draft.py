"""Tests for ``controllers/api/v1/show/script/draft.py``."""

import pycrdt
import tornado.escape

from models.script import ScriptRevision
from models.script_draft import ScriptDraft
from models.session import Session
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import create_show_script_revision


class TestScriptDraftStatus(DigiScriptTestCase):
    """``GET /api/v1/show/script/draft_status``."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show, script, revision = create_show_script_revision(session)
            older = ScriptRevision(script_id=script.id, revision=2, description="New")
            session.add(older)
            session.flush()
            script.current_revision = older.id
            self.show_id = show.id
            self.first_revision = revision.id
            self.current_revision = older.id
            session.commit()
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def status(self):
        response = self.fetch("/api/v1/show/script/draft_status")
        self.assertEqual(200, response.code)
        return tornado.escape.json_decode(response.body)

    def test_none(self):
        self.assertEqual({"state": "none", "revision_ids": []}, self.status())

    def test_editor_open_with_nothing_changed(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(Session(internal_id="editor", is_editor=True))
            session.commit()
        self.assertEqual(
            {"state": "editing", "revision_ids": [self.current_revision]},
            self.status(),
        )

    def test_draft_on_any_revision_wins_over_editing(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(Session(internal_id="editor", is_editor=True))
            session.add(ScriptDraft(revision_id=self.first_revision, data_path="/x"))
            session.commit()
        self.assertEqual(
            {
                "state": "draft",
                "revision_ids": [self.first_revision, self.current_revision],
            },
            self.status(),
        )

    def test_cut_mode_counts_as_editing(self):
        with self._app.get_db().sessionmaker() as session:
            session.add(Session(internal_id="cutter", is_cutting=True))
            session.commit()
        self.assertEqual(
            {"state": "editing", "revision_ids": [self.current_revision]},
            self.status(),
        )

    def test_unsaved_changes_held_only_in_an_open_room_are_a_draft(self):
        """A checkpoint that failed leaves a dirty room and no draft row."""
        manager = self._app.room_manager
        room = self.io_loop.run_sync(
            lambda: manager.get_or_create_room(self.current_revision)
        )
        self.assertEqual({"state": "none", "revision_ids": []}, self.status())
        room.doc.get("meta", type=pycrdt.Map)["edited"] = "yes"
        self.assertEqual(
            {"state": "draft", "revision_ids": [self.current_revision]},
            self.status(),
        )

    def test_another_shows_draft_and_room_do_not_count(self):
        with self._app.get_db().sessionmaker() as session:
            _show, _script, other = create_show_script_revision(session)
            other_revision = other.id
            session.add(ScriptDraft(revision_id=other_revision, data_path="/x"))
            session.commit()
        self.assertEqual({"state": "none", "revision_ids": []}, self.status())

        manager = self._app.room_manager
        room = self.io_loop.run_sync(lambda: manager.get_or_create_room(other_revision))
        room.doc.get("meta", type=pycrdt.Map)["edited"] = "yes"
        self.assertEqual({"state": "none", "revision_ids": []}, self.status())

    def test_no_show_loaded(self):
        self._app.digi_settings.settings["current_show"].set_value(None)
        response = self.fetch("/api/v1/show/script/draft_status")
        self.assertEqual(400, response.code)
