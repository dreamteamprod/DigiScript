from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import tornado.escape
from sqlalchemy import select, text

from controllers.api.v1.show import cues as cues_controller
from controllers.api.v1.show.cues import _sample_ids, get_line_positions
from models.cue import Cue, CueAssociation, CueGroup, CueType
from models.script import (
    Script,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptLineType,
    ScriptRevision,
)
from models.session import ShowSession
from models.show import Act, Scene, Show, ShowScriptType
from models.user import User
from rbac.role import Role
from test.conftest import DigiScriptTestCase
from utils.database import DigiDBSession


class TestCueController(DigiScriptTestCase):
    """Test suite for /api/v1/show/cues endpoint."""

    def setUp(self):
        super().setUp()
        # Create a test show with script
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision)
            session.flush()

            script.current_revision = revision.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_cues(self):
        """Test GET /api/v1/show/cues.

        This tests two queries in cues.py:
        - Line 176-177: Script lookup
          session.scalars(select(Script).where(Script.show_id == show.id)).first()
        - Line 190-193: CueAssociation filter
          session.scalars(select(CueAssociation).where(...)).all()
        """
        response = self.fetch("/api/v1/show/cues")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("cues", response_body)

    def test_get_cues_no_script(self):
        """Test GET returns error when no script exists."""
        # Create a show without a script
        with self._app.get_db().sessionmaker() as session:
            show2 = Show(name="Show 2", script_mode=ShowScriptType.FULL)
            session.add(show2)
            session.flush()
            show2_id = show2.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(show2_id)

        response = self.fetch("/api/v1/show/cues")
        # Should get an error because there's no script
        self.assertNotEqual(200, response.code)


class TestCuesStayInTheCurrentRevision(DigiScriptTestCase):
    """A cue can only be put on a line of the current revision (issue #1776)."""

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

            revisions = [
                ScriptRevision(script_id=script.id, revision=n, description=str(n))
                for n in (1, 2)
            ]
            session.add_all(revisions)
            session.flush()
            self.revision_id = revisions[0].id
            script.current_revision = self.revision_id

            lines = [
                ScriptLine(page=1, line_type=ScriptLineType.DIALOGUE) for _ in range(2)
            ]
            session.add_all(lines)
            session.flush()
            self.line_id, self.other_line_id = (line.id for line in lines)
            for revision, line in zip(revisions, lines):
                session.add(
                    ScriptLineRevisionAssociation(
                        revision_id=revision.id, line_id=line.id
                    )
                )

            cue_type = CueType(show_id=show.id, prefix="LX", colour="#ff0000")
            session.add(cue_type)
            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            self.cue_type_id = cue_type.id
            self.token = self._app.jwt_service.create_access_token(
                data={"user_id": admin.id}
            )

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def _send(self, method, path, body):
        return self.fetch(
            path,
            method=method,
            body=tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _rows(self):
        with self._app.get_db().sessionmaker() as session:
            return (
                [
                    (a.revision_id, a.line_id, a.cue_id, a.group_id)
                    for a in session.scalars(select(CueAssociation))
                ],
                [c.id for c in session.scalars(select(Cue))],
                [(g.id, g.label_override) for g in session.scalars(select(CueGroup))],
            )

    def _assert_refused(self, method, path, body):
        before = self._rows()

        response = self._send(method, path, body)

        self.assertEqual(400, response.code)
        self.assertEqual(
            "Line ID is not valid",
            tornado.escape.json_decode(response.body)["message"],
        )
        self.assertEqual(before, self._rows())

    def test_post_cue_refuses_a_line_of_another_revision(self):
        self._assert_refused(
            "POST",
            "/api/v1/show/cues",
            {"cueType": self.cue_type_id, "ident": "1", "lineId": self.other_line_id},
        )

    def test_post_group_refuses_a_line_of_another_revision(self):
        self._assert_refused(
            "POST",
            "/api/v1/show/cues/groups",
            {
                "cueTypeId": self.cue_type_id,
                "lineId": self.other_line_id,
                "cues": [{"ident": "1", "sortOrder": 0}],
            },
        )

    def test_patch_group_refuses_a_line_outside_the_current_revision(self):
        """Every cue sent would otherwise be added to the line as a new one."""
        group = self._send(
            "POST",
            "/api/v1/show/cues/groups",
            {
                "cueTypeId": self.cue_type_id,
                "lineId": self.line_id,
                "cues": [{"ident": "1", "sortOrder": 0}],
            },
        )
        self.assertEqual(200, group.code)

        for line_id in (self.other_line_id, 9999):
            with self.subTest(line_id=line_id):
                self._assert_refused(
                    "PATCH",
                    "/api/v1/show/cues/groups",
                    {
                        "groupId": tornado.escape.json_decode(group.body)["id"],
                        "lineId": line_id,
                        "labelOverride": "Changed",
                        "cues": [{"ident": "2", "sortOrder": 0}],
                    },
                )


class TestCueStatsController(DigiScriptTestCase):
    """Test suite for /api/v1/show/cues/stats endpoint."""

    def setUp(self):
        super().setUp()
        # Create a test show with script
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision)
            session.flush()

            script.current_revision = revision.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_get_cue_stats(self):
        """Test GET /api/v1/show/cues/stats.

        This tests the query at line 455-456 in cues.py:
        session.scalars(select(Script).where(Script.show_id == show.id)).first()
        """
        response = self.fetch("/api/v1/show/cues/stats")
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertIn("cue_counts", response_body)


class TestSpacingLineCueRestriction(DigiScriptTestCase):
    """Test suite for spacing line cue restriction."""

    def setUp(self):
        super().setUp()
        # Create comprehensive test data
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision)
            session.flush()
            self.revision_id = revision.id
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

            # Create a SPACING line
            spacing_line = ScriptLine(
                act_id=act.id,
                scene_id=scene.id,
                page=1,
                line_type=ScriptLineType.SPACING,
            )
            session.add(spacing_line)
            session.flush()
            self.spacing_line_id = spacing_line.id

            # Add line to revision
            assoc = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=spacing_line.id
            )
            session.add(assoc)

            # Create a regular DIALOGUE line for comparison
            dialogue_line = ScriptLine(
                act_id=act.id,
                scene_id=scene.id,
                page=1,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(dialogue_line)
            session.flush()
            self.dialogue_line_id = dialogue_line.id

            # Add dialogue line to revision
            assoc2 = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=dialogue_line.id
            )
            session.add(assoc2)

            # Create cue type
            cue_type = CueType(
                show_id=show.id,
                prefix="LX",
                description="Lighting",
                colour="#ff0000",
            )
            session.add(cue_type)
            session.flush()
            self.cue_type_id = cue_type.id

            # Create admin user for RBAC
            dummy_str = "test"
            admin = User(username="admin", is_admin=True, password=dummy_str)
            session.add(admin)
            session.flush()
            self.user_id = admin.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def test_post_cue_rejects_spacing_line(self):
        """
        Test adding a cue to a SPACING line returns 400.
        """
        cue_data = {
            "cueType": self.cue_type_id,
            "ident": "LX 1",
            "lineId": self.spacing_line_id,
        }

        response = self.fetch(
            "/api/v1/show/cues",
            method="POST",
            body=tornado.escape.json_encode(cue_data),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(
            "Cannot add cues to spacing lines",
            response_body["message"],
            "Should reject cue on SPACING line with specific error message",
        )

        # Verify no cue was created
        with self._app.get_db().sessionmaker() as session:
            cue_assocs = session.scalars(select(CueAssociation)).all()
            self.assertEqual(
                0,
                len(cue_assocs),
                "No CueAssociation should be created for SPACING line",
            )

    def test_post_cue_allows_dialogue_line(self):
        """
        Test adding a cue to a DIALOGUE line succeeds (regression test).

        Verifies that the SPACING restriction doesn't affect other line types.
        """
        cue_data = {
            "cueType": self.cue_type_id,
            "ident": "LX 1",
            "lineId": self.dialogue_line_id,
        }

        response = self.fetch(
            "/api/v1/show/cues",
            method="POST",
            body=tornado.escape.json_encode(cue_data),
            headers={"Authorization": f"Bearer {self.token}"},
        )

        self.assertEqual(200, response.code, "DIALOGUE line should accept cues")

        # Verify cue was created
        with self._app.get_db().sessionmaker() as session:
            cue_assocs = session.scalars(select(CueAssociation)).all()
            self.assertEqual(
                1,
                len(cue_assocs),
                "CueAssociation should be created for DIALOGUE line",
            )
            self.assertEqual(self.dialogue_line_id, cue_assocs[0].line_id)


class TestCueSearchController(DigiScriptTestCase):
    """Test suite for /api/v1/show/cues/search endpoint."""

    def setUp(self):
        super().setUp()
        # Create comprehensive test data for search functionality
        with self._app.get_db().sessionmaker() as session:
            # 1. Create Show
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id

            # 2. Create Script with current revision
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()
            self.script_id = script.id

            revision = ScriptRevision(
                script_id=script.id, revision=1, description="Initial"
            )
            session.add(revision)
            session.flush()
            self.revision_id = revision.id
            script.current_revision = revision.id

            # 3. Create Act and Scene for script lines
            act = Act(show_id=show.id, name="Act 1")
            session.add(act)
            session.flush()
            self.act_id = act.id

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()
            self.scene_id = scene.id

            # 4. Create multiple CueTypes for filtering tests
            cue_type_lighting = CueType(
                show_id=show.id,
                prefix="LX",
                description="Lighting",
                colour="#FF0000",
            )
            session.add(cue_type_lighting)
            session.flush()
            self.cue_type_lighting_id = cue_type_lighting.id

            cue_type_sound = CueType(
                show_id=show.id,
                prefix="SQ",
                description="Sound",
                colour="#00FF00",
            )
            session.add(cue_type_sound)
            session.flush()
            self.cue_type_sound_id = cue_type_sound.id

            # Empty cue type for testing no cues scenario
            cue_type_empty = CueType(
                show_id=show.id,
                prefix="VD",
                description="Video",
                colour="#0000FF",
            )
            session.add(cue_type_empty)
            session.flush()
            self.cue_type_empty_id = cue_type_empty.id

            # 5. Create script lines on different pages
            lines = []
            for page_num in range(1, 4):
                for i in range(4):
                    line = ScriptLine(
                        act_id=act.id,
                        scene_id=scene.id,
                        page=page_num,
                        line_type=ScriptLineType.DIALOGUE,
                    )
                    session.add(line)
                    session.flush()
                    lines.append(line.id)

            self.line_ids = lines

            # 6. Associate lines with revision
            for line_id in self.line_ids:
                assoc = ScriptLineRevisionAssociation(
                    revision_id=revision.id, line_id=line_id
                )
                session.add(assoc)

            # 7. Create diverse set of cues for comprehensive testing
            # Exact match cues (case variations)
            cue_exact1 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 1")
            session.add(cue_exact1)
            session.flush()

            cue_exact2 = Cue(cue_type_id=cue_type_lighting.id, ident="lx 1")
            session.add(cue_exact2)
            session.flush()

            # Fuzzy match cues with varying similarity to "LX 1"
            cue_fuzzy1 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 10")
            session.add(cue_fuzzy1)
            session.flush()

            cue_fuzzy2 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 100")
            session.add(cue_fuzzy2)
            session.flush()

            cue_fuzzy3 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 1.5")
            session.add(cue_fuzzy3)
            session.flush()

            cue_fuzzy4 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 11")
            session.add(cue_fuzzy4)
            session.flush()

            cue_fuzzy5 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 12")
            session.add(cue_fuzzy5)
            session.flush()

            cue_fuzzy6 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 2")
            session.add(cue_fuzzy6)
            session.flush()

            cue_fuzzy7 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 999")
            session.add(cue_fuzzy7)
            session.flush()

            # Additional cue for testing > 5 fuzzy matches
            cue_fuzzy8 = Cue(cue_type_id=cue_type_lighting.id, ident="LX 13")
            session.add(cue_fuzzy8)
            session.flush()

            # Cue with null ident for edge case testing
            cue_null = Cue(cue_type_id=cue_type_lighting.id, ident=None)
            session.add(cue_null)
            session.flush()

            # Different cue type (for filtering tests)
            cue_sound = Cue(cue_type_id=cue_type_sound.id, ident="SQ 1")
            session.add(cue_sound)
            session.flush()

            # Unique identifier for single exact match test
            cue_unique = Cue(cue_type_id=cue_type_lighting.id, ident="LX 42")
            session.add(cue_unique)
            session.flush()

            # 8. Create CueAssociations linking cues to lines
            cue_line_pairs = [
                (cue_exact1.id, self.line_ids[0]),
                (cue_exact2.id, self.line_ids[1]),
                (cue_fuzzy1.id, self.line_ids[2]),
                (cue_fuzzy2.id, self.line_ids[3]),
                (cue_fuzzy3.id, self.line_ids[4]),
                (cue_fuzzy4.id, self.line_ids[5]),
                (cue_fuzzy5.id, self.line_ids[6]),
                (cue_fuzzy6.id, self.line_ids[7]),
                (cue_fuzzy7.id, self.line_ids[8]),
                (cue_fuzzy8.id, self.line_ids[9]),
                (cue_null.id, self.line_ids[10]),
                (cue_sound.id, self.line_ids[11]),
                (cue_unique.id, self.line_ids[0]),
            ]

            for cue_id, line_id in cue_line_pairs:
                assoc = CueAssociation(
                    revision_id=revision.id, line_id=line_id, cue_id=cue_id
                )
                session.add(assoc)

            session.commit()

        # Set current show for @requires_show decorator
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    # A. Validation Tests (5 tests)

    def test_search_missing_identifier(self):
        """Test GET returns 400 when identifier parameter is missing."""
        response = self.fetch(
            f"/api/v1/show/cues/search?cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual("Identifier parameter is required", response_body["message"])

    def test_search_empty_identifier(self):
        """Test GET returns 400 when identifier is empty string."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual("Identifier parameter is required", response_body["message"])

    def test_search_missing_cue_type_id(self):
        """Test GET returns 400 when cue_type_id parameter is missing."""
        response = self.fetch("/api/v1/show/cues/search?identifier=LX%201")
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual("Cue type ID parameter is required", response_body["message"])

    def test_search_invalid_cue_type_id(self):
        """Test GET returns 400 when cue_type_id is not an integer."""
        response = self.fetch(
            "/api/v1/show/cues/search?identifier=LX%201&cue_type_id=abc"
        )
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual("Invalid cue_type_id parameter", response_body["message"])

    def test_search_no_current_revision(self):
        """Test GET returns 400 when script has no current revision."""
        # Create show without current revision
        with self._app.get_db().sessionmaker() as session:
            show2 = Show(name="Show 2", script_mode=ShowScriptType.FULL)
            session.add(show2)
            session.flush()
            show2_id = show2.id

            script2 = Script(show_id=show2.id)
            session.add(script2)
            session.flush()
            # Don't set current_revision
            script2.current_revision = None

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(show2_id)

        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%201&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(400, response.code)
        response_body = tornado.escape.json_decode(response.body)
        self.assertEqual(
            "Script does not have a current revision", response_body["message"]
        )

        # Restore original show
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    # B. Exact Match Tests (4 tests) - PRIORITY: Case-insensitivity

    def test_search_exact_match_single_result(self):
        """Test exact match returns single result with proper structure."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%2042&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Validate structure
        self.assertIn("exact_matches", response_body)
        self.assertIn("suggestions", response_body)

        # Should have exactly 1 exact match
        self.assertEqual(1, len(response_body["exact_matches"]))
        self.assertEqual(0, len(response_body["suggestions"]))

        # Validate exact match structure
        match = response_body["exact_matches"][0]
        self.assertIn("cue", match)
        self.assertIn("cue_type", match)
        self.assertIn("location", match)

        # Validate cue fields
        self.assertEqual("LX 42", match["cue"]["ident"])

        # Validate location fields
        self.assertIn("page", match["location"])
        self.assertIn("line_id", match["location"])
        self.assertIn("act_id", match["location"])
        self.assertIn("scene_id", match["location"])

    def test_search_exact_match_multiple_results(self):
        """Test exact match returns multiple results for 'LX 1'."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%201&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have 2 exact matches ("LX 1" and "lx 1")
        self.assertEqual(2, len(response_body["exact_matches"]))
        self.assertEqual(0, len(response_body["suggestions"]))

        # Verify both matches are for "LX 1" (case-insensitive)
        idents = [match["cue"]["ident"] for match in response_body["exact_matches"]]
        self.assertIn("LX 1", idents)
        self.assertIn("lx 1", idents)

    def test_search_exact_match_case_insensitive(self):
        """Test searching 'lx 1' (lowercase) matches 'LX 1' (uppercase)."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=lx%201&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have 2 exact matches (case-insensitive)
        self.assertEqual(2, len(response_body["exact_matches"]))
        self.assertEqual(0, len(response_body["suggestions"]))

    def test_search_exact_match_case_variations(self):
        """Test searching 'Lx 1' (mixed case) matches both variations."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=Lx%201&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have 2 exact matches
        self.assertEqual(2, len(response_body["exact_matches"]))
        self.assertEqual(0, len(response_body["suggestions"]))

    # C. Fuzzy Match Tests (5 tests) - PRIORITY: Algorithm accuracy

    def test_search_fuzzy_match_no_exact_match(self):
        """Test fuzzy matching returns suggestions when no exact match."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%2015&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have no exact matches
        self.assertEqual(0, len(response_body["exact_matches"]))

        # Should have fuzzy suggestions
        self.assertGreater(len(response_body["suggestions"]), 0)

        # All suggestions should have similarity_score
        for suggestion in response_body["suggestions"]:
            self.assertIn("similarity_score", suggestion)
            self.assertGreater(suggestion["similarity_score"], 0.3)

    def test_search_fuzzy_match_top_5_limit(self):
        """Test fuzzy matching returns max 5 suggestions."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%201&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # This search has exact matches, so suggestions should be empty
        # Let's search for something with many fuzzy matches
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%2014&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have no exact matches
        self.assertEqual(0, len(response_body["exact_matches"]))

        # Should have at most 5 suggestions
        self.assertLessEqual(len(response_body["suggestions"]), 5)

    def test_search_fuzzy_match_score_ordering(self):
        """Test fuzzy suggestions are sorted by similarity_score descending."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%2015&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        suggestions = response_body["suggestions"]
        if len(suggestions) > 1:
            # Verify descending order
            for i in range(len(suggestions) - 1):
                self.assertGreaterEqual(
                    suggestions[i]["similarity_score"],
                    suggestions[i + 1]["similarity_score"],
                    "Suggestions should be sorted by similarity_score descending",
                )

    def test_search_fuzzy_match_similarity_threshold(self):
        """Test only matches with similarity score > 0.3 are included."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=ABC&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # All suggestions must have score > 0.3
        for suggestion in response_body["suggestions"]:
            self.assertGreater(
                suggestion["similarity_score"],
                0.3,
                "All suggestions should have similarity_score > 0.3",
            )

    def test_search_fuzzy_match_includes_scores(self):
        """Test each fuzzy suggestion contains valid similarity_score."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%2015&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        for suggestion in response_body["suggestions"]:
            self.assertIn("similarity_score", suggestion)
            score = suggestion["similarity_score"]
            self.assertIsInstance(score, float)
            self.assertGreater(score, 0.3)
            self.assertLessEqual(score, 1.0)

    # D. Cue Type Filtering Tests (3 tests) - PRIORITY: Type filtering

    def test_search_exact_match_respects_cue_type_filter(self):
        """Test exact match only returns cues of specified cue_type_id."""
        # Search for "SQ 1" with lighting cue type (should not match)
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=SQ%201&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have no exact matches (SQ 1 is a sound cue, not lighting)
        self.assertEqual(0, len(response_body["exact_matches"]))

        # Now search with correct cue type
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=SQ%201&cue_type_id={self.cue_type_sound_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have 1 exact match
        self.assertEqual(1, len(response_body["exact_matches"]))
        self.assertEqual("SQ 1", response_body["exact_matches"][0]["cue"]["ident"])

    def test_search_fuzzy_match_respects_cue_type_filter(self):
        """Test fuzzy match only returns cues of specified cue_type_id."""
        # Search with sound cue type (should only get sound cue suggestions)
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=SQ&cue_type_id={self.cue_type_sound_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # All results should be sound cues
        all_results = response_body["exact_matches"] + response_body["suggestions"]
        for result in all_results:
            self.assertEqual(
                self.cue_type_sound_id,
                result["cue_type"]["id"],
                "All results should match the specified cue_type_id",
            )

    def test_search_no_cues_of_specified_type(self):
        """Test empty results when cue type exists but has no cues."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=VD%201&cue_type_id={self.cue_type_empty_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have empty results
        self.assertEqual(0, len(response_body["exact_matches"]))
        self.assertEqual(0, len(response_body["suggestions"]))

    # E. Edge Cases & Integration (3 tests)

    def test_search_empty_database(self):
        """Test empty results when no cues exist at all."""
        # Create new show without any cues
        with self._app.get_db().sessionmaker() as session:
            show3 = Show(name="Empty Show", script_mode=ShowScriptType.FULL)
            session.add(show3)
            session.flush()
            show3_id = show3.id

            script3 = Script(show_id=show3.id)
            session.add(script3)
            session.flush()

            revision3 = ScriptRevision(
                script_id=script3.id, revision=1, description="Empty"
            )
            session.add(revision3)
            session.flush()

            script3.current_revision = revision3.id

            cue_type3 = CueType(
                show_id=show3.id,
                prefix="LX",
                description="Lighting",
                colour="#FF0000",
            )
            session.add(cue_type3)
            session.flush()
            cue_type3_id = cue_type3.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(show3_id)

        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%201&cue_type_id={cue_type3_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Should have empty results
        self.assertEqual(0, len(response_body["exact_matches"]))
        self.assertEqual(0, len(response_body["suggestions"]))

        # Restore original show
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def test_search_fuzzy_match_ignores_null_idents(self):
        """Test cues with null ident are excluded from fuzzy results."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=null&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        # Verify no results have null ident
        all_results = response_body["exact_matches"] + response_body["suggestions"]
        for result in all_results:
            self.assertIsNotNone(
                result["cue"]["ident"], "Null idents should be excluded"
            )

    def test_search_location_data_accuracy(self):
        """Test location fields are accurate for different pages."""
        response = self.fetch(
            f"/api/v1/show/cues/search?identifier=LX%2042&cue_type_id={self.cue_type_lighting_id}"
        )
        self.assertEqual(200, response.code)
        response_body = tornado.escape.json_decode(response.body)

        match = response_body["exact_matches"][0]
        location = match["location"]

        # Verify all location fields are present and valid
        self.assertIn("page", location)
        self.assertIn("line_id", location)
        self.assertIn("act_id", location)
        self.assertIn("scene_id", location)

        # Verify values are integers
        self.assertIsInstance(location["page"], int)
        self.assertIsInstance(location["line_id"], int)
        self.assertIsInstance(location["act_id"], int)
        self.assertIsInstance(location["scene_id"], int)

        # Verify page number is valid (1-3 in our test data)
        self.assertGreaterEqual(location["page"], 1)
        self.assertLessEqual(location["page"], 3)


class TestCueTypeImportController(DigiScriptTestCase):
    """Test suite for GET /api/v1/show/cues/types/import endpoint."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            # Current show — its cue types must be excluded from import results
            current_show = Show(name="Current Show", script_mode=ShowScriptType.FULL)
            session.add(current_show)
            session.flush()
            self.current_show_id = current_show.id

            current_cue_type = CueType(
                show_id=current_show.id,
                prefix="LX",
                description="Lighting",
                colour="#ff0000",
            )
            session.add(current_cue_type)
            session.flush()
            self.current_cue_type_id = current_cue_type.id

            # Other show — its cue types should appear in import results
            other_show = Show(name="Other Show", script_mode=ShowScriptType.FULL)
            session.add(other_show)
            session.flush()
            self.other_show_id = other_show.id

            other_cue_type = CueType(
                show_id=other_show.id,
                prefix="SND",
                description="Sound",
                colour="#00ff00",
            )
            session.add(other_cue_type)
            session.flush()
            self.other_cue_type_id = other_cue_type.id

            # Empty show — no cue types, must not appear in import results
            empty_show = Show(name="Empty Show", script_mode=ShowScriptType.FULL)
            session.add(empty_show)
            session.flush()
            self.empty_show_id = empty_show.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.current_show_id)

    def test_get_import_requires_show(self):
        """Test that the endpoint returns 400 when no current show is set."""
        self._app.digi_settings.settings["current_show"].set_value(None)
        response = self.fetch("/api/v1/show/cues/types/import")
        self.assertEqual(400, response.code)

    def test_get_import_excludes_current_show(self):
        """Test that the current show's cue types are not included in the response."""
        response = self.fetch("/api/v1/show/cues/types/import")
        self.assertEqual(200, response.code)
        body = tornado.escape.json_decode(response.body)
        group_ids = [g["id"] for g in body["cue_type_groups"]]
        self.assertNotIn(self.current_show_id, group_ids)

    def test_get_import_includes_other_shows(self):
        """Test that other shows with cue types are included with correct data."""
        response = self.fetch("/api/v1/show/cues/types/import")
        self.assertEqual(200, response.code)
        body = tornado.escape.json_decode(response.body)

        other_group = next(
            (g for g in body["cue_type_groups"] if g["id"] == self.other_show_id), None
        )
        self.assertIsNotNone(other_group)
        self.assertEqual("Other Show", other_group["name"])
        self.assertEqual(1, len(other_group["cue_types"]))

        cue_type = other_group["cue_types"][0]
        self.assertEqual("SND", cue_type["prefix"])
        self.assertEqual("Sound", cue_type["description"])
        self.assertEqual("#00ff00", cue_type["colour"])

    def test_get_import_skips_shows_with_no_cue_types(self):
        """Test that shows with no cue types are not included in the response."""
        response = self.fetch("/api/v1/show/cues/types/import")
        self.assertEqual(200, response.code)
        body = tornado.escape.json_decode(response.body)
        group_ids = [g["id"] for g in body["cue_type_groups"]]
        self.assertNotIn(self.empty_show_id, group_ids)

    def test_get_import_returns_correct_structure(self):
        """Test that the response contains the expected top-level structure."""
        response = self.fetch("/api/v1/show/cues/types/import")
        self.assertEqual(200, response.code)
        body = tornado.escape.json_decode(response.body)

        self.assertIn("cue_type_groups", body)
        self.assertIsInstance(body["cue_type_groups"], list)

        for group in body["cue_type_groups"]:
            self.assertIn("id", group)
            self.assertIn("name", group)
            self.assertIn("cue_types", group)
            self.assertIsInstance(group["cue_types"], list)


class TestCueTypesController(DigiScriptTestCase):
    """Test suite for POST /api/v1/show/cues/types endpoint."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
            session.add(show)
            session.flush()
            self.show_id = show.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.admin_token = self._create_and_login_admin()
        self.user_token = self._create_and_login_user(self.admin_token)

        with self._app.get_db().sessionmaker() as session:
            admin = session.scalars(
                select(User).where(User.username == "admin")
            ).first()
            self.admin_id = admin.id
            user = session.scalars(select(User).where(User.username == "user")).first()
            self.user_id = user.id
            show = session.get(Show, self.show_id)
            self._app.rbac.give_role(user, show, Role.WRITE)

    def test_post_cue_type_grants_all_roles_to_creator(self):
        """Creating a cue type grants READ|WRITE|EXECUTE to the creating user."""
        response = self.fetch(
            "/api/v1/show/cues/types",
            method="POST",
            body=tornado.escape.json_encode(
                {"prefix": "LX", "description": "Lighting", "colour": "#ff0000"}
            ),
            headers={"Authorization": f"Bearer {self.user_token}"},
        )
        self.assertEqual(200, response.code)
        cue_type_id = tornado.escape.json_decode(response.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            user = session.get(User, self.user_id)
            cue_type = session.get(CueType, cue_type_id)
            self.assertTrue(
                self._app.rbac.has_role(
                    user, cue_type, Role.READ | Role.WRITE | Role.EXECUTE
                )
            )

    def test_post_cue_type_admin_also_gets_grant(self):
        """Creating a cue type as an admin still writes the RBAC grant."""
        response = self.fetch(
            "/api/v1/show/cues/types",
            method="POST",
            body=tornado.escape.json_encode(
                {"prefix": "SQ", "description": "Sound", "colour": "#00ff00"}
            ),
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(200, response.code)
        cue_type_id = tornado.escape.json_decode(response.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            admin = session.get(User, self.admin_id)
            cue_type = session.get(CueType, cue_type_id)
            self.assertTrue(
                self._app.rbac.has_role(
                    admin, cue_type, Role.READ | Role.WRITE | Role.EXECUTE
                )
            )

    def test_delete_cue_type_cascades_to_cue_groups(self):
        """Deleting a cue type via the API also removes any CueGroup referencing it."""
        response = self.fetch(
            "/api/v1/show/cues/types",
            method="POST",
            body=tornado.escape.json_encode(
                {"prefix": "LX", "description": "Lighting", "colour": "#ff0000"}
            ),
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(200, response.code)
        cue_type_id = tornado.escape.json_decode(response.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            group = CueGroup(cue_type_id=cue_type_id, label_override="Test Group")
            session.add(group)
            session.commit()
            group_id = group.id

        response = self.fetch(
            f"/api/v1/show/cues/types?id={cue_type_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(CueType, cue_type_id))
            self.assertIsNone(session.get(CueGroup, group_id))

    def test_delete_cue_type_cleans_up_rbac_mapping_row(self):
        """Deleting a cue type removes the RBAC grant auto-created for its creator
        (per #1154).

        ``CueTypesController.delete()`` has no explicit RBAC cleanup call -- this
        verifies the ``DigiDBSession`` delete-hook mechanism handles it instead.
        """
        response = self.fetch(
            "/api/v1/show/cues/types",
            method="POST",
            body=tornado.escape.json_encode(
                {"prefix": "SND", "description": "Sound", "colour": "#00ff00"}
            ),
            headers={"Authorization": f"Bearer {self.user_token}"},
        )
        self.assertEqual(200, response.code)
        cue_type_id = tornado.escape.json_decode(response.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            user = session.get(User, self.user_id)
            cue_type = session.get(CueType, cue_type_id)
            self.assertTrue(
                self._app.rbac.has_role(
                    user, cue_type, Role.READ | Role.WRITE | Role.EXECUTE
                )
            )

        response = self.fetch(
            f"/api/v1/show/cues/types?id={cue_type_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            row_count = session.execute(
                text("SELECT COUNT(*) FROM rbac_user_cuetypes WHERE cuetypes_id = :v"),
                {"v": cue_type_id},
            ).scalar()
            self.assertEqual(
                0,
                row_count,
                "rbac_user_cuetypes row should be removed when the cue type is deleted",
            )


class TestCueGroups(DigiScriptTestCase):
    """Tests for POST/PATCH/DELETE /api/v1/show/cues/groups."""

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

            scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
            session.add(scene)
            session.flush()

            line = ScriptLine(
                act_id=act.id,
                scene_id=scene.id,
                page=1,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(line)
            session.flush()
            self.line_id = line.id

            spacing_line = ScriptLine(
                act_id=act.id,
                scene_id=scene.id,
                page=1,
                line_type=ScriptLineType.SPACING,
            )
            session.add(spacing_line)
            session.flush()
            self.spacing_line_id = spacing_line.id

            assoc = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=line.id
            )
            session.add(assoc)
            assoc2 = ScriptLineRevisionAssociation(
                revision_id=revision.id, line_id=spacing_line.id
            )
            session.add(assoc2)

            cue_type = CueType(
                show_id=show.id, prefix="LX", description="Lighting", colour="#ff0000"
            )
            session.add(cue_type)
            session.flush()
            self.cue_type_id = cue_type.id

            dummy_str = "test"
            admin = User(username="admin", is_admin=True, password=dummy_str)
            session.add(admin)
            session.flush()
            self.user_id = admin.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def _create_group(self, cues=None, label_override=None):
        """Helper: POST a cue group and return the response."""
        if cues is None:
            cues = [{"ident": str(i), "sortOrder": i - 1} for i in range(1, 4)]
        body = {
            "cueTypeId": self.cue_type_id,
            "lineId": self.line_id,
            "cues": cues,
        }
        if label_override is not None:
            body["labelOverride"] = label_override
        return self.fetch(
            "/api/v1/show/cues/groups",
            method="POST",
            body=tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def test_post_creates_group_and_cues(self):
        """POST /cues/groups creates CueGroup, Cue rows, and CueAssociation rows."""
        response = self._create_group()
        self.assertEqual(200, response.code)
        body = tornado.escape.json_decode(response.body)
        self.assertIn("id", body)
        group_id = body["id"]

        with self._app.get_db().sessionmaker() as session:
            group = session.get(CueGroup, group_id)
            self.assertIsNotNone(group)
            self.assertEqual(self.cue_type_id, group.cue_type_id)
            self.assertIsNone(group.label_override)

            assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.group_id == group_id,
                    CueAssociation.revision_id == self.revision_id,
                )
            ).all()
            self.assertEqual(3, len(assocs))
            sort_orders = sorted(a.sort_order for a in assocs)
            self.assertEqual([0, 1, 2], sort_orders)

    def test_post_with_label_override(self):
        """POST stores label_override on the CueGroup."""
        response = self._create_group(label_override="Music Intro")
        self.assertEqual(200, response.code)
        group_id = tornado.escape.json_decode(response.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            group = session.get(CueGroup, group_id)
            self.assertEqual("Music Intro", group.label_override)

    def test_get_cues_includes_group_id_and_sort_order(self):
        """GET /cues response includes group_id, sort_order, and cue_groups."""
        response = self._create_group()
        group_id = tornado.escape.json_decode(response.body)["id"]

        get_response = self.fetch("/api/v1/show/cues")
        self.assertEqual(200, get_response.code)
        data = tornado.escape.json_decode(get_response.body)

        self.assertIn("cue_groups", data)
        group_ids_returned = [g["id"] for g in data["cue_groups"]]
        self.assertIn(group_id, group_ids_returned)

        line_cues = data["cues"].get(str(self.line_id), [])
        for cue in line_cues:
            self.assertIn("group_id", cue)
            self.assertIn("sort_order", cue)
            self.assertEqual(group_id, cue["group_id"])

    def test_post_rejects_spacing_line(self):
        """POST /cues/groups rejects SPACING lines."""
        body = {
            "cueTypeId": self.cue_type_id,
            "lineId": self.spacing_line_id,
            "cues": [{"ident": "1", "sortOrder": 0}],
        }
        response = self.fetch(
            "/api/v1/show/cues/groups",
            method="POST",
            body=tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(400, response.code)

    def test_post_rejects_empty_cue_list(self):
        """POST with no cues returns 400."""
        body = {
            "cueTypeId": self.cue_type_id,
            "lineId": self.line_id,
            "cues": [],
        }
        response = self.fetch(
            "/api/v1/show/cues/groups",
            method="POST",
            body=tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(400, response.code)

    def test_patch_updates_label_override(self):
        """PATCH /cues/groups updates label_override."""
        create_resp = self._create_group()
        group_id = tornado.escape.json_decode(create_resp.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.group_id == group_id,
                    CueAssociation.revision_id == self.revision_id,
                )
            ).all()
            existing_cues = [
                {"id": a.cue_id, "ident": a.cue.ident, "sortOrder": a.sort_order}
                for a in assocs
            ]

        patch_body = {
            "groupId": group_id,
            "lineId": self.line_id,
            "labelOverride": "New Label",
            "cues": existing_cues,
        }
        response = self.fetch(
            "/api/v1/show/cues/groups",
            method="PATCH",
            body=tornado.escape.json_encode(patch_body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            group = session.get(CueGroup, group_id)
            self.assertEqual("New Label", group.label_override)

    def test_patch_adds_and_removes_cues(self):
        """PATCH reconciles cue membership — adds new, removes absent."""
        create_resp = self._create_group(
            cues=[
                {"ident": "1", "sortOrder": 0},
                {"ident": "2", "sortOrder": 1},
            ]
        )
        group_id = tornado.escape.json_decode(create_resp.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.group_id == group_id,
                    CueAssociation.revision_id == self.revision_id,
                )
            ).all()
            # Keep cue "1", drop cue "2", add cue "3"
            keep_assoc = next(a for a in assocs if a.cue.ident == "1")

        patch_body = {
            "groupId": group_id,
            "lineId": self.line_id,
            "cues": [
                {"id": keep_assoc.cue_id, "ident": "1", "sortOrder": 0},
                {"ident": "3", "sortOrder": 1},
            ],
        }
        response = self.fetch(
            "/api/v1/show/cues/groups",
            method="PATCH",
            body=tornado.escape.json_encode(patch_body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.group_id == group_id,
                    CueAssociation.revision_id == self.revision_id,
                )
            ).all()
            self.assertEqual(2, len(assocs))
            idents = {a.cue.ident for a in assocs}
            self.assertEqual({"1", "3"}, idents)

    def test_delete_removes_group_and_cleans_up(self):
        """DELETE /cues/groups removes associations and orphaned CueGroup/Cue rows."""
        create_resp = self._create_group()
        group_id = tornado.escape.json_decode(create_resp.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(CueAssociation).where(CueAssociation.group_id == group_id)
            ).all()
            cue_ids = [a.cue_id for a in assocs]

        response = self.fetch(
            f"/api/v1/show/cues/groups?groupId={group_id}&lineId={self.line_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            group = session.get(CueGroup, group_id)
            self.assertIsNone(group)
            for cue_id in cue_ids:
                cue = session.get(Cue, cue_id)
                self.assertIsNone(cue)

    def test_revision_copy_forward_preserves_group(self):
        """Creating a new revision copies group_id and sort_order."""
        create_resp = self._create_group(
            cues=[
                {"ident": "1", "sortOrder": 0},
                {"ident": "2", "sortOrder": 1},
            ]
        )
        group_id = tornado.escape.json_decode(create_resp.body)["id"]

        response = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {"description": "Rev 2", "sourceRevision": self.revision_id}
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)
        new_rev_id = tornado.escape.json_decode(response.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            new_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == new_rev_id,
                    CueAssociation.group_id == group_id,
                )
            ).all()
            self.assertEqual(2, len(new_assocs))
            sort_orders = sorted(a.sort_order for a in new_assocs)
            self.assertEqual([0, 1], sort_orders)

    def test_mixed_individual_and_group_on_same_line(self):
        """A line can have both individual cues and cue group members."""
        self._create_group(cues=[{"ident": "1", "sortOrder": 0}])

        individual_body = {
            "cueType": self.cue_type_id,
            "ident": "solo",
            "lineId": self.line_id,
        }
        response = self.fetch(
            "/api/v1/show/cues",
            method="POST",
            body=tornado.escape.json_encode(individual_body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        get_resp = self.fetch("/api/v1/show/cues")
        data = tornado.escape.json_decode(get_resp.body)
        line_cues = data["cues"].get(str(self.line_id), [])
        self.assertEqual(2, len(line_cues))
        group_cues = [c for c in line_cues if c["group_id"] is not None]
        solo_cues = [c for c in line_cues if c["group_id"] is None]
        self.assertEqual(1, len(group_cues))
        self.assertEqual(1, len(solo_cues))
        self.assertEqual("solo", solo_cues[0]["ident"])

    def test_patch_forks_group_when_shared_across_revisions(self):
        """PATCH creates a new CueGroup for the current revision when another revision
        references the same group, leaving the other revision's associations untouched."""
        # Create group in revision 1
        create_resp = self._create_group(
            cues=[
                {"ident": "1", "sortOrder": 0},
                {"ident": "2", "sortOrder": 1},
            ]
        )
        original_group_id = tornado.escape.json_decode(create_resp.body)["id"]

        # Create revision 2 as a copy of revision 1
        rev_resp = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {"description": "Rev 2", "sourceRevision": self.revision_id}
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, rev_resp.code)
        rev2_id = tornado.escape.json_decode(rev_resp.body)["id"]

        # Switch current revision to revision 2
        with self._app.get_db().sessionmaker() as session:
            script = session.scalars(
                select(Script).where(Script.show_id == self.show_id)
            ).first()
            script.current_revision = rev2_id
            session.commit()

        # PATCH the group while in revision 2 (same cues, just triggers fork check)
        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.group_id == original_group_id,
                    CueAssociation.revision_id == rev2_id,
                )
            ).all()
            existing_cues = [
                {"id": a.cue_id, "ident": a.cue.ident, "sortOrder": a.sort_order}
                for a in assocs
            ]

        patch_body = {
            "groupId": original_group_id,
            "lineId": self.line_id,
            "labelOverride": "Forked Label",
            "cues": existing_cues,
        }
        patch_resp = self.fetch(
            "/api/v1/show/cues/groups",
            method="PATCH",
            body=tornado.escape.json_encode(patch_body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, patch_resp.code)

        with self._app.get_db().sessionmaker() as session:
            # Revision 2's associations should now reference a NEW group
            rev2_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == rev2_id,
                    CueAssociation.line_id == self.line_id,
                )
            ).all()
            rev2_group_ids = {a.group_id for a in rev2_assocs}
            self.assertEqual(
                1, len(rev2_group_ids), "Rev 2 should have exactly one group"
            )
            forked_group_id = next(iter(rev2_group_ids))
            self.assertNotEqual(
                original_group_id,
                forked_group_id,
                "Rev 2 should reference a new (forked) CueGroup",
            )

            # Verify the forked group has the updated label
            forked_group = session.get(CueGroup, forked_group_id)
            self.assertEqual("Forked Label", forked_group.label_override)

            # Revision 1's associations must still reference the original group
            rev1_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == self.revision_id,
                    CueAssociation.group_id == original_group_id,
                )
            ).all()
            self.assertEqual(
                2, len(rev1_assocs), "Rev 1 associations should be unchanged"
            )

    def test_delete_preserves_group_when_other_revision_references_it(self):
        """DELETE removes associations only for the current revision; the CueGroup
        row is retained as long as another revision still references it."""
        # Create group in revision 1
        create_resp = self._create_group()
        group_id = tornado.escape.json_decode(create_resp.body)["id"]

        # Create revision 2 (copy forward — group_id carries over)
        rev_resp = self.fetch(
            "/api/v1/show/script/revisions",
            method="POST",
            body=tornado.escape.json_encode(
                {"description": "Rev 2", "sourceRevision": self.revision_id}
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, rev_resp.code)
        rev2_id = tornado.escape.json_decode(rev_resp.body)["id"]

        # Switch current revision to revision 2
        with self._app.get_db().sessionmaker() as session:
            script = session.scalars(
                select(Script).where(Script.show_id == self.show_id)
            ).first()
            script.current_revision = rev2_id
            session.commit()

        # DELETE the group from revision 2
        delete_resp = self.fetch(
            f"/api/v1/show/cues/groups?groupId={group_id}&lineId={self.line_id}",
            method="DELETE",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, delete_resp.code)

        with self._app.get_db().sessionmaker() as session:
            # CueGroup must still exist — revision 1 still references it
            group = session.get(CueGroup, group_id)
            self.assertIsNotNone(
                group, "CueGroup must survive when another revision references it"
            )

            # Revision 2 must have no associations for this group
            rev2_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == rev2_id,
                    CueAssociation.group_id == group_id,
                )
            ).all()
            self.assertEqual(
                0,
                len(rev2_assocs),
                "Rev 2 should have no group associations after delete",
            )

            # Revision 1's associations must be intact
            rev1_assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == self.revision_id,
                    CueAssociation.group_id == group_id,
                )
            ).all()
            self.assertGreater(
                len(rev1_assocs), 0, "Rev 1 associations must remain untouched"
            )

    def test_patch_removes_orphaned_cue(self):
        """When PATCH removes a cue from a group, the orphaned Cue row is deleted."""
        create_resp = self._create_group(
            cues=[
                {"ident": "1", "sortOrder": 0},
                {"ident": "2", "sortOrder": 1},
            ]
        )
        group_id = tornado.escape.json_decode(create_resp.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            assocs = session.scalars(
                select(CueAssociation).where(
                    CueAssociation.group_id == group_id,
                    CueAssociation.revision_id == self.revision_id,
                )
            ).all()
            keep_assoc = next(a for a in assocs if a.cue.ident == "1")
            drop_cue_id = next(a.cue_id for a in assocs if a.cue.ident == "2")

        # PATCH keeping only cue "1"
        patch_body = {
            "groupId": group_id,
            "lineId": self.line_id,
            "cues": [{"id": keep_assoc.cue_id, "ident": "1", "sortOrder": 0}],
        }
        response = self.fetch(
            "/api/v1/show/cues/groups",
            method="PATCH",
            body=tornado.escape.json_encode(patch_body),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

        with self._app.get_db().sessionmaker() as session:
            dropped_cue = session.get(Cue, drop_cue_id)
            self.assertIsNone(
                dropped_cue, "Orphaned Cue must be deleted after removal from group"
            )

    def test_patch_and_delete_require_no_live_session(self):
        """PATCH and DELETE on /cues/groups are blocked when a live session exists."""
        create_resp = self._create_group()
        group_id = tornado.escape.json_decode(create_resp.body)["id"]

        with self._app.get_db().sessionmaker() as session:
            show_session = ShowSession(
                show_id=self.show_id,
                script_revision_id=self.revision_id,
            )
            session.add(show_session)
            session.flush()
            session_id = show_session.id
            show = session.get(Show, self.show_id)
            show.current_session_id = session_id
            session.commit()

        try:
            patch_body = {
                "groupId": group_id,
                "lineId": self.line_id,
                "cues": [{"ident": "1", "sortOrder": 0}],
            }
            patch_resp = self.fetch(
                "/api/v1/show/cues/groups",
                method="PATCH",
                body=tornado.escape.json_encode(patch_body),
                headers={"Authorization": f"Bearer {self.token}"},
            )
            self.assertEqual(409, patch_resp.code)

            delete_resp = self.fetch(
                f"/api/v1/show/cues/groups?groupId={group_id}&lineId={self.line_id}",
                method="DELETE",
                headers={"Authorization": f"Bearer {self.token}"},
            )
            self.assertEqual(409, delete_resp.code)
        finally:
            with self._app.get_db().sessionmaker() as session:
                show = session.get(Show, self.show_id)
                show.current_session_id = None
                ss = session.get(ShowSession, session_id)
                if ss:
                    session.delete(ss)
                session.commit()


def seed_show_with_dialogue_line(session):
    """Create a show with a current script revision holding one dialogue line.

    :param session: An open database session (not committed by this helper).
    :returns: A namespace with ``show_id``, ``revision_id``, ``line_id``, ``act_id``
        and ``scene_id``.
    """
    show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
    session.add(show)
    session.flush()

    script = Script(show_id=show.id)
    session.add(script)
    session.flush()

    revision = ScriptRevision(script_id=script.id, revision=1, description="Initial")
    session.add(revision)
    session.flush()
    script.current_revision = revision.id

    act = Act(show_id=show.id, name="Act 1")
    session.add(act)
    session.flush()
    scene = Scene(show_id=show.id, act_id=act.id, name="Scene 1")
    session.add(scene)
    session.flush()

    line = ScriptLine(
        act_id=act.id, scene_id=scene.id, page=1, line_type=ScriptLineType.DIALOGUE
    )
    session.add(line)
    session.flush()
    session.add(ScriptLineRevisionAssociation(revision_id=revision.id, line_id=line.id))

    return SimpleNamespace(
        show_id=show.id,
        revision_id=revision.id,
        line_id=line.id,
        act_id=act.id,
        scene_id=scene.id,
    )


class TestCueLinePositionOrdering(DigiScriptTestCase):
    """Tests that individual cues and cue groups are ordered by line_position."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            seeded = seed_show_with_dialogue_line(session)
            self.show_id = seeded.show_id
            self.revision_id = seeded.revision_id
            self.line_id = seeded.line_id

            cue_type = CueType(
                show_id=self.show_id,
                prefix="LX",
                description="Lighting",
                colour="#ff0000",
            )
            session.add(cue_type)
            session.flush()
            self.cue_type_id = cue_type.id

            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            self.user_id = admin.id

            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def _post_individual_cue(self, ident="Q1"):
        """Create an individual cue on the test line."""
        return self.fetch(
            "/api/v1/show/cues",
            method="POST",
            body=tornado.escape.json_encode(
                {"cueType": self.cue_type_id, "ident": ident, "lineId": self.line_id}
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _post_group(self, idents=None):
        """Create a cue group on the test line."""
        if idents is None:
            idents = ["G1"]
        cues = [{"ident": ident, "sortOrder": i} for i, ident in enumerate(idents)]
        return self.fetch(
            "/api/v1/show/cues/groups",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "cueTypeId": self.cue_type_id,
                    "lineId": self.line_id,
                    "cues": cues,
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def _get_cues_for_line(self):
        """Return the cue list for self.line_id from GET /api/v1/show/cues."""
        response = self.fetch("/api/v1/show/cues")
        self.assertEqual(200, response.code)
        body = tornado.escape.json_decode(response.body)
        return body["cues"].get(str(self.line_id), [])

    def test_individual_then_group_order(self):
        """Creating I then G → GET returns [I, G] by line_position."""
        self.assertEqual(200, self._post_individual_cue("I1").code)
        self.assertEqual(200, self._post_group(["G1"]).code)

        cues = self._get_cues_for_line()
        self.assertEqual(2, len(cues))
        # Individual cue was created first so has a lower line_position
        self.assertIsNone(cues[0]["group_id"])
        self.assertIsNotNone(cues[1]["group_id"])
        self.assertLess(cues[0]["line_position"], cues[1]["line_position"])

    def test_group_then_individual_order(self):
        """Creating G then I → GET returns [G, I] by line_position."""
        self.assertEqual(200, self._post_group(["G1"]).code)
        self.assertEqual(200, self._post_individual_cue("I1").code)

        cues = self._get_cues_for_line()
        self.assertEqual(2, len(cues))
        # Group was created first so has a lower line_position
        self.assertIsNotNone(cues[0]["group_id"])
        self.assertIsNone(cues[1]["group_id"])
        self.assertLess(cues[0]["line_position"], cues[1]["line_position"])

    def test_group_individual_group_order(self):
        """Creating G, I, G → GET returns [G, I, G] by line_position."""
        self.assertEqual(200, self._post_group(["G1"]).code)
        self.assertEqual(200, self._post_individual_cue("I1").code)
        self.assertEqual(200, self._post_group(["G2"]).code)

        cues = self._get_cues_for_line()
        self.assertEqual(3, len(cues))

        # Sort by line_position to verify ordering
        sorted_cues = sorted(cues, key=lambda c: c["line_position"])
        self.assertIsNotNone(sorted_cues[0]["group_id"])
        self.assertIsNone(sorted_cues[1]["group_id"])
        self.assertIsNotNone(sorted_cues[2]["group_id"])
        # Two groups must have distinct line_positions
        self.assertNotEqual(sorted_cues[0]["group_id"], sorted_cues[2]["group_id"])

    def test_all_cues_in_group_share_line_position(self):
        """All member cues in a single group share the same line_position."""
        self.assertEqual(200, self._post_group(["G1", "G2", "G3"]).code)

        cues = self._get_cues_for_line()
        self.assertEqual(3, len(cues))
        positions = {c["line_position"] for c in cues}
        self.assertEqual(
            1, len(positions), "All group members must share one line_position"
        )

    def test_line_position_stable_after_patch(self):
        """Editing a cue via PATCH does not change its line_position."""
        # Create: group first, then individual
        grp_resp = self._post_group(["G1"])
        self.assertEqual(200, grp_resp.code)
        self.assertEqual(200, self._post_individual_cue("I1").code)

        cues_before = self._get_cues_for_line()
        individual_before = next(c for c in cues_before if c["group_id"] is None)
        pos_before = individual_before["line_position"]

        # Edit the individual cue (cueType is required by PATCH handler)
        patch_resp = self.fetch(
            "/api/v1/show/cues",
            method="PATCH",
            body=tornado.escape.json_encode(
                {
                    "cueId": individual_before["id"],
                    "cueType": self.cue_type_id,
                    "lineId": self.line_id,
                    "ident": "I1-edited",
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, patch_resp.code)

        cues_after = self._get_cues_for_line()
        individual_after = next(c for c in cues_after if c["group_id"] is None)
        self.assertEqual(pos_before, individual_after["line_position"])
        # Group must still come before the individual cue
        group_after = next(c for c in cues_after if c["group_id"] is not None)
        self.assertLess(group_after["line_position"], individual_after["line_position"])

    def test_group_patch_new_member_first_keeps_line_position(self):
        """A member added at the front of a group keeps the group's place on the line.

        Regression test: new members were created without a ``line_position`` so
        a group whose first member was new sorted to the end of the line.
        """
        grp_resp = self._post_group(["G1", "G2"])
        self.assertEqual(200, grp_resp.code)
        group_id = tornado.escape.json_decode(grp_resp.body)["id"]
        self.assertEqual(200, self._post_individual_cue("I1").code)

        cues_before = self._get_cues_for_line()
        group_before = sorted(
            (c for c in cues_before if c["group_id"] == group_id),
            key=lambda c: c["sort_order"],
        )
        group_pos = group_before[0]["line_position"]
        individual = next(c for c in cues_before if c["group_id"] is None)
        self.assertLess(group_pos, individual["line_position"])

        # New member (no id) is first, existing members follow
        patch_cues = [{"ident": "G0", "sortOrder": 0}] + [
            {"id": c["id"], "ident": c["ident"], "sortOrder": i + 1}
            for i, c in enumerate(group_before)
        ]
        patch_resp = self.fetch(
            "/api/v1/show/cues/groups",
            method="PATCH",
            body=tornado.escape.json_encode(
                {"groupId": group_id, "lineId": self.line_id, "cues": patch_cues}
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, patch_resp.code)

        cues_after = self._get_cues_for_line()
        members = [c for c in cues_after if c["group_id"] == group_id]
        self.assertEqual(3, len(members))
        self.assertEqual(
            {group_pos},
            {c["line_position"] for c in members},
            "Every group member, including the new one, shares the group position",
        )
        individual_after = next(c for c in cues_after if c["group_id"] is None)
        self.assertLess(group_pos, individual_after["line_position"])

    def test_group_patch_replacing_all_members_keeps_line_position(self):
        """Replacing every member still leaves the group where it was."""
        grp_resp = self._post_group(["G1"])
        group_id = tornado.escape.json_decode(grp_resp.body)["id"]
        self.assertEqual(200, self._post_individual_cue("I1").code)
        group_pos = next(
            c["line_position"]
            for c in self._get_cues_for_line()
            if c["group_id"] == group_id
        )

        patch_resp = self.fetch(
            "/api/v1/show/cues/groups",
            method="PATCH",
            body=tornado.escape.json_encode(
                {
                    "groupId": group_id,
                    "lineId": self.line_id,
                    "cues": [{"ident": "N1", "sortOrder": 0}],
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, patch_resp.code)

        members = [c for c in self._get_cues_for_line() if c["group_id"] == group_id]
        self.assertEqual(["N1"], [c["ident"] for c in members])
        self.assertEqual(group_pos, members[0]["line_position"])


class TestCuePatchPermissions(DigiScriptTestCase):
    """PATCH /api/v1/show/cues must check write access to old and new cue types."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            seeded = seed_show_with_dialogue_line(session)
            self.show_id = seeded.show_id
            self.line_id = seeded.line_id
            show_id = seeded.show_id

            lx = CueType(show_id=show_id, prefix="LX", colour="#ff0000")
            snd = CueType(show_id=show_id, prefix="SND", colour="#0000ff")
            session.add_all([lx, snd])
            session.flush()
            self.lx_id = lx.id
            self.snd_id = snd.id

            lx_cue = Cue(cue_type_id=lx.id, ident="1")
            snd_cue = Cue(cue_type_id=snd.id, ident="1")
            session.add_all([lx_cue, snd_cue])
            session.flush()
            self.lx_cue_id = lx_cue.id
            self.snd_cue_id = snd_cue.id
            session.add_all(
                [
                    CueAssociation(
                        revision_id=seeded.revision_id,
                        line_id=self.line_id,
                        cue_id=self.lx_cue_id,
                        line_position=1,
                    ),
                    CueAssociation(
                        revision_id=seeded.revision_id,
                        line_id=self.line_id,
                        cue_id=self.snd_cue_id,
                        line_position=2,
                    ),
                ]
            )
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.admin_token = self._create_and_login_admin()
        self.user_token = self._create_and_login_user(self.admin_token)

        with self._app.get_db().sessionmaker() as session:
            user = session.scalars(select(User).where(User.username == "user")).first()
            self._app.rbac.give_role(
                user, session.get(CueType, self.lx_id), Role.READ | Role.WRITE
            )
            self._app.rbac.give_role(user, session.get(CueType, self.snd_id), Role.READ)

    def _patch(self, token, cue_id, cue_type_id, ident="9"):
        return self.fetch(
            "/api/v1/show/cues",
            method="PATCH",
            body=tornado.escape.json_encode(
                {
                    "cueId": cue_id,
                    "cueType": cue_type_id,
                    "lineId": self.line_id,
                    "ident": ident,
                }
            ),
            headers={"Authorization": f"Bearer {token}"},
        )

    def _cue_type_of(self, cue_id):
        with self._app.get_db().sessionmaker() as session:
            return session.get(Cue, cue_id).cue_type_id

    def test_cannot_change_unwritable_type_into_writable_type(self):
        """A user who may write LX but not SND cannot turn a SND cue into LX."""
        response = self._patch(self.user_token, self.snd_cue_id, self.lx_id)
        self.assertEqual(403, response.code)
        self.assertEqual(self.snd_id, self._cue_type_of(self.snd_cue_id))

    def test_cannot_change_writable_type_into_unwritable_type(self):
        """The requested type must still be writable (existing behaviour)."""
        response = self._patch(self.user_token, self.lx_cue_id, self.snd_id)
        self.assertEqual(403, response.code)
        self.assertEqual(self.lx_id, self._cue_type_of(self.lx_cue_id))

    def test_can_edit_cue_within_writable_type(self):
        """Editing an LX cue as LX is unaffected."""
        response = self._patch(self.user_token, self.lx_cue_id, self.lx_id, "7")
        self.assertEqual(200, response.code)

    def test_admin_can_change_between_types(self):
        """Admins bypass the type checks."""
        response = self._patch(self.admin_token, self.snd_cue_id, self.lx_id)
        self.assertEqual(200, response.code)
        self.assertEqual(self.lx_id, self._cue_type_of(self.snd_cue_id))


class TestCueReplacementIds(DigiScriptTestCase):
    """PATCH on a cue or cue group reports which record now stands in for the edited one.

    A cue or group shared with another script revision is forked on first edit, so the
    edited record gets a new id. The response and the LOAD_CUES message carry the mapping.
    """

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            seeded = seed_show_with_dialogue_line(session)
            self.show_id = seeded.show_id
            self.line_id = seeded.line_id
            self.revision_id = seeded.revision_id
            self.act_id = seeded.act_id
            self.scene_id = seeded.scene_id

            script = session.scalars(
                select(Script).where(Script.show_id == seeded.show_id)
            ).first()
            other = ScriptRevision(
                script_id=script.id, revision=2, description="Other revision"
            )
            session.add(other)
            session.flush()
            self.other_revision_id = other.id
            session.add(
                ScriptLineRevisionAssociation(
                    revision_id=other.id, line_id=seeded.line_id
                )
            )

            cue_type = CueType(show_id=seeded.show_id, prefix="LX", colour="#ff0000")
            session.add(cue_type)
            session.flush()
            self.cue_type_id = cue_type.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._create_and_login_admin()

    def _add_cue(self, ident, *, shared, group_id=None, position=1):
        """Associate a new cue with the current revision (and the other one if shared)."""
        with self._app.get_db().sessionmaker() as session:
            cue = Cue(cue_type_id=self.cue_type_id, ident=ident)
            session.add(cue)
            session.flush()
            for revision_id in (
                [self.revision_id, self.other_revision_id]
                if shared
                else [self.revision_id]
            ):
                session.add(
                    CueAssociation(
                        revision_id=revision_id,
                        line_id=self.line_id,
                        cue_id=cue.id,
                        group_id=group_id,
                        line_position=position,
                        sort_order=int(ident),
                    )
                )
            session.commit()
            return cue.id

    def _add_group(self, *, shared):
        with self._app.get_db().sessionmaker() as session:
            group = CueGroup(cue_type_id=self.cue_type_id)
            session.add(group)
            session.flush()
            session.commit()
            group_id = group.id
        cue_ids = [
            self._add_cue(str(i), shared=shared, group_id=group_id) for i in (1, 2)
        ]
        return group_id, cue_ids

    def _patch_cue(self, cue_id, ident="9"):
        return self._patch(
            "/api/v1/show/cues",
            {
                "cueId": cue_id,
                "cueType": self.cue_type_id,
                "lineId": self.line_id,
                "ident": ident,
            },
        )

    def _patch_group(self, group_id, cue_ids):
        return self._patch(
            "/api/v1/show/cues/groups",
            {
                "groupId": group_id,
                "lineId": self.line_id,
                "labelOverride": "Edited",
                "cues": [
                    {"id": cue_id, "ident": str(i + 1), "sortOrder": i}
                    for i, cue_id in enumerate(cue_ids)
                ],
            },
        )

    def _patch(self, url, body):
        """PATCH and return the decoded body and the LOAD_CUES payload that was sent."""
        with patch.object(self._app, "ws_send_event", new=AsyncMock()) as ws_send:
            response = self.fetch(
                url,
                method="PATCH",
                body=tornado.escape.json_encode(body),
                headers={"Authorization": f"Bearer {self.token}"},
            )
        self.assertEqual(200, response.code)
        ws_send.assert_awaited_once()
        event = ws_send.await_args.args[0]
        self.assertEqual(("NOOP", "LOAD_CUES"), (event.op, event.action))
        data = event.data
        return tornado.escape.json_decode(response.body), data

    def test_cue_forked_when_shared_reports_new_id(self):
        cue_id = self._add_cue("1", shared=True)

        body, ws_data = self._patch_cue(cue_id)

        new_id = body["cue_id"]
        self.assertNotEqual(cue_id, new_id)
        self.assertEqual(
            {str(cue_id): new_id}, {str(k): v for k, v in body["replaced_cues"].items()}
        )
        self.assertEqual({cue_id: new_id}, ws_data["replaced_cues"])
        self.assertEqual({}, body["replaced_groups"])
        self.assertEqual({}, ws_data["replaced_groups"])
        with self._app.get_db().sessionmaker() as session:
            current = session.get(
                CueAssociation,
                {
                    "revision_id": self.revision_id,
                    "line_id": self.line_id,
                    "cue_id": new_id,
                },
            )
            self.assertIsNotNone(current)

    def test_cue_edited_in_place_reports_same_id(self):
        cue_id = self._add_cue("1", shared=False)

        body, ws_data = self._patch_cue(cue_id)

        self.assertEqual(cue_id, body["cue_id"])
        self.assertEqual({}, body["replaced_cues"])
        self.assertEqual({"replaced_cues": {}, "replaced_groups": {}}, ws_data)

    def test_group_forked_when_shared_reports_group_and_member_ids(self):
        group_id, cue_ids = self._add_group(shared=True)

        body, ws_data = self._patch_group(group_id, cue_ids)

        new_group_id = body["group_id"]
        self.assertNotEqual(group_id, new_group_id)
        self.assertEqual({group_id: new_group_id}, ws_data["replaced_groups"])
        self.assertEqual(
            {str(group_id): new_group_id},
            {str(k): v for k, v in body["replaced_groups"].items()},
        )
        # Every member was shared too, so each one got a new id as well.
        self.assertEqual(set(cue_ids), set(ws_data["replaced_cues"]))
        self.assertFalse(set(ws_data["replaced_cues"].values()) & set(cue_ids))
        self.assertEqual(
            {str(k): v for k, v in ws_data["replaced_cues"].items()},
            {str(k): v for k, v in body["replaced_cues"].items()},
        )

    def test_group_edited_in_place_reports_same_group_id(self):
        group_id, cue_ids = self._add_group(shared=False)

        body, ws_data = self._patch_group(group_id, cue_ids)

        self.assertEqual(group_id, body["group_id"])
        self.assertEqual({}, body["replaced_groups"])
        self.assertEqual({}, body["replaced_cues"])
        self.assertEqual({"replaced_cues": {}, "replaced_groups": {}}, ws_data)

    def test_group_in_place_with_shared_member_reports_only_the_member(self):
        """A group used by one revision can still hold a cue another revision shares."""
        group_id, cue_ids = self._add_group(shared=False)
        shared_cue_id = cue_ids[0]
        with self._app.get_db().sessionmaker() as session:
            session.add(
                CueAssociation(
                    revision_id=self.other_revision_id,
                    line_id=self.line_id,
                    cue_id=shared_cue_id,
                    line_position=1,
                )
            )
            session.commit()

        body, ws_data = self._patch_group(group_id, cue_ids)

        self.assertEqual(group_id, body["group_id"])
        self.assertEqual({}, ws_data["replaced_groups"])
        self.assertEqual({shared_cue_id}, set(ws_data["replaced_cues"]))

    def _share_with_other_revision(self, cue_id, group_id=None):
        """Make the other revision reference an existing cue (and optionally a group)."""
        with self._app.get_db().sessionmaker() as session:
            session.add(
                CueAssociation(
                    revision_id=self.other_revision_id,
                    line_id=self.line_id,
                    cue_id=cue_id,
                    group_id=group_id,
                    line_position=1,
                )
            )
            session.commit()

    def _assoc_pairs(self, revision_id):
        """The (cue_id, group_id) pairs a revision holds on the line."""
        with self._app.get_db().sessionmaker() as session:
            return {
                (a.cue_id, a.group_id)
                for a in session.scalars(
                    select(CueAssociation).where(
                        CueAssociation.revision_id == revision_id,
                        CueAssociation.line_id == self.line_id,
                    )
                ).all()
            }

    def test_group_fork_moves_only_the_current_revision(self):
        """The current revision gets the new group and cues; the other keeps the old."""
        group_id, cue_ids = self._add_group(shared=True)

        body, _ = self._patch_group(group_id, cue_ids)

        new_group_id = body["group_id"]
        new_cue_ids = {int(k): v for k, v in body["replaced_cues"].items()}
        self.assertEqual(
            {(new_cue_ids[c], new_group_id) for c in cue_ids},
            self._assoc_pairs(self.revision_id),
        )
        self.assertEqual(
            {(c, group_id) for c in cue_ids},
            self._assoc_pairs(self.other_revision_id),
        )
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNotNone(session.get(CueGroup, group_id))
            for cue_id in cue_ids:
                self.assertIsNotNone(session.get(Cue, cue_id))

    def test_group_fork_with_only_some_members_shared(self):
        """A member only this revision uses is edited in place, so is not reported."""
        group_id, cue_ids = self._add_group(shared=False)
        self._share_with_other_revision(cue_ids[0], group_id)

        body, ws_data = self._patch_group(group_id, cue_ids)

        self.assertNotEqual(group_id, body["group_id"])
        self.assertEqual({group_id: body["group_id"]}, ws_data["replaced_groups"])
        self.assertEqual({cue_ids[0]}, set(ws_data["replaced_cues"]))
        pairs = self._assoc_pairs(self.revision_id)
        self.assertIn((cue_ids[1], body["group_id"]), pairs)

    def test_group_fork_that_adds_and_removes_members(self):
        """New and removed members are in neither map; only the kept, shared one is."""
        group_id, cue_ids = self._add_group(shared=True)
        kept, removed = cue_ids

        body, ws_data = self._patch(
            "/api/v1/show/cues/groups",
            {
                "groupId": group_id,
                "lineId": self.line_id,
                "labelOverride": "Edited",
                "cues": [
                    {"id": kept, "ident": "1", "sortOrder": 0},
                    {"ident": "7", "sortOrder": 1},
                ],
            },
        )

        self.assertEqual({kept}, set(ws_data["replaced_cues"]))
        self.assertEqual({group_id: body["group_id"]}, ws_data["replaced_groups"])
        current = self._assoc_pairs(self.revision_id)
        self.assertEqual(2, len(current))
        self.assertTrue(all(g == body["group_id"] for _, g in current))
        self.assertNotIn(removed, {c for c, _ in current})
        # The other revision still holds both original members.
        self.assertEqual(
            {(c, group_id) for c in cue_ids}, self._assoc_pairs(self.other_revision_id)
        )

    def test_second_fork_reports_the_latest_replacement_only(self):
        """Editing the replacement again reports B -> C, not A -> C."""
        cue_id = self._add_cue("1", shared=True)
        first, _ = self._patch_cue(cue_id)
        cue_b = first["cue_id"]

        self._share_with_other_revision(cue_b)
        second, ws_data = self._patch_cue(cue_b, ident="8")

        cue_c = second["cue_id"]
        self.assertNotIn(cue_c, (cue_id, cue_b))
        self.assertEqual({cue_b: cue_c}, ws_data["replaced_cues"])

    def test_cue_on_several_lines_of_one_revision_is_forked_for_this_line_only(self):
        """A cue on two lines is shared even within one revision, so it forks."""
        with self._app.get_db().sessionmaker() as session:
            second_line = ScriptLine(
                act_id=self.act_id,
                scene_id=self.scene_id,
                page=1,
                line_type=ScriptLineType.DIALOGUE,
            )
            session.add(second_line)
            session.flush()
            second_line_id = second_line.id
            session.add(
                ScriptLineRevisionAssociation(
                    revision_id=self.revision_id, line_id=second_line_id
                )
            )
            session.commit()
        cue_id = self._add_cue("1", shared=False)
        with self._app.get_db().sessionmaker() as session:
            session.add(
                CueAssociation(
                    revision_id=self.revision_id,
                    line_id=second_line_id,
                    cue_id=cue_id,
                    line_position=1,
                )
            )
            session.commit()

        body, ws_data = self._patch_cue(cue_id)

        self.assertNotEqual(cue_id, body["cue_id"])
        self.assertEqual({cue_id: body["cue_id"]}, ws_data["replaced_cues"])
        with self._app.get_db().sessionmaker() as session:
            untouched = session.get(
                CueAssociation,
                {
                    "revision_id": self.revision_id,
                    "line_id": second_line_id,
                    "cue_id": cue_id,
                },
            )
            self.assertIsNotNone(untouched)


class TestCueLinePositions(DigiScriptTestCase):
    """GET /api/v1/show/cues reports where each cued line sits in the script."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            seeded = seed_show_with_dialogue_line(session)
            self.show_id = seeded.show_id
            self.revision_id = seeded.revision_id
            self.act_id = seeded.act_id
            self.scene_id = seeded.scene_id

            # Script order: line_ids[0], [1] on page 1, then [2], [3] on page 2.
            self.line_ids = [seeded.line_id]
            self.line_ids += [self._add_line(session, page) for page in (1, 2, 2)]
            session.flush()
            self._link(session, self.line_ids)

            cue_type = CueType(show_id=self.show_id, prefix="LX", colour="#ff0000")
            session.add(cue_type)
            session.flush()
            self.cue_type_id = cue_type.id

            admin = User(username="admin", is_admin=True, password="test")
            session.add(admin)
            session.flush()
            self.user_id = admin.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": self.user_id}
        )

    def _add_line(self, session, page):
        """Create a dialogue line in the current revision and flush it."""
        line = ScriptLine(
            act_id=self.act_id,
            scene_id=self.scene_id,
            page=page,
            line_type=ScriptLineType.DIALOGUE,
        )
        session.add(line)
        session.flush()
        session.add(
            ScriptLineRevisionAssociation(revision_id=self.revision_id, line_id=line.id)
        )
        session.flush()
        return line.id

    def _cue_all_lines(self):
        for line_id in self.line_ids:
            self._add_cue(line_id)

    def _page_and_index(self, positions):
        """(page, index) for each line in ``self.line_ids`` order."""
        return [
            (positions[str(line_id)]["page"], positions[str(line_id)]["index"])
            for line_id in self.line_ids
        ]

    def _link(self, session, ordered_line_ids, revision_id=None):
        """Set previous/next pointers so the lines form one chain in this order."""
        revision_id = revision_id or self.revision_id
        assocs = {
            a.line_id: a
            for a in session.scalars(
                select(ScriptLineRevisionAssociation).where(
                    ScriptLineRevisionAssociation.revision_id == revision_id
                )
            )
        }
        last = len(ordered_line_ids) - 1
        for i, line_id in enumerate(ordered_line_ids):
            assocs[line_id].previous_line_id = ordered_line_ids[i - 1] if i else None
            assocs[line_id].next_line_id = ordered_line_ids[i + 1] if i < last else None

    def _assoc(self, session, line_id):
        return session.get(
            ScriptLineRevisionAssociation,
            {"revision_id": self.revision_id, "line_id": line_id},
        )

    def _add_cue(self, line_id, ident="1"):
        response = self.fetch(
            "/api/v1/show/cues",
            method="POST",
            body=tornado.escape.json_encode(
                {"cueType": self.cue_type_id, "ident": ident, "lineId": line_id}
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, response.code)

    def _get_cues_response(self):
        response = self.fetch("/api/v1/show/cues")
        self.assertEqual(200, response.code)
        return tornado.escape.json_decode(response.body)

    def _get_line_positions(self):
        return self._get_cues_response()["line_positions"]

    def test_no_cues_gives_empty_positions(self):
        self.assertEqual({}, self._get_line_positions())

    def test_only_cued_lines_are_returned(self):
        self._add_cue(self.line_ids[0])
        self._add_cue(self.line_ids[2])

        positions = self._get_line_positions()
        self.assertEqual(
            {str(self.line_ids[0]), str(self.line_ids[2])}, set(positions.keys())
        )

    def test_healthy_chain_logs_nothing(self):
        self._cue_all_lines()

        with self.assertNoLogs("DigiScript", level="WARNING"):
            self._get_line_positions()

    def test_index_is_zero_based_within_page_across_pages(self):
        self._cue_all_lines()

        positions = self._get_line_positions()
        self.assertEqual(
            [(1, 0), (1, 1), (2, 0), (2, 1)], self._page_and_index(positions)
        )
        self.assertEqual(self.act_id, positions[str(self.line_ids[0])]["act_id"])
        self.assertEqual(self.scene_id, positions[str(self.line_ids[0])]["scene_id"])

    def test_interleaved_pages_are_counted_per_page(self):
        """Pages 1, 2, 1, 2 in script order: indexes count per page, not per run."""
        a, b, c, d = self.line_ids  # pages 1, 1, 2, 2
        with self._app.get_db().sessionmaker() as session:
            self._link(session, [a, c, b, d])
            session.commit()
        self._cue_all_lines()

        positions = self._get_line_positions()
        got = {
            line_id: (positions[str(line_id)]["page"], positions[str(line_id)]["index"])
            for line_id in self.line_ids
        }
        self.assertEqual({a: (1, 0), c: (2, 0), b: (1, 1), d: (2, 1)}, got)

    def test_inserted_line_shifts_following_indexes(self):
        self._add_cue(self.line_ids[1])
        self.assertEqual(1, self._get_line_positions()[str(self.line_ids[1])]["index"])

        with self._app.get_db().sessionmaker() as session:
            inserted = self._add_line(session, 1)
            self._link(session, [self.line_ids[0], inserted, *self.line_ids[1:]])
            session.commit()

        self.assertEqual(2, self._get_line_positions()[str(self.line_ids[1])]["index"])

    def test_positions_follow_links_not_line_ids(self):
        """Reordering the chain changes the result even though ids are unchanged."""
        self._add_cue(self.line_ids[0])
        self._add_cue(self.line_ids[1])
        with self._app.get_db().sessionmaker() as session:
            self._link(
                session, [self.line_ids[1], self.line_ids[0], *self.line_ids[2:]]
            )
            session.commit()

        positions = self._get_line_positions()
        self.assertEqual(0, positions[str(self.line_ids[1])]["index"])
        self.assertEqual(1, positions[str(self.line_ids[0])]["index"])

    def test_only_the_current_revision_is_used(self):
        """Another revision holding the same lines in reverse must not interfere."""
        with self._app.get_db().sessionmaker() as session:
            current = session.get(ScriptRevision, self.revision_id)
            other = ScriptRevision(
                script_id=current.script_id, revision=2, description="Other"
            )
            session.add(other)
            session.flush()
            for line_id in self.line_ids:
                session.add(
                    ScriptLineRevisionAssociation(revision_id=other.id, line_id=line_id)
                )
            session.flush()
            self._link(session, list(reversed(self.line_ids)), revision_id=other.id)
            session.commit()

        self._cue_all_lines()

        positions = self._get_line_positions()
        self.assertEqual(
            [(1, 0), (1, 1), (2, 0), (2, 1)], self._page_and_index(positions)
        )

    def test_several_cues_and_a_group_on_one_line_give_one_entry(self):
        line_id = self.line_ids[0]
        self._add_cue(line_id, "1")
        self._add_cue(line_id, "2")
        group_response = self.fetch(
            "/api/v1/show/cues/groups",
            method="POST",
            body=tornado.escape.json_encode(
                {
                    "cueTypeId": self.cue_type_id,
                    "lineId": line_id,
                    "cues": [{"ident": "10", "sortOrder": 0}],
                }
            ),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(200, group_response.code)

        body = self._get_cues_response()
        self.assertEqual([str(line_id)], list(body["line_positions"].keys()))
        self.assertEqual(3, len(body["cues"][str(line_id)]))
        self.assertEqual(1, len(body["cue_groups"]))

    def test_line_without_a_page_gets_its_own_bucket(self):
        """``page`` is nullable; such a line reports ``page: null`` without erroring."""
        with self._app.get_db().sessionmaker() as session:
            for line_id in self.line_ids[2:]:
                session.get(ScriptLine, line_id).page = None
            session.commit()
        self._cue_all_lines()

        positions = self._get_line_positions()
        self.assertEqual(
            [(1, 0), (1, 1), (None, 0), (None, 1)], self._page_and_index(positions)
        )

    def test_multiple_heads_give_no_positions(self):
        """A broken chain with two heads reports nothing rather than wrong indexes."""
        self._cue_all_lines()
        with self._app.get_db().sessionmaker() as session:
            self._assoc(session, self.line_ids[2]).previous_line_id = None
            session.commit()

        with self.assertLogs("DigiScript", level="ERROR") as logs:
            body = self._get_cues_response()
        self.assertEqual({}, body["line_positions"])
        self.assertEqual(len(self.line_ids), len(body["cues"]))
        self.assertIn("2 heads", "".join(logs.output))

    def test_no_head_gives_no_positions(self):
        """A chain closed into a loop has no head; nothing can be positioned."""
        self._cue_all_lines()
        with self._app.get_db().sessionmaker() as session:
            self._assoc(session, self.line_ids[0]).previous_line_id = self.line_ids[3]
            self._assoc(session, self.line_ids[3]).next_line_id = self.line_ids[0]
            session.commit()

        with self.assertLogs("DigiScript", level="ERROR") as logs:
            positions = self._get_line_positions()
        self.assertEqual({}, positions)
        self.assertIn("0 heads", "".join(logs.output))

    def test_revision_without_associations_gives_no_positions(self):
        with self._app.get_db().sessionmaker() as session:
            with self.assertLogs("DigiScript", level="ERROR") as logs:
                positions = get_line_positions(session, 999999, self.line_ids)
        self.assertEqual({}, positions)
        self.assertIn("no line associations", "".join(logs.output))

    def test_cycle_terminates(self):
        """The last line pointing back into the chain must not hang the request."""
        self._cue_all_lines()
        with self._app.get_db().sessionmaker() as session:
            self._assoc(session, self.line_ids[3]).next_line_id = self.line_ids[1]
            session.commit()

        # A cycle back into the chain just ends the walk. Every row is still
        # reached, so there is no inconsistency to warn about.
        with self.assertNoLogs("DigiScript", level="WARNING"):
            positions = self._get_line_positions()
        self.assertEqual(
            [(1, 0), (1, 1), (2, 0), (2, 1)], self._page_and_index(positions)
        )

    def test_unreachable_line_is_omitted_and_warned_about(self):
        """A line hanging off the chain without being linked into it is skipped."""
        with self._app.get_db().sessionmaker() as session:
            orphan = self._add_line(session, 2)
            self._assoc(session, orphan).previous_line_id = self.line_ids[3]
            session.commit()
        self._add_cue(self.line_ids[0])
        self._add_cue(orphan)

        with self.assertLogs("DigiScript", level="WARNING") as logs:
            positions = self._get_line_positions()
        self.assertEqual({str(self.line_ids[0])}, set(positions.keys()))
        self.assertEqual(0, positions[str(self.line_ids[0])]["index"])
        self.assertIn("4/5 lines reachable", "".join(logs.output))
        self.assertIn(
            f"1 requested line(s) unreachable: [{orphan}]", "".join(logs.output)
        )

    def test_line_not_in_revision_is_omitted_and_warned_about(self):
        with self._app.get_db().sessionmaker() as session:
            with self.assertLogs("DigiScript", level="WARNING") as logs:
                positions = get_line_positions(
                    session, self.revision_id, [self.line_ids[0], 999999]
                )
            self.assertEqual({str(self.line_ids[0])}, set(positions.keys()))
            self.assertIn(
                "1 requested line(s) have no association in the revision: [999999]",
                "".join(logs.output),
            )
            self.assertEqual({}, get_line_positions(session, self.revision_id, []))

    def test_logged_id_lists_are_sorted_and_capped(self):
        self.assertEqual("[1, 2, 3]", _sample_ids({3, 1, 2}))
        self.assertEqual(str(list(range(20))), _sample_ids(range(19, -1, -1)))
        self.assertEqual(
            f"{list(range(20))} (+10 more)", _sample_ids(range(29, -1, -1))
        )


class TestCueEventVersioning(DigiScriptTestCase):
    """Cue mutations are numbered on the ``cues`` event channel (issue #1573)."""

    def setUp(self):
        super().setUp()
        with self._app.get_db().sessionmaker() as session:
            seeded = seed_show_with_dialogue_line(session)
            self.show_id = seeded.show_id
            self.line_id = seeded.line_id
            self.revision_id = seeded.revision_id
            cue_type = CueType(show_id=seeded.show_id, prefix="LX", colour="#ff0000")
            session.add(cue_type)
            session.flush()
            self.cue_type_id = cue_type.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._create_and_login_admin()

    def _call(self, method, url, body=None):
        """Send a request, returning the decoded body and the broadcast events."""
        with patch.object(self._app, "ws_send_event", new=AsyncMock()) as ws_send:
            response = self.fetch(
                url,
                method=method,
                body=tornado.escape.json_encode(body) if body is not None else None,
                headers={"Authorization": f"Bearer {self.token}"},
            )
        self.assertEqual(200, response.code)
        decoded = tornado.escape.json_decode(response.body)
        events = [call.args[0] for call in ws_send.await_args_list]
        # Every cue mutation broadcasts exactly one event, matching its response.
        self.assertEqual(1, len(events))
        self.assertEqual(("NOOP", "LOAD_CUES"), (events[0].op, events[0].action))
        self.assertEqual(decoded["version"], events[0].version)
        self.assertEqual(str(self.revision_id), events[0].scope)
        self.assertEqual(str(self.revision_id), decoded["scope"])
        return decoded, events

    def _post_cue(self, ident="1"):
        return self._call(
            "POST",
            "/api/v1/show/cues",
            {"cueType": self.cue_type_id, "ident": ident, "lineId": self.line_id},
        )

    def _post_group(self):
        return self._call(
            "POST",
            "/api/v1/show/cues/groups",
            {
                "cueTypeId": self.cue_type_id,
                "lineId": self.line_id,
                "cues": [{"ident": "G1", "sortOrder": 0}],
            },
        )

    def _get(self):
        response = self.fetch("/api/v1/show/cues")
        self.assertEqual(200, response.code)
        return tornado.escape.json_decode(response.body)

    def test_event_is_recorded_only_after_the_commit(self):
        # Tracks sessions holding flushed but uncommitted changes, rather than counting
        # rows: the in-memory test database can show those rows to another session.
        uncommitted = set()
        seen_at_record = []
        original_record = self._app.event_log.record
        originals = {
            name: getattr(DigiDBSession, name)
            for name in ("flush", "commit", "rollback", "close")
        }

        flushed_with_changes = []

        def flush(session, *args, **kwargs):
            if session.new or session.dirty or session.deleted:
                uncommitted.add(session)
                flushed_with_changes.append(session)
            return originals["flush"](session, *args, **kwargs)

        def settle(name):
            def wrapper(session, *args, **kwargs):
                result = originals[name](session, *args, **kwargs)
                uncommitted.discard(session)
                return result

            return wrapper

        def record(*args, **kwargs):
            seen_at_record.append(len(uncommitted))
            return original_record(*args, **kwargs)

        with (
            patch.object(self._app.event_log, "record", new=record),
            patch.object(DigiDBSession, "flush", new=flush),
            patch.object(DigiDBSession, "commit", new=settle("commit")),
            patch.object(DigiDBSession, "rollback", new=settle("rollback")),
            patch.object(DigiDBSession, "close", new=settle("close")),
        ):
            self._post_cue("1")
        # Without this, a session class other than DigiDBSession would pass vacuously.
        self.assertTrue(flushed_with_changes)
        self.assertEqual([0], seen_at_record)

    def test_get_reads_the_position_after_the_cues(self):
        order = []
        original_positions = cues_controller.get_line_positions
        original_position = self._app.event_log.position

        def line_positions(*args, **kwargs):
            order.append("read")
            return original_positions(*args, **kwargs)

        def position(*args, **kwargs):
            order.append("position")
            return original_position(*args, **kwargs)

        with (
            patch.object(cues_controller, "get_line_positions", new=line_positions),
            patch.object(self._app.event_log, "position", new=position),
        ):
            self._get()
        self.assertEqual(["read", "position"], order)

    def test_get_reports_position_and_revision(self):
        body = self._get()
        self.assertEqual("cues", body["channel"])
        self.assertEqual(self._app.event_log.epoch, body["epoch"])
        self.assertEqual(0, body["version"])
        self.assertEqual(self.revision_id, body["revision_id"])

    def test_every_mutation_is_numbered_consecutively(self):
        versions = []
        body, _ = self._post_cue("1")
        versions.append(body["version"])
        with self._app.get_db().sessionmaker() as session:
            cue_id = session.scalars(select(Cue.id)).first()
        body, _ = self._call(
            "PATCH",
            "/api/v1/show/cues",
            {
                "cueId": cue_id,
                "cueType": self.cue_type_id,
                "lineId": self.line_id,
                "ident": "2",
            },
        )
        versions.append(body["version"])
        body, _ = self._call(
            "DELETE",
            f"/api/v1/show/cues?cueId={body['cue_id']}&lineId={self.line_id}",
        )
        versions.append(body["version"])
        body, _ = self._post_group()
        versions.append(body["version"])
        group_id = body["id"]
        with self._app.get_db().sessionmaker() as session:
            member_id = (
                session.scalars(
                    select(CueAssociation).where(CueAssociation.group_id == group_id)
                )
                .first()
                .cue_id
            )
        body, _ = self._call(
            "PATCH",
            "/api/v1/show/cues/groups",
            {
                "groupId": group_id,
                "lineId": self.line_id,
                "cues": [{"id": member_id, "ident": "G2", "sortOrder": 0}],
            },
        )
        versions.append(body["version"])
        body, _ = self._call(
            "DELETE",
            f"/api/v1/show/cues/groups?groupId={body['group_id']}"
            f"&lineId={self.line_id}",
        )
        versions.append(body["version"])

        self.assertEqual([1, 2, 3, 4, 5, 6], versions)
        self.assertEqual("cues", body["channel"])
        self.assertEqual(self._app.event_log.epoch, body["epoch"])
        snapshot = self._get()
        self.assertEqual(6, snapshot["version"])
        self.assertEqual(6, len(self._app.event_log.since("cues", 0)))

    def test_broadcast_event_matches_response_and_scope(self):
        body, events = self._post_cue()
        self.assertEqual(1, len(events))
        event = events[0]
        self.assertEqual(
            ("NOOP", "LOAD_CUES", {}), (event.op, event.action, event.data)
        )
        self.assertEqual(str(self.revision_id), event.scope)
        self.assertEqual(
            (body["channel"], body["epoch"], body["version"]),
            (event.channel, event.epoch, event.version),
        )

    def test_failed_mutation_does_not_consume_a_version(self):
        response = self.fetch(
            "/api/v1/show/cues",
            method="POST",
            body=tornado.escape.json_encode({"cueType": self.cue_type_id}),
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertNotEqual(200, response.code)
        self.assertEqual(0, self._get()["version"])


class TestCueStatsWithoutShow(DigiScriptTestCase):
    def test_no_show_loaded_is_a_client_error(self):
        response = self.fetch("/api/v1/show/cues/stats")
        self.assertEqual(400, response.code)
