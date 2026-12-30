import tornado.escape
from sqlalchemy import select

from controllers.api.constants import CLIENT_SESSION_HEADER, ERROR_CUT_LOCK_NOT_HELD
from digi_server.settings import COLLAB_EDITING_SETTING
from models.cue import Cue, CueAssociation, CueGroup, CueType
from models.script import (
    CompiledScript,
    Script,
    ScriptCuts,
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
    ScriptLineType,
    ScriptRevision,
)
from models.session import Session
from models.show import Act, Character, CharacterGroup, Scene, Show, ShowScriptType
from models.user import User
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import ScriptedShow


class TestScriptController(DigiScriptTestCase):
    """Test suite for /api/v1/show/script endpoints."""

    def setUp(self):
        super().setUp()
        # Create base test data that many tests will need
        with self._app.get_db().sessionmaker() as session:
            # Create a test show
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            # Create script and revision
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Test Rev"
            )
            session.add(revision)
            session.flush()
            self.revision_id = revision.id

            # Link revision to script
            script.current_revision = revision.id

            # Create act and scene for lines
            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            self.act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            self.scene_id = scene.id

            # Create a character for line parts
            character = Character(show_id=show.id, name="Test Character")
            session.add(character)
            session.flush()
            self.character_id = character.id

            # Create admin user for RBAC
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()

            session.commit()

        # Set current show
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_script_page_no_page_param(self):
        """Test GET /api/v1/show/script without page parameter returns 400."""
        response = self.fetch("/api/v1/show/script")
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual("Page not given", response_body["message"])

    def test_get_script_page_with_no_lines(self):
        """Test GET /api/v1/show/script?page=1 with empty script.

        This tests the query at line 59-66:
        session.scalars(
            select(ScriptLineRevisionAssociation).where(
                ScriptLineRevisionAssociation.revision_id == revision.id,
                ScriptLineRevisionAssociation.line.has(page=page),
            )
        ).all()
        """
        response = self.fetch("/api/v1/show/script?page=1")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual([], response_body["lines"])
        self.assertEqual(1, response_body["page"])

    def test_get_script_page_with_lines(self):
        """Test GET /api/v1/show/script?page=1 with actual script lines.

        This tests multiple queries including:
        - Line 47: session.query(Script).filter(Script.show_id == show.id).first()
        - Line 59-66: ScriptLineRevisionAssociation with .has() filter
        - Line 91-97: session.get() with composite key dict
        """
        # Create script lines
        with self._app.get_db().sessionmaker() as session:
            revision = session.get(ScriptRevision, self.revision_id)

            # Create first line
            line1 = ScriptLine(
                act_id=self.act_id,
                scene_id=self.scene_id,
                page=1,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(line1)
            session.flush()

            part1 = ScriptLinePart(
                line_id=line1.id,
                part_index=0,
                character_id=self.character_id,
                line_text="Hello world",
            )
            session.add(part1)

            assoc1 = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=line1.id
            )
            session.add(assoc1)
            session.flush()

            # Create second line
            line2 = ScriptLine(
                act_id=self.act_id,
                scene_id=self.scene_id,
                page=1,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(line2)
            session.flush()

            part2 = ScriptLinePart(
                line_id=line2.id,
                part_index=0,
                character_id=self.character_id,
                line_text="Goodbye world",
            )
            session.add(part2)

            assoc2 = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=line2.id, previous_line_id=line1.id
            )
            session.add(assoc2)

            # Update first association
            assoc1.next_line_id = line2.id

            session.commit()

        response = self.fetch("/api/v1/show/script?page=1")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(2, len(response_body["lines"]))
        self.assertEqual(1, response_body["page"])

    def test_composite_key_get_pattern_used_throughout(self):
        """Verify the composite key .get() pattern is used in POST/PATCH.

        POST and PATCH methods use composite dict .get() extensively (lines 91-97,
        259-266, 416-419, 440-447, 511-518, 529-531, etc). These follow the same
        pattern already tested in test_script_models.py for the compile_script method.

        This test verifies the pattern works by directly using it.
        """
        with self._app.get_db().sessionmaker() as session:
            revision = session.get(ScriptRevision, self.revision_id)

            # Create a line and association
            line = ScriptLine(
                act_id=self.act_id,
                scene_id=self.scene_id,
                page=1,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(line)
            session.flush()

            assoc = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=line.id
            )
            session.add(assoc)
            session.commit()
            line_id = line.id

        # Test the composite key .get() pattern (SQLAlchemy 2.0 uses tuple)
        with self._app.get_db().sessionmaker() as session:
            # SQLAlchemy 2.0 pattern for composite primary keys
            found_assoc = session.get(
                ScriptLineRevisionAssociation, (self.revision_id, line_id)
            )
            self.assertIsNotNone(found_assoc)
            self.assertEqual(self.revision_id, found_assoc.revision_id)
            self.assertEqual(line_id, found_assoc.line_id)


class TestCompiledScriptController(DigiScriptTestCase):
    """Test suite for /api/v1/show/script/compiled endpoint."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(script_id=script.id, revision=1)
            session.add(revision)
            session.flush()

            script.current_revision = revision.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_compiled_script(self):
        """Test GET /api/v1/show/script/compiled.

        This tests the query at line 666:
        session.scalars(select(Script).where(Script.show_id == show.id)).first()
        """
        response = self.fetch("/api/v1/show/script/compiled")
        # Empty script won't have compiled form yet, so expect 404
        self.assertEqual(404, response.code)


class TestScriptCutsController(DigiScriptTestCase):
    """Test suite for /api/v1/show/script/cuts endpoint."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(script_id=script.id, revision=1)
            session.add(revision)
            session.flush()
            self.revision_id = revision.id

            script.current_revision = revision.id

            # Create a line part for cuts
            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()

            character = Character(show_id=show.id, name="Test Character")
            session.add(character)
            session.flush()

            line = ScriptLine(
                act_id=act.id,
                scene_id=scene.id,
                page=1,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(line)
            session.flush()

            line_part = ScriptLinePart(
                line_id=line.id,
                part_index=0,
                character_id=character.id,
                line_text="Test",
            )
            session.add(line_part)
            session.flush()
            self.line_part_id = line_part.id

            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            self.user_id = admin.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_get_script_cuts(self):
        """Test GET /api/v1/show/script/cuts.

        This tests the queries at lines 705 and 717-721:
        - session.query(Script).filter(Script.show_id == show.id).first()
        - session.query(ScriptCuts).filter(ScriptCuts.revision_id == revision.id).all()
        """
        response = self.fetch("/api/v1/show/script/cuts")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual([], response_body["cuts"])

    def test_script_cuts_query_patterns(self):
        """Test the query patterns used in PUT /api/v1/show/script/cuts.

        This tests the queries at lines 741 and 766-770 by using them directly:
        - session.query(Script).filter(Script.show_id == show.id).first()
        - session.query(ScriptCuts).filter(ScriptCuts.revision_id == revision.id).all()
        """
        # Create a cut directly to test the query pattern
        with self._app.get_db().sessionmaker() as session:
            cut = ScriptCuts(
                line_part_id=self.line_part_id, revision_id=self.revision_id
            )
            session.add(cut)
            session.commit()

        # Test the query patterns used in the controller
        with self._app.get_db().sessionmaker() as session:
            # Pattern 1: Get script by show_id (line 741)
            script = session.scalars(
                select(Script).where(Script.show_id == self.show_id)
            ).first()
            self.assertIsNotNone(script)

            # Pattern 2: Get all cuts for revision (lines 766-770)
            cuts = session.scalars(
                select(ScriptCuts).where(ScriptCuts.revision_id == self.revision_id)
            ).all()
            self.assertEqual(1, len(cuts))
            self.assertEqual(self.line_part_id, cuts[0].line_part_id)

    def test_put_script_cuts_via_http(self):
        """PUT /api/v1/show/script/cuts succeeds end-to-end via a real HTTP request.

        ScriptCutsController.put is a synchronous handler decorated with
        @no_active_script_draft, which must not assume every wrapped method
        is async — regression test for exactly that bug.
        """
        self._add_client("my-tab", user_id=self.user_id, is_cutting=True)

        response = self._put_cuts([self.line_part_id], client_id="my-tab")

        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            cuts = session.scalars(
                select(ScriptCuts).where(ScriptCuts.revision_id == self.revision_id)
            ).all()
        self.assertEqual(1, len(cuts))
        self.assertEqual(self.line_part_id, cuts[0].line_part_id)

    def _add_client(self, client_id, **kwargs):
        with self._app.get_db().sessionmaker() as session:
            session.add(Session(internal_id=client_id, **kwargs))
            session.commit()

    def _put_cuts(self, cuts, client_id=None):
        headers = {"Authorization": f"Bearer {self.token}"}
        if client_id:
            headers[CLIENT_SESSION_HEADER] = client_id
        return self.fetch(
            "/api/v1/show/script/cuts",
            method="PUT",
            body=tornado.escape.json_encode({"cuts": cuts}),
            headers=headers,
        )

    def _stored_cuts(self):
        with self._app.get_db().sessionmaker() as session:
            return [cut.line_part_id for cut in session.scalars(select(ScriptCuts))]

    def _assert_refused(self, client_id):
        response = self._put_cuts([self.line_part_id], client_id=client_id)

        self.assertEqual(409, response.code)
        self.assertEqual(
            ERROR_CUT_LOCK_NOT_HELD,
            tornado.escape.json_decode(response.body)["message"],
        )
        self.assertEqual([], self._stored_cuts())

    def test_put_cuts_refused_without_a_client_id(self):
        self._add_client("my-tab", user_id=self.user_id, is_cutting=True)
        self._assert_refused(None)

    def test_put_cuts_refused_for_an_unknown_client_id(self):
        self._assert_refused("gone")

    def test_put_cuts_refused_from_a_tab_without_the_lock(self):
        self._add_client("cutting-tab", user_id=self.user_id, is_cutting=True)
        self._add_client("stale-tab", user_id=self.user_id)
        self._assert_refused("stale-tab")

    def test_put_cuts_refused_using_another_users_client_id(self):
        with self._app.get_db().sessionmaker() as session:
            other = User(username="other", is_admin=True, password="test")
            session.add(other)
            session.commit()
            other_id = other.id
        self._add_client("their-tab", user_id=other_id, is_cutting=True)
        self._assert_refused("their-tab")

    def test_put_cuts_removes_cuts_which_are_no_longer_listed(self):
        self._add_client("my-tab", user_id=self.user_id, is_cutting=True)
        self._put_cuts([self.line_part_id], client_id="my-tab")

        response = self._put_cuts([], client_id="my-tab")

        self.assertEqual(200, response.code)
        self.assertEqual([], self._stored_cuts())

    def test_put_cuts_accepts_the_edit_lock_of_the_classic_editor(self):
        self._add_client("my-tab", user_id=self.user_id, is_editor=True)

        response = self._put_cuts([self.line_part_id], client_id="my-tab")

        self.assertEqual(200, response.code)
        self.assertEqual([self.line_part_id], self._stored_cuts())

    def test_put_cuts_refused_for_a_collaborative_draft_editor(self):
        self._app.digi_settings.settings[COLLAB_EDITING_SETTING].set_value(True)
        self._add_client("my-tab", user_id=self.user_id, is_editor=True)
        self._assert_refused("my-tab")


class TestScriptMaxPageController(DigiScriptTestCase):
    """Test suite for /api/v1/show/script/max_page endpoint."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(script_id=script.id, revision=1)
            session.add(revision)
            session.flush()
            self.revision_id = revision.id

            script.current_revision = revision.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_max_page_empty_script(self):
        """Test GET /api/v1/show/script/max_page with no lines.

        This tests the queries at lines 804 and 816-826:
        - session.query(Script).filter(Script.show_id == show.id).first()
        - session.query(...).with_entities(ScriptLineRevisionAssociation.line_id).filter(...)
        - session.query(...).with_entities(func.max(ScriptLine.page)).where(...).first()[0]
        """
        response = self.fetch("/api/v1/show/script/max_page")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(0, response_body["max_page"])

    def test_get_max_page_with_lines(self):
        """Test GET /api/v1/show/script/max_page with lines on multiple pages."""
        # Create lines on pages 1 and 2
        with self._app.get_db().sessionmaker() as session:
            revision = session.get(ScriptRevision, self.revision_id)

            act = Act(show_id=self.show_id, name="Act 1")
            session.add(act)
            session.flush()

            scene = Scene(show_id=self.show_id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()

            # Page 1 line
            line1 = ScriptLine(
                act_id=act.id,
                scene_id=scene.id,
                page=1,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(line1)
            session.flush()

            assoc1 = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=line1.id
            )
            session.add(assoc1)

            # Page 2 line
            line2 = ScriptLine(
                act_id=act.id,
                scene_id=scene.id,
                page=2,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(line2)
            session.flush()

            assoc2 = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=line2.id
            )
            session.add(assoc2)

            session.commit()

        response = self.fetch("/api/v1/show/script/max_page")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(2, response_body["max_page"])


class TestScriptUpdateWithAssociations(DigiScriptTestCase):
    """Test updating script lines with revision-scoped associations (Issue #670).

    When updating a line via PATCH, DigiScript creates new ScriptLine and
    ScriptLinePart objects. All revision-scoped associations (CueAssociation,
    ScriptCuts) must be migrated to the new objects, not cascade deleted.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision)
            session.flush()
            self.revision_id = revision.id
            script.current_revision = revision.id

            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            self.act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            self.scene_id = scene.id

            character = Character(show_id=show.id, name="Test Character")
            session.add(character)
            session.flush()
            self.character_id = character.id

            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            self.user_id = admin.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_update_line_with_cue_attached(self):
        """Test updating a line that has a cue attached.

        Verifies that CueAssociation is migrated to the new line object.
        """
        # Create initial line
        initial_lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Original text",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(initial_lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Get created line ID
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="GET",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        page_data = tornado.escape.json_decode(response.body)
        line_id = page_data["lines"][0]["id"]
        line_part_id = page_data["lines"][0]["line_parts"][0]["id"]

        # Add cue to the line
        with self._app.get_db().sessionmaker() as session:
            cue_type = CueType(
                show_id=self.show_id,
                prefix="LX",
                description="Lighting",
                colour="#ff0000",
            )
            session.add(cue_type)
            session.flush()

            cue = Cue(cue_type_id=cue_type.id, ident="LX 1")
            session.add(cue)
            session.flush()

            cue_assoc = CueAssociation(
                revision_id=self.revision_id, line_id=line_id, cue_id=cue.id
            )
            session.add(cue_assoc)
            session.commit()

        # Update the line
        updated_lines = [
            {
                "id": line_id,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": line_part_id,
                        "line_id": line_id,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Updated text",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        patch_data = {
            "page": updated_lines,
            "status": {"added": [], "updated": [0], "deleted": [], "inserted": []},
        }

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="PATCH",
            body=tornado.escape.json_encode(patch_data),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code, "PATCH should succeed")

        # Verify cue was migrated and old objects cleaned up
        with self._app.get_db().sessionmaker() as session:
            # 1. Should have exactly 1 cue association (old one deleted, new one created)
            cue_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == self.revision_id
                )
            ).all()
            self.assertEqual(1, len(cue_assocs), "Should have 1 cue association")

            # 2. Cue association should point to NEW line (not the old one)
            new_line_id = cue_assocs[0].line_id
            self.assertNotEqual(line_id, new_line_id, "Cue should point to NEW line")

            # 3. Old line should be deleted
            old_line = session.get(ScriptLine, line_id)
            self.assertIsNone(old_line, "Old line should be deleted")

            # 4. Old line_part should be deleted
            old_line_part = session.get(ScriptLinePart, line_part_id)
            self.assertIsNone(old_line_part, "Old line_part should be deleted")

            # 5. New line should exist
            new_line = session.get(ScriptLine, new_line_id)
            self.assertIsNotNone(new_line, "New line should exist")

            # 6. Exactly 1 line should exist (the new one)
            all_lines = session.scalars(select(ScriptLine)).all()
            self.assertEqual(1, len(all_lines), "Should have exactly 1 line")

    def test_update_line_with_cut_attached(self):
        """Test updating a line that has a line_part cut.

        Verifies that ScriptCuts is migrated to the new line_part object.
        """
        # Create initial line
        initial_lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "This line will be cut",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(initial_lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Get created line ID
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="GET",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        page_data = tornado.escape.json_decode(response.body)
        line_id = page_data["lines"][0]["id"]
        line_part_id = page_data["lines"][0]["line_parts"][0]["id"]

        # Mark line_part as cut
        with self._app.get_db().sessionmaker() as session:
            cut = ScriptCuts(revision_id=self.revision_id, line_part_id=line_part_id)
            session.add(cut)
            session.commit()

        # Update the line
        updated_lines = [
            {
                "id": line_id,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": line_part_id,
                        "line_id": line_id,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Updated cut line",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        patch_data = {
            "page": updated_lines,
            "status": {"added": [], "updated": [0], "deleted": [], "inserted": []},
        }

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="PATCH",
            body=tornado.escape.json_encode(patch_data),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code, "PATCH should succeed")

        # Verify cut was migrated and old objects cleaned up
        with self._app.get_db().sessionmaker() as session:
            # 1. Should have exactly 1 cut (old one deleted, new one created)
            cuts = session.scalars(
                select(ScriptCuts).where(ScriptCuts.revision_id == self.revision_id)
            ).all()
            self.assertEqual(1, len(cuts), "Should have 1 cut")

            # 2. Cut should point to NEW line_part (not the old one)
            new_line_part_id = cuts[0].line_part_id
            self.assertNotEqual(
                line_part_id, new_line_part_id, "Cut should point to NEW line_part"
            )

            # 3. Old line_part should be deleted
            old_line_part = session.get(ScriptLinePart, line_part_id)
            self.assertIsNone(old_line_part, "Old line_part should be deleted")

            # 4. Old line should be deleted
            old_line = session.get(ScriptLine, line_id)
            self.assertIsNone(old_line, "Old line should be deleted")

            # 5. New line_part should exist
            new_line_part = session.get(ScriptLinePart, new_line_part_id)
            self.assertIsNotNone(new_line_part, "New line_part should exist")

            # 6. Exactly 1 line should exist (the new one)
            all_lines = session.scalars(select(ScriptLine)).all()
            self.assertEqual(1, len(all_lines), "Should have exactly 1 line")

    def test_update_line_with_both_cue_and_cut(self):
        """Test updating a line that has both a cue and a cut.

        Comprehensive test ensuring both CueAssociation and ScriptCuts are migrated.
        """
        # Create initial line
        initial_lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Line with cue and cut",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(initial_lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Get created line ID
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="GET",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        page_data = tornado.escape.json_decode(response.body)
        line_id = page_data["lines"][0]["id"]
        line_part_id = page_data["lines"][0]["line_parts"][0]["id"]

        # Add both cue and cut
        with self._app.get_db().sessionmaker() as session:
            cue_type = CueType(
                show_id=self.show_id,
                prefix="LX",
                description="Lighting",
                colour="#ff0000",
            )
            session.add(cue_type)
            session.flush()

            cue = Cue(cue_type_id=cue_type.id, ident="LX 1")
            session.add(cue)
            session.flush()

            cue_assoc = CueAssociation(
                revision_id=self.revision_id, line_id=line_id, cue_id=cue.id
            )
            session.add(cue_assoc)

            cut = ScriptCuts(revision_id=self.revision_id, line_part_id=line_part_id)
            session.add(cut)

            session.commit()

        # Update the line
        updated_lines = [
            {
                "id": line_id,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": line_part_id,
                        "line_id": line_id,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Updated line with cue and cut",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        patch_data = {
            "page": updated_lines,
            "status": {"added": [], "updated": [0], "deleted": [], "inserted": []},
        }

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="PATCH",
            body=tornado.escape.json_encode(patch_data),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code, "PATCH should succeed")

        # Verify both cue and cut were migrated and old objects cleaned up
        with self._app.get_db().sessionmaker() as session:
            # 1. CueAssociation should be migrated
            cue_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == self.revision_id
                )
            ).all()
            self.assertEqual(1, len(cue_assocs), "Should have 1 cue association")
            new_line_id = cue_assocs[0].line_id
            self.assertNotEqual(line_id, new_line_id, "Cue should point to NEW line")

            # 2. ScriptCuts should be migrated
            cuts = session.scalars(
                select(ScriptCuts).where(ScriptCuts.revision_id == self.revision_id)
            ).all()
            self.assertEqual(1, len(cuts), "Should have 1 cut")
            new_line_part_id = cuts[0].line_part_id
            self.assertNotEqual(
                line_part_id, new_line_part_id, "Cut should point to NEW line_part"
            )

            # 3. Old line should be deleted
            old_line = session.get(ScriptLine, line_id)
            self.assertIsNone(old_line, "Old line should be deleted")

            # 4. Old line_part should be deleted
            old_line_part = session.get(ScriptLinePart, line_part_id)
            self.assertIsNone(old_line_part, "Old line_part should be deleted")

            # 5. New line should exist
            new_line = session.get(ScriptLine, new_line_id)
            self.assertIsNotNone(new_line, "New line should exist")

            # 6. New line_part should exist
            new_line_part = session.get(ScriptLinePart, new_line_part_id)
            self.assertIsNotNone(new_line_part, "New line_part should exist")

            # 7. Exactly 1 line should exist (the new one)
            all_lines = session.scalars(select(ScriptLine)).all()
            self.assertEqual(1, len(all_lines), "Should have exactly 1 line")

    def test_update_line_with_cue_group_preserves_group_id_and_sort_order(self):
        """Script PATCH migration must copy group_id and sort_order onto new CueAssociation.

        When a line with grouped cues is edited, the new ScriptLine must receive
        CueAssociation rows that retain group_id and sort_order — otherwise the
        cue group is silently broken after any line edit.
        """
        # Create a dialogue line via the API
        initial_lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Original text",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(initial_lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="GET",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        page_data = tornado.escape.json_decode(response.body)
        line_id = page_data["lines"][0]["id"]
        line_part_id = page_data["lines"][0]["line_parts"][0]["id"]

        # Add a cue group to the line directly in the DB
        with self._app.get_db().sessionmaker() as session:
            cue_type = CueType(
                show_id=self.show_id,
                prefix="LX",
                description="Lighting",
                colour="#ff0000",
            )
            session.add(cue_type)
            session.flush()

            group = CueGroup(cue_type_id=cue_type.id, label_override=None)
            session.add(group)
            session.flush()
            group_id = group.id

            for i, (ident, sort_order) in enumerate([("1", 0), ("5", 1)]):
                cue = Cue(cue_type_id=cue_type.id, ident=ident)
                session.add(cue)
                session.flush()
                assoc = CueAssociation(
                    revision_id=self.revision_id,
                    line_id=line_id,
                    cue_id=cue.id,
                    group_id=group_id,
                    sort_order=sort_order,
                )
                session.add(assoc)
            session.commit()

        # PATCH the line (change text, triggering new ScriptLine + migration)
        updated_lines = [
            {
                "id": line_id,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": line_part_id,
                        "line_id": line_id,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Updated text",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]
        patch_data = {
            "page": updated_lines,
            "status": {"added": [], "updated": [0], "deleted": [], "inserted": []},
        }
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="PATCH",
            body=tornado.escape.json_encode(patch_data),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code, "PATCH should succeed")

        # Verify migrated associations still carry group_id and sort_order
        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == self.revision_id
                )
            ).all()
            self.assertEqual(2, len(assocs), "Both group members should be migrated")
            for assoc in assocs:
                self.assertEqual(
                    group_id, assoc.group_id, "group_id must survive migration"
                )
                self.assertIsNotNone(
                    assoc.sort_order, "sort_order must survive migration"
                )
                self.assertNotEqual(
                    line_id, assoc.line_id, "Association must point to new line"
                )
            sort_orders = sorted(a.sort_order for a in assocs)
            self.assertEqual([0, 1], sort_orders, "sort_order values must be preserved")

    def test_post_compact_mode_rejects_multiple_line_parts(self):
        """Test that POST rejects multiple line_parts in COMPACT mode."""
        # Create show with COMPACT mode
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Compact Show", script_mode=ShowScriptType.COMPACT)
            session.add(show)
            session.flush()
            show_id = show.id

            # Create script and revision
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Test Rev"
            )
            session.add(revision)
            session.flush()
            revision_id = revision.id
            script.current_revision = revision_id

            # Create act and scene
            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            scene_id = scene.id

            # Create TWO characters for multi-part line
            char1 = Character(show_id=show.id, name="Character 1")
            char2 = Character(show_id=show.id, name="Character 2")
            session.add_all([char1, char2])
            session.flush()
            char1_id = char1.id
            char2_id = char2.id

            # Create admin user
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            user_id = admin.id
            session.commit()

        # Set current show
        self._app.digi_settings.settings["current_show"].set_value(show_id)

        # Create JWT token
        token = self._app.jwt_service.create_access_token(data={"user_id": user_id})

        # Prepare line with MULTIPLE line_parts (should fail)
        lines = [
            {
                "id": None,
                "act_id": act_id,
                "scene_id": scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": char1_id,
                        "character_group_id": None,
                        "line_text": "First character speaks",
                    },
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 1,
                        "character_id": char2_id,
                        "character_group_id": None,
                        "line_text": "Second character speaks",
                    },
                ],
                "stage_direction_style_id": None,
            }
        ]

        # Make POST request
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify error response
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn(
            "Lines can only have 1 line part in compact script mode",
            response_body["message"],
        )

    def test_post_compact_mode_accepts_single_line_part(self):
        """Test that POST accepts single line_part in COMPACT mode."""
        # Create show with COMPACT mode
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Compact Show", script_mode=ShowScriptType.COMPACT)
            session.add(show)
            session.flush()
            show_id = show.id

            # Create script and revision
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Test Rev"
            )
            session.add(revision)
            session.flush()
            revision_id = revision.id
            script.current_revision = revision_id

            # Create act and scene
            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            scene_id = scene.id

            # Create one character
            char = Character(show_id=show.id, name="Character 1")
            session.add(char)
            session.flush()
            char_id = char.id

            # Create admin user
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            user_id = admin.id
            session.commit()

        # Set current show
        self._app.digi_settings.settings["current_show"].set_value(show_id)

        # Create JWT token
        token = self._app.jwt_service.create_access_token(data={"user_id": user_id})

        # Prepare line with SINGLE line_part (should succeed)
        lines = [
            {
                "id": None,
                "act_id": act_id,
                "scene_id": scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": char_id,
                        "character_group_id": None,
                        "line_text": "Character speaks",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        # Make POST request
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify success response
        self.assertEqual(200, response.code)

        # Verify in database that line exists with exactly 1 line_part
        with self._app.get_db().sessionmaker() as session:
            script_lines = session.scalars(select(ScriptLine)).all()
            self.assertEqual(1, len(script_lines), "Should have exactly 1 line")

            line_parts = session.scalars(select(ScriptLinePart)).all()
            self.assertEqual(1, len(line_parts), "Should have exactly 1 line_part")

    def test_patch_compact_mode_rejects_multiple_line_parts(self):
        """Test that PATCH rejects updating line to have multiple line_parts in COMPACT mode."""
        # Create show with COMPACT mode and initial line
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Compact Show", script_mode=ShowScriptType.COMPACT)
            session.add(show)
            session.flush()
            show_id = show.id

            # Create script and revision
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Test Rev"
            )
            session.add(revision)
            session.flush()
            revision_id = revision.id
            script.current_revision = revision_id

            # Create act and scene
            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            scene_id = scene.id

            # Create TWO characters
            char1 = Character(show_id=show.id, name="Character 1")
            char2 = Character(show_id=show.id, name="Character 2")
            session.add_all([char1, char2])
            session.flush()
            char1_id = char1.id
            char2_id = char2.id

            # Create admin user
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            user_id = admin.id
            session.commit()

        # Set current show
        self._app.digi_settings.settings["current_show"].set_value(show_id)

        # Create JWT token
        token = self._app.jwt_service.create_access_token(data={"user_id": user_id})

        # First, create a line with single line_part (should succeed)
        initial_lines = [
            {
                "id": None,
                "act_id": act_id,
                "scene_id": scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": char1_id,
                        "character_group_id": None,
                        "line_text": "Original line",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(initial_lines),
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(200, response.code)

        # Get the line ID
        with self._app.get_db().sessionmaker() as session:
            line = session.scalar(select(ScriptLine))
            line_id = line.id

        # Now try to PATCH the line to have multiple line_parts (should fail)
        updated_lines = [
            {
                "id": line_id,
                "act_id": act_id,
                "scene_id": scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": line_id,
                        "part_index": 0,
                        "character_id": char1_id,
                        "character_group_id": None,
                        "line_text": "First part",
                    },
                    {
                        "id": None,
                        "line_id": line_id,
                        "part_index": 1,
                        "character_id": char2_id,
                        "character_group_id": None,
                        "line_text": "Second part",
                    },
                ],
                "stage_direction_style_id": None,
            }
        ]

        patch_data = {
            "page": updated_lines,
            "status": {"added": [], "updated": [0], "deleted": [], "inserted": []},
        }

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="PATCH",
            body=tornado.escape.json_encode(patch_data),
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify error response
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn(
            "Lines can only have 1 line part in compact script mode",
            response_body["message"],
        )

        # Verify original line unchanged in database
        with self._app.get_db().sessionmaker() as session:
            line_parts = session.scalars(select(ScriptLinePart)).all()
            self.assertEqual(
                1, len(line_parts), "Should still have exactly 1 line_part"
            )

    def test_full_mode_allows_multiple_line_parts(self):
        """Test that FULL mode allows multiple line_parts (regression test)."""
        # Create show with FULL mode
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Full Mode Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            show_id = show.id

            # Create script and revision
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Test Revision"
            )
            session.add(revision)
            session.flush()
            revision_id = revision.id
            script.current_revision = revision_id

            # Create act and scene
            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            scene_id = scene.id

            # Create TWO characters for multi-part line
            char1 = Character(show_id=show.id, name="Character 1")
            char2 = Character(show_id=show.id, name="Character 2")
            session.add_all([char1, char2])
            session.flush()
            char1_id = char1.id
            char2_id = char2.id

            # Create admin user
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            user_id = admin.id
            session.commit()

        # Set current show
        self._app.digi_settings.settings["current_show"].set_value(show_id)

        # Create JWT token
        token = self._app.jwt_service.create_access_token(data={"user_id": user_id})

        # Prepare line with MULTIPLE line_parts (should succeed in FULL mode)
        lines = [
            {
                "id": None,
                "act_id": act_id,
                "scene_id": scene_id,
                "page": 1,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": char1_id,
                        "character_group_id": None,
                        "line_text": "First character speaks",
                    },
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 1,
                        "character_id": char2_id,
                        "character_group_id": None,
                        "line_text": "Second character speaks",
                    },
                ],
                "stage_direction_style_id": None,
            }
        ]

        # Make POST request
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify success response
        self.assertEqual(200, response.code)

        # Verify both line_parts were created in database
        with self._app.get_db().sessionmaker() as session:
            line_parts = session.scalars(select(ScriptLinePart)).all()
            self.assertEqual(
                2, len(line_parts), "Should have exactly 2 line_parts in FULL mode"
            )
            # Verify the line_parts have correct text
            line_part_texts = {lp.line_text for lp in line_parts}
            self.assertIn("First character speaks", line_part_texts)
            self.assertIn("Second character speaks", line_part_texts)


class TestLineTypeValidation(DigiScriptTestCase):
    """Test suite for line type validation in POST/PATCH endpoints."""

    def setUp(self):
        super().setUp()
        # Create base test data
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Test Rev"
            )
            session.add(revision)
            session.flush()
            self.revision_id = revision.id
            script.current_revision = revision.id

            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            self.act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            self.scene_id = scene.id

            character = Character(show_id=show.id, name="Test Character")
            session.add(character)
            session.flush()
            self.character_id = character.id

            character_group = CharacterGroup(show_id=show.id, name="Test Group")
            session.add(character_group)
            session.flush()
            self.character_group_id = character_group.id

            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            self.user_id = admin.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_post_cue_line_succeeds_with_no_parts(self):
        """Test creating a CUE_LINE with no line_parts succeeds."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 3,
                "line_parts": [],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)

        # Verify in database
        with self._app.get_db().sessionmaker() as session:
            script_lines = session.scalars(
                select(ScriptLine).where(
                    ScriptLine.line_type == ScriptLineType.CUE_LINE
                )
            ).all()
            self.assertEqual(1, len(script_lines))
            self.assertEqual(ScriptLineType.CUE_LINE, script_lines[0].line_type)

            # Verify no line_parts created
            line_parts = session.scalars(select(ScriptLinePart)).all()
            self.assertEqual(0, len(line_parts))

    def test_post_cue_line_rejects_with_line_parts(self):
        """Test creating a CUE_LINE with line_parts returns 400."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 3,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "This should fail",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("cannot have line parts", response_body["message"])

    def test_post_spacing_line_succeeds_with_no_parts(self):
        """Test creating a SPACING line with no line_parts succeeds."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 4,
                "line_parts": [],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)

        # Verify in database
        with self._app.get_db().sessionmaker() as session:
            script_lines = session.scalars(
                select(ScriptLine).where(ScriptLine.line_type == ScriptLineType.SPACING)
            ).all()
            self.assertEqual(1, len(script_lines))
            self.assertEqual(ScriptLineType.SPACING, script_lines[0].line_type)

            # Verify no line_parts created
            line_parts = session.scalars(select(ScriptLinePart)).all()
            self.assertEqual(0, len(line_parts))

    def test_post_spacing_line_rejects_with_line_parts(self):
        """Test creating a SPACING line with line_parts returns 400."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 4,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": None,
                        "character_group_id": None,
                        "line_text": "This should fail",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("cannot have line parts", response_body["message"])

    def test_post_stage_direction_succeeds(self):
        """Test creating a STAGE_DIRECTION with valid data succeeds."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 2,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": None,
                        "character_group_id": None,
                        "line_text": "Enter stage left",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)

        # Verify in database
        with self._app.get_db().sessionmaker() as session:
            script_lines = session.scalars(
                select(ScriptLine).where(
                    ScriptLine.line_type == ScriptLineType.STAGE_DIRECTION
                )
            ).all()
            self.assertEqual(1, len(script_lines))
            self.assertEqual(ScriptLineType.STAGE_DIRECTION, script_lines[0].line_type)

            line_parts = session.scalars(select(ScriptLinePart)).all()
            self.assertEqual(1, len(line_parts))
            self.assertEqual("Enter stage left", line_parts[0].line_text)

    def test_post_stage_direction_rejects_multiple_parts(self):
        """Test STAGE_DIRECTION with >1 line_part returns 400."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 2,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": None,
                        "character_group_id": None,
                        "line_text": "Enter",
                    },
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 1,
                        "character_id": None,
                        "character_group_id": None,
                        "line_text": "Exit",
                    },
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("must have exactly 1 line part", response_body["message"])

    def test_post_stage_direction_allows_with_character(self):
        """Test STAGE_DIRECTION with character_id is accepted."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 2,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Enter stage left",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)

    def test_post_stage_direction_rejects_with_both_character_and_group(self):
        """Test STAGE_DIRECTION with both character_id and character_group_id returns 400."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 2,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": self.character_group_id,
                        "line_text": "Enter",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn(
            "cannot have both character and character group", response_body["message"]
        )

    def test_post_stage_direction_rejects_empty_text(self):
        """Test STAGE_DIRECTION with empty/whitespace text returns 400."""
        lines = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 1,
                "line_type": 2,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": None,
                        "character_group_id": None,
                        "line_text": "   ",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("must contain text", response_body["message"])


class _ScriptPatchTestSetup(DigiScriptTestCase):
    """Seed a Show/Script/Revision/Act/Scene/Character/admin User and a ready
    JWT, for PATCH regression tests against ``/api/v1/show/script``."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Test"
            )
            session.add(revision)
            session.flush()
            self.revision_id = revision.id
            script.current_revision = revision.id

            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            self.act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            self.scene_id = scene.id

            character = Character(show_id=show.id, name="Character A")
            session.add(character)
            session.flush()
            self.character_id = character.id

            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            self.user_id = admin.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def _make_line(self, page, line_id, parts=1, act_id=None, scene_id=None, text=None):
        return {
            "id": line_id,
            "act_id": act_id if act_id is not None else self.act_id,
            "scene_id": scene_id if scene_id is not None else self.scene_id,
            "page": page,
            "line_type": 1,
            "line_parts": [
                {
                    "id": None,
                    "line_id": line_id,
                    "part_index": i,
                    "character_id": self.character_id,
                    "character_group_id": None,
                    "line_text": text if text is not None else f"Part {i}",
                }
                for i in range(parts)
            ],
            "stage_direction_style_id": None,
        }


class TestPatchLinePartCountChange(_ScriptPatchTestSetup):
    """Regression tests for page-boundary corruption when line_parts count changes.

    When a line's line_parts array grows, deep-object-diff classifies the line index
    as both "added" and "updated". Previously, the backend treated this as "added"
    (creating a new association without removing the old), which left a split
    doubly-linked list and broke the page boundary.
    """

    def test_patch_existing_line_adding_line_part_does_not_corrupt_page(self):
        """PATCH a line with status added (misclassified by deep-object-diff when line_parts
        grows) should not create a duplicate association or leave the old one dangling.
        After the PATCH, GET should return 200 and yield exactly one association per line.
        """
        # Create one line on page 1 with 1 part
        post_body = [self._make_line(1, None, 1)]
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(post_body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        get_resp = self.fetch(
            "/api/v1/show/script?page=1",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        existing_line = tornado.escape.json_decode(get_resp.body)["lines"][0]
        line_id = existing_line["id"]

        # PATCH the line with status=added (as deep-object-diff would send it when
        # a line_part is added) but with the existing line id present
        updated_line = self._make_line(1, line_id, 2)  # now 2 parts
        patch_data = {
            "page": [updated_line],
            "status": {"added": [0], "updated": [], "deleted": [], "inserted": []},
        }
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="PATCH",
            body=tornado.escape.json_encode(patch_data),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # GET must still work (no "Failed to establish page line order")
        get_resp = self.fetch(
            "/api/v1/show/script?page=1",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, get_resp.code)
        lines = tornado.escape.json_decode(get_resp.body)["lines"]
        self.assertEqual(1, len(lines))
        self.assertEqual(2, len(lines[0]["line_parts"]))

        # Exactly one association must exist for this revision (no duplicates)
        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == self.revision_id
                )
            ).all()
            self.assertEqual(
                1, len(assocs), "Must have exactly 1 association — no duplicates"
            )
            self.assertNotEqual(
                line_id, assocs[0].line_id, "Association must point to new line"
            )

    def test_patch_page_n_then_page_n_plus_1_boundary_intact(self):
        """Patching both page 1 and page 2 with status=added on existing IDs must not
        corrupt the page boundary.

        Without the fix the failure is:
          1. PATCH page 1 (status=added) creates new associations but leaves old ones.
          2. PATCH page 2 (status=added) looks up the first page-2 line's previous_line
             (which still points to the OLD last page-1 line), creates a new association
             also pointing to that old line.
          3. GET page 2 now finds TWO associations with previous_line.page == 1 → 400.

        With the fix both PATCHes route through "updated", old associations are replaced,
        and GET page 2 returns 200 with exactly one association for the page.
        """
        # Create 2 lines on page 1 and 1 line on page 2 via POST
        post_p1 = [
            self._make_line(1, None, 1),
            self._make_line(1, None, 1),
        ]
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(post_p1),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        post_p2 = [self._make_line(2, None, 1)]
        response = self.fetch(
            "/api/v1/show/script?page=2",
            method="POST",
            body=tornado.escape.json_encode(post_p2),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Get existing line IDs for both pages
        get_p1 = tornado.escape.json_decode(
            self.fetch(
                "/api/v1/show/script?page=1",
                headers={"Authorization": f"Bearer {self.token}"},
            ).body
        )
        line1_id = get_p1["lines"][0]["id"]
        line2_id = get_p1["lines"][1]["id"]

        get_p2 = tornado.escape.json_decode(
            self.fetch(
                "/api/v1/show/script?page=2",
                headers={"Authorization": f"Bearer {self.token}"},
            ).body
        )
        line3_id = get_p2["lines"][0]["id"]

        # PATCH page 1: both lines with status=added (simulating deep-object-diff
        # when line_parts count increases on existing lines)
        patch_p1 = {
            "page": [
                self._make_line(1, line1_id, 2),
                self._make_line(1, line2_id, 2),
            ],
            "status": {"added": [0, 1], "updated": [], "deleted": [], "inserted": []},
        }
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="PATCH",
            body=tornado.escape.json_encode(patch_p1),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # PATCH page 2 with status=added too — this is the step that creates the second
        # duplicate association pointing to the old last-page-1 line.
        patch_p2 = {
            "page": [self._make_line(2, line3_id, 2)],
            "status": {"added": [0], "updated": [], "deleted": [], "inserted": []},
        }
        response = self.fetch(
            "/api/v1/show/script?page=2",
            method="PATCH",
            body=tornado.escape.json_encode(patch_p2),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # GET page 2 must return 200 — without the fix this returns 400
        # "Failed to establish page line order"
        get_p2_after = self.fetch(
            "/api/v1/show/script?page=2",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(
            200,
            get_p2_after.code,
            "GET page 2 must succeed after patching both pages with status=added",
        )
        p2_lines = tornado.escape.json_decode(get_p2_after.body)["lines"]
        self.assertEqual(1, len(p2_lines))

        # Exactly one association must exist for page 2 (no duplicates)
        with self._app.get_db().sessionmaker() as session:
            assocs_p2 = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == self.revision_id,
                    ScriptLineRevisionAssociation.line.has(page=2),
                )
            ).all()
            self.assertEqual(
                1, len(assocs_p2), "Must have exactly 1 association for page 2"
            )
            prev_line = assocs_p2[0].previous_line
            self.assertIsNotNone(
                prev_line, "Page 2 first line must have a previous line"
            )
            self.assertEqual(1, prev_line.page, "Previous line must be on page 1")


class TestPatchAppendNewLineToNonLastPage(_ScriptPatchTestSetup):
    """Regression tests for the "stuck page" bug (collab mode could never reach
    the real last page of a script).

    A genuinely new line (no id) appended to the end of a page that is NOT the
    script's last page is classified by the frontend diff as "added", the same
    status used for a true end-of-script append. ``create_new_line`` used to
    splice it in one-directionally: it set the new association's previous_line
    but never its next_line, and never fixed the real next line's previous_line
    — silently severing the forward chain to every page after it, even though
    those associations still exist in the table. The classic per-page GET
    endpoint never notices (it only needs local, per-page ordering), which is
    why collaborative mode — which walks the whole document as one chain — was
    the only place this ever surfaced, as an editor that could never page past
    the break.
    """

    def test_appending_a_blank_line_to_page_one_preserves_the_link_to_page_two(self):
        # Page 1 has one line, page 2 has one line (this is what makes page 1
        # "not the last page" — the scenario that `addBlankLine` never excludes).
        post_p1 = [self._make_line(1, None, text="Page 1 line")]
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(post_p1),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        post_p2 = [self._make_line(2, None, text="Page 2 line")]
        response = self.fetch(
            "/api/v1/show/script?page=2",
            method="POST",
            body=tornado.escape.json_encode(post_p2),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        line1_id = tornado.escape.json_decode(
            self.fetch(
                "/api/v1/show/script?page=1",
                headers={"Authorization": f"Bearer {self.token}"},
            ).body
        )["lines"][0]["id"]
        line2_id = tornado.escape.json_decode(
            self.fetch(
                "/api/v1/show/script?page=2",
                headers={"Authorization": f"Bearer {self.token}"},
            ).body
        )["lines"][0]["id"]

        # PATCH page 1: the existing line plus one brand-new blank line appended
        # after it — exactly what the "add line" button sends, with status=added
        # on the new (id == None) index, same as `addBlankLine` in scriptConfig.ts.
        patch_p1 = {
            "page": [
                self._make_line(1, line1_id, text="Page 1 line"),
                self._make_line(1, None, text="Appended blank line"),
            ],
            "status": {"added": [1], "updated": [], "deleted": [], "inserted": []},
        }
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="PATCH",
            body=tornado.escape.json_encode(patch_p1),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == self.revision_id
                )
            ).all()
            by_line = {a.line_id: a for a in assocs}
            self.assertEqual(3, len(assocs))

            appended = next(a for a in assocs if a.line_id not in (line1_id, line2_id))

            # The new line must sit between the two original lines in both
            # directions — not dead-end, and not skip over line 2.
            self.assertEqual(appended.previous_line_id, line1_id)
            self.assertEqual(
                appended.next_line_id,
                line2_id,
                "Appending to a non-last page must not sever the link to the "
                "next page's first line",
            )
            self.assertEqual(by_line[line1_id].next_line_id, appended.line_id)
            self.assertEqual(by_line[line2_id].previous_line_id, appended.line_id)

            # A full head-to-tail walk must reach every line.
            head = next(a for a in assocs if a.previous_line_id is None)
            walked = []
            current = head
            while current is not None:
                walked.append(current.line_id)
                current = by_line.get(current.next_line_id)
            self.assertEqual(3, len(walked))


class TestPostNewPageAfterEmptyingAMiddlePage(_ScriptPatchTestSetup):
    """Regression tests for the second entry point to this PR's splice bug:
    the classic POST "new page" handler had the identical
    ``previous_lines[-1].next_line_id = line_obj.id`` overwrite, reachable by
    POSTing a page's content back after every line on it was deleted (rather
    than PATCHing it with an "added"/"inserted" line) — the same "stuck page"
    symptom could resurface through this unfixed path.
    """

    def _post_page(self, page, text):
        response = self.fetch(
            f"/api/v1/show/script?page={page}",
            method="POST",
            body=tornado.escape.json_encode([self._make_line(page, None, text=text)]),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)
        return tornado.escape.json_decode(
            self.fetch(
                f"/api/v1/show/script?page={page}",
                headers={"Authorization": f"Bearer {self.token}"},
            ).body
        )["lines"][0]["id"]

    def _empty_page_by_bridging_neighbours(self, session, emptied_line_id):
        """Delete *emptied_line_id*'s association and bridge its neighbours
        directly — simulating the state after that page's last line was
        properly deleted (not what this test is exercising), so the POST
        handler's own splice logic is what's actually under test."""
        assoc = session.get(
            ScriptLineRevisionAssociation, (self.revision_id, emptied_line_id)
        )
        prev_assoc, next_assoc = assoc.previous_line, assoc.next_line
        if prev_assoc is not None:
            prev_a = session.get(
                ScriptLineRevisionAssociation, (self.revision_id, prev_assoc.id)
            )
            prev_a.next_line_id = next_assoc.id if next_assoc else None
        if next_assoc is not None:
            next_a = session.get(
                ScriptLineRevisionAssociation, (self.revision_id, next_assoc.id)
            )
            next_a.previous_line_id = prev_assoc.id if prev_assoc else None
        session.delete(assoc)
        session.commit()

    def test_repopulating_an_emptied_middle_page_preserves_the_link_onward(self):
        line1_id = self._post_page(1, "Page 1 line")
        line2_id = self._post_page(2, "Page 2 line")
        line3_id = self._post_page(3, "Page 3 line")

        with self._app.get_db().sessionmaker() as session:
            self._empty_page_by_bridging_neighbours(session, line2_id)

        new_line2_id = self._post_page(2, "Repopulated page 2 line")

        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == self.revision_id
                )
            ).all()
            by_line = {a.line_id: a for a in assocs}
            self.assertEqual(3, len(assocs))  # line1, line3, and the new page-2 line

            self.assertEqual(by_line[line1_id].next_line_id, new_line2_id)
            self.assertEqual(by_line[new_line2_id].previous_line_id, line1_id)
            self.assertEqual(
                by_line[new_line2_id].next_line_id,
                line3_id,
                "Re-POSTing a page after it was emptied must not sever the "
                "link to the next page",
            )
            self.assertEqual(by_line[line3_id].previous_line_id, new_line2_id)

    def test_repopulating_with_several_lines_links_the_last_one_onward(self):
        line1_id = self._post_page(1, "Page 1 line")
        line2_id = self._post_page(2, "Page 2 line")
        line3_id = self._post_page(3, "Page 3 line")
        headers = {"Authorization": f"Bearer {self.token}"}

        response = self.fetch(
            "/api/v1/show/script?page=2",
            method="PATCH",
            body=tornado.escape.json_encode(
                {
                    "page": [self._make_line(2, line2_id)],
                    "status": {
                        "added": [],
                        "updated": [],
                        "deleted": [0],
                        "inserted": [],
                    },
                }
            ),
            headers=headers,
        )
        self.assertEqual(200, response.code)

        response = self.fetch(
            "/api/v1/show/script?page=2",
            method="POST",
            body=tornado.escape.json_encode(
                [self._make_line(2, None) for _ in range(3)]
            ),
            headers=headers,
        )
        self.assertEqual(200, response.code)
        new_ids = [
            line["id"]
            for line in tornado.escape.json_decode(
                self.fetch("/api/v1/show/script?page=2", headers=headers).body
            )["lines"]
        ]
        self.assertEqual(3, len(new_ids))

        with self._app.get_db().sessionmaker() as session:
            links = {
                a.line_id: (a.previous_line_id, a.next_line_id)
                for a in session.scalars(select(ScriptLineRevisionAssociation))
            }
        order = [line1_id, *new_ids, line3_id]
        self.assertEqual(
            dict(zip(order, zip([None, *order], [*order[1:], None]))), links
        )

    # A dedicated test for the dangling-pointer / 409 branch (previous_lines[-1]
    # .next_line_id pointing at a line with no association in this revision) was
    # tried and dropped: the composite self-referential FK on next_line_id
    # (deferred, but still enforced at commit) already makes that state
    # impossible to construct through the app's own engine, including for test
    # setup — which is exactly why it's a defensive branch rather than a
    # reachable one under normal operation. The identical logic in
    # create_new_line has a direct test (test_line_helpers.py) that exercises
    # it pre-commit, where it actually would manifest if it ever did (e.g. via
    # a migration that disables FK enforcement, as this PR's other findings
    # already established is possible).


class TestPostPageThatAlreadyHasLines(_ScriptPatchTestSetup):
    """POSTing a page which already has lines in the current revision must be
    rejected: a second copy breaks the line order (issue #1676)."""

    def _post(self, page, texts):
        return self.fetch(
            f"/api/v1/show/script?page={page}",
            method="POST",
            body=tornado.escape.json_encode(
                [self._make_line(page, None, text=text) for text in texts]
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _snapshot(self):
        """Every line row, and the current order of every association."""
        with self._app.get_db().sessionmaker() as session:
            lines = set(session.scalars(select(ScriptLine.id)).all())
            order = {
                (a.revision_id, a.line_id, a.previous_line_id, a.next_line_id)
                for a in session.scalars(select(ScriptLineRevisionAssociation)).all()
            }
        return lines, order

    def _assert_repost_rejected(self, page):
        before = self._snapshot()

        response = self._post(page, ["Second copy A", "Second copy B"])

        self.assertEqual(409, response.code)
        self.assertEqual(
            f"Page {page} already has lines, so it cannot be created again.",
            tornado.escape.json_decode(response.body)["message"],
        )
        self.assertEqual(before, self._snapshot())

        get_response = self.fetch(f"/api/v1/show/script?page={page}")
        self.assertEqual(200, get_response.code)
        self.assertEqual(
            ["First A", "First B"],
            [
                line["line_parts"][0]["line_text"]
                for line in tornado.escape.json_decode(get_response.body)["lines"]
            ],
        )

    def test_posting_first_page_twice_is_rejected(self):
        self.assertEqual(200, self._post(1, ["First A", "First B"]).code)

        self._assert_repost_rejected(1)

    def test_posting_later_page_twice_is_rejected(self):
        self.assertEqual(200, self._post(1, ["Page one"]).code)
        self.assertEqual(200, self._post(2, ["First A", "First B"]).code)

        self._assert_repost_rejected(2)

    def test_lines_in_another_revision_do_not_block_the_page(self):
        self.assertEqual(200, self._post(1, ["Old revision"]).code)
        with self._app.get_db().sessionmaker() as session:
            script = session.scalars(select(Script)).one()
            revision = ScriptRevision(
                script_id=script.id, revision=2, description="Empty"
            )
            session.add(revision)
            session.flush()
            script.current_revision = revision.id
            session.commit()

        self.assertEqual(200, self._post(1, ["New revision"]).code)

    def test_lines_for_a_different_page_than_requested_are_rejected(self):
        self.assertEqual(200, self._post(1, ["First A", "First B"]).code)
        before = self._snapshot()

        response = self.fetch(
            "/api/v1/show/script?page=2",
            method="POST",
            body=tornado.escape.json_encode(
                [self._make_line(2, None), self._make_line(1, None)]
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(400, response.code)
        self.assertEqual(before, self._snapshot())


class TestPageNumberBounds(_ScriptPatchTestSetup):
    """Page numbers start at 1. A line stored below that sits outside the line
    order, and its page cannot be loaded (issue #1691)."""

    def _send(self, method, page, body=None):
        return self.fetch(
            f"/api/v1/show/script?page={page}",
            method=method,
            body=None if body is None else tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _snapshot(self):
        with self._app.get_db().sessionmaker() as session:
            lines = {
                (line.id, line.page) for line in session.scalars(select(ScriptLine))
            }
            order = {
                (a.revision_id, a.line_id, a.previous_line_id, a.next_line_id)
                for a in session.scalars(select(ScriptLineRevisionAssociation))
            }
        return lines, order

    def _seed_first_page(self):
        response = self._send("POST", 1, [self._make_line(1, None, text="First")])
        self.assertEqual(200, response.code)
        with self._app.get_db().sessionmaker() as session:
            return session.scalars(select(ScriptLine.id)).one()

    def _seed_lines(self, *pages):
        """POST one line for each entry, grouped by page, and return their ids."""
        for page in sorted(set(pages)):
            lines = [self._make_line(page, None) for p in pages if p == page]
            self.assertEqual(200, self._send("POST", page, lines).code)
        with self._app.get_db().sessionmaker() as session:
            return session.scalars(select(ScriptLine.id).order_by(ScriptLine.id)).all()

    def _assert_rejected(self, response, message, before):
        self.assertEqual(400, response.code)
        self.assertEqual(message, tornado.escape.json_decode(response.body)["message"])
        self.assertEqual(before, self._snapshot())

    def test_page_below_one_is_rejected(self):
        line_id = self._seed_first_page()
        before = self._snapshot()

        for page in (0, -1):
            requests = {
                "GET": None,
                "POST": [self._make_line(page, None)],
                "PATCH": {
                    "page": [self._make_line(page, line_id)],
                    "status": {
                        "added": [],
                        "updated": [0],
                        "deleted": [],
                        "inserted": [],
                    },
                },
            }
            for method, body in requests.items():
                with self.subTest(method=method, page=page):
                    self._assert_rejected(
                        self._send(method, page, body),
                        "Page must be a whole number of 1 or more",
                        before,
                    )

    def test_page_which_is_not_a_number_is_rejected(self):
        before = self._snapshot()

        for method, body in (("GET", None), ("POST", []), ("PATCH", {})):
            with self.subTest(method=method):
                self._assert_rejected(
                    self._send(method, "one", body),
                    "Page must be a whole number of 1 or more",
                    before,
                )

    def test_patch_line_for_a_different_page_than_requested_is_rejected(self):
        line_id, second_id = self._seed_lines(1, 1)
        before = self._snapshot()
        # A valid change first, so the rejection has something to roll back
        valid = self._make_line(1, line_id, text="Changed")
        cases = {
            "added": self._make_line(0, None),
            "inserted": self._make_line(0, None),
            "updated": self._make_line(0, second_id),
        }

        for change, bad_line in cases.items():
            with self.subTest(change=change):
                lines = [valid, bad_line]
                if change != "updated":
                    lines.insert(1, self._make_line(1, second_id))
                status = {"added": [], "updated": [0], "inserted": [], "deleted": []}
                status[change].append(len(lines) - 1)

                self._assert_rejected(
                    self._send("PATCH", 1, {"page": lines, "status": status}),
                    "Line page does not match the requested page",
                    before,
                )

    def test_patch_cannot_put_an_existing_line_on_another_page(self):
        """Otherwise any page number can be created, and compiling walks every
        page up to the highest one on the event loop."""
        _, second_id = self._seed_lines(1, 2)
        before = self._snapshot()
        cases = {
            "moved": ([self._make_line(40000, second_id)], {"updated": [0]}),
            "added after an unchanged line": (
                [self._make_line(2, second_id), self._make_line(5000, None)],
                {"added": [1]},
            ),
        }
        pages = {"moved": 40000, "added after an unchanged line": 5000}

        for name, (lines, changes) in cases.items():
            with self.subTest(name):
                status = {"added": [], "updated": [], "deleted": [], "inserted": []}
                status.update(changes)
                self._assert_rejected(
                    self._send("PATCH", pages[name], {"page": lines, "status": status}),
                    "Line is not stored on the requested page",
                    before,
                )

    def test_page_too_large_to_store_is_rejected(self):
        before = self._snapshot()

        for method, body in (("GET", None), ("POST", []), ("PATCH", {})):
            with self.subTest(method=method):
                self._assert_rejected(
                    self._send(method, 2**63, body),
                    "Page must be a whole number of 1 or more",
                    before,
                )

    def test_patch_of_a_later_page_with_no_lines_is_rejected(self):
        self._seed_lines(1)
        before = self._snapshot()
        status = {"added": [], "updated": [], "deleted": [], "inserted": []}

        self._assert_rejected(
            self._send("PATCH", 2, {"page": [], "status": status}),
            "Cannot establish line order as first line has no ID",
            before,
        )

    def test_patch_line_not_stored_on_the_requested_page_is_rejected(self):
        first_id, second_id = self._seed_lines(1, 2)
        with self._app.get_db().sessionmaker() as session:
            # Legacy data: a line with no page at all
            unpaged = ScriptLine(page=None, line_type=ScriptLineType.DIALOGUE)
            session.add(unpaged)
            session.flush()
            session.add(
                ScriptLineRevisionAssociation(
                    revision_id=self.revision_id, line_id=unpaged.id
                )
            )

            # A line which only another revision has
            other_revision = ScriptRevision(
                script_id=session.scalars(select(Script.id)).one(),
                revision=2,
                description="Other",
            )
            other_line = ScriptLine(page=1, line_type=ScriptLineType.DIALOGUE)
            session.add_all([other_revision, other_line])
            session.flush()
            session.add(
                ScriptLineRevisionAssociation(
                    revision_id=other_revision.id, line_id=other_line.id
                )
            )
            session.commit()
            unpaged_id = unpaged.id
            other_revision_line_id = other_line.id
        before = self._snapshot()
        cases = {
            "from a later page": [
                self._make_line(1, first_id),
                self._make_line(1, second_id),
            ],
            "with no page": [
                self._make_line(1, first_id),
                self._make_line(1, unpaged_id),
            ],
            "only in another revision": [
                self._make_line(1, first_id),
                self._make_line(1, other_revision_line_id),
            ],
            "not in the revision": [
                self._make_line(1, 9999),
                self._make_line(1, None),
            ],
        }

        for name, lines in cases.items():
            with self.subTest(name):
                status = {"added": [], "updated": [], "deleted": [], "inserted": []}
                status["added" if lines[1]["id"] is None else "updated"].append(1)
                self._assert_rejected(
                    self._send("PATCH", 1, {"page": lines, "status": status}),
                    "Line is not stored on the requested page",
                    before,
                )


class _LineOrderTestSetup(_ScriptPatchTestSetup):
    """Drive the script API and check the stored line chain across pages."""

    def _send(self, method, page, body=None):
        return self.fetch(
            f"/api/v1/show/script?page={page}",
            method=method,
            body=None if body is None else tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _post(self, page, *texts):
        return self._send(
            "POST", page, [self._make_line(page, None, text=text) for text in texts]
        )

    def _patch(self, page, lines, **changes):
        status = {"added": [], "updated": [], "deleted": [], "inserted": []}
        status.update(changes)
        return self._send("PATCH", page, {"page": lines, "status": status})

    def _page(self, page):
        """The lines of a page, as request bodies ready to be sent back."""
        response = self._send("GET", page)
        self.assertEqual(200, response.code)
        return [
            self._make_line(page, line["id"], text=line["line_parts"][0]["line_text"])
            for line in tornado.escape.json_decode(response.body)["lines"]
        ]

    def _empty(self, page):
        lines = self._page(page)
        response = self._patch(page, lines, deleted=list(range(len(lines))))
        self.assertEqual(200, response.code)

    def _assert_script(self, **pages):
        """Check every page's lines, and that one chain joins them both ways.

        :param pages: ``p1=["text"]`` for each page which has lines.
        """
        expected = {int(key[1:]): texts for key, texts in pages.items()}
        ids = []
        for page in range(1, max(expected, default=0) + 1):
            lines = self._page(page)
            self.assertEqual(
                expected.get(page, []),
                [line["line_parts"][0]["line_text"] for line in lines],
                f"page {page}",
            )
            ids.extend(line["id"] for line in lines)

        with self._app.get_db().sessionmaker() as session:
            links = {
                a.line_id: (a.previous_line_id, a.next_line_id)
                for a in session.scalars(
                    select(ScriptLineRevisionAssociation).where(
                        ScriptLineRevisionAssociation.revision_id == self.revision_id
                    )
                )
            }
        self.assertEqual(dict(zip(ids, zip([None, *ids], [*ids[1:], None]))), links)


class TestEmptiedPages(_LineOrderTestSetup):
    """Emptying a page must leave the pages around it usable (issue #1677)."""

    def setUp(self):
        super().setUp()
        for page in (1, 2, 3):
            self.assertEqual(200, self._post(page, f"P{page}").code)

    def test_emptied_first_page_leaves_later_pages_loadable(self):
        self._empty(1)

        self._assert_script(p2=["P2"], p3=["P3"])

    def test_emptied_middle_page_leaves_later_pages_loadable(self):
        self._empty(2)

        self._assert_script(p1=["P1"], p3=["P3"])

    def test_emptied_last_page(self):
        self._empty(3)

        self._assert_script(p1=["P1"], p2=["P2"])

    def test_new_page_after_an_emptied_one(self):
        self._empty(2)

        self.assertEqual(200, self._post(4, "P4").code)

        self._assert_script(p1=["P1"], p3=["P3"], p4=["P4"])

    def test_first_page_posted_again_links_to_the_following_page(self):
        self._empty(1)

        self.assertEqual(200, self._post(1, "New A", "New B").code)

        self._assert_script(p1=["New A", "New B"], p2=["P2"], p3=["P3"])

    def test_first_page_posted_again_past_an_emptied_second_page(self):
        self._empty(1)
        self._empty(2)

        self.assertEqual(200, self._post(1, "New").code)

        self._assert_script(p1=["New"], p3=["P3"])

    def test_page_after_an_emptied_one_can_be_edited(self):
        for emptied, edited in ((1, 2), (2, 3)):
            with self.subTest(emptied=emptied):
                self._empty(emptied)
                lines = self._page(edited)
                lines[0]["line_parts"][0]["line_text"] = f"Edited {edited}"
                self.assertEqual(200, self._patch(edited, lines, updated=[0]).code)

        self._assert_script(p3=["Edited 3"])

    def test_compiled_script_includes_pages_after_an_emptied_one(self):
        self._empty(2)

        self.io_loop.run_sync(
            lambda: CompiledScript.compile_script(self._app, self.revision_id)
        )

        compiled = CompiledScript.load_compiled_script(self._app, self.revision_id)
        self.assertEqual(
            ["P1", "P3"],
            [
                line["line_parts"][0]["line_text"]
                for page in ("1", "2", "3")
                for line in compiled[page]
            ],
        )


class TestPatchKeepsOneLineOrder(_LineOrderTestSetup):
    """A PATCH must never leave a page with two first lines (issue #1684)."""

    def setUp(self):
        super().setUp()
        self.assertEqual(200, self._post(1, "A", "B").code)
        self.assertEqual(200, self._post(2, "C").code)

    def _assert_rejected(self, response):
        self.assertEqual(400, response.code)
        self.assertEqual(
            "This page no longer matches the saved script. Note down any changes you "
            "want to keep, then reload",
            tornado.escape.json_decode(response.body)["message"],
        )
        self._assert_script(p1=["A", "B"], p2=["C"])

    def test_leaving_out_an_existing_line_is_rejected(self):
        a, b = self._page(1)
        for name, lines in {"all": [], "first": [b], "last": [a]}.items():
            with self.subTest(name):
                added = [len(lines)]
                lines = [*lines, self._make_line(1, None, text="New")]
                self._assert_rejected(self._patch(1, lines, added=added))

    def test_reordering_existing_lines_is_rejected(self):
        a, b = self._page(1)

        self._assert_rejected(self._patch(1, [b, a]))

    def test_sending_a_line_twice_is_rejected(self):
        a, b = self._page(1)

        self._assert_rejected(self._patch(1, [a, b, b]))

    def test_new_line_reported_as_updated_or_not_at_all(self):
        """The classic editor's diff can report a new line as "updated", or miss
        it, when lines were both appended and inserted before saving."""
        a, b = self._page(1)
        new = [self._make_line(1, None, text=text) for text in ("N1", "X", "N2")]

        response = self._patch(1, [a, b, *new], updated=[3], inserted=[4])

        self.assertEqual(200, response.code)
        self._assert_script(p1=["A", "B", "N1", "X", "N2"], p2=["C"])

    def test_deleting_every_line_and_adding_one(self):
        """The classic editor sends this when a page is cleared and rewritten."""
        for page in (1, 2):
            with self.subTest(page=page):
                lines = self._page(page)
                count = len(lines)
                lines.append(self._make_line(page, None, text=f"New {page}"))
                response = self._patch(
                    page, lines, deleted=list(range(count)), added=[count]
                )
                self.assertEqual(200, response.code)

        self._assert_script(p1=["New 1"], p2=["New 2"])

    def test_inserting_after_a_first_line_which_is_deleted(self):
        a, b = self._page(1)

        response = self._patch(
            1,
            [a, self._make_line(1, None, text="New"), b],
            deleted=[0],
            inserted=[1],
        )

        self.assertEqual(200, response.code)
        self._assert_script(p1=["New", "B"], p2=["C"])

    def test_new_line_ahead_of_the_first_line(self):
        for page, status in ((1, "added"), (2, "inserted")):
            with self.subTest(page=page):
                lines = [self._make_line(page, None, text=f"New {page}")]
                lines += self._page(page)
                response = self._patch(page, lines, **{status: [0]})
                self.assertEqual(200, response.code)

        self._assert_script(p1=["New 1", "A", "B"], p2=["New 2", "C"])

    def test_mixed_changes_keep_one_chain(self):
        a, b = self._page(1)
        a["line_parts"][0]["line_text"] = "Edited A"
        response = self._patch(
            1,
            [a, self._make_line(1, None, text="New"), b],
            updated=[0],
            inserted=[1],
            deleted=[2],
        )

        self.assertEqual(200, response.code)
        self._assert_script(p1=["Edited A", "New"], p2=["C"])


class TestPagesAroundLinesWithoutAPage(_LineOrderTestSetup):
    """Older data can hold lines with no page number. The pages around them must
    still load, unless one of them would be missing a line."""

    def _seed(self, *pages):
        with self._app.get_db().sessionmaker() as session:
            associations = []
            for index, page in enumerate(pages):
                line = ScriptLine(page=page, line_type=ScriptLineType.DIALOGUE)
                session.add(line)
                session.flush()
                session.add(
                    ScriptLinePart(line_id=line.id, part_index=0, line_text=f"{index}")
                )
                association = ScriptLineRevisionAssociation(
                    revision_id=self.revision_id, line_id=line.id
                )
                session.add(association)
                associations.append(association)
            session.flush()
            for before, after in zip(associations, associations[1:]):
                before.next_line_id = after.line_id
                after.previous_line_id = before.line_id
            session.commit()

    def _texts(self, page):
        return [line["line_parts"][0]["line_text"] for line in self._page(page)]

    def test_pages_load_and_compile(self):
        for pages, expected in (
            ((1, None, 2), {1: ["0"], 2: ["2"]}),
            ((None, 1), {1: ["1"]}),
        ):
            with self.subTest(pages=pages):
                with self._app.get_db().sessionmaker() as session:
                    for association in session.scalars(
                        select(ScriptLineRevisionAssociation)
                    ):
                        session.delete(association)
                self._seed(*pages)

                for page, texts in expected.items():
                    self.assertEqual(texts, self._texts(page))
                self.io_loop.run_sync(
                    lambda: CompiledScript.compile_script(self._app, self.revision_id)
                )
                compiled = CompiledScript.load_compiled_script(
                    self._app, self.revision_id
                )
                self.assertEqual(
                    {str(page): texts for page, texts in expected.items()},
                    {
                        page: [line["line_parts"][0]["line_text"] for line in lines]
                        for page, lines in compiled.items()
                    },
                )


class TestRejectedRequestsChangeNothing(_LineOrderTestSetup):
    """A request is applied in one go or not at all."""

    def setUp(self):
        super().setUp()
        self.assertEqual(200, self._post(1, "A", "B", "C").code)

    def _rows(self):
        with self._app.get_db().sessionmaker() as session:
            return (
                set(session.scalars(select(ScriptLine.id))),
                {
                    (c.line_id, c.cue_id)
                    for c in session.scalars(select(CueAssociation))
                },
                set(session.scalars(select(ScriptCuts.line_part_id))),
            )

    def _add_cue_and_cut(self, line_id):
        with self._app.get_db().sessionmaker() as session:
            cue_type = CueType(show_id=self.show_id, prefix="LX", description="")
            session.add(cue_type)
            session.flush()
            cue = Cue(cue_type_id=cue_type.id, ident="1")
            session.add(cue)
            session.flush()
            session.add(
                CueAssociation(
                    revision_id=self.revision_id, line_id=line_id, cue_id=cue.id
                )
            )
            part = session.scalars(
                select(ScriptLinePart).where(ScriptLinePart.line_id == line_id)
            ).one()
            session.add(ScriptCuts(revision_id=self.revision_id, line_part_id=part.id))

    def test_invalid_line_after_a_new_one(self):
        """With nothing else changed, a partial save would commit cleanly and
        leave page 1 with two first lines."""
        lines = [
            *self._page(1),
            self._make_line(1, None, text="New"),
            self._make_line(1, None, parts=0),
        ]
        before = self._rows()

        response = self._patch(1, lines, added=[3, 4])

        self.assertEqual(400, response.code)
        self.assertEqual(before, self._rows())
        self._assert_script(p1=["A", "B", "C"])

    def test_invalid_line_after_other_changes(self):
        a, b, c = self._page(1)
        self._add_cue_and_cut(a["id"])
        self._add_cue_and_cut(b["id"])
        before = self._rows()
        a["line_parts"][0]["line_text"] = "Edited"
        invalid = self._make_line(1, None, parts=0)

        response = self._patch(
            1,
            [a, b, c, self._make_line(1, None, text="New"), invalid],
            updated=[0],
            deleted=[1],
            added=[3, 4],
        )

        self.assertEqual(400, response.code)
        self.assertEqual(before, self._rows())
        self._assert_script(p1=["A", "B", "C"])

    def test_page_which_can_only_be_partly_read(self):
        """A line the page's order doesn't reach must not be relinked around."""
        lines = self._page(1)
        with self._app.get_db().sessionmaker() as session:
            session.get(
                ScriptLineRevisionAssociation, (self.revision_id, lines[0]["id"])
            ).next_line_id = None

        response = self._patch(1, lines[:1])

        self.assertEqual(400, response.code)
        self.assertEqual(
            "Failed to establish page line order on page 1",
            tornado.escape.json_decode(response.body)["message"],
        )

    def test_posting_a_page_after_an_empty_one(self):
        response = self._post(3, "Too far")

        self.assertEqual(400, response.code)
        self.assertEqual(
            "Previous page does not contain any lines",
            tornado.escape.json_decode(response.body)["message"],
        )
        self._assert_script(p1=["A", "B", "C"])


class TestMalformedRequestBodies(_LineOrderTestSetup):
    """A body which cannot be read is refused, and nothing is stored (issue #1771)."""

    def setUp(self):
        super().setUp()
        self.assertEqual(200, self._post(1, "A").code)
        [self.stored] = self._page(1)

    def _assert_refused(self, method, page, body):
        response = self.fetch(
            f"/api/v1/show/script?page={page}",
            method=method,
            body=body if isinstance(body, str) else tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(400, response.code, body)
        self._assert_script(p1=["A"])

    def _bad_lines(self, page):
        """Lines which are each wrong in one way."""
        line = self._make_line(page, None, text="New")
        [part] = line["line_parts"]
        yield from (1, "line", None, [])
        for key in (
            "act_id",
            "scene_id",
            "line_type",
            "stage_direction_style_id",
            "line_parts",
        ):
            yield {k: v for k, v in line.items() if k != key}
        for key in ("act_id", "scene_id", "stage_direction_style_id"):
            for value in ("1", [1], {}, 1.5, True, 10**30):
                yield {**line, key: value}
        yield {**line, "line_type": [1]}
        for parts in (None, 1, "part", {}, [1], [None], [[]]):
            yield {**line, "line_parts": parts}
        for key in ("part_index", "character_id", "character_group_id", "line_text"):
            yield {**line, "line_parts": [{k: v for k, v in part.items() if k != key}]}
        for key in ("part_index", "character_id", "character_group_id"):
            for value in ("zz", [1], {}, 1.5, True, 10**30):
                yield {**line, "line_parts": [{**part, key: value}]}
        yield {**line, "line_parts": [{**part, "part_index": None}]}
        for value in (1, [1], {}, "\ud800"):
            yield {**line, "line_parts": [{**part, "line_text": value}]}

    def test_post_refuses_a_body_which_is_not_a_list_of_lines(self):
        for body in ("{", "null", "1", '"x"', "{}", '["x"]'):
            with self.subTest(body=body):
                self._assert_refused("POST", 2, body)

    def test_patch_refuses_a_body_which_is_not_an_object(self):
        for body in ("{", "null", "1", '"x"', "[]"):
            with self.subTest(body=body):
                self._assert_refused("PATCH", 1, body)

    def test_patch_refuses_a_page_which_is_not_a_list_of_lines(self):
        for page in (1, "x", {}, ["x"], [None], [[]]):
            with self.subTest(page=page):
                self._assert_refused("PATCH", 1, {"page": page, "status": {}})

    def test_patch_refuses_a_malformed_status(self):
        statuses = [1, "x", []]
        for value in (1, None, "0", {}, [[1]], [{}], ["0"]):
            statuses.extend(
                {change: value}
                for change in ("added", "updated", "deleted", "inserted")
            )
        for status in statuses:
            with self.subTest(status=status):
                self._assert_refused(
                    "PATCH", 1, {"page": [self.stored], "status": status}
                )

    def test_post_refuses_a_malformed_line(self):
        for line in self._bad_lines(2):
            with self.subTest(line=line):
                self._assert_refused("POST", 2, [line])

    def test_patch_refuses_a_malformed_new_line(self):
        for line in self._bad_lines(1):
            with self.subTest(line=line):
                self._assert_refused(
                    "PATCH",
                    1,
                    {"page": [self.stored, line], "status": {"added": [1]}},
                )


class TestBrokenScriptPage(ScriptedShow, DigiScriptTestCase):
    """Pages whose stored line order does not account for all of their lines (#1732),
    and requests PATCH cannot read (#1737).
    """

    def setUp(self):
        super().setUp()
        self.create_scripted_show()
        self.write_page(("1", "X"), ("1", "X"), ("1", "X"))
        self.line_ids = self.current_line_ids()

    def set_links(self, line_index, **links):
        """Overwrite a line's stored pointers, as older bugs left them."""
        with self._app.get_db().sessionmaker() as session:
            association = session.get(
                ScriptLineRevisionAssociation,
                (self.revision_id, self.line_ids[line_index]),
            )
            for name, value in links.items():
                setattr(association, name, value)
            session.commit()

    def get_page(self):
        return self.request("GET", "/api/v1/show/script?page=1")

    def test_get_refuses_a_page_cut_part_way(self):
        self.set_links(0, next_line_id=None)

        response = self.get_page()

        self.assertEqual(400, response.code)
        self.assertEqual(1, tornado.escape.json_decode(response.body)["broken_page"])

    def test_partial_get_keeps_the_runs_of_a_cut_page_together(self):
        """A line inserted mid-page has the highest id, but still leads its run."""
        first, second, third = self.line_ids
        self.assertEqual(
            200,
            self.request(
                "PATCH",
                "/api/v1/show/script?page=1",
                {
                    "page": [
                        self.line("1", "X", line_id=first),
                        self.line("1", "X", text="New"),
                        self.line("1", "X", line_id=second),
                        self.line("1", "X", line_id=third),
                    ],
                    "status": {
                        "added": [],
                        "updated": [],
                        "deleted": [],
                        "inserted": [1],
                    },
                },
            ).code,
        )
        order = self.current_line_ids()
        self.set_links(0, next_line_id=None)

        response = self.request("GET", "/api/v1/show/script?page=1&partial=true")

        lines = tornado.escape.json_decode(response.body)["lines"]
        self.assertEqual(order, [line["id"] for line in lines])

    def test_get_refuses_a_page_which_loops_with_no_first_line(self):
        self.set_links(0, previous_line_id=self.line_ids[2])
        self.set_links(2, next_line_id=self.line_ids[0])

        self.assertEqual(400, self.get_page().code)

    def test_partial_get_returns_every_line_of_a_cut_page(self):
        self.set_links(0, next_line_id=None)

        response = self.request("GET", "/api/v1/show/script?page=1&partial=true")

        self.assertEqual(200, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertTrue(body["incomplete"])
        self.assertEqual(self.line_ids, [line["id"] for line in body["lines"]])

    def test_partial_get_returns_every_line_of_a_looping_page(self):
        self.set_links(0, previous_line_id=self.line_ids[2])
        self.set_links(2, next_line_id=self.line_ids[0])

        response = self.request("GET", "/api/v1/show/script?page=1&partial=true")

        body = tornado.escape.json_decode(response.body)
        self.assertTrue(body["incomplete"])
        self.assertEqual(self.line_ids, [line["id"] for line in body["lines"]])

    def test_partial_get_of_a_sound_page_is_not_marked_incomplete(self):
        response = self.request("GET", "/api/v1/show/script?page=1&partial=true")

        self.assertNotIn("incomplete", tornado.escape.json_decode(response.body))

    def test_post_refuses_to_follow_a_page_which_cannot_be_read(self):
        self.set_links(0, next_line_id=None)

        response = self.request(
            "POST", "/api/v1/show/script?page=2", [self.line("1", "X", page=2)]
        )

        self.assertEqual(400, response.code)

    def test_get_refuses_a_page_interrupted_by_a_line_without_a_page(self):
        with self._app.get_db().sessionmaker() as session:
            session.get(ScriptLine, self.line_ids[1]).page = None
            session.commit()

        self.assertEqual(400, self.get_page().code)

    def test_patch_refuses_a_line_id_which_is_not_a_number(self):
        for line_id in ([1], {"id": 1}):
            with self.subTest(line_id=line_id):
                response = self.edit_page(
                    [self.line("1", "X", line_id=line_id)], updated=[0]
                )

                self.assertEqual(400, response.code)
                self.assertEqual(self.line_ids, self.current_line_ids())
