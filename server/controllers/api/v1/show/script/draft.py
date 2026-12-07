from sqlalchemy import select

from controllers.api.constants import ERROR_SCRIPT_NOT_FOUND, ERROR_SHOW_NOT_FOUND
from digi_server.logger import get_logger
from models.script import Script
from models.show import Show
from rbac.role import Role
from services.script_draft_status import get_draft_status
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import requires_show


@ApiRoute("show/script/draft", ApiVersion.V1)
class ScriptDraftController(BaseAPIController):
    @requires_show
    async def delete(self):
        """Discard the current script draft.

        Deletes the draft file and DB record, then closes the room so all
        connected clients receive ROOM_CLOSED and revert to the saved
        script.
        """
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if not show:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return

            script = session.scalars(
                select(Script).where(Script.show_id == show.id)
            ).first()
            if not script:
                self.set_status(404)
                await self.finish({"message": ERROR_SCRIPT_NOT_FOUND})
                return

            self.requires_role(script, Role.WRITE)

        room_manager = getattr(self.application, "room_manager", None)
        if room_manager:
            try:
                await room_manager.discard_active_room()
            except Exception:
                get_logger().exception("Failed to discard active script draft")
                self.set_status(500)
                await self.finish({"message": "Failed to discard draft"})
                return

        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_CONFIG_STATUS", {})
        await self.application.ws_send_to_all("NOOP", "GET_SCRIPT_REVISIONS", {})

        self.set_status(200)
        await self.finish({"message": "Draft discarded"})


@ApiRoute("show/script/draft_status", ApiVersion.V1)
class ScriptDraftStatusController(BaseAPIController):
    @requires_show
    def get(self):
        """Return whether the script has an active draft on any revision.

        The body is ``{state: "none" | "editing" | "draft", revision_ids: [...]}``
        (see :func:`services.script_draft_status.get_draft_status`). Changes are
        pushed as the ``GET_SCRIPT_DRAFT_STATUS`` websocket action, with the same
        body as its data.
        """
        with self.make_session() as session:
            show = session.get(Show, self.get_current_show()["id"])
            if not show:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
            status = get_draft_status(session, show)
        self.set_status(200)
        self.finish(status)
