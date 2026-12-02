"""Shared helpers for tests that drive the running-order endpoints through the API.

Acts, scenes and script lines are all created through the public endpoints, so the
data always has a shape the application can really produce.
"""

import tornado.escape
from sqlalchemy import select

from models.script import Script, ScriptRevision
from models.show import Act, Character, Scene, Show, ShowScriptType
from test.helpers.stage_fixtures import create_admin_user


class RunningOrderApiMixin:
    """Mixin for a ``DigiScriptTestCase`` that needs a show with a script.

    Call :meth:`setup_order_show` from ``setUp``. Everything is created through the
    API, except the show/user/script scaffolding itself.
    """

    def setup_order_show(self):
        """Create an admin user, a show with a script and revision, and a character."""
        with self._app.get_db().sessionmaker() as session:
            user_id = create_admin_user(session)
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

            character = Character(show_id=show.id, name="Character")
            session.add(character)
            session.flush()
            self.character_id = character.id
            session.commit()

        self._app.digi_settings.settings["current_show"].set_value(self.show_id)
        self.token = self._app.jwt_service.create_access_token(
            data={"user_id": user_id}
        )

    def api(self, method, path, body=None, token=None):
        """Call an endpoint as an admin; returns ``(status, decoded body)``."""
        response = self.fetch(
            path,
            method=method,
            body=None if body is None else tornado.escape.json_encode(body),
            headers={"Authorization": f"Bearer {token or self.token}"},
            raise_error=False,
        )
        try:
            return response.code, tornado.escape.json_decode(response.body)
        except ValueError:
            return response.code, response.body

    def add_act(self, name="Act", interval_after=False, **extra):
        """POST an act and return its id."""
        code, body = self.api(
            "POST",
            "/api/v1/show/act",
            {"name": name, "interval_after": interval_after, **extra},
        )
        self.assertEqual(200, code, body)
        return body["id"]

    def add_scene(self, act_id, name="Scene", **extra):
        """POST a scene and return its id."""
        code, body = self.api(
            "POST", "/api/v1/show/scene", {"act_id": act_id, "name": name, **extra}
        )
        self.assertEqual(200, code, body)
        return body["id"]

    def get_order(self):
        """Return the ``GET /api/v1/show/order`` body."""
        code, body = self.api("GET", "/api/v1/show/order")
        self.assertEqual(200, code, body)
        return body

    def order_of(self):
        """Return the running order as ``[(act_id, [scene_id, ...]), ...]``."""
        return [(a["id"], a["scenes"]) for a in self.get_order()["acts"]]

    def put_order(self, acts, token=None, expected=200):
        """PUT a new order (``acts`` as ``[(act_id, [scene_id, ...])]``)."""
        code, body = self.api(
            "PUT",
            "/api/v1/show/order",
            {
                "token": token if token is not None else self.get_order()["token"],
                "acts": [{"id": a, "scenes": list(s)} for a, s in acts],
            },
        )
        self.assertEqual(expected, code, body)
        return body

    def db_chains(self):
        """Return every persisted chain pointer, for before/after comparisons."""
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, self.show_id)
            acts = session.execute(
                select(Act.id, Act.previous_act_id, Act.first_scene_id, Act.name)
                .where(Act.show_id == self.show_id)
                .order_by(Act.id)
            ).all()
            scenes = session.execute(
                select(Scene.id, Scene.act_id, Scene.previous_scene_id, Scene.name)
                .where(Scene.show_id == self.show_id)
                .order_by(Scene.id)
            ).all()
            return (
                show.first_act_id,
                [tuple(r) for r in acts],
                [tuple(r) for r in scenes],
            )

    def line_payload(self, act_id, scene_id, page, text="Line"):
        """Return the JSON for one dialogue line."""
        return {
            "id": None,
            "act_id": act_id,
            "scene_id": scene_id,
            "page": page,
            "line_type": 1,
            "line_parts": [
                {
                    "id": None,
                    "line_id": None,
                    "part_index": 0,
                    "character_id": self.character_id,
                    "character_group_id": None,
                    "line_text": text,
                }
            ],
            "stage_direction_style_id": None,
        }

    def post_page(self, act_id, scene_id, page, count=1):
        """POST ``count`` lines for a scene on a page of the current revision."""
        lines = [self.line_payload(act_id, scene_id, page) for _ in range(count)]
        code, body = self.api("POST", f"/api/v1/show/script?page={page}", lines)
        self.assertEqual(200, code, body)

    def delete_page_lines(self, page):
        """Delete every line on a page of the current revision, through PATCH."""
        code, body = self.api("GET", f"/api/v1/show/script?page={page}")
        self.assertEqual(200, code, body)
        lines = body["lines"]
        code, body = self.api(
            "PATCH",
            f"/api/v1/show/script?page={page}",
            {
                "page": lines,
                "status": {
                    "added": [],
                    "updated": [],
                    "deleted": list(range(len(lines))),
                    "inserted": [],
                },
            },
        )
        self.assertEqual(200, code, body)

    def new_revision(self, description="Revision 2"):
        """Create a revision as a copy of the current one and make it current."""
        code, body = self.api(
            "POST", "/api/v1/show/script/revisions", {"description": description}
        )
        self.assertEqual(200, code, body)
        return body["id"]
