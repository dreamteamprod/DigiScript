from typing import List

from sqlalchemy import select
from tornado import escape

from controllers.api.constants import (
    ERROR_ACT_ID_MISSING,
    ERROR_ACT_NOT_FOUND,
    ERROR_ID_MISSING,
    ERROR_INVALID_ID,
    ERROR_NAME_MISSING,
    ERROR_SCENE_ID_MISSING,
    ERROR_SCENE_NOT_FOUND,
    ERROR_SHOW_NOT_FOUND,
)
from controllers.api.v1.show.order import respond_refused
from models.show import Act, Scene, Show
from rbac.role import Role
from schemas.schemas import ActSchema
from services.running_order_service import (
    ChangeRefused,
    DraftBlocked,
    add_act_to_order,
    current_token,
    is_whole_number,
    move_scene_to_front,
    notify_order_changed,
    parse_position,
    remove_from_order,
)
from utils.show.running_order import PositionError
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
                new_act = Act(
                    show_id=show.id,
                    name=name,
                    interval_after=interval_after,
                )
                try:
                    index, after_id = parse_position(data, "after_act_id")
                    removed = add_act_to_order(session, show, new_act, index, after_id)
                except PositionError as error:
                    session.rollback()
                    self.set_status(400)
                    await self.finish({"message": str(error)})
                    return

                new_id = new_act.id
                session.commit()

                self.set_status(200)
                await self.finish(
                    {
                        "id": new_id,
                        "message": "Successfully added act",
                        "token": current_token(session, show),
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
                if not is_whole_number(act_id):
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return

                entry: Act = session.get(Act, act_id)
                if entry and entry.show_id == show.id:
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

                    # ``previous_act_id`` is ignored: an act's position is not
                    # changed by editing it.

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
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)

                act_id_str = self.get_argument("id", None)
                if not act_id_str:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ID_MISSING})
                    return

                try:
                    act_id = int(act_id_str)
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return

                entry: Act = session.get(Act, act_id)
                if entry and entry.show_id == show.id:
                    # Rewrite the order without this act and its scenes (the next act
                    # becomes first if this one was), in the same transaction as the
                    # delete.
                    try:
                        removed = remove_from_order(session, show, act_ids=[act_id])
                    except (ChangeRefused, DraftBlocked) as error:
                        session.rollback()
                        await respond_refused(self, error)
                        return

                    session.delete(session.get(Act, act_id))
                    session.commit()

                    self.set_status(200)
                    await self.finish(
                        {
                            "message": "Successfully deleted act",
                            "token": current_token(session, show),
                            "removed_crew_assignments": removed,
                        }
                    )

                    await notify_order_changed(self.application, removed)
                else:
                    self.set_status(404)
                    await self.finish({"message": ERROR_ACT_NOT_FOUND})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})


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
                if not is_whole_number(act_id):
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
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
                if not is_whole_number(scene_id):
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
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
                try:
                    removed = move_scene_to_front(session, show, act.id, scene_id)
                except PositionError as error:
                    session.rollback()
                    self.set_status(400)
                    await self.finish({"message": str(error)})
                    return
                except (ChangeRefused, DraftBlocked) as error:
                    session.rollback()
                    await respond_refused(self, error)
                    return
                session.commit()

                self.set_status(200)
                await self.finish(
                    {
                        "message": "Successfully set first scene",
                        "token": current_token(session, show),
                        "removed_crew_assignments": removed,
                    }
                )

                await notify_order_changed(self.application, removed)

            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
