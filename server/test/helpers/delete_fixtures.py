"""Helpers for tests of deleting acts and scenes, their impact and the order counts.

Script lines, cues and cuts are created through the API (see
:class:`test.helpers.order_fixtures.RunningOrderApiMixin`); allocations, crew
assignments and interval records, which do not affect script structure, are added
directly.
"""

from sqlalchemy import func, select

from models.cue import Cue, CueAssociation
from models.mics import Microphone, MicrophoneAllocation
from models.script import (
    ScriptCuts,
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
)
from models.session import Interval, ShowSession
from models.show import Show
from models.stage import CrewAssignment, PropsAllocation
from test.helpers.order_fixtures import RunningOrderApiMixin
from test.helpers.stage_fixtures import create_crew, create_prop


class DeleteApiMixin(RunningOrderApiMixin):
    """Adds script, cue, allocation and inspection helpers to the order mixin."""

    # ---- script content through the API ----

    def line_ids(self, scene_id):
        """Return the ids of every script line of a scene."""
        with self._app.get_db().sessionmaker() as session:
            return sorted(
                session.scalars(
                    select(ScriptLine.id).where(ScriptLine.scene_id == scene_id)
                )
            )

    def add_cue_type(self):
        code, body = self.api(
            "POST",
            "/api/v1/show/cues/types",
            {"prefix": "LX", "description": "Lighting", "colour": "#ff0000"},
        )
        self.assertEqual(200, code, body)
        return body["id"]

    def add_cue(self, line_id, cue_type_id, ident="1"):
        """Put a cue on a line of the current revision."""
        code, body = self.api(
            "POST",
            "/api/v1/show/cues",
            {"cueType": cue_type_id, "ident": ident, "lineId": line_id},
        )
        self.assertEqual(200, code, body)

    def cut_lines(self, line_ids):
        """Cut every part of some lines in the current revision."""
        with self._app.get_db().sessionmaker() as session:
            parts = list(
                session.scalars(
                    select(ScriptLinePart.id).where(
                        ScriptLinePart.line_id.in_(line_ids)
                    )
                )
            )
        code, body = self.api("PUT", "/api/v1/show/script/cuts", {"cuts": parts})
        self.assertEqual(200, code, body)

    # ---- other things that hang off scenes ----

    def allocate(self, scene_id, mics=0, props=0, crew=0):
        """Give a scene mic and prop allocations, and SET crew assignments on the
        first *crew* of those props (``crew <= props``)."""
        self.assertLessEqual(crew, props)
        with self._app.get_db().sessionmaker() as session:
            for index in range(mics):
                mic = Microphone(show_id=self.show_id, name=f"Mic {scene_id}-{index}")
                session.add(mic)
                session.flush()
                session.add(
                    MicrophoneAllocation(
                        mic_id=mic.id,
                        scene_id=scene_id,
                        character_id=self.character_id,
                    )
                )
            for index in range(props):
                _, prop_id = create_prop(
                    session, self.show_id, name=f"Prop {scene_id}-{index}"
                )
                session.add(PropsAllocation(props_id=prop_id, scene_id=scene_id))
                if index < crew:
                    crew_id = create_crew(session, self.show_id, "Crew", str(index))
                    session.add(
                        CrewAssignment(
                            crew_id=crew_id,
                            scene_id=scene_id,
                            assignment_type="set",
                            prop_id=prop_id,
                        )
                    )
            session.commit()

    def add_interval_records(self, act_id, count):
        """Record past intervals after an act (in a finished show session)."""
        with self._app.get_db().sessionmaker() as session:
            show_session = ShowSession(
                show_id=self.show_id, script_revision_id=self.revision_id
            )
            session.add(show_session)
            session.flush()
            for _ in range(count):
                session.add(Interval(session_id=show_session.id, act_id=act_id))
            session.commit()

    def start_live_session(self):
        """Make a show session live (every change is then refused)."""
        with self._app.get_db().sessionmaker() as session:
            show_session = ShowSession(
                show_id=self.show_id, script_revision_id=self.revision_id
            )
            session.add(show_session)
            session.flush()
            session.get(Show, self.show_id).current_session_id = show_session.id
            session.commit()

    # ---- inspection ----

    def walk_revision(self, revision_id):
        """
        Walk a revision's line list and check it is one consistent list.

        :returns: The line ids in list order
        """
        with self._app.get_db().sessionmaker() as session:
            rows = {
                line_id: (previous, following)
                for line_id, previous, following in session.execute(
                    select(
                        ScriptLineRevisionAssociation.line_id,
                        ScriptLineRevisionAssociation.previous_line_id,
                        ScriptLineRevisionAssociation.next_line_id,
                    ).where(ScriptLineRevisionAssociation.revision_id == revision_id)
                )
            }
        heads = [line for line, (previous, _n) in rows.items() if previous is None]
        if not rows:
            return []
        self.assertEqual(1, len(heads), f"revision {revision_id} heads: {heads}")
        walked, current, previous = [], heads[0], None
        while current is not None:
            self.assertIn(current, rows, "link to a line outside the revision")
            self.assertNotIn(current, walked, "loop in the line list")
            self.assertEqual(previous, rows[current][0], "previous link mismatch")
            walked.append(current)
            previous, current = current, rows[current][1]
        self.assertEqual(set(rows), set(walked), "lines not reached by the walk")
        return walked

    def count_rows(self, model, *conditions):
        with self._app.get_db().sessionmaker() as session:
            return session.scalar(
                select(func.count()).select_from(model).where(*conditions)
            )

    def cue_rows(self):
        """Every ``(revision_id, line_id, cue_id)`` cue placement, plus cue ids."""
        with self._app.get_db().sessionmaker() as session:
            placements = sorted(
                session.execute(
                    select(
                        CueAssociation.revision_id,
                        CueAssociation.line_id,
                        CueAssociation.cue_id,
                    )
                ).all()
            )
            cues = sorted(session.scalars(select(Cue.id)))
        return [tuple(p) for p in placements], cues

    def cut_rows(self):
        with self._app.get_db().sessionmaker() as session:
            return sorted(
                tuple(r)
                for r in session.execute(
                    select(ScriptCuts.revision_id, ScriptCuts.line_part_id)
                ).all()
            )

    def impact(self, kind, item_id, expected=200):
        code, body = self.api("GET", f"/api/v1/show/{kind}/impact?id={item_id}")
        self.assertEqual(expected, code, body)
        return body

    def delete(self, kind, item_id, fingerprint=None, expected=200):
        path = f"/api/v1/show/{kind}?id={item_id}"
        if fingerprint is not None:
            path += f"&fingerprint={fingerprint}"
        code, body = self.api("DELETE", path)
        self.assertEqual(expected, code, body)
        return body
