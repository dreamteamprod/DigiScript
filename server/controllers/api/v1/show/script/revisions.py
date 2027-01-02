import os
from dataclasses import asdict
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from tornado import escape
from tornado.web import MissingArgumentError

from controllers.api.constants import (
    ERROR_DESCRIPTION_MISSING,
    ERROR_REVISION_CHANGE_LOCKED,
    ERROR_ROOM_OPEN_LOAD,
    ERROR_ROOM_OPEN_OR_DRAFT,
    ERROR_SCRIPT_NOT_FOUND,
    ERROR_SCRIPT_REVISION_NOT_FOUND,
    ERROR_SHOW_NOT_FOUND,
)
from digi_server.logger import get_logger
from models.cue import CueAssociation
from models.script import (
    CompiledScript,
    Script,
    ScriptCuts,
    ScriptLineRevisionAssociation,
    ScriptRevision,
)
from models.script_draft import ScriptDraft
from models.session import Session
from models.show import Show
from rbac.role import Role
from schemas.schemas import ScriptRevisionsSchema
from utils.script.readiness import revision_problems
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import no_live_session, requires_show


def _revision_is_locked(session, application, rev_id: int) -> bool:
    """Return True if a revision has an active draft, or its room is in use.

    A room is in use while it has an editor, or edits which aren't checkpointed.


    :param session: Active SQLAlchemy session.
    :param application: Tornado application instance.
    :param rev_id: Revision ID to check.
    :returns: True if the revision is locked; False otherwise.
    """
    draft = session.scalar(select(ScriptDraft).where(ScriptDraft.revision_id == rev_id))
    if draft:
        return True
    room_manager = getattr(application, "room_manager", None)
    if room_manager:
        room = room_manager.get_active_room()
        # is_in_use, not "not room.is_empty": Phase 4 Step A made a mere
        # viewer join the room too (to watch the live draft) — with nobody
        # editing and no unsaved edits, there's nothing a revision switch would
        # disrupt. Without this, the Revisions page would show every
        # revision as locked for as long as anyone merely has the script tab
        # open, not just while someone is actually editing.
        if room and room.revision_id == rev_id and room.is_in_use:
            return True
    return False


def _script_lock_held(session) -> bool:
    """Return True if any client holds the script's edit or cut lock.

    Cuts, and the classic editor's pages, are saved to whichever revision is current
    when they arrive, so it must not change under whoever is holding the lock (#1689).
    This is kept apart from :func:`_revision_is_locked`, which also tells the client
    which revisions have a draft.

    :param session: Active SQLAlchemy session.
    """
    holder = session.scalar(
        select(Session.internal_id)
        .where(or_(Session.is_editor, Session.is_cutting))
        .limit(1)
    )
    return holder is not None


async def _close_replaced_room(application, current_revision_id: int) -> None:
    """Close a draft room left open on a revision which is no longer current.

    Call after committing a change of current revision. The caller has already
    refused the change if that room was in use, so only viewers are in it, and
    closing it lets them rejoin on the new revision.

    :param application: Tornado application instance.
    :param current_revision_id: The revision which is now current.
    """
    room_manager = getattr(application, "room_manager", None)
    if room_manager:
        await room_manager.close_room_if_stale_revision(current_revision_id)


@ApiRoute("show/script/revisions", ApiVersion.V1)
class ScriptRevisionsController(BaseAPIController):
    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]
        revisions_schema = ScriptRevisionsSchema()

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script:
                    revisions = []
                    problems = revision_problems(
                        session, [c.id for c in script.revisions]
                    )
                    for c in script.revisions:
                        rev_dict = revisions_schema.dump(c)
                        rev_dict["has_draft"] = _revision_is_locked(
                            session, self.application, c.id
                        )
                        rev_dict["live_problems"] = [
                            asdict(problem) for problem in problems[c.id]
                        ]
                        revisions.append(rev_dict)
                    self.set_status(200)
                    self.finish(
                        {
                            "current_revision": script.current_revision,
                            "revisions": revisions,
                        }
                    )
                else:
                    self.set_status(404)
                    self.finish({"message": ERROR_SCRIPT_NOT_FOUND})
            else:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def post(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                data = escape.json_decode(self.request.body)

                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()
                if not script:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCRIPT_NOT_FOUND})
                    return
                self.requires_role(script, Role.WRITE)

                # Get parent revision ID (defaults to current revision)
                parent_rev_id = data.get("parent_revision_id", None)
                if parent_rev_id is None:
                    parent_rev_id = script.current_revision

                if not parent_rev_id:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCRIPT_REVISION_NOT_FOUND})
                    return

                # Get set_as_current flag (defaults to True for backward compatibility)
                set_as_current = data.get("set_as_current", True)

                # Validate parent revision exists
                parent_rev: ScriptRevision = session.get(ScriptRevision, parent_rev_id)
                if not parent_rev:
                    self.set_status(404)
                    await self.finish({"message": "404 parent revision not found"})
                    return

                # Validate parent belongs to this script
                if parent_rev.script_id != script.id:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Parent revision belongs to different script"}
                    )
                    return

                if _revision_is_locked(session, self.application, parent_rev.id):
                    self.set_status(409)
                    await self.finish({"message": ERROR_ROOM_OPEN_OR_DRAFT})
                    return

                if set_as_current:
                    # The revision being replaced, which need not be the parent
                    if _revision_is_locked(
                        session, self.application, script.current_revision
                    ):
                        self.set_status(409)
                        await self.finish({"message": ERROR_ROOM_OPEN_OR_DRAFT})
                        return
                    if _script_lock_held(session):
                        self.set_status(409)
                        await self.finish({"message": ERROR_REVISION_CHANGE_LOCKED})
                        return

                max_rev = session.scalar(
                    select(func.max(ScriptRevision.revision)).where(
                        ScriptRevision.script_id == script.id
                    )
                )

                description: str = data.get("description", None)
                if not description:
                    self.set_status(400)
                    await self.finish({"message": ERROR_DESCRIPTION_MISSING})
                    return

                now_time = datetime.now(UTC)
                new_rev = ScriptRevision(
                    script_id=script.id,
                    revision=max_rev + 1,
                    created_at=now_time,
                    edited_at=now_time,
                    description=description,
                    previous_revision_id=parent_rev.id,
                )
                session.add(new_rev)
                session.flush()

                # Copy associations from parent revision
                for line_association in parent_rev.line_associations:
                    new_rev.line_associations.append(
                        ScriptLineRevisionAssociation(
                            revision_id=new_rev.id,
                            line_id=line_association.line_id,
                            next_line_id=line_association.next_line_id,
                            previous_line_id=line_association.previous_line_id,
                        )
                    )
                for cue_association in parent_rev.cue_associations:
                    new_rev.cue_associations.append(
                        CueAssociation(
                            revision_id=new_rev.id,
                            line_id=cue_association.line_id,
                            cue_id=cue_association.cue_id,
                            group_id=cue_association.group_id,
                            sort_order=cue_association.sort_order,
                        )
                    )
                for cut_association in parent_rev.line_part_cuts:
                    new_rev.line_part_cuts.append(
                        ScriptCuts(
                            revision_id=new_rev.id,
                            line_part_id=cut_association.line_part_id,
                        )
                    )

                # Only set as current if requested
                if set_as_current:
                    script.current_revision = new_rev.id

                session.commit()

                if set_as_current:
                    await _close_replaced_room(self.application, new_rev.id)

                # Create a new compiled version of the script
                await CompiledScript.compile_script(self.application, new_rev.id)

                self.set_status(200)
                await self.finish(
                    {"id": new_rev.id, "message": "Successfully added script revision"}
                )
                await self.application.ws_send_to_all(
                    "NOOP", "GET_SCRIPT_REVISIONS", {}
                )
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def delete(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()
                if not script:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCRIPT_NOT_FOUND})
                    return
                self.requires_role(script, Role.WRITE)

                try:
                    rev_id: int = int(self.get_query_argument("rev_id"))
                except MissingArgumentError:
                    self.set_status(400)
                    await self.finish({"message": "Revision missing"})
                    return

                rev: ScriptRevision = session.get(ScriptRevision, rev_id)
                if not rev:
                    self.set_status(404)
                    await self.finish({"message": "Revision not found"})
                    return

                if rev.script_id != script.id:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Revision is not for the current script"}
                    )
                    return

                if rev.revision == 1:
                    self.set_status(400)
                    await self.finish(
                        {"message": "Cannot delete first script revision"}
                    )
                    return

                if _revision_is_locked(session, self.application, rev.id):
                    self.set_status(409)
                    await self.finish({"message": ERROR_ROOM_OPEN_OR_DRAFT})
                    return

                if script.current_revision == rev.id and _script_lock_held(session):
                    self.set_status(409)
                    await self.finish({"message": ERROR_REVISION_CHANGE_LOCKED})
                    return

                changed_rev = False
                if script.current_revision == rev.id:
                    changed_rev = True
                    if rev.previous_revision_id:
                        script.current_revision = rev.previous_revision_id
                    else:
                        first_rev: ScriptRevision = session.scalars(
                            select(ScriptRevision).where(
                                ScriptRevision.script_id == script.id,
                                ScriptRevision.revision == 1,
                            )
                        ).one()
                        script.current_revision = first_rev.id

                # Update children to point to deleted revision's parent
                # This prevents breaking the tree when deleting middle nodes
                children = session.scalars(
                    select(ScriptRevision).where(
                        ScriptRevision.previous_revision_id == rev.id
                    )
                ).all()
                for child in children:
                    child.previous_revision_id = rev.previous_revision_id

                session.delete(rev)

                # Delete the compiled script file if there is one
                compiled_script: CompiledScript = session.get(CompiledScript, rev_id)
                if compiled_script:
                    try:
                        os.remove(compiled_script.data_path)
                    except OSError:
                        get_logger().exception("Failed to remove compiled script file")
                    session.delete(compiled_script)

                session.commit()

                if changed_rev:
                    await _close_replaced_room(
                        self.application, script.current_revision
                    )

                self.set_status(200)
                await self.finish({"message": "Successfully deleted script revision"})
                if changed_rev:
                    await self.application.ws_send_to_all(
                        "NOOP", "SCRIPT_REVISION_CHANGED", {}
                    )
                else:
                    await self.application.ws_send_to_all(
                        "NOOP", "GET_SCRIPT_REVISIONS", {}
                    )
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})


@ApiRoute("show/script/revisions/current", ApiVersion.V1)
class ScriptCurrentRevisionController(BaseAPIController):
    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()

                if script:
                    self.set_status(200)
                    self.finish(
                        {
                            "current_revision": script.current_revision,
                        }
                    )
                else:
                    self.set_status(404)
                    self.finish({"message": ERROR_SCRIPT_NOT_FOUND})
            else:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def post(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)
                data = escape.json_decode(self.request.body)

                script: Script = session.scalars(
                    select(Script).where(Script.show_id == show.id)
                ).first()
                if not script:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCRIPT_NOT_FOUND})
                    return

                new_rev_id: int = data.get("new_rev_id", None)
                if not new_rev_id:
                    self.set_status(400)
                    await self.finish({"message": "New revision missing"})
                    return

                new_rev: ScriptRevision = session.get(ScriptRevision, new_rev_id)
                if not new_rev:
                    self.set_status(404)
                    await self.finish({"message": "New revision not found"})
                    return

                if new_rev.script_id != script.id:
                    self.set_status(400)
                    await self.finish(
                        {"message": "New revision is not for the current script"}
                    )
                    return

                if _revision_is_locked(
                    session, self.application, script.current_revision
                ):
                    self.set_status(409)
                    await self.finish({"message": ERROR_ROOM_OPEN_LOAD})
                    return

                if _script_lock_held(session):
                    self.set_status(409)
                    await self.finish({"message": ERROR_REVISION_CHANGE_LOCKED})
                    return

                script.current_revision = new_rev.id
                session.commit()

                await _close_replaced_room(self.application, new_rev.id)

                # If there isn't a compiled script or there is one but it was last updated
                # before the revision was updated, then create a compiled script
                compiled_script: CompiledScript = session.get(
                    CompiledScript, new_rev.id
                )
                if compiled_script:
                    if compiled_script.updated_at < new_rev.edited_at:
                        await CompiledScript.compile_script(
                            self.application, new_rev.id
                        )
                else:
                    await CompiledScript.compile_script(self.application, new_rev.id)

                self.set_status(200)
                await self.finish({"message": "Successfully changed script revision"})
                await self.application.ws_send_to_all(
                    "NOOP", "SCRIPT_REVISION_CHANGED", {}
                )
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
