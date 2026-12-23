from datetime import UTC, datetime
from functools import partial
from typing import List, Optional

from sqlalchemy import func, select
from tornado import escape
from tornado.ioloop import IOLoop

from controllers.api.constants import ERROR_SHOW_NOT_FOUND
from digi_server.logger import get_logger
from models.cue import CueAssociation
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
from models.show import Show
from rbac.role import Role
from schemas.schemas import ScriptLineSchema
from utils.script.line_helpers import create_new_line, validate_line
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import (
    no_active_script_draft,
    no_collaborative_editing,
    no_live_session,
    requires_show,
)


# The largest integer SQLite can hold, so larger page numbers can't be queried
MAX_PAGE_NUMBER = 2**63 - 1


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

                revision_lines: List[ScriptLineRevisionAssociation] = session.scalars(
                    select(ScriptLineRevisionAssociation).where(
                        ScriptLineRevisionAssociation.revision_id == revision.id,
                        ScriptLineRevisionAssociation.line.has(page=page),
                    )
                ).all()

                first_line = None
                for line in revision_lines:
                    if (
                        page == 1
                        and line.previous_line is None
                        or line.previous_line.page == page - 1
                    ):
                        if first_line:
                            self.set_status(400)
                            self.finish(
                                {"message": "Failed to establish page line order"}
                            )
                            return

                        first_line = line

                lines = []
                line_revision = first_line
                while line_revision:
                    if line_revision.line.page != page:
                        break

                    lines.append(line_schema.dump(line_revision.line))
                    line_revision = session.get(
                        ScriptLineRevisionAssociation,
                        (revision.id, line_revision.next_line_id),
                    )

                self.set_status(200)
                self.finish({"lines": lines, "page": page})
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

    @staticmethod
    def _validate_line(show, line_json, page):
        """Validate a line which is about to be written to ``page``.

        :param show: Show model instance.
        :param line_json: Line data from the request body.
        :param page: The page number given in the request.
        :returns: ``(is_valid, error_message)`` tuple.
        """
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

                lines = escape.json_decode(self.request.body)

                previous_line: Optional[ScriptLineRevisionAssociation] = None
                # First line after this page, linked once the page's last line is known
                next_association: Optional[ScriptLineRevisionAssociation] = None
                for index, line in enumerate(lines):
                    # Validate each line before we do anything with it
                    valid_status, valid_reason = self._validate_line(show, line, page)
                    if not valid_status:
                        session.rollback()
                        self.set_status(400)
                        await self.finish({"message": valid_reason})
                        return

                    # Create the initial line object, and flush it to the database as we need
                    # the ID for further in the loop
                    line_obj = ScriptLine(
                        act_id=line["act_id"],
                        scene_id=line["scene_id"],
                        page=line["page"],
                        line_type=ScriptLineType(line["line_type"]),
                        stage_direction_style_id=line["stage_direction_style_id"],
                    )
                    session.add(line_obj)
                    session.flush()

                    # Line revision object to keep track of that thing
                    line_revision = ScriptLineRevisionAssociation(
                        revision_id=revision.id, line_id=line_obj.id
                    )
                    session.add(line_revision)
                    session.flush()

                    if index == 0 and page > 1:
                        # First line and not the first page, so need to get the last line of the
                        # previous page and set its next line to this one
                        prev_page_lines: List[ScriptLineRevisionAssociation] = (
                            session.scalars(
                                select(ScriptLineRevisionAssociation).where(
                                    ScriptLineRevisionAssociation.revision_id
                                    == revision.id,
                                    ScriptLineRevisionAssociation.line.has(
                                        page=page - 1
                                    ),
                                )
                            ).all()
                        )

                        if not prev_page_lines:
                            session.rollback()
                            self.set_status(400)
                            await self.finish(
                                {"message": "Previous page does not contain any lines"}
                            )
                            return

                        # Perform some iteration here to establish the first line of the script
                        # of the previous page
                        first_line = None
                        for prev_line in prev_page_lines:
                            if (
                                prev_line.previous_line is None
                                or prev_line.previous_line.page
                                == prev_line.line.page - 1
                            ):
                                if first_line:
                                    session.rollback()
                                    self.set_status(400)
                                    await self.finish(
                                        {
                                            "message": "Failed to establish page line order for "
                                            "previous page"
                                        }
                                    )
                                    return

                                first_line = prev_line

                        # Construct an ordered list of lines, because we need to get the last
                        # line of a page, and right now there is no better way of doing it
                        previous_lines = []
                        prev_line = first_line
                        while prev_line:
                            if prev_line.line.page != page - 1:
                                break

                            previous_lines.append(prev_line)
                            prev_line = session.get(
                                ScriptLineRevisionAssociation,
                                (revision.id, prev_line.next_line_id),
                            )

                        # previous_lines[-1].next_line_id may already point to
                        # a real page after this one (e.g. POSTing a fresh page
                        # back in after every one of its lines was deleted) —
                        # remember it, or the chain to everything after this
                        # page is silently severed even though those
                        # associations still exist in the table
                        old_next_id = previous_lines[-1].next_line_id
                        previous_lines[-1].next_line_id = line_obj.id
                        line_revision.previous_line_id = previous_lines[-1].line_id
                        if old_next_id is not None:
                            next_association = session.get(
                                ScriptLineRevisionAssociation,
                                (revision.id, old_next_id),
                            )
                            if next_association is None:
                                get_logger().error(
                                    f"POST script page: previous line's "
                                    f"next_line_id={old_next_id} has no "
                                    f"ScriptLineRevisionAssociation for "
                                    f"revision={revision.id} — the chain is "
                                    f"already broken ahead of this insert"
                                )
                                session.rollback()
                                self.set_status(409)
                                await self.finish(
                                    {
                                        "message": "Script revision's line "
                                        "order is already inconsistent ahead "
                                        "of this page; cannot safely insert"
                                    }
                                )
                                return
                        session.flush()

                    # Set the next and previous line reference
                    if previous_line:
                        previous_line.next_line = line_obj
                        line_revision.previous_line = previous_line.line
                        session.flush()

                    # Construct the line part objects and add these to the line itself
                    for line_part in line["line_parts"]:
                        part_obj = ScriptLinePart(
                            line_id=line_obj.id,
                            part_index=line_part["part_index"],
                            character_id=line_part["character_id"],
                            character_group_id=line_part["character_group_id"],
                            line_text=line_part["line_text"],
                        )
                        session.add(part_obj)
                        line_obj.line_parts.append(part_obj)

                    # Flush once more at the end of the loop iteration (not for luck,
                    # I promise...!) to ensure the database is up-to-date for the next time
                    # around
                    session.flush()

                    previous_line = line_revision

                if next_association:
                    previous_line.next_line_id = next_association.line_id
                    next_association.previous_line_id = previous_line.line_id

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
    def _create_new_line(session, revision, line, previous_line, with_association=True):
        return create_new_line(session, revision, line, previous_line, with_association)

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

                request_body = escape.json_decode(self.request.body)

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

                # Every existing line must already be on this page. Otherwise a line
                # could be moved, or new ones added after it, on any page number
                sent_ids = {line["id"] for line in lines if line.get("id") is not None}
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
                if not sent_ids <= page_ids:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Line is not stored on the requested page"}
                    )
                    return

                # If we are editing a page other than the first page, we need to get the previous
                # line based on the last line from the previous page to ensure that any edits made
                # to the first line of this page are reflected properly
                if page > 1:
                    if lines and lines[0]["id"] is not None:
                        first_line = session.get(
                            ScriptLineRevisionAssociation,
                            (revision.id, lines[0]["id"]),
                        )

                        if not first_line:
                            session.rollback()
                            self.set_status(400)
                            await self.finish(
                                {"message": "Unable to load line data for first line"}
                            )
                            return

                        if not first_line.previous_line:
                            session.rollback()
                            self.set_status(400)
                            await self.finish(
                                {
                                    "message": "Unable to establish page line order - "
                                    "first line on this page does not have a previous line"
                                }
                            )
                            return

                        previous_line = session.get(
                            ScriptLineRevisionAssociation,
                            (revision.id, first_line.previous_line.id),
                        )

                        if not previous_line:
                            session.rollback()
                            self.set_status(400)
                            await self.finish(
                                {
                                    "message": "Unable to establish page line order - "
                                    "could not find previous line data for first line on this "
                                    "page"
                                }
                            )
                            return
                    else:
                        session.rollback()
                        self.set_status(400)
                        await self.finish(
                            {
                                "message": "Cannot establish line order as first line has "
                                "no ID"
                            }
                        )
                        return
                else:
                    previous_line: Optional[ScriptLineRevisionAssociation] = None

                for index, line in enumerate(lines):
                    is_truly_new = index in status["added"] and line.get("id") is None
                    is_updated = index in status["updated"] or (
                        index in status["added"] and line.get("id") is not None
                    )
                    if is_truly_new:
                        # Validate the line
                        valid_status, valid_reason = self._validate_line(
                            show, line, page
                        )
                        if not valid_status:
                            session.rollback()
                            self.set_status(400)
                            await self.finish({"message": valid_reason})
                            return

                        try:
                            line_association, line_object = self._create_new_line(
                                session, revision, line, previous_line
                            )
                        except ValueError as exc:
                            session.rollback()
                            self.set_status(409)
                            await self.finish({"message": str(exc)})
                            return
                        previous_line = line_association
                    elif index in status["inserted"]:
                        # Validate the line
                        valid_status, valid_reason = self._validate_line(
                            show, line, page
                        )
                        if not valid_status:
                            session.rollback()
                            self.set_status(400)
                            await self.finish({"message": valid_reason})
                            return

                        line_association, line_object = self._create_new_line(
                            session,
                            revision,
                            line,
                            previous_line,
                            with_association=False,
                        )
                        line_association = ScriptLineRevisionAssociation(
                            revision_id=revision.id, line_id=line_object.id
                        )
                        line_association.previous_line = previous_line.line
                        session.add(line_association)
                        session.flush()

                        if previous_line.next_line:
                            next_association: ScriptLineRevisionAssociation = (
                                session.get(
                                    ScriptLineRevisionAssociation,
                                    (revision.id, previous_line.next_line.id),
                                )
                            )
                            next_association.previous_line = line_object
                            line_association.next_line = next_association.line

                        previous_line.next_line = line_object

                        session.flush()

                        previous_line = line_association
                    elif (
                        is_updated
                        and index not in status["deleted"]
                        and index not in status["inserted"]
                    ):
                        # Validate the line
                        valid_status, valid_reason = self._validate_line(
                            show, line, page
                        )
                        if not valid_status:
                            session.rollback()
                            self.set_status(400)
                            await self.finish({"message": valid_reason})
                            return

                        curr_association: ScriptLineRevisionAssociation = session.get(
                            ScriptLineRevisionAssociation,
                            (revision.id, line["id"]),
                        )
                        curr_line = curr_association.line

                        if not curr_association:
                            session.rollback()
                            self.set_status(500)
                            await self.finish({"message": "Unable to load line data"})
                            return

                        line_association, line_object = self._create_new_line(
                            session,
                            revision,
                            line,
                            previous_line,
                            with_association=False,
                        )
                        curr_association.line = line_object
                        if previous_line:
                            previous_line.next_line = line_object
                            curr_association.previous_line = previous_line.line

                        if curr_association.next_line:
                            next_association: ScriptLineRevisionAssociation = (
                                session.get(
                                    ScriptLineRevisionAssociation,
                                    (revision.id, curr_association.next_line.id),
                                )
                            )
                            next_association.previous_line = line_object
                        session.flush()

                        cue_assocs = session.scalars(
                            select(CueAssociation).where(
                                CueAssociation.revision_id == revision.id,
                                CueAssociation.line_id == curr_line.id,
                            )
                        ).all()

                        for old_cue_assoc in cue_assocs:
                            new_cue_assoc = CueAssociation(
                                revision_id=revision.id,
                                line_id=line_object.id,
                                cue_id=old_cue_assoc.cue_id,
                                group_id=old_cue_assoc.group_id,
                                sort_order=old_cue_assoc.sort_order,
                            )
                            session.add(new_cue_assoc)
                            session.delete(old_cue_assoc)

                        old_parts_map = {
                            part.part_index: part.id for part in curr_line.line_parts
                        }
                        new_parts_map = {
                            part.part_index: part.id for part in line_object.line_parts
                        }

                        for part_index, old_part_id in old_parts_map.items():
                            cuts = session.scalars(
                                select(ScriptCuts).where(
                                    ScriptCuts.revision_id == revision.id,
                                    ScriptCuts.line_part_id == old_part_id,
                                )
                            ).all()

                            for old_cut in cuts:
                                new_part_id = new_parts_map.get(part_index)
                                if new_part_id:
                                    new_cut = ScriptCuts(
                                        revision_id=revision.id,
                                        line_part_id=new_part_id,
                                    )
                                    session.add(new_cut)
                                session.delete(old_cut)

                        session.flush()

                        if len(curr_line.revision_associations) == 0:
                            session.delete(curr_line)

                        session.flush()

                        previous_line = curr_association
                    elif index in status["deleted"]:
                        curr_association: ScriptLineRevisionAssociation = session.get(
                            ScriptLineRevisionAssociation,
                            (revision.id, line["id"]),
                        )

                        # Logic for handling next/previous line associations
                        if (
                            curr_association.next_line
                            and curr_association.previous_line
                        ):
                            # Next line and previous line, so need to update both
                            next_association: ScriptLineRevisionAssociation = (
                                session.get(
                                    ScriptLineRevisionAssociation,
                                    (revision.id, curr_association.next_line.id),
                                )
                            )
                            next_association.previous_line = (
                                curr_association.previous_line
                            )
                            session.flush()

                            prev_association: ScriptLineRevisionAssociation = (
                                session.get(
                                    ScriptLineRevisionAssociation,
                                    (revision.id, curr_association.previous_line.id),
                                )
                            )
                            prev_association.next_line = next_association.line
                            session.flush()
                        elif curr_association.next_line:
                            # No previous line, so need to update next line only
                            next_association: ScriptLineRevisionAssociation = (
                                session.get(
                                    ScriptLineRevisionAssociation,
                                    (revision.id, curr_association.next_line.id),
                                )
                            )
                            next_association.previous_line = None
                            session.flush()
                        elif curr_association.previous_line:
                            # No next line, so need to update previous line only
                            prev_association: ScriptLineRevisionAssociation = (
                                session.get(
                                    ScriptLineRevisionAssociation,
                                    (revision.id, curr_association.previous_line.id),
                                )
                            )
                            prev_association.next_line = None
                            session.flush()

                        # Store line_id before deleting association for orphan cleanup
                        line_id_to_cleanup = curr_association.line_id

                        # Delete any cue associations for this (revision, line) before deleting the line association
                        # CueAssociation is revision-scoped, so we need to explicitly clean it up
                        cue_assocs = session.scalars(
                            select(CueAssociation).where(
                                CueAssociation.revision_id == revision.id,
                                CueAssociation.line_id == line_id_to_cleanup,
                            )
                        ).all()
                        cue_ids_to_cleanup = [ca.cue_id for ca in cue_assocs]
                        for cue_assoc in cue_assocs:
                            session.delete(cue_assoc)

                        session.delete(curr_association)

                        # Explicitly cleanup orphaned objects after deletion
                        # This ensures immediate cleanup in PATCH operations
                        ScriptLineRevisionAssociation.cleanup_orphaned_line(
                            session, line_id_to_cleanup
                        )
                        for cue_id in cue_ids_to_cleanup:
                            CueAssociation.cleanup_orphaned_cue(session, cue_id)
                    else:
                        previous_line = session.get(
                            ScriptLineRevisionAssociation,
                            (revision.id, line["id"]),
                        )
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

                line_cuts: List[ScriptCuts] = session.scalars(
                    select(ScriptCuts).where(ScriptCuts.revision_id == revision.id)
                ).all()

                # Remove any cuts not in the list
                existing_cuts = []
                for cut in line_cuts:
                    if cut.line_part_id not in cuts:
                        session.delete(cut)
                    else:
                        existing_cuts.append(cut.line_part_id)

                # Add new cuts
                cuts_to_add = [cut for cut in cuts if cut not in existing_cuts]
                for cut in cuts_to_add:
                    session.add(
                        ScriptCuts(
                            line_part_id=cut,
                            revision_id=revision.id,
                        )
                    )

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
