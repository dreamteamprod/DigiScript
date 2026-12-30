"""Repairing, page by page, a revision which isn't ready for a live show."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from typing import Optional

from sqlalchemy import select
from tornado import escape
from tornado.ioloop import IOLoop

from controllers.api.constants import (
    CLIENT_SESSION_HEADER,
    ERROR_REPAIR_LOCK_NOT_HELD,
    ERROR_REPAIR_PAGE_CHANGED,
    ERROR_REVISION_ALREADY_READY,
    ERROR_ROOM_OPEN_OR_DRAFT,
    ERROR_SCRIPT_REVISION_NOT_FOUND,
)
from controllers.api.v1.show.script.revisions import _revision_is_locked
from models.cue import CueAssociation
from models.script import (
    CompiledScript,
    ScriptCuts,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptRevision,
)
from models.session import Session
from rbac.role import Role
from schemas.schemas import ScriptLineSchema
from utils.script.line_helpers import (
    MAX_DB_INTEGER,
    create_new_line,
    replace_line,
    validate_page_line,
)
from utils.script.line_order import LineOrderError
from utils.script.readiness import (
    Problem,
    describe,
    pages_to_save,
    revision_problems,
)
from utils.script.repair import (
    line_links,
    order_page,
    page_breaks,
    relink_page,
    shown_pages,
)
from utils.web.base_controller import BaseAPIController
from utils.web.repair_lock import holds_repair_lock
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import holds_script_lock, requires_show


def _is_id_list(value) -> bool:
    # Not isinstance, which would let booleans through as ints
    return type(value) is list and all(type(item) is int for item in value)


def _summary(revision_id: int, problems: list[Problem]) -> dict:
    return {
        "revision_id": revision_id,
        "problems": [asdict(problem) for problem in problems],
        "pages": pages_to_save(problems),
        "fixable": all(problem.fixable for problem in problems),
    }


def _page_contents(session, revision_id: int, page: int) -> dict:
    """One page of a damaged revision, in the best order its links allow."""
    links = line_links(session, revision_id)
    pages = shown_pages(links)
    order = order_page(links, pages, page)
    schema = ScriptLineSchema()

    def dump(line_id: int) -> dict:
        # A line with no page of its own is shown on the one it will be saved to
        return {**schema.dump(session.get(ScriptLine, line_id)), "page": pages[line_id]}

    # The neighbours a save links the page between, as relink_page finds them
    earlier = max((n for n in pages.values() if n < page), default=None)
    later = min((n for n in pages.values() if n > page), default=None)
    return {
        "page": page,
        "lines": [dump(line_id) for line_id in order],
        "breaks": page_breaks(links, order),
        "previous_line": None
        if earlier is None
        else dump(order_page(links, pages, earlier)[-1]),
        "next_line": None
        if later is None
        else dump(order_page(links, pages, later)[0]),
    }


def _request_problem(body, page: int, stored_ids: set[int]) -> Optional[str]:
    """What is wrong with the body of a page save, apart from the lines' contents.

    :param body: The decoded request body.
    :param page: The page being saved.
    :param stored_ids: Every line shown on that page.
    """
    if not isinstance(body, dict):
        return "Malformed request body, expected an object"
    lines = body.get("lines")
    if type(lines) is not list or any(type(line) is not dict for line in lines):
        return "Malformed request body, `lines` must list lines"
    updated, deleted = body.get("updated", []), body.get("deleted", [])
    if not _is_id_list(updated) or not _is_id_list(deleted):
        return "Malformed request body, `updated` and `deleted` must list line ids"

    kept = [line["id"] for line in lines if line.get("id") is not None]
    if not _is_id_list(kept):
        return "Line id must be a whole number"
    if any(type(line.get("page")) is not int or line["page"] != page for line in lines):
        return "Line page does not match the requested page"
    # Every stored line of the page is kept or deleted, exactly once
    sent = [*kept, *deleted]
    if len(sent) != len(set(sent)) or set(sent) != stored_ids:
        return ERROR_REPAIR_PAGE_CHANGED
    if not set(updated) <= set(kept):
        return "Only lines which are being kept can be updated"
    return None


@ApiRoute("show/script/repair", ApiVersion.V1)
class ScriptRepairController(BaseAPIController):
    def _number_argument(self, name: str) -> Optional[int]:
        """Read a query argument which must be a whole number of 1 or more, ending
        the request if it is not.
        """
        value = self.get_query_argument(name, "")
        number = int(value) if value.isdecimal() else 0
        if not 1 <= number <= MAX_DB_INTEGER:
            self.set_status(400)
            self.finish({"message": f"{name} must be a whole number of 1 or more"})
            return None
        return number

    def _find_revision(self, session, revision_id: int) -> Optional[ScriptRevision]:
        """A revision of the current show's script, ending the request if there is
        no such one.
        """
        revision = session.get(ScriptRevision, revision_id)
        if not revision or revision.script.show_id != self.get_current_show()["id"]:
            self.set_status(404)
            self.finish({"message": ERROR_SCRIPT_REVISION_NOT_FOUND})
            return None
        return revision

    def _refuse(self, status: int, message: str) -> None:
        self.set_status(status)
        self.finish({"message": message})

    def _problems_to_repair(self, session, revision_id: int) -> Optional[list[Problem]]:
        """The problems of a revision whose pages can be repaired, ending the request
        if it has none or they can't be.
        """
        problems = revision_problems(session, [revision_id])[revision_id]
        if not problems:
            self._refuse(409, ERROR_REVISION_ALREADY_READY)
            return None
        if not all(problem.fixable for problem in problems):
            self._refuse(
                409, f"This revision can't be repaired here: {describe(problems)}"
            )
            return None
        return problems

    @requires_show
    def get(self):
        revision_id = self._number_argument("revision_id")
        if revision_id is None:
            return
        page = None
        if self.get_query_argument("page", None) is not None:
            page = self._number_argument("page")
            if page is None:
                return

        with self.make_session() as session:
            if not self._find_revision(session, revision_id):
                return
            if page is None:
                problems = revision_problems(session, [revision_id])[revision_id]
                self.finish(_summary(revision_id, problems))
            elif self._problems_to_repair(session, revision_id):
                self.finish(_page_contents(session, revision_id, page))

    def _holds_lock(self, session) -> bool:
        client_id = self.request.headers.get(CLIENT_SESSION_HEADER)
        entry = session.get(Session, client_id) if client_id else None
        # Session ids are visible to other users, so ownership must match too
        return (
            entry is not None
            and holds_repair_lock(self.application, entry)
            and entry.user_id == self.current_user["id"]
        )

    # The lock stops a draft being opened or saved, and a session being started,
    # between the checks below and the commit
    @requires_show
    @holds_script_lock
    async def patch(self):
        revision_id = self._number_argument("revision_id")
        if revision_id is None:
            return
        page = self._number_argument("page")
        if page is None:
            return

        with self.make_session() as session:
            revision = self._find_revision(session, revision_id)
            if not revision:
                return
            self.requires_role(revision.script, Role.WRITE)

            if _revision_is_locked(session, self.application, revision.id):
                self._refuse(409, ERROR_ROOM_OPEN_OR_DRAFT)
                return
            if not self._holds_lock(session):
                self._refuse(409, ERROR_REPAIR_LOCK_NOT_HELD)
                return
            if not self._problems_to_repair(session, revision.id):
                return

            try:
                body = escape.json_decode(self.request.body)
            except ValueError:
                body = None
            pages = shown_pages(line_links(session, revision.id))
            stored_ids = {line_id for line_id, shown in pages.items() if shown == page}
            if error := _request_problem(body, page, stored_ids):
                self._refuse(400, error)
                return

            updated = set(body.get("updated", []))
            for line in body["lines"]:
                if line.get("id") is None or line["id"] in updated:
                    valid, reason = validate_page_line(revision.script.show, line, page)
                    if not valid:
                        self._refuse(400, reason)
                        return

            try:
                self._save_page(session, revision, page, body)
            except LineOrderError as exc:
                session.rollback()
                self._refuse(400, str(exc))
                return
            session.commit()
            is_current = revision.script.current_revision == revision.id
            response = _summary(
                revision.id,
                revision_problems(session, [revision.id])[revision.id],
            )

        # Viewers of a draft of this revision hold the script as it was, and one
        # of them could later save it back over the repair
        await self.application.room_manager.close_revision_room_locked(revision_id)
        IOLoop.current().add_callback(
            partial(CompiledScript.compile_script, self.application, revision_id)
        )
        if is_current:
            await self.application.ws_send_to_all(
                "NOOP", "SCRIPT_PAGE_CHANGED", {"page": page}
            )
        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_REVISIONS", {})
        await self.finish(response)

    @staticmethod
    def _save_page(session, revision: ScriptRevision, page: int, body: dict) -> None:
        """Apply a page save which has been checked, without committing."""
        updated = set(body.get("updated", []))
        schema = ScriptLineSchema()
        # Each line leaving the revision, mapped to its replacement if it has one
        removed: dict[int, Optional[int]] = {}
        removed_cue_ids = []

        for line_id in body.get("deleted", []):
            association = session.get(
                ScriptLineRevisionAssociation, (revision.id, line_id)
            )
            # Cues and cuts are scoped to the revision, so go with the line
            for cue_assoc in session.scalars(
                select(CueAssociation).where(
                    CueAssociation.revision_id == revision.id,
                    CueAssociation.line_id == line_id,
                )
            ).all():
                removed_cue_ids.append(cue_assoc.cue_id)
                session.delete(cue_assoc)
            part_ids = [part.id for part in association.line.line_parts]
            for cut in session.scalars(
                select(ScriptCuts).where(
                    ScriptCuts.revision_id == revision.id,
                    ScriptCuts.line_part_id.in_(part_ids),
                )
            ).all():
                session.delete(cut)
            session.delete(association)
            removed[line_id] = None

        page_lines = []
        for line in body["lines"]:
            line_id = line.get("id")
            if line_id is None:
                association, _ = create_new_line(session, revision, line, None)
            else:
                association = session.get(
                    ScriptLineRevisionAssociation, (revision.id, line_id)
                )
                replacement = None
                if line_id in updated:
                    replacement = line
                elif association.line.page != page:
                    # Copied from what is stored, as the request was not checked
                    replacement = {**schema.dump(association.line), "page": page}
                if replacement is not None:
                    replace_line(session, revision, association, replacement)
                    removed[line_id] = association.line_id
            page_lines.append(association)

        relink_page(session, revision.id, page, page_lines, removed)

        # Only now that nothing links to them can removed lines be tidied away
        for line_id in removed:
            ScriptLineRevisionAssociation.cleanup_orphaned_line(session, line_id)
        for cue_id in removed_cue_ids:
            CueAssociation.cleanup_orphaned_cue(session, cue_id)
        revision.edited_at = datetime.now(UTC)
