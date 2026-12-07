"""Running order endpoints: read the order, and save a whole new order atomically."""

from typing import Any, Dict, List, Optional

from tornado import escape

from controllers.api.constants import ERROR_SHOW_NOT_FOUND
from models.show import Show
from rbac.role import Role
from services.running_order_service import (
    ChangeRefused,
    DraftBlocked,
    build_order_payload,
    check_script_draft,
    commit_order,
    load_script_context,
    load_snapshot,
    notify_order_changed,
)
from utils.show.running_order import (
    KIND_CHANGE_OF_ACT,
    KIND_OTHER_REVISION,
    KIND_SCRIPT_ORDER,
    OrderedAct,
    OrderStructureError,
    check_structure,
    order_token,
    to_ordered,
    validate_change,
    walk_order,
)
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import no_live_session, requires_show


REASON_STALE = "stale"
REASON_MALFORMED = "malformed"
REASON_DRAFT = "draft"

_VIOLATION_MESSAGES = {
    KIND_SCRIPT_ORDER: "The running order has to match the script",
    KIND_CHANGE_OF_ACT: "A scene with script lines cannot move to another act",
    KIND_OTHER_REVISION: "The running order has to match every script revision",
}


def violations_response(violations) -> Dict[str, Any]:
    """Build the 409 body for a refused change from its violations."""
    primary = violations[0]
    return {
        "message": _VIOLATION_MESSAGES.get(primary.kind, "The change is not allowed"),
        "reason": primary.kind,
        "details": primary.to_dict(),
        "violations": [v.to_dict() for v in violations],
    }


async def respond_refused(controller, error: Exception) -> None:
    """
    Answer a request whose order change was refused.

    :param controller: The request handler
    :param error: A :class:`ChangeRefused` (rule breach) or :class:`DraftBlocked`
    """
    controller.set_status(409)
    if isinstance(error, ChangeRefused):
        await controller.finish(violations_response(error.violations))
    elif isinstance(error, DraftBlocked):
        await controller.finish(
            {
                "message": "The script has an active draft",
                "reason": REASON_DRAFT,
                "details": error.details,
            }
        )
    else:
        raise error


def parse_ordered_acts(data: Any) -> List[OrderedAct]:
    """
    Parse the ``acts`` list of a PUT body.

    :param data: ``[{"id": int, "scenes": [int, ...]}, ...]``
    :returns: The structure
    :raises OrderStructureError: if the shape is wrong
    """
    if not isinstance(data, list):
        raise OrderStructureError("acts must be a list")
    result: List[OrderedAct] = []
    for entry in data:
        if (
            not isinstance(entry, dict)
            or not _is_id(entry.get("id"))
            or not isinstance(entry.get("scenes"), list)
            or not all(_is_id(s) for s in entry["scenes"])
        ):
            raise OrderStructureError(
                "Each act must be an object with a whole number id and a list of "
                "scene ids"
            )
        result.append(OrderedAct(entry["id"], list(entry["scenes"])))
    return result


def _is_id(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@ApiRoute("show/order", ApiVersion.V1)
class RunningOrderController(BaseAPIController):
    @requires_show
    def get(self):
        """
        Return the running order.

        The body is ``{acts: [{id, scenes: [id]}], not_in_order: {acts: [id],
        scenes: [id]}, token, disagreements: [...]}``.
        """
        show_id = self.get_current_show()["id"]
        with self.make_session() as session:
            show = session.get(Show, show_id)
            if not show:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
            snapshot = load_snapshot(session, show)
            payload = build_order_payload(
                snapshot, walk_order(snapshot), load_script_context(session, show)
            )
        self.set_status(200)
        self.finish(payload)

    @requires_show
    @no_live_session
    async def put(self):
        """
        Replace the whole running order, all or nothing.

        Body: ``{token, acts: [{id, scenes: [id]}]}``. Items that are currently not in
        the order may be left out and then stay out. A refused change alters nothing.
        """
        show_id = self.get_current_show()["id"]
        with self.make_session() as session:
            show = session.get(Show, show_id)
            if not show:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
            self.requires_role(show, Role.WRITE)

            try:
                data = escape.json_decode(self.request.body)
            except ValueError:
                data = None
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("token"), str)
                or "acts" not in data
            ):
                await self._malformed("The body must be {token, acts}")
                return

            snapshot = load_snapshot(session, show)
            context = load_script_context(session, show)
            current = walk_order(snapshot)

            if data["token"] != order_token(snapshot):
                self.set_status(409)
                await self.finish(
                    {
                        "message": "Someone else changed the running order",
                        "reason": REASON_STALE,
                        "latest": build_order_payload(snapshot, current, context),
                    }
                )
                return

            try:
                ordered = parse_ordered_acts(data["acts"])
                check_structure(snapshot, ordered, current)
            except OrderStructureError as error:
                await self._malformed(error.message, error.details)
                return

            violations = validate_change(
                to_ordered(current),
                ordered,
                {sid: link.act_id for sid, link in snapshot.scenes.items()},
                context,
            )
            if violations:
                self.set_status(409)
                await self.finish(violations_response(violations))
                return

            blocking = check_script_draft(session, show)
            if blocking:
                self.set_status(409)
                await self.finish(
                    {
                        "message": "The script has an active draft",
                        "reason": REASON_DRAFT,
                        "details": blocking,
                    }
                )
                return

            removed = commit_order(session, show, snapshot, ordered)
            session.commit()

            new_snapshot = load_snapshot(session, show)
            payload = build_order_payload(
                new_snapshot,
                walk_order(new_snapshot),
                load_script_context(session, show),
            )

        payload["message"] = "Successfully updated running order"
        payload["removed_crew_assignments"] = removed
        self.set_status(200)
        await self.finish(payload)
        await notify_order_changed(self.application, removed)

    async def _malformed(self, message: str, details: Optional[dict] = None):
        self.set_status(400)
        await self.finish(
            {"message": message, "reason": REASON_MALFORMED, "details": details or {}}
        )
