from datetime import UTC, datetime
from functools import partial
from typing import List, Optional

from sqlalchemy import func, select
from tornado import escape
from tornado.ioloop import IOLoop

from controllers.api.constants import (
    CLIENT_SESSION_HEADER,
    ERROR_CUT_LOCK_NOT_HELD,
    ERROR_SHOW_NOT_FOUND,
)
from digi_server.logger import get_logger
from digi_server.settings import COLLAB_EDITING_SETTING
from models.cue import CueAssociation
from models.script import (
    CompiledScript,
    Script,
    ScriptCuts,
    ScriptLine,
    ScriptLineRevisionAssociation,
    ScriptRevision,
)
from models.session import Session
from models.show import Show
from rbac.role import Role
from schemas.schemas import ScriptLineSchema
from utils.script.line_helpers import (
    MAX_DB_INTEGER,
    create_new_line,
    line_shape_error,
    validate_line,
)
from utils.script.line_order import (
    PAGE_ORDER_ERROR,
    LineOrderError,
    link_lines,
    load_page,
    page_neighbours,
    read_page,
)
from utils.show.script_lines import moved_line_error, page_start_error
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import (
    no_active_script_draft,
    no_collaborative_editing,
    no_live_session,
    requires_show,
)


# Larger page numbers can't be queried
MAX_PAGE_NUMBER = MAX_DB_INTEGER

LINE_CHANGES = ("added", "updated", "deleted", "inserted")


def _is_list_of(value, item_type) -> bool:
    # Not isinstance, which would let booleans through as ints
    return type(value) is list and all(type(item) is item_type for item in value)


@ApiRoute("/show/script", ApiVersion.V1)
class ScriptController(BaseAPIController):
    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        page = self._parse_page()
        if page is None:
            return

        line_schema = ScriptLineSchema()

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    self.finish({"message": "Script does not have a current revision"})
                    return

                associations, sound = read_page(session, revision.id, page)
                if not sound:
                    error = LineOrderError(PAGE_ORDER_ERROR, page)
                    self._log_line_order_error(revision.id, page, error)
                    # Only for showing a running show, where some of a page in a
                    # doubtful order is better than none of it
                    if self.get_query_argument("partial", None) != "true":
                        self.set_status(400)
                        self.finish({"message": str(error), "broken_page": page})
                        return
                response = {
                    "lines": [line_schema.dump(a.line) for a in associations],
                    "page": page,
                }
                if not sound:
                    response["incomplete"] = True

                self.set_status(200)
                self.finish(response)
            else:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return

    def _parse_page(self) -> Optional[int]:
        """Read the ``page`` query argument, ending the request if it is unusable.

        :returns: The page number, or None if a 400 response has been sent.
        """
        page = self.get_query_argument("page", None)
        if not page:
            self.set_status(400)
            self.finish({"message": "Page not given"})
            return None

        try:
            page_number = int(page)
        except ValueError:
            page_number = 0

        # Lines stored below page 1 are outside the line order and can't be loaded
        if not 1 <= page_number <= MAX_PAGE_NUMBER:
            self.set_status(400)
            self.finish({"message": "Page must be a whole number of 1 or more"})
            return None

        return page_number

    def _json_body(self):
        """The request body, or None if it is not JSON."""
        try:
            return escape.json_decode(self.request.body)
        except ValueError:
            return None

    @staticmethod
    def _log_line_order_error(revision_id, page, error):
        # A neighbouring page may be the one which could not be read
        failed_page = error.page or page
        get_logger().error(f"Revision {revision_id}, page {failed_page}: {error}")

    @staticmethod
    def _validate_line(show, line_json, page):
        """Validate a line which is about to be written to ``page``.

        :param show: Show model instance.
        :param line_json: Line data from the request body.
        :param page: The page number given in the request.
        :returns: ``(is_valid, error_message)`` tuple.
        """
        if shape_error := line_shape_error(line_json):
            return False, shape_error
        valid_status, valid_reason = validate_line(show, line_json)
        # A line is stored under its own page number, not the requested one
        if valid_status and line_json.get("page") != page:
            return False, "Line page does not match the requested page"
        return valid_status, valid_reason

    @requires_show
    @no_collaborative_editing
    @no_active_script_draft
    @no_live_session
    async def post(self):
        page = self._parse_page()
        if page is None:
            return

        with self.make_session() as session:
            show = session.get(Show, self.get_current_show()["id"])
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()
                self.requires_role(script, Role.WRITE)

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Script does not have a current revision"}
                    )
                    return

                # POST only creates a page. A second copy of one would leave the
                # revision with two competing line orders for it
                page_has_lines = session.scalars(
                    select(ScriptLineRevisionAssociation).where(
                        ScriptLineRevisionAssociation.revision_id == revision.id,
                        ScriptLineRevisionAssociation.line.has(page=page),
                    )
                ).first()
                if page_has_lines:
                    self.set_status(409)
                    await self.finish(
                        {
                            "message": f"Page {page} already has lines, "
                            "so it cannot be created again."
                        }
                    )
                    return

                try:
                    previous_page = (
                        load_page(session, revision.id, page - 1) if page > 1 else []
                    )
                except LineOrderError as exc:
                    self._log_line_order_error(revision.id, page - 1, exc)
                    self.set_status(400)
                    await self.finish(
                        {
                            "message": "Failed to establish page line order for "
                            "previous page"
                        }
                    )
                    return
                if page > 1 and not previous_page:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Previous page does not contain any lines"}
                    )
                    return

                lines = self._json_body()
                if not _is_list_of(lines, dict):
                    self.set_status(400)
                    await self.finish(
                        {"message": "Malformed request body, expected a list of lines"}
                    )
                    return

                new_lines = []
                corrected = []
                for line in lines:
                    # Validate each line before we do anything with it
                    valid_status, valid_reason = self._validate_line(show, line, page)
                    if not valid_status:
                        session.rollback()
                        self.set_status(400)
                        await self.finish({"message": valid_reason})
                        return

                    association, _ = create_new_line(session, revision, line, None)
                    new_lines.append(association)
                    if association.line.act_id != line["act_id"]:
                        corrected.append(association)

                try:
                    before_id, after_id = page_neighbours(
                        session, revision.id, page, []
                    )
                    link_lines(session, revision.id, before_id, new_lines, after_id)
                except LineOrderError as exc:
                    session.rollback()
                    self._log_line_order_error(revision.id, page, exc)
                    self.set_status(400)
                    await self.finish({"message": str(exc)})
                    return

                error = moved_line_error(session, show.id, corrected)
                if not error and new_lines:
                    error = page_start_error(session, show.id, new_lines[0], None)
                if error:
                    session.rollback()
                    self.set_status(409)
                    await self.finish({"message": error})
                    return

                # Update the revision edit time
                revision.edited_at = datetime.now(UTC)

                # Save everything to the DB
                session.commit()

                # Spawn a callback to create a compiled version of the script
                IOLoop.current().add_callback(
                    partial(
                        CompiledScript.compile_script, self.application, revision.id
                    )
                )
                await self.application.ws_send_to_all(
                    "NOOP", "SCRIPT_PAGE_CHANGED", {"page": page}
                )
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return

    @staticmethod
    def _replace_line(session, revision, association, line):
        """Point *association* at a new line built from *line*, moving the
        revision's cues and cuts across to it."""
        old_line = association.line
        _, new_line = create_new_line(
            session, revision, line, None, with_association=False
        )
        association.line = new_line

        for old_cue_assoc in session.scalars(
            select(CueAssociation).where(
                CueAssociation.revision_id == revision.id,
                CueAssociation.line_id == old_line.id,
            )
        ).all():
            session.add(
                CueAssociation(
                    revision_id=revision.id,
                    line_id=new_line.id,
                    cue_id=old_cue_assoc.cue_id,
                    group_id=old_cue_assoc.group_id,
                    sort_order=old_cue_assoc.sort_order,
                )
            )
            session.delete(old_cue_assoc)

        new_parts = {part.part_index: part.id for part in new_line.line_parts}
        for old_part in old_line.line_parts:
            for old_cut in session.scalars(
                select(ScriptCuts).where(
                    ScriptCuts.revision_id == revision.id,
                    ScriptCuts.line_part_id == old_part.id,
                )
            ).all():
                new_part_id = new_parts.get(old_part.part_index)
                if new_part_id:
                    session.add(
                        ScriptCuts(revision_id=revision.id, line_part_id=new_part_id)
                    )
                session.delete(old_cut)
        session.flush()

    @requires_show
    @no_collaborative_editing
    @no_active_script_draft
    @no_live_session
    async def patch(self):
        page = self._parse_page()
        if page is None:
            return

        with self.make_session() as session:
            show = session.get(Show, self.get_current_show()["id"])
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()
                self.requires_role(script, Role.WRITE)

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Script does not have a current revision"}
                    )
                    return

                request_body = self._json_body()
                if not isinstance(request_body, dict):
                    self.set_status(400)
                    await self.finish(
                        {"message": "Malformed request body, expected an object"}
                    )
                    return

                lines = request_body.get("page", None)
                if lines is None:
                    self.set_status(400)
                    await self.finish(
                        {
                            "message": "Malformed request body, could not find `page` data"
                        }
                    )
                    return

                status = request_body.get("status", None)
                if status is None:
                    self.set_status(400)
                    await self.finish(
                        {
                            "message": "Malformed request body, could not find `status` data"
                        }
                    )
                    return

                if not _is_list_of(lines, dict):
                    self.set_status(400)
                    await self.finish(
                        {"message": "Malformed request body, `page` must list lines"}
                    )
                    return
                # A request which changes nothing may leave any of these out
                if not isinstance(status, dict) or not all(
                    _is_list_of(status.get(change, []), int) for change in LINE_CHANGES
                ):
                    self.set_status(400)
                    await self.finish(
                        {
                            "message": "Malformed request body, `status` must list "
                            "line numbers"
                        }
                    )
                    return

                # Every existing line must already be on this page. Otherwise a line
                # could be moved, or new ones added after it, on any page number
                sent_ids = [line["id"] for line in lines if line.get("id") is not None]
                if any(type(line_id) is not int for line_id in sent_ids):
                    self.set_status(400)
                    await self.finish({"message": "Line id must be a whole number"})
                    return
                page_ids = set(
                    session.scalars(
                        select(ScriptLineRevisionAssociation.line_id).where(
                            ScriptLineRevisionAssociation.revision_id == revision.id,
                            ScriptLineRevisionAssociation.line.has(
                                ScriptLine.page == page
                            ),
                        )
                    )
                )
                if not page_ids.issuperset(sent_ids):
                    self.set_status(400)
                    await self.finish(
                        {"message": "Line is not stored on the requested page"}
                    )
                    return

                changes = {
                    change: set(status.get(change, [])) for change in LINE_CHANGES
                }

                try:
                    stored = load_page(session, revision.id, page)

                    # The page is relinked from the request, so it must hold each of
                    # the page's lines once, in order. Any line without an id is new,
                    # whatever the status says: the classic editor's diff can report
                    # one as "updated", or not at all
                    existing_ids = [
                        line["id"] for line in lines if line.get("id") is not None
                    ]
                    if existing_ids != [a.line_id for a in stored] or any(
                        line.get("id") is not None and index in changes["inserted"]
                        for index, line in enumerate(lines)
                    ):
                        self.set_status(400)
                        await self.finish(
                            {
                                "message": "This page no longer matches the saved "
                                "script. Note down any changes you want to keep, "
                                "then reload"
                            }
                        )
                        return

                    if page > 1 and not stored:
                        self.set_status(400)
                        await self.finish(
                            {
                                "message": "Cannot establish line order as first line "
                                "has no ID"
                            }
                        )
                        return

                    before_id, after_id = page_neighbours(
                        session, revision.id, page, stored
                    )
                except LineOrderError as exc:
                    self._log_line_order_error(revision.id, page, exc)
                    self.set_status(400)
                    await self.finish({"message": str(exc)})
                    return

                old_first_act_id = stored[0].line.act_id if stored else None
                page_lines: List[ScriptLineRevisionAssociation] = []
                removed_line_ids = []
                removed_cue_ids = []
                corrected: List[ScriptLineRevisionAssociation] = []
                # Lines which are new, or which this save gives another act
                moved: List[ScriptLineRevisionAssociation] = []
                for index, line in enumerate(lines):
                    is_new = line.get("id") is None
                    if not is_new:
                        association = session.get(
                            ScriptLineRevisionAssociation, (revision.id, line["id"])
                        )
                    if index in changes["deleted"]:
                        if is_new:
                            continue
                        # CueAssociation is revision-scoped, so it has to be removed
                        # along with the line's association
                        for cue_assoc in session.scalars(
                            select(CueAssociation).where(
                                CueAssociation.revision_id == revision.id,
                                CueAssociation.line_id == association.line_id,
                            )
                        ).all():
                            removed_cue_ids.append(cue_assoc.cue_id)
                            session.delete(cue_assoc)
                        removed_line_ids.append(association.line_id)
                        session.delete(association)
                        continue

                    if not is_new and index not in (
                        changes["updated"] | changes["added"]
                    ):
                        page_lines.append(association)
                        continue

                    # Validate the line
                    valid_status, valid_reason = self._validate_line(show, line, page)
                    if not valid_status:
                        session.rollback()
                        self.set_status(400)
                        await self.finish({"message": valid_reason})
                        return

                    old_act_id = None if is_new else association.line.act_id
                    if is_new:
                        association, _ = create_new_line(session, revision, line, None)
                    else:
                        removed_line_ids.append(association.line_id)
                        self._replace_line(session, revision, association, line)
                    if association.line.act_id != old_act_id:
                        moved.append(association)
                    page_lines.append(association)
                    if association.line.act_id != line["act_id"]:
                        corrected.append(association)

                session.flush()
                try:
                    link_lines(session, revision.id, before_id, page_lines, after_id)
                except LineOrderError as exc:
                    session.rollback()
                    self._log_line_order_error(revision.id, page, exc)
                    self.set_status(400)
                    await self.finish({"message": str(exc)})
                    return
                session.flush()

                error = moved_line_error(session, show.id, corrected)
                if not error and page_lines and page_lines[0] in moved:
                    error = page_start_error(
                        session, show.id, page_lines[0], old_first_act_id
                    )
                if error:
                    session.rollback()
                    self.set_status(409)
                    await self.finish({"message": error})
                    return

                # Only now that nothing links to them can replaced lines be removed
                for line_id in removed_line_ids:
                    ScriptLineRevisionAssociation.cleanup_orphaned_line(
                        session, line_id
                    )
                for cue_id in removed_cue_ids:
                    CueAssociation.cleanup_orphaned_cue(session, cue_id)

                # Spawn a callback to create a compiled version of the script
                session.commit()
                IOLoop.current().add_callback(
                    partial(
                        CompiledScript.compile_script, self.application, revision.id
                    )
                )
                await self.application.ws_send_to_all(
                    "NOOP", "SCRIPT_PAGE_CHANGED", {"page": page}
                )
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return


@ApiRoute("/show/script/compiled", ApiVersion.V1)
class CompiledScriptController(BaseAPIController):
    @requires_show
    def get(self):
        with self.make_session() as session:
            show = session.get(Show, self.get_current_show()["id"])
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    self.finish({"message": "Script does not have a current revision"})
                    return

                compiled_script = CompiledScript.load_compiled_script(
                    self.application, revision.id
                )
                if not compiled_script:
                    self.set_status(404)
                    self.finish({"message": "Script does not have a compiled form"})
                    return

                self.set_status(200)
                self.finish(compiled_script)
            else:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return


@ApiRoute("/show/script/cuts", ApiVersion.V1)
class ScriptCutsController(BaseAPIController):
    def _holds_cut_lock(self, session) -> bool:
        """Whether the calling client may replace the script's cuts.

        The classic editor cuts under the edit lock. In collaborative mode that
        lock belongs to draft editors, who must not write cuts.

        :param session: Active SQLAlchemy session.
        """
        client_id = self.request.headers.get(CLIENT_SESSION_HEADER)
        entry = session.get(Session, client_id) if client_id else None
        # Session ids are visible to other users, so ownership must match too
        if entry is None or entry.user_id != self.current_user["id"]:
            return False
        if entry.is_cutting:
            return True
        collab = self.application.digi_settings.get_sync(COLLAB_EDITING_SETTING)
        return bool(entry.is_editor) and not collab

    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    self.finish({"message": "Script does not have a current revision"})
                    return

                line_cuts = session.scalars(
                    select(ScriptCuts).where(ScriptCuts.revision_id == revision.id)
                ).all()
                line_cuts = [line_cut.line_part_id for line_cut in line_cuts]

                self.set_status(200)
                self.finish({"cuts": line_cuts})
            else:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return

    @staticmethod
    def _replace_cuts(session, revision_id: int, cuts: list) -> None:
        """Make the revision's cuts match *cuts*, without committing.

        :param session: Active SQLAlchemy session.
        :param revision_id: The revision being cut.
        :param cuts: IDs of every line part which is to be cut.
        """
        line_cuts: List[ScriptCuts] = session.scalars(
            select(ScriptCuts).where(ScriptCuts.revision_id == revision_id)
        ).all()

        # Remove any cuts not in the list
        existing_cuts = []
        for cut in line_cuts:
            if cut.line_part_id not in cuts:
                session.delete(cut)
            else:
                existing_cuts.append(cut.line_part_id)

        # Add new cuts
        for cut in [cut for cut in cuts if cut not in existing_cuts]:
            session.add(ScriptCuts(line_part_id=cut, revision_id=revision_id))

    @requires_show
    @no_active_script_draft
    @no_live_session
    def put(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()
                self.requires_role(script, Role.WRITE)

                if not self._holds_cut_lock(session):
                    self.set_status(409)
                    self.finish({"message": ERROR_CUT_LOCK_NOT_HELD})
                    return

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    self.finish({"message": "Script does not have a current revision"})
                    return

                request_body = escape.json_decode(self.request.body)

                cuts = request_body.get("cuts", None)
                if cuts is None:
                    self.set_status(400)
                    self.finish(
                        {
                            "message": "Malformed request body, could not find `cuts` data"
                        }
                    )
                    return

                self._replace_cuts(session, revision.id, cuts)
                session.commit()


@ApiRoute("/show/script/max_page", ApiVersion.V1)
class ScriptMaxPageController(BaseAPIController):
    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script.current_revision:
                    revision: ScriptRevision = session.get(
                        ScriptRevision, script.current_revision
                    )
                else:
                    self.set_status(400)
                    self.finish({"message": "Script does not have a current revision"})
                    return

                line_ids_stmt = select(ScriptLineRevisionAssociation.line_id).where(
                    ScriptLineRevisionAssociation.revision_id == revision.id
                )
                max_page = session.execute(
                    select(func.max(ScriptLine.page)).where(
                        ScriptLine.id.in_(line_ids_stmt)
                    )
                ).scalar()

                if max_page is None:
                    max_page = 0

                self.set_status(200)
                self.finish({"max_page": max_page})
            else:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
