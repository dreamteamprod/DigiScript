import json
from unittest.mock import MagicMock

import tornado.escape
from sqlalchemy import select, text
from tornado.httpclient import HTTPRequest
from tornado.testing import gen_test
from tornado.websocket import websocket_connect

from controllers.api.constants import CLIENT_SESSION_HEADER
from models.cue import CueAssociation
from models.script import (
    ScriptCuts,
    ScriptLine,
    ScriptLinePart,
    ScriptLineRevisionAssociation,
)
from models.script_draft import ScriptDraft
from models.session import Session, ShowSession
from models.show import Show
from models.user import User
from test.conftest import DigiScriptTestCase
from test.helpers.script_fixtures import ScriptedShow


class _RepairShow(ScriptedShow):
    """A two page script of two lines each, and a client holding the repair lock."""

    CLIENT = "repair-tab"

    def setUp(self):
        super().setUp()
        self.create_scripted_show()
        for page in (1, 2):
            response = self.request(
                "POST",
                f"/api/v1/show/script?page={page}",
                [self.line("1", "X", page, f"{page}{name}") for name in "ab"],
            )
            self.assertEqual(200, response.code, response.body)
        self.ids = self.current_line_ids()
        with self._app.get_db().sessionmaker() as session:
            self.admin_id = session.scalar(select(User.id))
            session.add(
                Session(internal_id=self.CLIENT, user_id=self.admin_id, is_editor=True)
            )
        self._app.repair_clients.add(self.CLIENT)

    def set_links(self, index, **links):
        with self._app.get_db().sessionmaker() as session:
            association = session.get(
                ScriptLineRevisionAssociation, (self.revision_id, self.ids[index])
            )
            for name, value in links.items():
                setattr(association, name, value)

    def cut_between_pages(self):
        self.set_links(1, next_line_id=None)
        self.set_links(2, previous_line_id=None)

    def set_page(self, index, page):
        with self._app.get_db().sessionmaker() as session:
            session.get(ScriptLine, self.ids[index]).page = page

    def branch(self):
        """Branch the current revision, which the lock would refuse."""
        with self._app.get_db().sessionmaker() as session:
            session.get(Session, self.CLIENT).is_editor = False
        self.new_revision()
        with self._app.get_db().sessionmaker() as session:
            session.get(Session, self.CLIENT).is_editor = True

    def repair_listed_pages(self):
        """Save listed pages as they are shown until none are left."""
        saved = []
        while pages := self.get_json()["pages"]:
            self.assertNotIn(pages[0], saved)
            saved.append(pages[0])
            response = self.save(pages[0], self.get_json(pages[0])["lines"])
            self.assertEqual(200, response.code, response.body)
        return saved

    def url(self, page=None, revision_id=None):
        url = (
            f"/api/v1/show/script/repair?revision_id={revision_id or self.revision_id}"
        )
        return url if page is None else f"{url}&page={page}"

    def get_json(self, page=None):
        response = self.request("GET", self.url(page))
        self.assertEqual(200, response.code, response.body)
        return tornado.escape.json_decode(response.body)

    def save(self, page, lines, updated=(), deleted=(), client=CLIENT, **kwargs):
        headers = {"Authorization": f"Bearer {kwargs.get('token', self.token)}"}
        if client:
            headers[CLIENT_SESSION_HEADER] = client
        return self.fetch(
            self.url(page, kwargs.get("revision_id")),
            method="PATCH",
            body=tornado.escape.json_encode(
                {"lines": lines, "updated": list(updated), "deleted": list(deleted)}
            ),
            headers=headers,
        )

    def message(self, response):
        return tornado.escape.json_decode(response.body)["message"]

    def rows(self):
        with self._app.get_db().sessionmaker() as session:
            return (
                sorted(
                    (a.revision_id, a.line_id, a.previous_line_id, a.next_line_id)
                    for a in session.scalars(select(ScriptLineRevisionAssociation))
                ),
                sorted(
                    (i.id, i.page or 0) for i in session.scalars(select(ScriptLine))
                ),
                sorted(
                    (c.revision_id, c.line_id, c.cue_id)
                    for c in session.scalars(select(CueAssociation))
                ),
            )

    def texts(self, lines):
        return [line["line_parts"][0]["line_text"] for line in lines]


class TestScriptRepairGet(_RepairShow, DigiScriptTestCase):
    def test_a_ready_revision_has_nothing_to_repair(self):
        self.assertEqual(
            {
                "revision_id": self.revision_id,
                "problems": [],
                "pages": [],
                "fixable": True,
            },
            self.get_json(),
        )
        self.assertEqual(409, self.request("GET", self.url(1)).code)

    def test_damage_between_pages_names_both(self):
        self.cut_between_pages()

        summary = self.get_json()

        self.assertEqual([1, 2], summary["pages"])
        self.assertTrue(summary["fixable"])
        first, second = self.get_json(1), self.get_json(2)
        self.assertEqual(["1a", "1b"], self.texts(first["lines"]))
        self.assertIsNone(first["previous_line"])
        self.assertEqual(self.ids[2], first["next_line"]["id"])
        self.assertEqual(self.ids[1], second["previous_line"]["id"])
        self.assertIsNone(second["next_line"])
        self.assertEqual([], first["breaks"])

    def test_breaks_are_marked(self):
        self.set_links(0, next_line_id=None)
        self.set_links(1, previous_line_id=None)

        self.assertEqual([1], self.get_json(1)["breaks"])

    def test_a_line_with_no_page_is_returned_on_the_page_it_is_shown_on(self):
        self.set_page(1, None)

        page = self.get_json(1)

        self.assertEqual([1, 1], [line["page"] for line in page["lines"]])

    def test_values_which_cannot_be_read_are_not_fixable(self):
        with self._app.get_db().sessionmaker() as session:
            session.execute(
                text("UPDATE script_line_parts SET part_index='zz' WHERE line_id=:i"),
                {"i": self.ids[0]},
            )

        self.assertFalse(self.get_json()["fixable"])
        response = self.request("GET", self.url(1))
        self.assertEqual(409, response.code)
        self.assertIn("can't be repaired here", self.message(response))

    def test_bad_arguments(self):
        for url, status in (
            ("/api/v1/show/script/repair", 400),
            ("/api/v1/show/script/repair?revision_id=x", 400),
            (f"/api/v1/show/script/repair?revision_id={10**30}", 400),
            (self.url(0), 400),
            (self.url("x"), 400),
            (self.url(revision_id=999), 404),
        ):
            with self.subTest(url=url):
                self.assertEqual(status, self.request("GET", url).code)


class TestScriptRepairPatch(_RepairShow, DigiScriptTestCase):
    def test_saving_each_listed_page_makes_the_revision_ready(self):
        self.cut_between_pages()

        response = self.save(1, self.get_json(1)["lines"])

        self.assertEqual(200, response.code, response.body)
        self.assertEqual([], tornado.escape.json_decode(response.body)["problems"])
        self.assertEqual(self.ids, self.current_line_ids())

    def test_lines_can_be_reordered_added_and_deleted(self):
        self.add_cue(self.ids[0])
        self.cut_between_pages()
        first, second = self.get_json(1)["lines"]
        new = self.line("1", "X", text="New")

        response = self.save(1, [second, new], deleted=[first["id"]])

        self.assertEqual(200, response.code, response.body)
        order = self.current_line_ids()
        self.assertEqual(self.ids[1], order[0])
        self.assertEqual(self.ids[2:], order[2:])
        self.assertEqual([], self.stored_script()[1])
        with self._app.get_db().sessionmaker() as session:
            self.assertIsNone(session.get(ScriptLine, first["id"]))

    def test_replaced_lines_keep_cues_and_cuts_and_leave_other_revisions(self):
        original = self.revision_id
        self.add_cue(self.ids[1])
        with self._app.get_db().sessionmaker() as session:
            part = session.scalar(
                select(ScriptLinePart.id).where(ScriptLinePart.line_id == self.ids[1])
            )
            session.add(ScriptCuts(revision_id=original, line_part_id=part))
        self.branch()
        self.set_page(1, None)
        other_rows = [row for row in self.rows()[0] if row[0] == original]

        # Not listed as updated, so it is copied from what is stored
        lines = self.get_json(1)["lines"]
        lines[1]["line_parts"] = "not read"
        response = self.save(1, lines)

        self.assertEqual(200, response.code, response.body)
        replacement = self.current_line_ids()[1]
        self.assertNotEqual(self.ids[1], replacement)
        with self._app.get_db().sessionmaker() as session:
            line = session.get(ScriptLine, replacement)
            self.assertEqual(1, line.page)
            self.assertEqual("1b", line.line_parts[0].line_text)
            cue = session.scalar(
                select(CueAssociation).where(
                    CueAssociation.revision_id == self.revision_id
                )
            )
            self.assertEqual(replacement, cue.line_id)
            cut = session.scalar(
                select(ScriptCuts).where(ScriptCuts.revision_id == self.revision_id)
            )
            self.assertEqual(line.line_parts[0].id, cut.line_part_id)
        self.assertEqual(
            other_rows, [row for row in self.rows()[0] if row[0] == original]
        )

    def test_cuts_of_parts_which_share_an_index_are_all_kept(self):
        for index in (None, 0):
            with self.subTest(index=index):
                line_id = self.current_line_ids()[1]
                with self._app.get_db().sessionmaker() as session:
                    session.get(ScriptLine, line_id).page = None
                    parts = session.scalars(
                        select(ScriptLinePart).where(ScriptLinePart.line_id == line_id)
                    ).all()
                    if len(parts) == 1:
                        parts.append(ScriptLinePart(line_id=line_id, line_text="2"))
                        session.add(parts[-1])
                    for part in parts:
                        part.part_index = index
                    session.flush()
                    for part in parts:
                        session.merge(
                            ScriptCuts(
                                revision_id=self.revision_id, line_part_id=part.id
                            )
                        )

                response = self.save(1, self.get_json(1)["lines"])

                self.assertEqual(200, response.code, response.body)
                with self._app.get_db().sessionmaker() as session:
                    line = session.get(ScriptLine, self.current_line_ids()[1])
                    self.assertEqual(
                        sorted(part.id for part in line.line_parts),
                        sorted(
                            cut.line_part_id
                            for cut in session.scalars(select(ScriptCuts))
                        ),
                    )
                    self.assertEqual(2, len(line.line_parts))

    def test_the_act_order_checks_of_a_normal_save_are_not_applied(self):
        self.cut_between_pages()
        first, second = self.get_json(1)["lines"]
        # Act 2 before act 1, which a normal save refuses
        later = self.line("2", "Z", text="Later", line_id=first["id"])

        response = self.save(1, [later, second], updated=[first["id"]])

        self.assertEqual(200, response.code, response.body)

    def test_updated_lines_are_saved(self):
        self.cut_between_pages()
        lines = self.get_json(1)["lines"]
        lines[0]["line_parts"][0]["line_text"] = "Edited"

        response = self.save(1, lines, updated=[lines[0]["id"]])

        self.assertEqual(200, response.code, response.body)
        response = self.request("GET", "/api/v1/show/script?page=1")
        lines = tornado.escape.json_decode(response.body)["lines"]
        self.assertEqual(["Edited", "1b"], self.texts(lines))

    def test_an_earlier_revision_can_be_repaired(self):
        original = self.revision_id
        self.branch()
        self.revision_id = original
        self.cut_between_pages()

        self.assertEqual([1], self.repair_listed_pages())

    def test_refused_requests_change_nothing(self):
        self.cut_between_pages()
        lines = self.get_json(1)["lines"]
        first, second = lines
        new = self.line("1", "X", text="New")
        invalid = {**new, "line_parts": []}
        cases = {
            "missing": ([first], {}),
            "twice": ([first, second, second], {}),
            "kept and deleted": (lines, {"deleted": [first["id"]]}),
            "another page's": ([*lines, {**first, "id": self.ids[2]}], {}),
            "wrong page": ([first, {**second, "page": 2}], {}),
            "no page": ([first, {**second, "page": None}], {}),
            "bad id": ([first, {**second, "id": str(second["id"])}], {}),
            "updated not kept": (lines, {"updated": [999]}),
            "invalid new": ([first, second, invalid], {}),
            "invalid update": (
                [new, {**first, "line_type": 99}, second],
                {"updated": [first["id"]]},
            ),
            "not lines": ([1], {}),
        }
        before = self.rows()

        for name, (sent, extra) in cases.items():
            with self.subTest(name):
                response = self.save(1, sent, **extra)
                self.assertEqual(400, response.code, response.body)
                self.assertEqual(before, self.rows())

    def assert_refused(self, status, **kwargs):
        before = self.rows()
        response = self.save(1, [], deleted=self.ids[:2], **kwargs)
        self.assertEqual(status, response.code, response.body)
        self.assertEqual(before, self.rows())

    def test_the_repair_lock_is_needed(self):
        self.cut_between_pages()
        with self._app.get_db().sessionmaker() as session:
            user = User(username="other", password="x", is_admin=True)
            session.add(user)
            session.flush()
            other = self._app.jwt_service.create_access_token(data={"user_id": user.id})

        self.assert_refused(409, client=None)
        self.assert_refused(409, client="unknown")
        self.assert_refused(409, token=other)
        self._app.repair_clients.clear()
        # An ordinary edit lock is not a repair lock
        self.assert_refused(409)

    def test_write_access_is_needed(self):
        self.cut_between_pages()
        user = self._create_and_login_user(self.token)

        self.assert_refused(403, token=user)

    def test_refused_during_a_live_session(self):
        self.cut_between_pages()
        with self._app.get_db().sessionmaker() as session:
            live = ShowSession(
                show_id=self.show_id, script_revision_id=self.revision_id
            )
            session.add(live)
            session.flush()
            session.get(Show, self.show_id).current_session_id = live.id

        self.assert_refused(409)

    def test_refused_while_there_is_a_draft_or_a_room_in_use(self):
        self.cut_between_pages()
        manager = self._app.room_manager
        manager._room = MagicMock(revision_id=self.revision_id, is_in_use=True)
        self.assert_refused(409)
        manager._room = None
        with self._app.get_db().sessionmaker() as session:
            session.add(ScriptDraft(revision_id=self.revision_id, data_path="x"))

        self.assert_refused(409)

    def test_a_ready_revision_is_refused(self):
        self.assert_refused(409)


class TestScriptRepairWithViewers(_RepairShow, DigiScriptTestCase):
    """A draft room left with only viewers would still hold the unrepaired script."""

    async def _connect_and_join(self):
        ws = await websocket_connect(
            self.get_url("/api/v1/ws").replace("http://", "ws://")
        )
        uuid = json.loads(await ws.read_message())["DATA"]
        await ws.read_message()  # GET_SETTINGS
        await ws.write_message(
            json.dumps({"OP": "AUTHENTICATE", "DATA": {"token": self.token}})
        )
        await ws.read_message()
        return ws, uuid

    async def _read_until(self, ws, action):
        for _ in range(20):
            if json.loads(await ws.read_message()).get("ACTION") == action:
                return
        self.fail(f"{action} was not sent")

    async def _join(self, ws):
        await ws.write_message(json.dumps({"OP": "JOIN_SCRIPT_ROOM", "DATA": {}}))
        await self._read_until(ws, "YJS_SYNC")

    @gen_test
    async def test_a_rejected_save_leaves_the_room_open(self):
        self.set_page(1, None)
        self._app.digi_settings.settings["collaborative_script_editing"].set_value(True)
        viewer, _ = await self._connect_and_join_room()
        repairer, uuid = await self._connect_and_join()
        await repairer.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"repair": True}})
        )
        await self._read_until(repairer, "GET_SCRIPT_CONFIG_STATUS")

        response = await self.http_client.fetch(
            HTTPRequest(
                self.get_url(self.url(1)),
                method="PATCH",
                headers={
                    "Authorization": f"Bearer {self.token}",
                    CLIENT_SESSION_HEADER: uuid,
                },
                body=json.dumps({"lines": [], "updated": [], "deleted": []}),
            ),
            raise_error=False,
        )

        self.assertEqual(400, response.code)
        self.assertIsNotNone(self._app.room_manager.get_active_room())
        viewer.close()
        repairer.close()

    async def _connect_and_join_room(self):
        ws, uuid = await self._connect_and_join()
        await self._join(ws)
        return ws, uuid

    @gen_test
    async def test_save_closes_the_room_and_keeps_the_repairers_lock(self):
        self._app.digi_settings.settings["collaborative_script_editing"].set_value(True)
        # Sound links, so that the room can be opened
        self.set_page(1, None)
        viewer, _ = await self._connect_and_join()
        repairer, uuid = await self._connect_and_join()
        await repairer.write_message(
            json.dumps({"OP": "REQUEST_SCRIPT_EDIT", "DATA": {"repair": True}})
        )
        await self._read_until(repairer, "GET_SCRIPT_CONFIG_STATUS")
        # The fixture's row would refuse the request above
        await self._join(viewer)
        await self._join(repairer)
        room = self._app.room_manager.get_active_room()
        self.assertEqual({"viewer"}, set(room.clients.values()))

        headers = {
            "Authorization": f"Bearer {self.token}",
            CLIENT_SESSION_HEADER: uuid,
        }
        response = await self.http_client.fetch(
            self.get_url(self.url(1)), headers=headers
        )
        lines = json.loads(response.body)["lines"]
        response = await self.http_client.fetch(
            HTTPRequest(
                self.get_url(self.url(1)),
                method="PATCH",
                headers=headers,
                body=json.dumps({"lines": lines, "updated": [], "deleted": []}),
            )
        )

        self.assertEqual(200, response.code)
        self.assertIsNone(self._app.room_manager.get_active_room())
        await self._read_until(viewer, "ROOM_CLOSED")
        await self._read_until(repairer, "GET_SCRIPT_REVISIONS")
        with self._app.get_db().sessionmaker() as session:
            self.assertTrue(session.get(Session, uuid).is_editor)
        self.assertIn(uuid, self._app.repair_clients)
        viewer.close()
        repairer.close()

    def setUp(self):
        super().setUp()
        # Only the clients of this test may hold the lock
        with self._app.get_db().sessionmaker() as session:
            session.delete(session.get(Session, self.CLIENT))
        self._app.repair_clients.clear()
