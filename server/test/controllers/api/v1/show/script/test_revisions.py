from unittest.mock import AsyncMock, MagicMock

import tornado.escape
from sqlalchemy import select

from models.cue import Cue, CueAssociation, CueType
from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptLineType,
    ScriptRevision,
)
from models.script_draft import ScriptDraft
from models.session import Session
from models.show import Act, Character, Scene, Show, ShowScriptType
from models.user import User
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import create_show_script_revision, mock_active_room


class TestScriptRevisionsController(DigiScriptTestCase):
    """Test suite for /api/v1/show/script/revisions endpoints."""

    def setUp(self):
        super().setUp()
        # Create base test data
        with self._app.get_db().sessionmaker() as session:
            # Create a test show
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            # Create script
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            # Create first revision
            revision1 = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision1)
            session.flush()
            self.revision1_id = revision1.id

            # Link revision to script
            script.current_revision = revision1.id

            # Create second revision
            revision2 = ScriptRevision(
                script_id=script.id,
                revision=2,
                description="Second",
                previous_revision_id=revision1.id,
            )
            session.add(revision2)
            session.flush()
            self.revision2_id = revision2.id

            session.commit()

        # Set current show
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_revisions(self):
        """Test GET /api/v1/show/script/revisions.

        This tests the query at line 36:
        session.scalars(select(Script).where(Script.show_id == show.id)).first()
        """
        response = self.fetch("/api/v1/show/script/revisions")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(self.revision1_id, response_body["current_revision"])
        self.assertEqual(2, len(response_body["revisions"]))

    def test_get_revisions_reports_what_stops_a_live_show(self):
        with self._app.get_db().sessionmaker() as session:
            line = ScriptLine(page=None, line_type=ScriptLineType.DIALOGUE)
            session.add(line)
            session.flush()
            session.add(
                ScriptLineRevisionAssociation(
                    revision_id=self.revision2_id, line_id=line.id
                )
            )

        response = self.fetch("/api/v1/show/script/revisions")

        revisions = tornado.escape.json_decode(response.body)["revisions"]
        self.assertEqual(
            {
                self.revision1_id: [],
                self.revision2_id: [
                    {
                        "pages": [1],
                        "message": "1 line on page 1 has no page number",
                        "advice": "Check it is in the right place, then save.",
                        "fixable": True,
                    }
                ],
            },
            {revision["id"]: revision["live_problems"] for revision in revisions},
        )

    def test_get_revisions_no_script(self):
        """Test GET /api/v1/show/script/revisions returns 404 when no script exists."""
        # Create a show with no script
        with self._app.get_db().sessionmaker() as session:
            show2 = Show(name="Empty Show", script_mode=ShowScriptType.FULL)
            session.add(show2)
            session.commit()
            empty_show_id = show2.id

        self._app.digi_settings.settings["current_show"].set_value(empty_show_id)

        response = self.fetch("/api/v1/show/script/revisions")
        self.assertEqual(404, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual("404 script not found", response_body["message"])


class TestScriptCurrentRevisionController(DigiScriptTestCase):
    """Test suite for /api/v1/show/script/revisions/current endpoints."""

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
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_current_revision(self):
        """Test GET /api/v1/show/script/revisions/current.

        This tests the query at line 255:
        session.scalars(select(Script).where(Script.show_id == show.id)).first()
        """
        response = self.fetch("/api/v1/show/script/revisions/current")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(self.revision_id, response_body["current_revision"])

    def test_get_current_revision_no_script(self):
        """Test GET returns 404 when no script exists."""
        with self._app.get_db().sessionmaker() as session:
            show2 = Show(name="Empty Show", script_mode=ShowScriptType.FULL)
            session.add(show2)
            session.commit()
            empty_show_id = show2.id

        self._app.digi_settings.settings["current_show"].set_value(empty_show_id)

        response = self.fetch("/api/v1/show/script/revisions/current")
        self.assertEqual(404, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual("404 script not found", response_body["message"])


class TestScriptRevisionCreate(DigiScriptTestCase):
    """Test POST /api/v1/show/script/revisions endpoint.

    This tests the func.max() query at lines 89-93 in controllers/api/show/script/revisions.py:
    session.scalar(
        select(func.max(ScriptRevision.revision))
        .where(ScriptRevision.script_id == script.id)
    )

    The query is used to determine the next revision number when creating a new revision.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            # Create admin user for authentication
            user = User(username="admin", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            # Create show
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            # Create script
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            # Create initial revision
            revision1 = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision1)
            session.flush()
            self.revision1_id = revision1.id
            script.current_revision = revision1.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_create_revision_uses_max_query(self):
        """Test POST /api/v1/show/script/revisions creates revision with correct number.

        When creating a new revision, the endpoint uses func.max() to find the highest
        existing revision number and increments it. This test verifies that behavior.
        """
        # Create a JWT token for authentication
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Create a new revision - this triggers the max query
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "Second revision"}),
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify the revision was created
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        new_revision_id = response_body["id"]

        # Verify the new revision has the correct number (2)
        with self._app.get_db().sessionmaker() as session:
            new_rev = session.get(ScriptRevision, new_revision_id)
            self.assertEqual(2, new_rev.revision)


class TestScriptRevisionDelete(DigiScriptTestCase):
    """Test DELETE /api/v1/show/script/revisions endpoint.

    This tests the "find revision 1" query at lines 206-213 in controllers/api/show/script/revisions.py:
    session.scalars(
        select(ScriptRevision)
        .where(ScriptRevision.script_id == script.id, ScriptRevision.revision == 1)
    ).one()

    The query is used as a fallback when deleting the current revision and it has no previous_revision_id.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            # Create admin user for authentication
            user = User(username="admin", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            # Create show
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            # Create script
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            # Create revision 1
            revision1 = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision1)
            session.flush()
            self.revision1_id = revision1.id

            # Create revision 2 WITHOUT previous_revision_id (unusual case)
            # This forces the fallback query when we delete it
            revision2 = ScriptRevision(
                script_id=script.id,
                revision=2,
                description="Second",
                previous_revision_id=None,  # No link to previous!
            )
            session.add(revision2)
            session.flush()
            self.revision2_id = revision2.id

            # Make revision 2 current
            script.current_revision = revision2.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_delete_revision_uses_find_first_query(self):
        """Test DELETE /api/v1/show/script/revisions falls back to revision 1.

        When deleting the current revision that has no previous_revision_id,
        the endpoint uses a query to find revision 1 as a fallback.
        """
        # Create a JWT token for authentication
        token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

        # Delete revision 2 - this triggers the "find revision 1" fallback query
        response = self.fetch(
            f"/api/v1/show/script/revisions?rev_id={self.revision2_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )

        # Verify the deletion succeeded
        self.assertEqual(200, response.code)

        # Verify the script now points to revision 1 (the fallback)
        with self._app.get_db().sessionmaker() as session:
            script = session.get(Script, self.script_id)
            self.assertEqual(self.revision1_id, script.current_revision)


class TestRevisionDeletionWithLines(DigiScriptTestCase):
    """Test deleting revisions with script lines (Issue #670).

    When deleting a revision, the post_delete hook in ScriptLineRevisionAssociation
    must properly clean up orphaned lines without triggering FK constraint errors.
    This tests the fix that uses session.no_autoflush to prevent lazy loading from
    triggering premature autoflush during cascade deletion.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            user = User(username="admin", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            revision1 = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision1)
            session.flush()
            self.revision1_id = revision1.id
            script.current_revision = revision1.id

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

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_delete_revision_with_multiple_lines(self):
        """Test deleting a revision that has multiple script lines.

        This test creates a revision with 5 lines (with next/previous pointers),
        then creates a second revision via the API (which copies the lines),
        then deletes the second revision. This should succeed without FK errors.
        """
        # Create lines in revision 1 via API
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
                        "line_text": f"Line {i}",
                    }
                ],
                "stage_direction_style_id": None,
            }
            for i in range(1, 6)
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(initial_lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Create revision 2 via API (copies all lines from revision 1)
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "Second revision"}),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        revision2_id = response_body["id"]

        # Now delete revision 2
        response = self.fetch(
            f"/api/v1/show/script/revisions?rev_id={revision2_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

        # Should succeed without FK constraint error
        self.assertEqual(200, response.code)

        # Verify complete cascade deletion
        with self._app.get_db().sessionmaker() as session:
            # 1. Revision should be deleted
            deleted_rev = session.get(ScriptRevision, revision2_id)
            self.assertIsNone(deleted_rev)

            # 2. ScriptLineRevisionAssociation records for revision 2 should be deleted
            rev2_assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == revision2_id
                )
            ).all()
            self.assertEqual(
                0,
                len(rev2_assocs),
                "All associations for revision 2 should be deleted",
            )

            # 3. Verify revision 1 still has its associations (shared lines should still exist)
            rev1_assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == self.revision1_id
                )
            ).all()
            self.assertEqual(
                5, len(rev1_assocs), "Revision 1 associations should still exist"
            )

            # 4. ScriptLine objects should still exist (shared with revision 1)
            # Note: When creating revision 2, lines are SHARED (same line_id), not duplicated
            lines = session.scalars(select(ScriptLine)).all()
            self.assertEqual(
                5, len(lines), "Lines should still exist (shared with revision 1)"
            )

    def test_delete_non_current_revision(self):
        """Test deleting a non-current revision with lines.

        This ensures the deletion works even when deleting an old revision
        while a newer one is current.
        """
        # Create lines in revision 1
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
                        "line_text": "Line 1",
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

        # Create revision 2
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "Second"}),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)
        revision2_id = tornado.escape.json_decode(response.body)["id"]

        # Create revision 3 (now current)
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "Third"}),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Delete revision 2 (non-current)
        response = self.fetch(
            f"/api/v1/show/script/revisions?rev_id={revision2_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)

        # Verify complete cascade deletion
        with self._app.get_db().sessionmaker() as session:
            # 1. Revision 2 should be deleted
            deleted_rev = session.get(ScriptRevision, revision2_id)
            self.assertIsNone(deleted_rev)

            # 2. ScriptLineRevisionAssociation records for revision 2 should be deleted
            rev2_assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == revision2_id
                )
            ).all()
            self.assertEqual(
                0,
                len(rev2_assocs),
                "All associations for revision 2 should be deleted",
            )

            # 3. Verify other revisions still have their associations
            all_assocs = session.scalars(select(ScriptLineRevisionAssociation)).all()
            self.assertGreater(
                len(all_assocs),
                0,
                "Associations for other revisions should still exist",
            )

    def test_delete_revision_with_cues(self):
        """Test deleting a revision that has cues attached to lines.

        This ensures the CueAssociation.post_delete hook properly handles
        cascade deletion without triggering FK constraint errors.
        """
        # Create lines in revision 1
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
                        "line_text": "Line 1",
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

        # Create a cue type
        with self._app.get_db().sessionmaker() as session:
            cue_type = CueType(
                show_id=self.show_id,
                prefix="LX",
                description="Lighting",
                colour="#FF0000",
            )
            session.add(cue_type)
            session.flush()
            cue_type_id = cue_type.id
            session.commit()

        # Create a cue
        with self._app.get_db().sessionmaker() as session:
            cue = Cue(cue_type_id=cue_type_id, ident="1")
            session.add(cue)
            session.flush()
            cue_id = cue.id

            # Get the line we just created
            line = session.scalars(
                select(ScriptLine).where(ScriptLine.page == 1)
            ).first()
            line_id = line.id

            # Create cue association
            cue_assoc = CueAssociation(
                revision_id=self.revision1_id, line_id=line_id, cue_id=cue_id
            )
            session.add(cue_assoc)
            session.commit()

        # Create revision 2 (copies lines and cue associations)
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "Second"}),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)
        revision2_id = tornado.escape.json_decode(response.body)["id"]

        # Delete revision 2 (should not cause FK constraint error)
        response = self.fetch(
            f"/api/v1/show/script/revisions?rev_id={revision2_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

        # Should succeed without FK constraint error
        self.assertEqual(200, response.code)

        # Verify complete cascade deletion
        with self._app.get_db().sessionmaker() as session:
            # 1. Revision should be deleted
            deleted_rev = session.get(ScriptRevision, revision2_id)
            self.assertIsNone(deleted_rev)

            # 2. CueAssociation for revision 2 should be deleted
            rev2_cue_assocs = session.scalars(
                select(CueAssociation).where(CueAssociation.revision_id == revision2_id)
            ).all()
            self.assertEqual(
                0,
                len(rev2_cue_assocs),
                "Cue associations for revision 2 should be deleted",
            )

            # 3. CueAssociation for revision 1 should still exist
            rev1_cue_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == self.revision1_id
                )
            ).all()
            self.assertEqual(
                1,
                len(rev1_cue_assocs),
                "Cue associations for revision 1 should still exist",
            )

            # 4. Cue object should still exist (shared with revision 1)
            cues = session.scalars(select(Cue)).all()
            self.assertEqual(
                1, len(cues), "Cue should still exist (shared with revision 1)"
            )


class TestScriptRevisionBranching(DigiScriptTestCase):
    """Test branching functionality for script revisions (Issue #785).

    Tests the new parent_revision_id and set_as_current parameters that allow
    creating revisions from any node in the revision tree, not just the current revision.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            user = User(username="admin", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            # Create revision 1
            revision1 = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision1)
            session.flush()
            self.revision1_id = revision1.id
            script.current_revision = revision1.id

            # Create revision 2 (child of revision 1)
            revision2 = ScriptRevision(
                script_id=script.id,
                revision=2,
                description="Second",
                previous_revision_id=revision1.id,
            )
            session.add(revision2)
            session.flush()
            self.revision2_id = revision2.id

            # Create revision 3 (child of revision 2, now current)
            revision3 = ScriptRevision(
                script_id=script.id,
                revision=3,
                description="Third",
                previous_revision_id=revision2.id,
            )
            session.add(revision3)
            session.flush()
            self.revision3_id = revision3.id
            script.current_revision = revision3.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_create_revision_from_current_revision_default_behavior(self):
        """Test creating a revision without specifying parent (backward compatibility).

        When no parent_revision_id is provided, should default to current revision
        and set_as_current should default to True.
        """
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "Fourth revision"}),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        new_revision_id = response_body["id"]

        with self._app.get_db().sessionmaker() as session:
            new_rev = session.get(ScriptRevision, new_revision_id)
            script = session.get(Script, self.script_id)

            # Should be child of revision 3 (current)
            self.assertEqual(self.revision3_id, new_rev.previous_revision_id)
            self.assertEqual(4, new_rev.revision)
            # Should be set as current
            self.assertEqual(new_revision_id, script.current_revision)

    def test_create_branch_from_non_current_revision(self):
        """Test creating a branch from a non-current revision.

        When parent_revision_id points to a non-current revision and
        set_as_current is False, should create a branch without changing current.
        """
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "description": "Branch from revision 2",
                    "parent_revision_id": self.revision2_id,
                    "set_as_current": False,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        branch_revision_id = response_body["id"]

        with self._app.get_db().sessionmaker() as session:
            branch_rev = session.get(ScriptRevision, branch_revision_id)
            script = session.get(Script, self.script_id)

            # Should be child of revision 2 (not current revision 3)
            self.assertEqual(self.revision2_id, branch_rev.previous_revision_id)
            self.assertEqual(4, branch_rev.revision)
            # Current revision should NOT change
            self.assertEqual(self.revision3_id, script.current_revision)

    def test_create_branch_from_non_current_with_set_as_current_true(self):
        """Test creating a branch from non-current revision and setting it as current.

        When parent_revision_id points to a non-current revision but
        set_as_current is True, should create branch AND set it as current.
        """
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "description": "Branch from revision 1, set as current",
                    "parent_revision_id": self.revision1_id,
                    "set_as_current": True,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        branch_revision_id = response_body["id"]

        with self._app.get_db().sessionmaker() as session:
            branch_rev = session.get(ScriptRevision, branch_revision_id)
            script = session.get(Script, self.script_id)

            # Should be child of revision 1
            self.assertEqual(self.revision1_id, branch_rev.previous_revision_id)
            self.assertEqual(4, branch_rev.revision)
            # Should be set as current
            self.assertEqual(branch_revision_id, script.current_revision)

    def test_invalid_parent_revision_id(self):
        """Test that providing an invalid parent_revision_id returns 404."""
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "description": "Branch from invalid parent",
                    "parent_revision_id": 99999,  # Non-existent ID
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(404, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual("404 parent revision not found", response_body["message"])

    def test_parent_revision_from_different_script(self):
        """Test that parent_revision_id must belong to the same script."""
        # Create a second show with its own script and revision
        with self._app.get_db().sessionmaker() as session:
            show2 = Show(name="Second Show", script_mode=ShowScriptType.FULL)
            session.add(show2)
            session.flush()

            script2 = Script(show_id=show2.id)
            session.add(script2)
            session.flush()

            revision_other = ScriptRevision(
                script_id=script2.id, revision=1, description="Other script revision"
            )
            session.add(revision_other)
            session.flush()
            other_revision_id = revision_other.id
            script2.current_revision = other_revision_id

            session.commit()

        # Try to create a revision in script 1 with parent from script 2
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "description": "Invalid cross-script branch",
                    "parent_revision_id": other_revision_id,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(
            "Parent revision belongs to different script", response_body["message"]
        )


class TestScriptRevisionBranchingWithLines(DigiScriptTestCase):
    """Test branching with script lines to ensure associations are copied correctly.

    When branching from a non-current revision, the associations (lines, cues, cuts)
    should be copied from the parent revision, not from the current revision.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            user = User(username="admin", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            revision1 = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision1)
            session.flush()
            self.revision1_id = revision1.id
            script.current_revision = revision1.id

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

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_branch_copies_associations_from_parent_not_current(self):
        """Test that branching copies associations from parent, not current revision.

        Create revision 1 with 2 lines, then revision 2 with 3 lines (current).
        Branch from revision 1 should copy 2 lines, not 3.
        """
        # Create 2 lines in revision 1
        lines_rev1 = [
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
                        "line_text": f"Rev1 Line {i}",
                    }
                ],
                "stage_direction_style_id": None,
            }
            for i in range(1, 3)
        ]

        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines_rev1),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Create revision 2 (copies 2 lines from revision 1)
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "Second revision"}),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)
        revision2_id = tornado.escape.json_decode(response.body)["id"]

        # Add 1 more line to revision 2 (now current has 3 lines)
        lines_rev2_additional = [
            {
                "id": None,
                "act_id": self.act_id,
                "scene_id": self.scene_id,
                "page": 2,
                "line_type": 1,
                "line_parts": [
                    {
                        "id": None,
                        "line_id": None,
                        "part_index": 0,
                        "character_id": self.character_id,
                        "character_group_id": None,
                        "line_text": "Rev2 Additional Line",
                    }
                ],
                "stage_direction_style_id": None,
            }
        ]

        response = self.fetch(
            "/api/v1/show/script?page=2",
            method="POST",
            body=tornado.escape.json_encode(lines_rev2_additional),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Verify revision 2 now has 3 line associations
        with self._app.get_db().sessionmaker() as session:
            rev2_assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == revision2_id
                )
            ).all()
            self.assertEqual(3, len(rev2_assocs))

        # Now branch from revision 1 (which has 2 lines)
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "description": "Branch from revision 1",
                    "parent_revision_id": self.revision1_id,
                    "set_as_current": False,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)
        branch_revision_id = tornado.escape.json_decode(response.body)["id"]

        # Verify the branch has 2 line associations (from revision 1, not 3 from revision 2)
        with self._app.get_db().sessionmaker() as session:
            branch_assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == branch_revision_id
                )
            ).all()
            self.assertEqual(
                2,
                len(branch_assocs),
                "Branch should copy 2 lines from revision 1 parent, not 3 from current revision 2",
            )

            # Verify current revision is still revision 2
            script = session.get(Script, self.script_id)
            self.assertEqual(revision2_id, script.current_revision)

    def test_branch_preserves_linked_list_integrity(self):
        """After branching, the new revision's linked list is fully traversable.

        Regression guard: any change to the revision creation logic that breaks
        pointer copying will make the full walk return fewer than 5 lines.
        """
        # Create 5 lines in revision 1
        lines = [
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
                        "line_text": f"Line {i}",
                    }
                ],
                "stage_direction_style_id": None,
            }
            for i in range(1, 6)
        ]
        response = self.fetch(
            "/api/v1/show/script?page=1",
            method="POST",
            body=tornado.escape.json_encode(lines),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        # Branch from revision 1
        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "description": "Branch from revision 1",
                    "parent_revision_id": self.revision1_id,
                    "set_as_current": False,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)
        branch_revision_id = tornado.escape.json_decode(response.body)["id"]

        # Walk the linked list from head to verify all 5 lines are reachable
        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == branch_revision_id
                )
            ).all()

            by_id = {
                a.line_id: {"next": a.next_line_id, "prev": a.previous_line_id}
                for a in assocs
            }

            # Find head (previous_line_id IS NULL)
            heads = [lid for lid, d in by_id.items() if d["prev"] is None]
            self.assertEqual(
                1, len(heads), "Branch revision should have exactly one head"
            )

            # Walk the chain
            visited = []
            current = heads[0]
            seen = set()
            while current is not None:
                self.assertNotIn(current, seen, "Linked list must not contain a loop")
                self.assertIn(current, by_id, "Broken pointer: line not in revision")
                seen.add(current)
                visited.append(current)
                current = by_id[current]["next"]

            self.assertEqual(
                5,
                len(visited),
                f"All 5 lines must be reachable via the linked list; got {len(visited)}",
            )


class TestScriptRevisionDeletionTreeIntegrity(DigiScriptTestCase):
    """Test that deleting middle nodes maintains tree integrity.

    When deleting a revision in the middle of a chain (A→B→C), the children
    of the deleted revision should be updated to point to the deleted revision's
    parent, maintaining a connected tree.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            user = User(username="admin", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            # Create revision 1 (A)
            revision1 = ScriptRevision(
                script_id=script.id, revision=1, description="Revision A"
            )
            session.add(revision1)
            session.flush()
            self.revision1_id = revision1.id
            script.current_revision = revision1.id

            # Create revision 2 (B) - child of A
            revision2 = ScriptRevision(
                script_id=script.id,
                revision=2,
                description="Revision B",
                previous_revision_id=revision1.id,
            )
            session.add(revision2)
            session.flush()
            self.revision2_id = revision2.id

            # Create revision 3 (C) - child of B
            revision3 = ScriptRevision(
                script_id=script.id,
                revision=3,
                description="Revision C",
                previous_revision_id=revision2.id,
            )
            session.add(revision3)
            session.flush()
            self.revision3_id = revision3.id

            # Create revision 4 (D) - another child of B (to test multiple children)
            revision4 = ScriptRevision(
                script_id=script.id,
                revision=4,
                description="Revision D",
                previous_revision_id=revision2.id,
            )
            session.add(revision4)
            session.flush()
            self.revision4_id = revision4.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_delete_middle_revision_updates_children(self):
        """Test deleting B in chain A→B→C updates C to point to A.

        Tree before: A → B → C
                         └─→ D

        Tree after deleting B: A → C
                                  └─→ D
        """
        # Delete revision 2 (B)
        response = self.fetch(
            f"/api/v1/show/script/revisions?rev_id={self.revision2_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)

        # Verify the tree structure is maintained
        with self._app.get_db().sessionmaker() as session:
            # B should be deleted
            deleted_rev = session.get(ScriptRevision, self.revision2_id)
            self.assertIsNone(deleted_rev, "Revision B should be deleted")

            # C should now point to A (not orphaned)
            revision_c = session.get(ScriptRevision, self.revision3_id)
            self.assertEqual(
                self.revision1_id,
                revision_c.previous_revision_id,
                "Revision C should now point to A as parent",
            )

            # D should also point to A (multiple children case)
            revision_d = session.get(ScriptRevision, self.revision4_id)
            self.assertEqual(
                self.revision1_id,
                revision_d.previous_revision_id,
                "Revision D should now point to A as parent",
            )

            # Verify A still exists
            revision_a = session.get(ScriptRevision, self.revision1_id)
            self.assertIsNotNone(revision_a, "Revision A should still exist")

    def test_delete_middle_revision_in_longer_chain(self):
        """Test deleting middle revision in a longer chain A→B→C→D→E.

        After deleting C, D should point to B.
        """
        # Create revision 5 (E) - child of C
        with self._app.get_db().sessionmaker() as session:
            revision5 = ScriptRevision(
                script_id=self.script_id,
                revision=5,
                description="Revision E",
                previous_revision_id=self.revision3_id,  # Child of C
            )
            session.add(revision5)
            session.commit()
            revision5_id = revision5.id

        # Delete revision 3 (C) from chain A→B→C→E
        response = self.fetch(
            f"/api/v1/show/script/revisions?rev_id={self.revision3_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code)

        # Verify E now points to B (C's parent)
        with self._app.get_db().sessionmaker() as session:
            revision_e = session.get(ScriptRevision, revision5_id)
            self.assertEqual(
                self.revision2_id,
                revision_e.previous_revision_id,
                "Revision E should now point to B after C is deleted",
            )


class TestRevisionLifecycleGuards(DigiScriptTestCase):
    """Test Phase 5 lifecycle guards on load, create, and delete revision operations.

    Guards prevent destructive operations when a collaborative room is active
    or an unsaved draft exists for the target revision.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            user = User(username="admin", password="hashed", is_admin=True)
            session.add(user)
            session.flush()
            self.user_id = user.id

            show, script, revision1 = create_show_script_revision(
                session, description="Initial"
            )
            self.show_id = show.id
            self.script_id = script.id
            self.revision1_id = revision1.id

            revision2 = ScriptRevision(
                script_id=script.id,
                revision=2,
                description="Second",
                previous_revision_id=revision1.id,
            )
            session.add(revision2)
            session.flush()
            self.revision2_id = revision2.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_get_revisions_annotates_has_draft(self):
        """GET /revisions annotates each revision with has_draft from DB draft record."""
        with self._app.get_db().sessionmaker() as session:
            draft = ScriptDraft(revision_id=self.revision1_id)
            session.add(draft)
            session.commit()

        response = self.fetch("/api/v1/show/script/revisions")
        self.assertEqual(200, response.code)

        body = tornado.escape.json_decode(response.body)
        rev1 = next(r for r in body["revisions"] if r["id"] == self.revision1_id)
        rev2 = next(r for r in body["revisions"] if r["id"] == self.revision2_id)
        self.assertTrue(
            rev1["has_draft"], "Revision with draft should have has_draft=True"
        )

        self.assertFalse(
            rev2["has_draft"], "Revision without draft should have has_draft=False"
        )

    def test_get_revisions_annotates_has_draft_via_room(self):
        """GET /revisions sets has_draft=True for revision whose room is active."""
        with mock_active_room(
            self._app, has_editors=True, revision_id=self.revision1_id
        ):
            response = self.fetch("/api/v1/show/script/revisions")
            self.assertEqual(200, response.code)

            body = tornado.escape.json_decode(response.body)
            rev1 = next(r for r in body["revisions"] if r["id"] == self.revision1_id)
            rev2 = next(r for r in body["revisions"] if r["id"] == self.revision2_id)
            self.assertTrue(rev1["has_draft"])
            self.assertFalse(rev2["has_draft"])

    def test_load_current_revision_with_active_room_returns_409(self):
        """POST /revisions/current returns 409 when current revision has a non-empty room."""
        with mock_active_room(
            self._app, has_editors=True, revision_id=self.revision1_id
        ):
            response = self.fetch(
                "/api/v1/show/script/revisions/current",
                method="POST",
                body=tornado.escape.json_encode({"new_rev_id": self.revision2_id}),
                headers={"Authorization": f"Bearer {self.token}"},
            )
            self.assertEqual(409, response.code)
            body = tornado.escape.json_decode(response.body)
            self.assertIn("collaborative edit session", body["message"])

    def test_load_current_revision_with_a_viewer_but_no_editor_succeeds(self):
        """POST /revisions/current succeeds when the current revision's room has
        no editor — even with a viewer in it (Phase 4 Step A: a mere viewer
        watching the live draft has nothing a revision load would disrupt).

        revision_id and is_empty are both set explicitly to realistic,
        non-default values (a room for *this* revision, not empty because a
        viewer is in it) so this only passes because of has_editors=False —
        not because an unset MagicMock attribute happened to be falsy/truthy.
        """
        # setUp's current_show.set_value() queues a deferred show_changed IOLoop
        # callback (itself an unconditional close_active_room()) that only runs on
        # the next request this test drives the loop with — flush it here, against
        # the real (inactive) room_manager, before mock_active_room installs the
        # mock this test's own close_room_if_stale_revision assertion below cares
        # about.
        self.fetch("/api/v1/show/script/revisions")

        with mock_active_room(
            self._app,
            revision_id=self.revision1_id,
            has_editors=False,
            is_empty=False,
        ):
            response = self.fetch(
                "/api/v1/show/script/revisions/current",
                method="POST",
                body=tornado.escape.json_encode({"new_rev_id": self.revision2_id}),
                headers={"Authorization": f"Bearer {self.token}"},
            )
            self.assertEqual(200, response.code)

            # The room was left open on revision1 — now stale, since the current
            # revision just became revision2 — so it must be closed; otherwise
            # every viewer in it keeps watching a Y.Doc for a revision that's no
            # longer current.
            self._app.room_manager.close_room_if_stale_revision.assert_awaited_once_with(
                self.revision2_id
            )

    def test_load_current_revision_delegates_the_close_decision_with_the_correct_revision_id(
        self,
    ):
        """POST /revisions/current always delegates the close-or-not decision to
        close_room_if_stale_revision (direct unit tests on that method, in
        test_script_room.py, cover whether it actually closes — e.g. leaving a
        room alone that's already for the new revision, such as a viewer who
        already followed the switch via a role-refresh join). This test only
        confirms the controller passes the target revision id through, even when no
        room can be seen yet, as while a viewer's join is still building one.
        """
        # See the sibling test above for why this flushes setUp's deferred
        # show_changed callback before mock_active_room installs the mock.
        self.fetch("/api/v1/show/script/revisions")

        with mock_active_room(
            self._app,
            revision_id=self.revision2_id,
            has_editors=False,
            is_empty=False,
        ):
            self._app.room_manager.get_active_room.return_value = None
            response = self.fetch(
                "/api/v1/show/script/revisions/current",
                method="POST",
                body=tornado.escape.json_encode({"new_rev_id": self.revision2_id}),
                headers={"Authorization": f"Bearer {self.token}"},
            )
            self.assertEqual(200, response.code)
            self._app.room_manager.close_room_if_stale_revision.assert_awaited_once_with(
                self.revision2_id
            )

    def test_create_revision_with_db_draft_on_parent_returns_409(self):
        """POST /revisions returns 409 when parent revision has a DB draft record."""
        with self._app.get_db().sessionmaker() as session:
            draft = ScriptDraft(revision_id=self.revision1_id)
            session.add(draft)
            session.commit()

        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "Blocked revision"}),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(409, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertIn("active room or unsaved draft", body["message"])

    def test_create_revision_with_active_room_on_parent_returns_409(self):
        """POST /revisions returns 409 when parent revision has a non-empty in-memory room."""
        with mock_active_room(
            self._app, has_editors=True, revision_id=self.revision1_id
        ):
            response = self.fetch(
                "/api/v1/show/script/revisions",
                method="POST",
                body=tornado.escape.json_encode({"description": "Blocked revision"}),
                headers={"Authorization": f"Bearer {self.token}"},
            )
            self.assertEqual(409, response.code)
            body = tornado.escape.json_decode(response.body)
            self.assertIn("active room or unsaved draft", body["message"])

    def test_delete_revision_with_db_draft_returns_409(self):
        """DELETE /revisions returns 409 when target revision has a DB draft record."""
        with self._app.get_db().sessionmaker() as session:
            draft = ScriptDraft(revision_id=self.revision2_id)
            session.add(draft)
            session.commit()

        response = self.fetch(
            f"/api/v1/show/script/revisions?rev_id={self.revision2_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(409, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertIn("active room or unsaved draft", body["message"])

    def test_delete_revision_with_active_room_returns_409(self):
        """DELETE /revisions returns 409 when target revision has a non-empty in-memory room."""
        with mock_active_room(
            self._app, has_editors=True, revision_id=self.revision2_id
        ):
            response = self.fetch(
                f"/api/v1/show/script/revisions?rev_id={self.revision2_id}",
                method="DELETE",
                headers={"Authorization": f"Bearer {self.token}"},
            )
            self.assertEqual(409, response.code)
            body = tornado.escape.json_decode(response.body)
            self.assertIn("active room or unsaved draft", body["message"])

    def _hold_lock(self, *, is_editor=False, is_cutting=False):
        """Give a client the edit or cut lock."""
        with self._app.get_db().sessionmaker() as session:
            session.add(
                Session(
                    internal_id="lock-holder",
                    user_id=self.user_id,
                    is_editor=is_editor,
                    is_cutting=is_cutting,
                )
            )
            session.commit()

    def _current_revision(self):
        with self._app.get_db().sessionmaker() as session:
            return session.get(Script, self.script_id).current_revision

    def _load_revision(self, revision_id):
        return self.fetch(
            "/api/v1/show/script/revisions/current",
            method="POST",
            body=tornado.escape.json_encode({"new_rev_id": revision_id}),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _create_revision(self, **data):
        return self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode({"description": "New", **data}),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _delete_revision(self, revision_id):
        return self.fetch(
            f"/api/v1/show/script/revisions?rev_id={revision_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _make_current(self, revision_id):
        with self._app.get_db().sessionmaker() as session:
            session.get(Script, self.script_id).current_revision = revision_id
            session.commit()

    def _assert_refused_for_lock(self, response):
        self.assertEqual(409, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertIn("editing or cutting", body["message"])
        self.assertEqual(self.revision1_id, self._current_revision())

    def _open_viewer_room(self, revision_id):
        """Open a real draft room on a revision, with just a viewer in it."""
        # Flush setUp's deferred show_changed callback, which closes any room
        self.fetch("/api/v1/show/script/revisions")
        room = self.io_loop.run_sync(
            lambda: self._app.room_manager.get_or_create_room(revision_id)
        )
        viewer = MagicMock()
        viewer.write_message = AsyncMock()
        viewer.internal_id = "viewer"
        room.add_client(viewer, "viewer")
        return viewer

    def _assert_room_closed(self, viewer):
        self.assertIsNone(self._app.room_manager.get_active_room())
        viewer.write_message.assert_any_await(
            {"OP": "NOOP", "ACTION": "ROOM_CLOSED", "DATA": {}}
        )

    def _assert_room_open(self, revision_id):
        room = self._app.room_manager.get_active_room()
        self.assertIsNotNone(room)
        self.assertEqual(revision_id, room.revision_id)

    def test_create_current_revision_closes_viewer_room(self):
        """Viewers must not stay on the revision which was replaced (#1752)."""
        viewer = self._open_viewer_room(self.revision1_id)
        self.assertEqual(200, self._create_revision().code)
        self._assert_room_closed(viewer)

    def test_create_revision_not_set_as_current_keeps_viewer_room(self):
        self._open_viewer_room(self.revision1_id)
        self.assertEqual(200, self._create_revision(set_as_current=False).code)
        self._assert_room_open(self.revision1_id)

    def test_delete_current_revision_closes_viewer_room(self):
        """Viewers must not stay on a revision which no longer exists (#1752)."""
        self._make_current(self.revision2_id)
        viewer = self._open_viewer_room(self.revision2_id)
        self.assertEqual(200, self._delete_revision(self.revision2_id).code)
        self._assert_room_closed(viewer)

    def test_delete_other_revision_keeps_viewer_room(self):
        self._open_viewer_room(self.revision1_id)
        self.assertEqual(200, self._delete_revision(self.revision2_id).code)
        self._assert_room_open(self.revision1_id)

    def test_load_revision_while_cutting_returns_409(self):
        """A cutter's save must not be able to land on another revision (#1689)."""
        self._hold_lock(is_cutting=True)
        self._assert_refused_for_lock(self._load_revision(self.revision2_id))

    def test_load_revision_while_editing_returns_409(self):
        """The classic editor holds the edit lock without joining a room (#1689)."""
        self._hold_lock(is_editor=True)
        self._assert_refused_for_lock(self._load_revision(self.revision2_id))

    def test_create_current_revision_while_cutting_returns_409(self):
        self._hold_lock(is_cutting=True)
        self._assert_refused_for_lock(self._create_revision())

    def test_branch_as_current_while_editing_returns_409(self):
        self._hold_lock(is_editor=True)
        self._assert_refused_for_lock(
            self._create_revision(parent_revision_id=self.revision2_id)
        )

    def test_branch_as_current_while_current_revision_room_is_in_use_returns_409(self):
        """The revision being replaced matters, not only the one branched from."""
        with mock_active_room(
            self._app, has_editors=True, revision_id=self.revision1_id
        ):
            response = self._create_revision(parent_revision_id=self.revision2_id)
        self.assertEqual(409, response.code)
        self.assertEqual(self.revision1_id, self._current_revision())

    def test_create_revision_not_set_as_current_while_cutting_succeeds(self):
        self._hold_lock(is_cutting=True)
        response = self._create_revision(set_as_current=False)
        self.assertEqual(200, response.code)
        self.assertEqual(self.revision1_id, self._current_revision())

    def test_delete_current_revision_while_cutting_returns_409(self):
        self._make_current(self.revision2_id)
        self._hold_lock(is_cutting=True)
        response = self._delete_revision(self.revision2_id)
        self.assertEqual(409, response.code)
        self.assertEqual(self.revision2_id, self._current_revision())

    def test_delete_other_revision_while_cutting_succeeds(self):
        self._hold_lock(is_cutting=True)
        self.assertEqual(200, self._delete_revision(self.revision2_id).code)
