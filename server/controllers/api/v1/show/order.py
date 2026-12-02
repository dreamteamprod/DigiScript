"""Running order endpoints: read the order, and save a whole new order atomically."""

from typing import Any, Dict, List, Optional, Tuple

from tornado import escape

from controllers.api.constants import ERROR_SHOW_NOT_FOUND
from models.show import Show
from rbac.role import Role
from services.running_order_service import (
    ChangeRefused,
    DraftBlocked,
    apply_validated_change,
    build_order_payload,
    check_script_draft,
    commit_order,
    load_script_context,
    load_snapshot,
)
from utils.show.running_order import (
    KIND_CHANGE_OF_ACT,
    KIND_OTHER_REVISION,
    KIND_SCRIPT_ORDER,
    NoCleanPosition,
    OrderedAct,
    OrderStructureError,
    PositionError,
    add_to_order,
    check_structure,
    order_token,
    suggest_clean_order,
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
REASON_INVALID_ITEM = "invalid_item"
REASON_NO_CLEAN_POSITION = "no_clean_position"

_VIOLATION_MESSAGES = {
    KIND_SCRIPT_ORDER: "The running order has to match the script",
    KIND_CHANGE_OF_ACT: "A scene with script lines cannot move to another act",
    KIND_OTHER_REVISION: "The running order has to match every script revision",
}


async def notify_order_changed(application, removed_assignments=()) -> None:
    """
    Tell connected clients that the running order changed.

    :param application: The Tornado application
    :param removed_assignments: Crew assignments removed by the change; if any, the
        crew assignment list is refreshed too
    """
    for action in (
        "GET_ACT_LIST",
        "GET_SCENE_LIST",
        "GET_RUNNING_ORDER",
        "GET_SHOW_DETAILS",
    ):
        await application.ws_send_to_all("NOOP", action, {})
    if removed_assignments:
        await application.ws_send_to_all("NOOP", "GET_CREW_ASSIGNMENTS", {})


def parse_position(
    data: Dict[str, Any], after_key: str
) -> Tuple[Optional[int], Optional[int]]:
    """
    Read the optional insert position from a request body.

    :param data: The decoded JSON body
    :param after_key: ``after_act_id`` or ``after_scene_id``
    :returns: ``(index, after_id)``; both ``None`` means "at the end"
    :raises ValueError: if a value is not a whole number
    """
    values = []
    for key in ("index", after_key):
        value = data.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int)
        ):
            raise ValueError(f"{key} must be a whole number")
        values.append(value)
    return values[0], values[1]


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


@ApiRoute("show/order/suggestion", ApiVersion.V1)
class SuggestedRunningOrderController(BaseAPIController):
    @requires_show
    def get(self):
        """
        Return a complete proposed order for a show with items left out of the order.

        Nothing is saved. When a clean order exists the body is ``{acts: [{id, status,
        page, scenes: [{id, status, page}]}], token}``; ``status`` is ``in_order``,
        ``moved``, ``added_script`` or ``added_created``. Send the ids back with the
        token to ``PUT /api/v1/show/order`` to save it. A suggestion never contains a
        disagreement with the script: when none exists the body is ``{token,
        suggestion: null, reason: "no_clean_order", conflicts: [...]}``.
        """
        show_id = self.get_current_show()["id"]
        with self.make_session() as session:
            show = session.get(Show, show_id)
            if not show:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
            snapshot = load_snapshot(session, show)
            payload = suggest_clean_order(
                snapshot, load_script_context(session, show)
            ).to_payload()
            payload["token"] = order_token(snapshot)
        self.set_status(200)
        self.finish(payload)


@ApiRoute("show/order/add", ApiVersion.V1)
class AddToRunningOrderController(BaseAPIController):
    @requires_show
    @no_live_session
    async def post(self):
        """
        Put one item that is not in the running order into it.

        Body: ``{token, act_id}`` or ``{token, scene_id}``. The item goes before the
        first item the script places after it, otherwise at the end (an act brings its
        scenes; a scene needs its act in the order). If that position would create a
        disagreement with the script the nearest clean position is used; if there is
        none the answer is 409 ``no_clean_position`` and nothing changes. The other
        answers are those of ``PUT /api/v1/show/order``.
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
            act_id = data.get("act_id") if isinstance(data, dict) else None
            scene_id = data.get("scene_id") if isinstance(data, dict) else None
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("token"), str)
                or (act_id is None) == (scene_id is None)
                or not all(_is_id(v) for v in (act_id, scene_id) if v is not None)
            ):
                self.set_status(400)
                await self.finish(
                    {
                        "message": "The body must be {token, act_id} or "
                        "{token, scene_id}",
                        "reason": REASON_MALFORMED,
                        "details": {},
                    }
                )
                return

            snapshot = load_snapshot(session, show)
            context = load_script_context(session, show)
            if data["token"] != order_token(snapshot):
                self.set_status(409)
                await self.finish(
                    {
                        "message": "Someone else changed the running order",
                        "reason": REASON_STALE,
                        "latest": build_order_payload(
                            snapshot, walk_order(snapshot), context
                        ),
                    }
                )
                return

            try:
                ordered = add_to_order(snapshot, context, act_id, scene_id)
            except PositionError as error:
                self.set_status(400)
                await self.finish(
                    {
                        "message": str(error),
                        "reason": REASON_INVALID_ITEM,
                        "details": {},
                    }
                )
                return
            except NoCleanPosition:
                self.set_status(409)
                await self.finish(
                    {
                        "message": "No position avoids disagreeing with the script",
                        "reason": REASON_NO_CLEAN_POSITION,
                        "details": {},
                    }
                )
                return

            try:
                removed = apply_validated_change(session, show, snapshot, ordered)
            except (ChangeRefused, DraftBlocked) as error:
                await respond_refused(self, error)
                return
            session.commit()

            new_snapshot = load_snapshot(session, show)
            payload = build_order_payload(
                new_snapshot,
                walk_order(new_snapshot),
                load_script_context(session, show),
            )

        payload["message"] = "Successfully added to the running order"
        payload["removed_crew_assignments"] = removed
        self.set_status(200)
        await self.finish(payload)
        await notify_order_changed(self.application, removed)
