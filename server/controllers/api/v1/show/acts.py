from typing import List

from sqlalchemy import select
from tornado import escape

from controllers.api.constants import (
    ERROR_ACT_ID_MISSING,
    ERROR_ACT_NOT_FOUND,
    ERROR_ID_MISSING,
    ERROR_NAME_MISSING,
    ERROR_SCENE_ID_MISSING,
    ERROR_SCENE_NOT_FOUND,
    ERROR_SHOW_NOT_FOUND,
)
from controllers.api.v1.show.order import (
    delete_item,
    get_delete_impact,
    respond_refused,
)
from models.show import Act, Scene, Show
from rbac.role import Role
from schemas.schemas import ActSchema
from services.delete_impact_service import KIND_ACT
from services.running_order_service import (
    ChangeRefused,
    DraftBlocked,
    apply_validated_change,
    commit_order,
    load_snapshot,
    notify_order_changed,
    parse_position,
)
from utils.show.running_order import (
    PositionError,
    insert_act,
    order_token,
    to_ordered,
    walk_order,
)
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import no_live_session, requires_show


@ApiRoute("show/act", ApiVersion.V1)
class ActController(BaseAPIController):
    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]
        act_schema = ActSchema()

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                acts: List[Act] = session.scalars(
                    select(Act).where(Act.show_id == show.id)
                ).all()
                acts = [act_schema.dump(c) for c in acts]
                self.set_status(200)
                self.finish({"acts": acts})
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

                name: str = data.get("name", None)
                if not name:
                    self.set_status(400)
                    await self.finish({"message": ERROR_NAME_MISSING})
                    return

                interval_after: bool = data.get("interval_after", None)
                if interval_after is None:
                    self.set_status(400)
                    await self.finish({"message": "Interval after missing"})
                    return

                # ``previous_act_id`` from older clients is ignored: the running order
                # is only ever written by the running-order engine.
                try:
                    index, after_id = parse_position(data, "after_act_id")
                except ValueError as error:
                    self.set_status(400)
                    await self.finish({"message": str(error)})
                    return

                new_act = Act(
                    show_id=show.id,
                    name=name,
                    interval_after=interval_after,
                )
                session.add(new_act)
                session.flush()
                snapshot = load_snapshot(session, show)
                current = walk_order(snapshot)

                try:
                    ordered = insert_act(
                        to_ordered(current), new_act.id, index, after_id
                    )
                except PositionError as error:
                    session.rollback()
                    self.set_status(400)
                    await self.finish({"message": str(error)})
                    return

                removed = commit_order(session, show, snapshot, ordered)
                new_id = new_act.id
                session.commit()
                token = order_token(load_snapshot(session, show))

                self.set_status(200)
                await self.finish(
                    {
                        "id": new_id,
                        "message": "Successfully added act",
                        "token": token,
                        "removed_crew_assignments": removed,
                    }
                )

                await notify_order_changed(self.application, removed)
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def patch(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)
                data = escape.json_decode(self.request.body)

                act_id = data.get("id", None)
                if not act_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ID_MISSING})
                    return

                entry: Act = session.get(Act, act_id)
                if entry:
                    name = data.get("name", None)
                    if not name:
                        self.set_status(400)
                        await self.finish({"message": ERROR_NAME_MISSING})
                        return
                    entry.name = name

                    interval_after: bool = data.get("interval_after", None)
                    if interval_after is None:
                        self.set_status(400)
                        await self.finish({"message": "Interval after missing"})
                        return
                    entry.interval_after = interval_after

                    # ``previous_act_id`` is ignored: position is changed with
                    # ``PUT /api/v1/show/order``.

                    session.commit()

                    self.set_status(200)
                    await self.finish({"message": "Successfully updated act"})

                    await self.application.ws_send_to_all("NOOP", "GET_ACT_LIST", {})
                    await self.application.ws_send_to_all(
                        "NOOP", "GET_RUNNING_ORDER", {}
                    )
                else:
                    self.set_status(404)
                    await self.finish({"message": ERROR_ACT_NOT_FOUND})
                    return
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    async def delete(self):
        """Delete by ``?id=`` (optionally ``&fingerprint=``); see :func:`delete_item`."""
        await delete_item(self, KIND_ACT)


@ApiRoute("show/act/first_scene", ApiVersion.V1)
class FirstSceneController(BaseAPIController):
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

                act_id: int = data.get("act_id", None)
                if not act_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ACT_ID_MISSING})
                    return

                if "scene_id" not in data:
                    self.set_status(400)
                    await self.finish({"message": ERROR_SCENE_ID_MISSING})
                    return

                scene_id: int = data.get("scene_id", None)
                if not scene_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_SCENE_ID_MISSING})
                    return

                scene: Scene = session.get(Scene, scene_id)
                if not scene:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCENE_NOT_FOUND})
                    return

                act: Act = session.get(Act, act_id)
                if not act or act.show_id != show.id:
                    self.set_status(404)
                    await self.finish({"message": ERROR_ACT_NOT_FOUND})
                    return

                if scene.act_id != act.id:
                    self.set_status(400)
                    await self.finish({"message": "Scene is not in this act"})
                    return

                # Making a scene the first of its act is a reorder: move it to the
                # front of the act through the engine rather than writing the pointer.
                snapshot = load_snapshot(session, show)
                ordered = to_ordered(walk_order(snapshot))
                target = next((a for a in ordered if a.id == act.id), None)
                if target is None:
                    self.set_status(400)
                    await self.finish({"message": "Act is not in the running order"})
                    return
                if scene_id not in target.scenes:
                    self.set_status(400)
                    await self.finish({"message": "Scene is not in the running order"})
                    return
                target.scenes.remove(scene_id)
                target.scenes.insert(0, scene_id)

                try:
                    removed = apply_validated_change(session, show, snapshot, ordered)
                except (ChangeRefused, DraftBlocked) as error:
                    await respond_refused(self, error)
                    return
                session.commit()

                self.set_status(200)
                await self.finish(
                    {
                        "message": "Successfully set first scene",
                        "removed_crew_assignments": removed,
                    }
                )

                await notify_order_changed(self.application, removed)

            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})


@ApiRoute("show/act/impact", ApiVersion.V1)
class ActDeleteImpactController(BaseAPIController):
    @requires_show
    def get(self):
        """What deleting ``?id=`` would remove; see :func:`get_delete_impact`."""
        get_delete_impact(self, KIND_ACT)
