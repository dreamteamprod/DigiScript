from datetime import UTC, datetime

from dateutil import parser
from sqlalchemy import select
from sqlalchemy.orm import Session
from tornado import escape

from controllers.api.constants import (
    ERROR_ID_MISSING,
    ERROR_INVALID_ID,
    ERROR_LIVE_SESSION,
    ERROR_SHOW_NOT_FOUND,
)
from digi_server.logger import get_logger
from models.script import Script, ScriptRevision
from models.show import Act, Show, ShowScriptType
from rbac.role import Role
from schemas.schemas import ShowSchema
from utils.show.chain import get_in_show, parse_optional_id
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import (
    api_authenticated,
    no_live_session,
    require_admin,
    requires_show,
)


def _parse_show_date(value, label: str) -> tuple[datetime | None, str | None]:
    """Parse a date field from a new-show payload.

    :returns: ``(date, None)`` on success, ``(None, error message)`` otherwise.
    """
    if not value:
        return None, f"{label} date missing"
    try:
        return parser.parse(value), None
    except Exception:
        return None, f"Unable to parse {label.lower()} date value"


def _parse_new_show(data: dict):
    """Validate a new-show payload.

    Checks fields in the order the API reports them: name, start, end, date order,
    script mode.

    :returns: ``((name, start_date, end_date, script_mode), None)`` on success, or
        ``(None, error message)`` for the first problem found.
    """
    show_name = data.get("name", None)
    if not show_name:
        return None, "Show name missing"

    start_date, error = _parse_show_date(data.get("start", None), "Start")
    if error:
        return None, error
    end_date, error = _parse_show_date(data.get("end", None), "End")
    if error:
        return None, error
    if start_date > end_date:
        return None, "Start date must be before or the same as the end date"

    script_mode_value = data.get("script_mode", None)
    if not script_mode_value:
        return None, "Script mode missing"
    try:
        script_mode = ShowScriptType(int(script_mode_value))
    except (ValueError, KeyError):
        return None, "Invalid script mode value"

    return (show_name, start_date, end_date, script_mode), None


@ApiRoute("show", ApiVersion.V1)
class ShowController(BaseAPIController):
    @staticmethod
    def _new_first_act_error(session: Session, act_id: int, show_id: int) -> str | None:
        """
        Check that an act can become the show's first act.

        :param session: Database session
        :param act_id: ID of the act
        :param show_id: ID of the show
        :returns: Why it can't, or None if it can
        """
        act = get_in_show(session, Act, act_id, show_id)
        if not act:
            return "First act not found"
        if act.previous_act_id:
            return "First act cannot already have a previous act"
        return None

    @api_authenticated
    @require_admin
    async def post(self):
        """
        Create a new show
        """
        data = escape.json_decode(self.request.body)
        get_logger().debug(f"New show data posted: {data}")

        show_fields, error = _parse_new_show(data)
        if error:
            self.set_status(400)
            self.write({"message": error})
            return
        show_name, start_date, end_date, script_mode = show_fields

        # Checked before anything is created, so that trying again can't make a
        # duplicate
        should_load = self.get_query_argument("load", default="false").lower() == "true"
        room_manager = getattr(self.application, "room_manager", None)
        # Includes edits in the room which aren't checkpointed yet
        if should_load and room_manager and await room_manager.has_unsaved_changes():
            self.set_status(409)
            await self.finish(
                {"message": "Cannot change show while a script draft is active"}
            )
            return

        with self.make_session() as session:
            # Read here, as a session may have started during the wait above
            current_show = self.get_current_show()
            if should_load and current_show:
                loaded = session.get(Show, current_show["id"])
                if loaded and loaded.current_session_id:
                    self.set_status(409)
                    await self.finish({"message": ERROR_LIVE_SESSION})
                    return

            now_time = datetime.now(UTC)
            show = Show(
                name=show_name,
                start_date=start_date,
                end_date=end_date,
                script_mode=script_mode,
                created_at=now_time,
                edited_at=now_time,
            )
            session.add(show)
            session.flush()

            # Configure the new script for this show
            script = Script(show_id=show.id)
            session.add(script)
            session.flush()

            # Auto insert the first script revision
            script_revision = ScriptRevision(
                script_id=script.id,
                revision=1,
                created_at=now_time,
                edited_at=now_time,
                description="Initial script revision",
            )
            session.add(script_revision)
            session.flush()

            # Update the script to point to the new revision
            script.current_revision = script_revision.id

            session.commit()

            if should_load:
                await self.application.digi_settings.set("current_show", show.id)

        self.set_status(200)
        self.write({"message": "Successfully created show"})

    @requires_show
    def get(self):
        current_show = self.get_current_show()

        show_id = current_show["id"]
        show_schema = ShowSchema()
        show = None

        if show_id:
            with self.make_session() as session:
                show = session.get(Show, show_id)
                if show:
                    show = show_schema.dump(show)

        if show:
            self.set_status(200)
            self.write(show)
        else:
            self.set_status(404)
            self.write({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def patch(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)
                data = escape.json_decode(self.request.body)

                try:
                    first_act_id = parse_optional_id(data.get("first_act_id"))
                except ValueError:
                    self.set_status(400)
                    self.write({"message": ERROR_INVALID_ID})
                    return
                # Only a new choice is checked, as the client always sends the
                # stored one, which must not block editing the other fields
                if first_act_id and first_act_id != show.first_act_id:
                    error = self._new_first_act_error(session, first_act_id, show.id)
                    if error:
                        self.set_status(400)
                        self.write({"message": error})
                        return

                # Name
                show_name = data.get("name", None)
                if not show_name:
                    self.set_status(400)
                    self.write({"message": "Show name missing"})
                    return

                # Start date
                start_date = data.get("start_date", None)
                if not start_date:
                    self.set_status(400)
                    self.write({"message": "Start date missing"})
                    return
                try:
                    start_date = parser.parse(start_date)
                    if not start_date:
                        raise Exception
                except BaseException:
                    self.set_status(400)
                    self.write({"message": "Unable to parse start date value"})
                    return

                # End date
                end_date = data.get("end_date", None)
                if not end_date:
                    self.set_status(400)
                    self.write({"message": "End date missing"})
                    return
                try:
                    end_date = parser.parse(end_date)
                    if not end_date:
                        raise Exception
                except BaseException:
                    self.set_status(400)
                    self.write({"message": "Unable to parse end date value"})
                    return

                if start_date > end_date or end_date < start_date:
                    self.set_status(400)
                    self.write(
                        {
                            "message": "Start date must be before or the same as the end date"
                        }
                    )
                    return
                # Nothing is assigned before this point, as leaving the session saves
                # whatever has already changed
                show.name = show_name
                show.start_date = start_date
                show.end_date = end_date

                # First act
                show.first_act_id = first_act_id

                show.edited_at = datetime.now(UTC)
                session.commit()

                self.set_status(200)
                await self.finish({"message": "Successfully updated act"})

                await self.application.ws_send_to_all("NOOP", "GET_SHOW_DETAILS", {})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @api_authenticated
    @require_admin
    @requires_show
    @no_live_session
    async def delete(self):
        """
        Deletes a show. This is a destructive action and will delete all associated data including scripts, script revisions, acts, cues, etc. Use with caution.
        """
        show_id_str = self.get_argument("id", None)
        if not show_id_str:
            self.set_status(400)
            await self.finish({"message": ERROR_ID_MISSING})
            return

        try:
            show_id = int(show_id_str)
        except ValueError:
            self.set_status(400)
            await self.finish({"message": ERROR_INVALID_ID})
            return

        current_show = self.get_current_show()
        current_show_id = current_show["id"]
        if show_id == current_show_id:
            self.set_status(400)
            await self.finish({"message": "Cannot delete the currently loaded show"})
            return

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                # Break circular FKs before cascade: shows.current_session_id → showsession,
                # and script.current_revision → script_revisions.
                show.current_session_id = None
                for script in show.scripts:
                    script.current_revision = None
                session.flush()
                with session.no_autoflush:
                    session.delete(show)
                session.commit()

                self.set_status(200)
                await self.application.ws_send_to_all("NOOP", "GET_SHOW_DETAILS", {})
                await self.finish({"message": "Successfully deleted show"})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})


@ApiRoute("show/script_modes", ApiVersion.V1)
class ShowScriptModesController(BaseAPIController):
    async def get(self):
        self.set_status(200)
        await self.finish(
            {
                "script_modes": [
                    {"text": mode.name, "value": mode.value} for mode in ShowScriptType
                ]
            }
        )


@ApiRoute("shows", ApiVersion.V1)
class ShowsController(BaseAPIController):
    def get(self):
        shows = []
        show_schema = ShowSchema()
        with self.make_session() as session:
            shows = session.scalars(select(Show)).all()
            shows = [show_schema.dump(s) for s in shows]

        self.set_status(200)
        self.write({"shows": shows})
