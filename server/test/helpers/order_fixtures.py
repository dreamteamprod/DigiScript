"""Shared helpers for tests that drive the running-order endpoints through the API.

Acts, scenes and script lines are all created through the public endpoints, so the
data always has a shape the application can really produce.
"""

import contextlib
import signal

import tornado.escape
from sqlalchemy import select

from models.script import Script, ScriptRevision
from models.show import Act, Character, Scene, Show, ShowScriptType
from services.running_order_service import load_snapshot
from test.helpers.stage_fixtures import create_admin_user
from utils.show.running_order import walk_order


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

    def chain_pointers(self):
        """Return the persisted chains as a ``ChainSnapshot`` (pointers only)."""
        with self._app.get_db().sessionmaker() as session:
            return load_snapshot(session, session.get(Show, self.show_id))

    def walked(self):
        """Return the running order walked from the database by the engine."""
        return walk_order(self.chain_pointers())

    def order_of(self):
        """Return the running order as ``[(act_id, [scene_id, ...]), ...]``."""
        return [(a.id, list(a.scenes)) for a in self.walked().acts]

    def not_in_order(self):
        """Return the ids of the acts and scenes that are not in the running order."""
        walked = self.walked()
        return {
            "acts": list(walked.not_in_order_acts),
            "scenes": list(walked.not_in_order_scenes),
        }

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

    @staticmethod
    @contextlib.contextmanager
    def fails_if_hangs(message, seconds=10):
        """
        Fail with ``TimeoutError`` if the block does not finish in time.

        A hang in a handler blocks the whole event loop, so a signal is the only way
        out. The previous ``SIGALRM`` handler is restored afterwards, so nothing leaks
        into later tests on the same worker.
        """

        def hang(*_):
            raise TimeoutError(message)

        previous = signal.signal(signal.SIGALRM, hang)
        signal.alarm(seconds)
        try:
            yield
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)

    def db_chains(self, show_id=None):
        """Return every persisted chain pointer of a show (default: the test show)."""
        show_id = show_id or self.show_id
        with self._app.get_db().sessionmaker() as session:
            show = session.get(Show, show_id)
            acts = session.execute(
                select(Act.id, Act.previous_act_id, Act.first_scene_id, Act.name)
                .where(Act.show_id == show_id)
                .order_by(Act.id)
            ).all()
            scenes = session.execute(
                select(Scene.id, Scene.act_id, Scene.previous_scene_id, Scene.name)
                .where(Scene.show_id == show_id)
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

    def make_scripted_pair(self):
        """Two acts, scenes A1S1/A1S2 in act 1 and A2S1 in act 2, all scripted."""
        self.act1 = self.add_act("Act 1")
        self.act2 = self.add_act("Act 2")
        self.s1 = self.add_scene(self.act1, "Scene 1")
        self.s2 = self.add_scene(self.act1, "Scene 2")
        self.s3 = self.add_scene(self.act2, "Scene 3")
        self.post_page(self.act1, self.s1, 1)
        self.post_page(self.act1, self.s2, 2)
        self.post_page(self.act2, self.s3, 3)

    def add_loose_act(self, name="Loose"):
        """Insert an act the way broken data has it: created, but never linked."""
        with self._app.get_db().sessionmaker() as session:
            act = Act(show_id=self.show_id, name=name, interval_after=False)
            session.add(act)
            session.commit()
            return act.id

    def add_loose_scene(self, act_id, name="Loose scene", previous=None):
        with self._app.get_db().sessionmaker() as session:
            scene = Scene(
                show_id=self.show_id,
                act_id=act_id,
                name=name,
                previous_scene_id=previous,
            )
            session.add(scene)
            session.commit()
            return scene.id

    def make_other_show(self):
        """Create a second show with one act and one scene, linked as the API would.

        :returns: ``(show_id, act_id, scene_id)``
        """
        with self._app.get_db().sessionmaker() as session:
            other = Show(name="Other Show", script_mode=ShowScriptType.FULL)
            session.add(other)
            session.flush()
            act = Act(show_id=other.id, name="Other act", interval_after=False)
            session.add(act)
            session.flush()
            scene = Scene(show_id=other.id, act_id=act.id, name="Other scene")
            session.add(scene)
            session.flush()
            other.first_act_id = act.id
            act.first_scene_id = scene.id
            session.commit()
            return other.id, act.id, scene.id

    def build_broken_show(self):
        """A loop, a fork, an act left out, and the first act in the middle."""
        a1 = self.add_act("Act 1")
        a2 = self.add_act("Act 2")
        a3 = self.add_act("Act 3")
        s1 = self.add_scene(a1)
        s2 = self.add_scene(a1)
        s3 = self.add_scene(a1)
        loose_act = self.add_loose_act()
        fork_scene = self.add_loose_scene(a1, previous=s1)  # follows s1, like s2
        with self._app.get_db().sessionmaker() as session:
            # scene loop: s1 follows s3
            session.get(Scene, s1).previous_scene_id = s3
            # two acts following the same act
            fork_act = Act(
                show_id=self.show_id,
                name="Forked",
                interval_after=False,
                previous_act_id=a1,
            )
            session.add(fork_act)
            # first act in the middle
            session.get(Show, self.show_id).first_act_id = a2
            session.commit()
            fork_act_id = fork_act.id
        return {
            "acts": [a1, a2, a3, loose_act, fork_act_id],
            "scenes": [s1, s2, s3, fork_scene],
            "a1": a1,
            "a2": a2,
            "loose_act": loose_act,
        }
