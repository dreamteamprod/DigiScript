"""Shared test fixture helpers for script/revision-related tests.

These helpers reduce duplication across test setUp methods that need
Show / Script / ScriptRevision scaffolding.
"""

from contextlib import contextmanager
from unittest.mock import MagicMock

import tornado.escape
from sqlalchemy import select

from models.cue import CueAssociation, CueType
from models.script import Script, ScriptLineRevisionAssociation, ScriptRevision
from models.show import Act, Character, Scene, Show, ShowScriptType
from models.user import User
from utils.script.line_order import check_revision
from utils.script_room_manager import RoomManager


def create_show_script_revision(session, description="Test Rev"):
    """Create a Show, Script, and an initial current ScriptRevision.

    :param session: SQLAlchemy session.
    :param description: Description for the created revision.
    :returns: Tuple of (show, script, revision) ORM objects.
    """
    show = Show(name="Test Show", script_mode=ShowScriptType.FULL)
    session.add(show)
    session.flush()

    script = Script(show_id=show.id)
    session.add(script)
    session.flush()

    revision = ScriptRevision(script_id=script.id, revision=1, description=description)
    session.add(revision)
    session.flush()
    script.current_revision = revision.id

    return show, script, revision


@contextmanager
def mock_active_room(app, **room_attrs):
    """Patch ``app.room_manager`` so ``get_active_room()`` returns a mock room.

    :param app: The application instance (``self._app`` in a test).
    :param room_attrs: Attributes to set on the mock room, e.g. ``has_editors=True``.
    :yields: The mock room, in case a test needs to assert against it.
    """
    mock_room = MagicMock()
    # A mock room has no unsaved edits, so only its editors make it in use
    mock_room.is_in_use = room_attrs.get("has_editors", False)
    for name, value in room_attrs.items():
        setattr(mock_room, name, value)
    # spec=RoomManager so unittest.mock auto-detects its async methods
    # (close_active_room, discard_active_room, has_unsaved_changes) as
    # AsyncMock — a plain MagicMock() isn't awaitable and raises TypeError
    # the moment a caller does `await room_manager.close_active_room()`.
    mock_manager = MagicMock(spec=RoomManager)
    mock_manager.get_active_room.return_value = mock_room
    app.room_manager = mock_manager

    try:
        yield mock_room
    finally:
        del app.room_manager


class ScriptedShow:
    """Mixin for ``DigiScriptTestCase``: a show with two acts, whose script is written
    and changed through the API.

    Act "1" holds scenes "X" and "Y", and act "2" holds scene "Z".
    """

    def create_scripted_show(self):
        with self._app.get_db().sessionmaker() as session:
            show, _, revision = create_show_script_revision(session)
            act_1 = Act(show_id=show.id, name="Act 1", interval_after=False)
            act_2 = Act(show_id=show.id, name="Act 2", interval_after=False)
            session.add_all([act_1, act_2])
            session.flush()
            act_2.previous_act_id = act_1.id
            show.first_act_id = act_1.id

            scenes = {}
            for name, act, previous in (
                ("X", act_1, None),
                ("Y", act_1, "X"),
                ("Z", act_2, None),
            ):
                scene = Scene(
                    show_id=show.id,
                    act_id=act.id,
                    name=name,
                    previous_scene_id=scenes.get(previous),
                )
                session.add(scene)
                session.flush()
                scenes[name] = scene.id
                if previous is None:
                    act.first_scene_id = scene.id

            character = Character(show_id=show.id, name="Character")
            cue_type = CueType(show_id=show.id, prefix="LX")
            admin = User(username="admin", password="x", is_admin=True)
            session.add_all([character, cue_type, admin])
            session.commit()

            self.show_id = show.id
            self.revision_id = revision.id
            self.scenes = scenes
            self.acts = {"1": act_1.id, "2": act_2.id}
            self.character_id = character.id
            self.cue_type_id = cue_type.id
            self.token = self._app.jwt_service.create_access_token(
                data={"user_id": admin.id}
            )
        self._app.digi_settings.settings["current_show"].set_value(self.show_id)

    def request(self, method, path, body=None):
        return self.fetch(
            path,
            method=method,
            body=None if body is None else tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def line(self, act, scene, page=1, text="Line", line_id=None):
        """A dialogue line as the classic editor sends it."""
        line = {
            "act_id": self.acts[act],
            "scene_id": self.scenes[scene],
            "page": page,
            "line_type": 1,
            "stage_direction_style_id": None,
            "line_parts": [
                {
                    "character_id": self.character_id,
                    "character_group_id": None,
                    "line_text": text,
                    "part_index": 0,
                }
            ],
        }
        if line_id is not None:
            line["id"] = line_id
        return line

    def write_page(self, *lines, page=1):
        """Create a page of the current revision from ``(act, scene)`` pairs."""
        response = self.request(
            "POST",
            f"/api/v1/show/script?page={page}",
            [self.line(act, scene, page) for act, scene in lines],
        )
        self.assertEqual(200, response.code, response.body)

    def edit_page(self, lines, updated, page=1):
        return self.request(
            "PATCH",
            f"/api/v1/show/script?page={page}",
            {
                "page": lines,
                "status": {
                    "added": [],
                    "updated": updated,
                    "deleted": [],
                    "inserted": [],
                },
            },
        )

    def add_cue(self, line_id):
        response = self.request(
            "POST",
            "/api/v1/show/cues",
            {"cueType": self.cue_type_id, "ident": "1", "lineId": line_id},
        )
        self.assertEqual(200, response.code, response.body)

    def new_revision(self):
        """Branch the current revision, and make the branch current."""
        response = self.request(
            "POST", "/api/v1/show/script/revisions", {"description": "Branch"}
        )
        self.assertEqual(200, response.code, response.body)
        self.revision_id = tornado.escape.json_decode(response.body)["id"]

    def current_line_ids(self):
        """The current revision's line ids, in script order."""
        return [row[0] for row in self.stored_script()[0][self.revision_id]]

    def stored_script(self):
        """Every revision's lines and cues, after checking each line order is sound.

        :returns: ``({revision_id: [(line_id, act_id, scene_id)] in script order},
            [(revision_id, line_id, cue_id)])``
        """
        with self._app.get_db().sessionmaker() as session:
            revisions = {}
            for revision_id in session.scalars(select(ScriptRevision.id)).all():
                check_revision(session, revision_id)
                links = {
                    a.line_id: a
                    for a in session.scalars(
                        select(ScriptLineRevisionAssociation).where(
                            ScriptLineRevisionAssociation.revision_id == revision_id
                        )
                    )
                }
                chain = []
                current = next(
                    (a for a in links.values() if a.previous_line_id is None), None
                )
                while current:
                    line = current.line
                    chain.append((line.id, line.act_id, line.scene_id))
                    current = links.get(current.next_line_id)
                revisions[revision_id] = chain
            cues = [
                (c.revision_id, c.line_id, c.cue_id)
                for c in session.scalars(
                    select(CueAssociation).order_by(
                        CueAssociation.revision_id, CueAssociation.line_id
                    )
                )
            ]
        return revisions, cues
