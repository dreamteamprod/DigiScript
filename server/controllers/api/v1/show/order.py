"""Running order endpoints: read the order, and save a whole new order atomically."""

from functools import partial
from typing import Any, Dict, List, Optional, Tuple

from tornado import escape
from tornado.ioloop import IOLoop

# Imported for its side effect too: it registers the script draft check in
# ``DRAFT_CHECKS`` before any order change can be made.
import services.script_draft_status  # noqa: F401
from controllers.api.constants import (
    ERROR_ACT_NOT_FOUND,
    ERROR_ID_MISSING,
    ERROR_INVALID_ID,
    ERROR_SCENE_NOT_FOUND,
    ERROR_SHOW_NOT_FOUND,
)
from controllers.api.v1.show.cues import CUE_EVENT_CHANNEL
from digi_server.logger import get_logger
from models.script import CompiledScript
from models.show import Act, Scene, Show
from rbac.role import Role
from services.delete_impact_service import (
    KIND_ACT,
    KIND_SCENE,
    BrokenLineList,
    build_impact,
    delete_interval_records,
    delete_script_lines,
    plan_delete,
)
from services.order_counts_service import build_stats_payload
from services.running_order_service import (
    ChangeRefused,
    DraftBlocked,
    apply_validated_change,
    build_order_payload,
    check_script_draft,
    current_token,
    get_order_payload,
    is_whole_number,
    load_script_context,
    load_snapshot,
    notify_order_changed,
)
from utils.show.running_order import (
    KIND_CHANGE_OF_ACT,
    KIND_OTHER_REVISION,
    KIND_SCRIPT_ORDER,
    REASON_NO_CLEAN_POSITION,
    NoCleanPosition,
    OrderedAct,
    OrderStructureError,
    PositionError,
    Violation,
    add_to_order,
    check_structure,
    order_token,
    suggest_clean_order,
    walk_order,
)
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import no_live_session, requires_show


REASON_STALE = "stale"
REASON_MALFORMED = "malformed"
REASON_DRAFT = "draft"
REASON_INVALID_ITEM = "invalid_item"

_VIOLATION_MESSAGES = {
    KIND_SCRIPT_ORDER: "The running order has to match the script",
    KIND_CHANGE_OF_ACT: "A scene with script lines cannot move to another act",
    KIND_OTHER_REVISION: (
        "The running order has to match the script revisions that have lines in "
        "both scenes"
    ),
}


def violations_response(violations: List[Violation]) -> Dict[str, Any]:
    """
    Build the 409 body for a refused change from its violations.

    :param violations: The violations, at least one; the first is the primary reason
    :returns: ``{message, reason, details, violations}``
    :raises ValueError: if *violations* is empty
    """
    if not violations:
        raise ValueError("A refused change needs at least one violation")
    primary = violations[0]
    return {
        "message": _VIOLATION_MESSAGES[primary.kind],
        "reason": primary.kind,
        "details": primary.to_dict(),
        "violations": [v.to_dict() for v in violations],
    }


async def respond_refused(
    controller: BaseAPIController, error: ChangeRefused | DraftBlocked
) -> None:
    """
    Answer a request whose order change was refused.

    :param controller: The request handler
    :param error: A :class:`ChangeRefused` (rule breach) or :class:`DraftBlocked`
    """
    controller.set_status(409)
    if isinstance(error, ChangeRefused):
        await controller.finish(violations_response(error.violations))
    else:
        await controller.finish(
            {
                "message": "The script has an active draft",
                "reason": REASON_DRAFT,
                "details": error.details,
            }
        )


async def respond_malformed(
    controller: BaseAPIController, message: str, details: Optional[dict] = None
) -> None:
    """Answer 400 ``{message, reason: "malformed", details}``."""
    controller.set_status(400)
    await controller.finish(
        {"message": message, "reason": REASON_MALFORMED, "details": details or {}}
    )


async def respond_stale(controller: BaseAPIController, latest: Dict[str, Any]) -> None:
    """Answer 409 ``{message, reason: "stale", latest}`` with the current order."""
    controller.set_status(409)
    await controller.finish(
        {
            "message": "Someone else changed the running order",
            "reason": REASON_STALE,
            "latest": latest,
        }
    )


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
            or not is_whole_number(entry.get("id"))
            or not isinstance(entry.get("scenes"), list)
            or not all(is_whole_number(s) for s in entry["scenes"])
        ):
            raise OrderStructureError(
                "Each act must be an object with a whole number id and a list of "
                "scene ids"
            )
        result.append(OrderedAct(entry["id"], list(entry["scenes"])))
    return result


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
            payload = get_order_payload(session, show)
        self.set_status(200)
        self.finish(payload)

    @requires_show
    @no_live_session
    async def put(self):
        """
        Replace the whole running order, all or nothing.

        Body: ``{token, acts: [{id, scenes: [id]}]}``. Every item that is in the order
        must be listed. Items that are not in the order may be left out, and then stay
        out; listing one puts it into the order at that position.

        Answers (a refused change alters nothing and notifies no one):

        * 200: the ``GET`` payload of the new order, plus ``message`` and
          ``removed_crew_assignments``;
        * 400 ``malformed``: the body is not ``{token, acts}``, or ``acts`` lists an
          unknown or duplicate id, or leaves out an item that is in the order;
        * 409 ``stale`` (with ``latest``): the token is not the current one;
        * 409 ``script_order`` / ``change_of_act`` / ``other_revision``: the change
          breaks the script-order rules;
        * 409 ``draft``: the script has an active draft;
        * 409 (live session) and 403 (no write access) as for every write.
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
                await respond_malformed(self, "The body must be {token, acts}")
                return

            snapshot = load_snapshot(session, show)
            context = load_script_context(session, show)
            current = walk_order(snapshot)

            if data["token"] != order_token(snapshot):
                await respond_stale(
                    self, build_order_payload(snapshot, current, context)
                )
                return

            try:
                ordered = parse_ordered_acts(data["acts"])
                check_structure(snapshot, ordered, current)
            except OrderStructureError as error:
                await respond_malformed(self, error.message, error.details)
                return

            try:
                removed = apply_validated_change(
                    session, show, snapshot, ordered, context=context
                )
            except (ChangeRefused, DraftBlocked) as error:
                session.rollback()
                await respond_refused(self, error)
                return
            session.commit()
            payload = get_order_payload(session, show)

        payload["message"] = "Successfully updated running order"
        payload["removed_crew_assignments"] = removed
        self.set_status(200)
        await self.finish(payload)
        await notify_order_changed(self.application, removed)


@ApiRoute("show/order/suggestion", ApiVersion.V1)
class SuggestedRunningOrderController(BaseAPIController):
    @requires_show
    def get(self):
        """
        Return a complete proposed order for the show, without saving anything.

        Any show can ask: items left out of the order are brought in, and items in the
        script are put into their required order. When a clean order exists the body is
        ``{acts: [{id, status, page, scenes: [{id, status, page}]}], token}``;
        ``status`` is ``in_order``, ``moved``, ``added_script`` or ``added_created``.
        Send the ids back with the token to ``PUT /api/v1/show/order`` to save it.

        A suggestion never disagrees with the script. When no order can avoid every
        disagreement the body is ``{token, suggestion: null, reason: "no_clean_order",
        conflicts: [...]}`` instead.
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


def _parse_add_body(data: Any) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """Return ``(act_id, scene_id)`` from an add body, or ``None`` if it is malformed."""
    if not isinstance(data, dict) or not isinstance(data.get("token"), str):
        return None
    act_id, scene_id = data.get("act_id"), data.get("scene_id")
    if (act_id is None) == (scene_id is None):
        return None
    if not is_whole_number(act_id if act_id is not None else scene_id):
        return None
    return act_id, scene_id


@ApiRoute("show/order/add", ApiVersion.V1)
class AddToRunningOrderController(BaseAPIController):
    @requires_show
    @no_live_session
    async def post(self):
        """
        Put one item that is not in the running order into it.

        Body: ``{token, act_id}`` or ``{token, scene_id}``. The item goes before the
        first item the script places after it, otherwise at the end (an act brings its
        scenes; a scene needs its act in the order).

        Answers (a refused change alters nothing):

        * 200: as for ``PUT /api/v1/show/order``;
        * 409 ``no_clean_position`` with ``details: {conflicts}``: that position would
          create a disagreement with the script (no other position could avoid it);
        * 400 ``invalid_item``: the item is unknown or already in the order, or the
          scene's act is not in the order;
        * the other answers are those of ``PUT /api/v1/show/order``.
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
            item = _parse_add_body(data)
            if item is None:
                await respond_malformed(
                    self, "The body must be {token, act_id} or {token, scene_id}"
                )
                return

            snapshot = load_snapshot(session, show)
            context = load_script_context(session, show)
            if data["token"] != order_token(snapshot):
                await respond_stale(
                    self, build_order_payload(snapshot, walk_order(snapshot), context)
                )
                return

            try:
                ordered = add_to_order(snapshot, context, *item)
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
            except NoCleanPosition as error:
                self.set_status(409)
                await self.finish(
                    {
                        "message": str(error),
                        "reason": REASON_NO_CLEAN_POSITION,
                        "details": {"conflicts": error.conflicts},
                    }
                )
                return

            try:
                removed = apply_validated_change(
                    session, show, snapshot, ordered, context=context
                )
            except (ChangeRefused, DraftBlocked) as error:
                session.rollback()
                await respond_refused(self, error)
                return
            session.commit()
            payload = get_order_payload(session, show)

        payload["message"] = "Successfully added to the running order"
        payload["removed_crew_assignments"] = removed
        self.set_status(200)
        await self.finish(payload)
        await notify_order_changed(self.application, removed)


@ApiRoute("show/order/stats", ApiVersion.V1)
class RunningOrderStatsController(BaseAPIController):
    @requires_show
    def get(self):
        """
        Return the counts shown on the Acts & Scenes page.

        Read-only, allowed during a live session. The body is ``{current_revision_id,
        revisions: [{id, revision, description, current}], scenes: [{id, act_id,
        revisions: [{revision_id, revision, current, lines, first_page, last_page,
        cues}], allocations: {mics, props, scenery, crew}}], acts: [{id,
        interval_records}]}``. ``revisions`` lists the current revision first, then
        the others, newest first; a scene lists only the revisions that have lines in
        it. Lines include cut lines and every line type.
        """
        show_id = self.get_current_show()["id"]
        with self.make_session() as session:
            show = session.get(Show, show_id)
            if not show:
                self.set_status(404)
                self.finish({"message": ERROR_SHOW_NOT_FOUND})
                return
            snapshot = load_snapshot(session, show)
            payload = build_stats_payload(
                session,
                show,
                sorted(
                    (scene_id, link.act_id)
                    for scene_id, link in snapshot.scenes.items()
                ),
                sorted(snapshot.acts),
            )
        self.set_status(200)
        self.finish(payload)


# =============================================================================
# Delete impact and delete, shared by the act and scene endpoints
# =============================================================================

REASON_IMPACT_CHANGED = "impact_changed"
REASON_BROKEN_SCRIPT = "broken_script"

_DELETE_KINDS = {
    KIND_ACT: (Act, ERROR_ACT_NOT_FOUND, "act"),
    KIND_SCENE: (Scene, ERROR_SCENE_NOT_FOUND, "scene"),
}


def _parse_item_id(controller) -> Optional[int]:
    """Read the ``id`` query argument; answers 400 and returns ``None`` if bad."""
    raw = controller.get_argument("id", None)
    if not raw:
        controller.set_status(400)
        controller.finish({"message": ERROR_ID_MISSING})
        return None
    try:
        return int(raw)
    except ValueError:
        controller.set_status(400)
        controller.finish({"message": ERROR_INVALID_ID})
        return None


def _find_item(controller, session, show: Show, kind: str, item_id: int):
    """Return the act or scene of *show*; answers 404 and returns ``None`` if not."""
    model, not_found, _ = _DELETE_KINDS[kind]
    entry = session.get(model, item_id)
    if entry is None or entry.show_id != show.id:
        controller.set_status(404)
        controller.finish({"message": not_found})
        return None
    return entry


def get_delete_impact(controller, kind: str) -> None:
    """
    Answer ``GET show/act/impact?id=`` or ``GET show/scene/impact?id=``.

    :param controller: The request handler
    :param kind: ``act`` or ``scene``
    """
    show_id = controller.get_current_show()["id"]
    with controller.make_session() as session:
        show = session.get(Show, show_id)
        if not show:
            controller.set_status(404)
            controller.finish({"message": ERROR_SHOW_NOT_FOUND})
            return
        item_id = _parse_item_id(controller)
        if item_id is None:
            return
        if _find_item(controller, session, show, kind, item_id) is None:
            return
        impact = build_impact(session, show, plan_delete(session, show, kind, item_id))
        impact["draft"] = check_script_draft(session, show)
    controller.set_status(200)
    controller.finish(impact)


async def delete_item(controller, kind: str) -> None:
    """
    Answer ``DELETE show/act?id=[&fingerprint=]`` or ``DELETE show/scene?id=...``.

    In one transaction: joins the running order up (promoting the next first act or
    scene), removes the crew assignments the delete strands on other scenes, deletes
    the item's script lines from every revision (with cue placements, cuts and line
    parts), its allocations and crew assignments, an act's scenes and past interval
    records, and the item. A draft answers 409 ``draft``; a ``fingerprint`` that no
    longer matches the impact answers 409 ``impact_changed`` with the new impact.
    Leaving ``fingerprint`` out skips that check (older clients). A refused or failed
    delete changes nothing.

    :param controller: The request handler
    :param kind: ``act`` or ``scene``
    """
    model, _, noun = _DELETE_KINDS[kind]
    show_id = controller.get_current_show()["id"]
    with controller.make_session() as session:
        show = session.get(Show, show_id)
        if not show:
            controller.set_status(404)
            await controller.finish({"message": ERROR_SHOW_NOT_FOUND})
            return
        controller.requires_role(show, Role.WRITE)
        item_id = _parse_item_id(controller)
        if item_id is None:
            return
        if _find_item(controller, session, show, kind, item_id) is None:
            return

        blocking = check_script_draft(session, show)
        if blocking is not None:
            # make_session commits on a normal exit, so every refusal rolls back.
            session.rollback()
            await respond_refused(controller, DraftBlocked(blocking))
            return

        plan = plan_delete(session, show, kind, item_id)
        impact = build_impact(session, show, plan)
        expected = controller.get_argument("fingerprint", None)
        if expected is not None and expected != impact["fingerprint"]:
            session.rollback()
            impact["draft"] = None
            controller.set_status(409)
            await controller.finish(
                {
                    "message": f"What deleting this {noun} removes has changed",
                    "reason": REASON_IMPACT_CHANGED,
                    "impact": impact,
                }
            )
            return

        try:
            removed = apply_validated_change(
                session,
                show,
                plan.snapshot,
                plan.ordered,
                removed_acts=plan.removed_acts,
                removed_scenes=[] if kind == KIND_ACT else [item_id],
            )
        except (ChangeRefused, DraftBlocked) as error:
            session.rollback()
            await respond_refused(controller, error)
            return

        try:
            deleted_lines = delete_script_lines(
                session, plan.removed_scenes, plan.line_act_ids
            )
        except BrokenLineList as error:
            session.rollback()
            get_logger().error(f"Cannot delete {noun} {item_id}: {error}")
            revisions = ", ".join(str(r) for r in error.revision_ids)
            controller.set_status(409)
            await controller.finish(
                {
                    "message": f"The script's line order needs repair before this "
                    f"{noun} can be deleted (script revision id {revisions})",
                    "reason": REASON_BROKEN_SCRIPT,
                    "details": {"revision_ids": error.revision_ids},
                }
            )
            return
        delete_interval_records(session, plan.removed_acts)
        session.delete(session.get(model, item_id))
        session.commit()
        # Numbered cue events must be recorded straight after the commit.
        cue_events = [
            controller.application.event_log.record(
                CUE_EVENT_CHANNEL, "LOAD_CUES", {}, scope=str(revision_id)
            )
            for revision_id in sorted(deleted_lines.cue_revision_ids)
        ]
        token = current_token(session, show)

    # What must happen once the lines are gone comes before anything that can fail
    # on a client's connection.
    for revision_id in sorted(deleted_lines.revision_ids):
        IOLoop.current().add_callback(
            partial(CompiledScript.compile_script, controller.application, revision_id)
        )
    try:
        await controller.application.room_manager.discard_room_for_revisions(
            deleted_lines.revision_ids
        )
    except Exception:
        get_logger().exception("Failed to close the script room after a delete")

    impact["draft"] = None
    controller.set_status(200)
    await controller.finish(
        {
            "message": f"Successfully deleted {noun}",
            "token": token,
            "removed_crew_assignments": removed,
            "deleted": impact,
        }
    )
    await notify_order_changed(controller.application, removed)
    await notify_content_deleted(
        controller.application, impact, deleted_lines, cue_events
    )


async def notify_content_deleted(application, impact, deleted_lines, cue_events):
    """
    Tell clients about what a delete removed besides the order.

    :param application: The Tornado application
    :param impact: The impact of the delete
    :param deleted_lines: What :func:`delete_script_lines` removed
    :param cue_events: Numbered ``LOAD_CUES`` events recorded after the commit
    """
    for event in cue_events:
        await application.ws_send_event(event)
    allocations = impact["allocations"]
    for kind, action in (
        ("mics", "GET_MIC_ALLOCATIONS"),
        ("props", "GET_PROPS_LIST"),
        ("scenery", "GET_SCENERY_LIST"),
        ("crew", "GET_CREW_ASSIGNMENTS"),
    ):
        if allocations.get(kind):
            await application.ws_send_to_all("NOOP", action, {})
    for page in sorted(set().union(*deleted_lines.pages.values())):
        await application.ws_send_to_all("NOOP", "SCRIPT_PAGE_CHANGED", {"page": page})
