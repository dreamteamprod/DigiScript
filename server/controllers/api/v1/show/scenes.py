from typing import List

from sqlalchemy import select
from sqlalchemy.orm import Session
from tornado import escape

from controllers.api.constants import (
    ERROR_ACT_ID_MISSING,
    ERROR_ACT_NOT_FOUND,
    ERROR_ID_MISSING,
    ERROR_INVALID_ID,
    ERROR_NAME_MISSING,
    ERROR_PREVIOUS_SCENE_FOLLOWED,
    ERROR_SCENE_NOT_FOUND,
    ERROR_SCRIPT_IN_USE,
    ERROR_SHOW_NOT_FOUND,
)
from digi_server.logger import get_logger
from models.script import ScriptLine
from models.show import Act, Scene, Show
from rbac.role import Role
from schemas.schemas import SceneSchema
from utils.show.chain import (
    forms_loop,
    get_in_show,
    has_successor,
    parse_optional_id,
    walk_chain,
)
from utils.show.script_lines import (
    lines_in_use_error,
    order_reversal,
    order_reversal_error,
    revisions_with_lines,
    script_in_use,
)
from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion
from utils.web.web_decorators import (
    holds_script_lock,
    no_live_session,
    requires_show,
)


@ApiRoute("show/scene", ApiVersion.V1)
class SceneController(BaseAPIController):
    @staticmethod
    def _successors_in_act(session: Session, scene: Scene) -> List[Scene]:
        """
        Find the scenes which follow a scene within its act.

        :param session: Database session
        :param scene: The scene being followed
        :returns: The following scenes, more than one if the chain has forked
        """
        return session.scalars(
            select(Scene).where(
                Scene.previous_scene_id == scene.id, Scene.act_id == scene.act_id
            )
        ).all()

    @staticmethod
    def _unlink_from_act(session: Session, scene: Scene):
        """
        Close the gap a scene leaves in its act's chain when it moves to another act
        or is deleted. If it was the first scene, its only successor takes over; with
        none or several, the act's first scene is cleared.

        :param session: Database session
        :param scene: The scene, still assigned to its old act
        """
        # A stored self-link would otherwise make the scene its own successor
        if scene.previous_scene_id == scene.id:
            scene.previous_scene_id = None
            session.flush()

        successors = SceneController._successors_in_act(session, scene)
        if len(successors) > 1:
            get_logger().warning(
                f"Removing scene {scene.id} from act {scene.act_id}, where scenes "
                f"{[s.id for s in successors]} all followed it; check the scene "
                "order of that act"
            )
        for successor in successors:
            # In a stored loop the successor can also be the previous scene, and
            # must not be linked to itself
            successor.previous_scene_id = (
                scene.previous_scene_id
                if scene.previous_scene_id != successor.id
                else None
            )

        old_act: Act = scene.act
        if old_act and old_act.first_scene_id == scene.id:
            old_act.first_scene_id = successors[0].id if len(successors) == 1 else None

    @staticmethod
    def _end_of_chain(act: Act) -> int | None:
        """
        Find the scene which a scene added to the end of an act should follow.

        :param act: The act
        :returns: ID of the last scene, or None if the chain has no usable end
        """
        chain = list(walk_chain(act.first_scene, "next_scene"))
        if not chain or chain[-1].act_id != act.id or chain[-1].next_scene:
            return None
        return chain[-1].id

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

                try:
                    act_id = parse_optional_id(data.get("act_id"))
                    previous_scene_id = parse_optional_id(data.get("previous_scene_id"))
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return
                if not act_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ACT_ID_MISSING})
                    return

                name: str = data.get("name", None)
                if not name:
                    self.set_status(400)
                    await self.finish({"message": ERROR_NAME_MISSING})
                    return

                if not get_in_show(session, Act, act_id, show.id):
                    self.set_status(404)
                    await self.finish({"message": ERROR_ACT_NOT_FOUND})
                    return

                if previous_scene_id:
                    previous_scene: Scene = session.get(Scene, previous_scene_id)
                    if not previous_scene:
                        self.set_status(400)
                        await self.finish({"message": "Previous scene not found"})
                        return

                    if previous_scene.act_id != act_id:
                        self.set_status(400)
                        await self.finish(
                            {
                                "message": "Previous scene must be in the same act as new scene"
                            }
                        )
                        return

                    if has_successor(
                        session, Scene.previous_scene_id, previous_scene_id
                    ):
                        self.set_status(400)
                        await self.finish({"message": ERROR_PREVIOUS_SCENE_FOLLOWED})
                        return

                new_scene = Scene(
                    show_id=show_id,
                    act_id=act_id,
                    name=name,
                    previous_scene_id=previous_scene_id,
                )
                session.add(new_scene)
                session.flush()

                # A scene placed after another is not the start of the order
                sets_first_scene = (
                    not new_scene.act.first_scene and previous_scene_id is None
                )
                if sets_first_scene:
                    new_scene.act.first_scene = new_scene

                session.commit()

                self.set_status(200)
                await self.finish(
                    {"id": new_scene.id, "message": "Successfully added scene"}
                )

                await self.application.ws_send_to_all("NOOP", "GET_SCENE_LIST", {})
                if sets_first_scene:
                    await self.application.ws_send_to_all("NOOP", "GET_ACT_LIST", {})

            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    @holds_script_lock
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

                entry: Scene = get_in_show(session, Scene, scene_id, show.id)
                if entry:
                    revisions = revisions_with_lines(
                        session, ScriptLine.scene_id == entry.id
                    )
                    if revisions:
                        self.set_status(409)
                        await self.finish(
                            {"message": lines_in_use_error("scene", revisions)}
                        )
                        return
                    # A draft can use a scene which no saved line does
                    if self.application.room_manager.has_open_draft(session, show.id):
                        self.set_status(409)
                        await self.finish({"message": ERROR_SCRIPT_IN_USE})
                        return

                    self._unlink_from_act(session, entry)
                    # Defensive: had next_scene been loaded before the re-link,
                    # deleting would null that scene's previous_scene_id
                    session.flush()
                    session.expire(entry, ["next_scene"])

                    session.delete(entry)
                    session.commit()

                    self.set_status(200)
                    await self.finish({"message": "Successfully deleted scene"})

                    await self.application.ws_send_to_all("NOOP", "GET_SCENE_LIST", {})
                    await self.application.ws_send_to_all("NOOP", "GET_ACT_LIST", {})
                else:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCENE_NOT_FOUND})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})

    @requires_show
    @no_live_session
    @holds_script_lock
    async def patch(self):
        current_show = self.get_current_show()
        show_id = current_show["id"]

        with self.make_session() as session:
            show: Show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)
                data = escape.json_decode(self.request.body)

                try:
                    scene_id = parse_optional_id(data.get("scene_id"))
                    act_id = parse_optional_id(data.get("act_id"))
                    previous_scene_id = parse_optional_id(data.get("previous_scene_id"))
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return
                if not scene_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ID_MISSING})
                    return

                entry: Scene = get_in_show(session, Scene, scene_id, show.id)
                if entry:
                    if not act_id:
                        self.set_status(400)
                        await self.finish({"message": ERROR_ACT_ID_MISSING})
                        return

                    name: str = data.get("name", None)
                    if not name:
                        self.set_status(400)
                        await self.finish({"message": ERROR_NAME_MISSING})
                        return

                    if previous_scene_id:
                        if previous_scene_id == scene_id:
                            self.set_status(400)
                            await self.finish(
                                {"message": "Previous scene cannot be current scene"}
                            )
                            return

                        previous_scene: Scene = session.get(Scene, previous_scene_id)
                        if not previous_scene:
                            self.set_status(400)
                            await self.finish({"message": "Previous scene not found"})
                            return

                        if previous_scene.act_id != act_id:
                            self.set_status(400)
                            await self.finish(
                                {
                                    "message": "Previous scene must be in the same act as new scene"
                                }
                            )
                            return

                        if forms_loop(entry.id, previous_scene, "previous_scene"):
                            self.set_status(400)
                            await self.finish(
                                {
                                    "message": "Previous scene cannot form a circular "
                                    "dependency between scenes"
                                }
                            )
                            return

                        # An unchanged link is allowed, so an already forked scene
                        # can still be edited. A link kept when moving act (one which
                        # crossed acts) would be shared with the scenes left behind,
                        # as they are relinked to it.
                        if previous_scene_id != entry.previous_scene_id:
                            forks = has_successor(
                                session, Scene.previous_scene_id, previous_scene_id
                            )
                        else:
                            forks = act_id != entry.act_id and bool(
                                self._successors_in_act(session, entry)
                            )
                        if forks:
                            self.set_status(400)
                            await self.finish(
                                {"message": ERROR_PREVIOUS_SCENE_FOLLOWED}
                            )
                            return

                        # Walks from the act's first scene would miss whatever came
                        # before it. A stored link is left, so that the scene can
                        # still be edited
                        if (
                            act_id == entry.act_id
                            and previous_scene_id != entry.previous_scene_id
                            and entry.act.first_scene_id == entry.id
                        ):
                            self.set_status(400)
                            await self.finish(
                                {
                                    "message": "The act's first scene cannot have a "
                                    "previous scene"
                                }
                            )
                            return

                    act_changed = act_id != entry.act_id
                    if not act_changed and previous_scene_id != entry.previous_scene_id:
                        if script_in_use(
                            session, self.application.room_manager, show.id
                        ):
                            self.set_status(409)
                            await self.finish({"message": ERROR_SCRIPT_IN_USE})
                            return
                        # Taking it out of the order can't contradict anything
                        if previous_scene_id is not None:
                            order = {
                                s.id: s.previous_scene_id for s in entry.act.scene_list
                            }
                            reversal = order_reversal(
                                session,
                                show.id,
                                "scene_id",
                                order,
                                {**order, entry.id: previous_scene_id},
                            )
                            if reversal:
                                revisions, earlier, later = reversal
                                self.set_status(409)
                                await self.finish(
                                    {
                                        "message": order_reversal_error(
                                            "scene",
                                            revisions,
                                            session.get(Scene, earlier).name,
                                            session.get(Scene, later).name,
                                        )
                                    }
                                )
                                return
                    if act_changed:
                        new_act: Act = get_in_show(session, Act, act_id, show.id)
                        if not new_act:
                            self.set_status(404)
                            await self.finish({"message": ERROR_ACT_NOT_FOUND})
                            return
                        # Lines are not re-ordered, so moving a scene which has
                        # any could leave a script going back to an earlier act
                        revisions = revisions_with_lines(
                            session, ScriptLine.scene_id == entry.id
                        )
                        if revisions:
                            self.set_status(409)
                            await self.finish(
                                {
                                    "message": lines_in_use_error(
                                        "scene", revisions, "moved to another act"
                                    )
                                }
                            )
                            return
                        # Unsaved lines can use a scene which no saved line does,
                        # and hold its act
                        if script_in_use(
                            session, self.application.room_manager, show.id
                        ):
                            self.set_status(409)
                            await self.finish({"message": ERROR_SCRIPT_IN_USE})
                            return
                        # With no scene chosen, it goes at the end of the act's
                        # order. Found before anything is changed, so that the move
                        # can be refused if that order has no end
                        if not previous_scene_id and new_act.first_scene_id not in (
                            None,
                            entry.id,
                        ):
                            previous_scene_id = self._end_of_chain(new_act)
                            if not previous_scene_id:
                                self.set_status(409)
                                await self.finish(
                                    {
                                        "message": "This scene can't be added to the "
                                        "end of the act, as the scene order of act "
                                        f"{new_act.name} is broken. Choose a Previous "
                                        "Scene, or repair that order first"
                                    }
                                )
                                return
                        self._unlink_from_act(session, entry)
                        if not previous_scene_id and not new_act.first_scene_id:
                            new_act.first_scene_id = entry.id

                    entry.act_id = act_id
                    entry.name = name
                    entry.previous_scene_id = previous_scene_id

                    session.commit()

                    self.set_status(200)
                    await self.finish({"message": "Successfully updated scene"})

                    await self.application.ws_send_to_all("NOOP", "GET_SCENE_LIST", {})
                    if act_changed:
                        await self.application.ws_send_to_all(
                            "NOOP", "GET_ACT_LIST", {}
                        )
                else:
                    self.set_status(404)
                    await self.finish({"message": ERROR_SCENE_NOT_FOUND})
            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
