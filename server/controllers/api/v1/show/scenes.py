from typing import List

from sqlalchemy import select
from tornado import escape

from controllers.api.constants import (
    ERROR_ACT_ID_MISSING,
    ERROR_ACT_NOT_FOUND,
    ERROR_ID_MISSING,
    ERROR_INVALID_ID,
    ERROR_NAME_MISSING,
    ERROR_SCENE_NOT_FOUND,
    ERROR_SHOW_NOT_FOUND,
)
from controllers.api.v1.show.order import (
    notify_order_changed,
    parse_position,
    respond_refused,
)
from models.show import Act, Scene, Show
from rbac.role import Role
from schemas.schemas import SceneSchema
from services.running_order_service import (
    ChangeRefused,
    DraftBlocked,
    apply_validated_change,
    commit_order,
    load_snapshot,
)
from utils.show.running_order import (
    PositionError,
    insert_scene,
    move_scene_to_act,
    order_token,
    remove_items,
    to_ordered,
    walk_order,
)
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import no_live_session, requires_show


@ApiRoute("show/scene", ApiVersion.V1)
class SceneController(BaseAPIController):
    @requires_show
    def get(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]
        scene_schema = SceneSchema()

        with self.make_session() as session:
            show = session.get(Show, show_id)
            if show:
                scenes: List[Scene] = session.scalars(
                    select(Scene).where(Scene.show_id == show.id)
                ).all()
                scenes = [scene_schema.dump(c) for c in scenes]
                self.set_status(200)
                self.finish({"scenes": scenes})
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

                act_id: int = data.get("act_id", None)
                if not act_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ACT_ID_MISSING})
                    return

                name: str = data.get("name", None)
                if not name:
                    self.set_status(400)
                    await self.finish({"message": ERROR_NAME_MISSING})
                    return

                # ``previous_scene_id`` from older clients is ignored: the running
                # order is only ever written by the running-order engine.
                act = session.get(Act, act_id)
                if not act or act.show_id != show.id:
                    self.set_status(404)
                    await self.finish({"message": ERROR_ACT_NOT_FOUND})
                    return

                try:
                    index, after_id = parse_position(data, "after_scene_id")
                except ValueError as error:
                    self.set_status(400)
                    await self.finish({"message": str(error)})
                    return

                new_scene = Scene(show_id=show_id, act_id=act_id, name=name)
                session.add(new_scene)
                session.flush()
                snapshot = load_snapshot(session, show)
                current = walk_order(snapshot)
                ordered = to_ordered(current)

                detached = None
                try:
                    if act_id in current.not_in_order_acts:
                        # The act itself is not in the order, so the scene joins the end
                        # of the act and stays out with it.
                        detached = {act_id: [new_scene.id]}
                    else:
                        ordered = insert_scene(
                            ordered, act_id, new_scene.id, index, after_id
                        )
                except PositionError as error:
                    session.rollback()
                    self.set_status(400)
                    await self.finish({"message": str(error)})
                    return

                removed = commit_order(
                    session, show, snapshot, ordered, append_to_detached=detached
                )
                new_id = new_scene.id
                session.commit()
                token = order_token(load_snapshot(session, show))

                self.set_status(200)
                await self.finish(
                    {
                        "id": new_id,
                        "message": "Successfully added scene",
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
    async def delete(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)

                scene_id_str = self.get_argument("id", None)
                if not scene_id_str:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ID_MISSING})
                    return

                try:
                    scene_id = int(scene_id_str)
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return

                entry: Scene = session.get(Scene, scene_id)
                if entry and entry.show_id == show.id:
                    # Join the order up (promoting the next scene if this was the
                    # first) in the same transaction as the delete.
                    snapshot = load_snapshot(session, show)
                    ordered = remove_items(
                        to_ordered(walk_order(snapshot)), scene_ids=[scene_id]
                    )
                    try:
                        removed = apply_validated_change(
                            session,
                            show,
                            snapshot,
                            ordered,
                            removed_scenes=[scene_id],
                        )
                    except (ChangeRefused, DraftBlocked) as error:
                        await respond_refused(self, error)
                        return

                    session.delete(session.get(Scene, scene_id))
                    session.commit()

                    self.set_status(200)
                    await self.finish(
                        {
                            "message": "Successfully deleted scene",
                            "removed_crew_assignments": removed,
                        }
                    )

                    await notify_order_changed(self.application, removed)
                else:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCENE_NOT_FOUND})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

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

                scene_id = data.get("scene_id", None)
                if not scene_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ID_MISSING})
                    return

                entry: Scene = session.get(Scene, scene_id)
                if entry:
                    act_id: int = data.get("act_id", None)
                    if not act_id:
                        self.set_status(400)
                        await self.finish({"message": ERROR_ACT_ID_MISSING})
                        return

                    name: str = data.get("name", None)
                    if not name:
                        self.set_status(400)
                        await self.finish({"message": ERROR_NAME_MISSING})
                        return

                    # ``previous_scene_id`` is ignored: position is changed with
                    # ``PUT /api/v1/show/order``.
                    removed = []
                    if act_id != entry.act_id:
                        target_act = session.get(Act, act_id)
                        if not target_act or target_act.show_id != show.id:
                            self.set_status(404)
                            await self.finish({"message": ERROR_ACT_NOT_FOUND})
                            return

                        # A change of act is a reorder: the scene goes to the end of the
                        # new act, judged by the same rules as any other change.
                        snapshot = load_snapshot(session, show)
                        current = walk_order(snapshot)
                        in_order = scene_id in current.flat_scenes()
                        try:
                            moved_in_order = in_order and act_id in {
                                a.id for a in current.acts
                            }
                            if moved_in_order:
                                ordered = move_scene_to_act(
                                    to_ordered(current), scene_id, act_id
                                )
                            else:
                                # Out of the order (or into an act that is): the scene
                                # changes act without being added to the order.
                                ordered = remove_items(
                                    to_ordered(current), scene_ids=[scene_id]
                                )
                            removed = apply_validated_change(
                                session,
                                show,
                                snapshot,
                                ordered,
                                reassign_acts=(
                                    None if moved_in_order else {scene_id: act_id}
                                ),
                                append_to_detached=(
                                    {act_id: [scene_id]}
                                    if act_id in current.not_in_order_acts
                                    else None
                                ),
                            )
                        except (ChangeRefused, DraftBlocked) as error:
                            await respond_refused(self, error)
                            return
                        except PositionError as error:
                            self.set_status(400)
                            await self.finish({"message": str(error)})
                            return
                        entry = session.get(Scene, scene_id)

                    entry.name = name
                    session.commit()

                    self.set_status(200)
                    await self.finish(
                        {
                            "message": "Successfully updated scene",
                            "removed_crew_assignments": removed,
                        }
                    )

                    await notify_order_changed(self.application, removed)
                else:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCENE_NOT_FOUND})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
