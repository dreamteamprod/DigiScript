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
    ERROR_PREVIOUS_ACT_FOLLOWED,
    ERROR_SCENE_ID_MISSING,
    ERROR_SCENE_NOT_FOUND,
    ERROR_SCRIPT_IN_USE,
    ERROR_SHOW_NOT_FOUND,
)
from digi_server.logger import get_logger
from models.show import Act, Scene, Show
from rbac.role import Role
from schemas.schemas import ActSchema
from utils.show.chain import (
    forms_loop,
    get_in_show,
    has_successor,
    parse_optional_id,
    walk_chain,
)
from utils.show.script_lines import (
    lines_in_act,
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


@ApiRoute("show/act", ApiVersion.V1)
class ActController(BaseAPIController):
    @staticmethod
    def _new_previous_error(
        session: Session, previous_act_id: int, show_id: int
    ) -> str | None:
        """
        Check that a new act can follow another.

        :param session: Database session
        :param previous_act_id: ID of the act it would follow
        :param show_id: ID of the show the new act is for
        :returns: Why it can't, or None if it can
        """
        if not get_in_show(session, Act, previous_act_id, show_id):
            return "Previous act not found"
        if has_successor(session, Act.previous_act_id, previous_act_id):
            return ERROR_PREVIOUS_ACT_FOLLOWED
        return None

    @staticmethod
    def _make_first_if_unset(show: Show, act: Act) -> bool:
        """
        Make a new act the show's first act, if the show has none.

        :param show: The show
        :param act: The new act
        :returns: True if it became the first act
        """
        # An act placed after another is not the start of the order
        if not show.first_act and act.previous_act_id is None:
            show.first_act = act
            return True
        return False

    @staticmethod
    def _relink_successors(
        session: Session, act: Act, previous: Act | None
    ) -> List[Act]:
        """
        Close the gap a deleted act leaves in the act order. Every act which followed
        it is relinked, as more than one can if the chain has forked.

        :param session: Database session
        :param act: The act being deleted
        :param previous: The act of the same show which it follows, if any
        :returns: The acts of the same show which followed it
        """
        # Queries the column, as next_act holds only one of the followers
        successors = session.scalars(
            select(Act).where(Act.previous_act_id == act.id, Act.id != act.id)
        ).all()
        if len(successors) > 1:
            get_logger().warning(
                f"Deleting act {act.id}, which acts {[s.id for s in successors]} all "
                "followed; check the act order"
            )
        for successor in successors:
            # In a stored loop the successor can also be the previous act, and must
            # not be linked to itself
            keeps_link = (
                previous is not None
                and previous.id != successor.id
                and successor.show_id == act.show_id
            )
            successor.previous_act_id = previous.id if keeps_link else None
        return [s for s in successors if s.show_id == act.show_id]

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

                try:
                    previous_act_id = parse_optional_id(data.get("previous_act_id"))
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return
                if previous_act_id:
                    error = self._new_previous_error(session, previous_act_id, show.id)
                    if error:
                        self.set_status(400)
                        await self.finish({"message": error})
                        return

                new_act = Act(
                    show_id=show.id,
                    name=name,
                    interval_after=interval_after,
                    previous_act_id=previous_act_id,
                )
                session.add(new_act)
                session.flush()

                sets_first_act = self._make_first_if_unset(show, new_act)

                session.commit()

                self.set_status(200)
                await self.finish(
                    {"id": new_act.id, "message": "Successfully added act"}
                )

                await self.application.ws_send_to_all("NOOP", "GET_ACT_LIST", {})
                if sets_first_act:
                    await self.application.ws_send_to_all(
                        "NOOP", "GET_SHOW_DETAILS", {}
                    )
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
            show = session.get(Show, show_id)
            if show:
                self.requires_role(show, Role.WRITE)
                data = escape.json_decode(self.request.body)

                try:
                    act_id = parse_optional_id(data.get("id"))
                    previous_act_id = parse_optional_id(data.get("previous_act_id"))
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return
                if not act_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ID_MISSING})
                    return

                entry: Act = get_in_show(session, Act, act_id, show.id)
                if entry:
                    name = data.get("name", None)
                    if not name:
                        self.set_status(400)
                        await self.finish({"message": ERROR_NAME_MISSING})
                        return

                    interval_after: bool = data.get("interval_after", None)
                    if interval_after is None:
                        self.set_status(400)
                        await self.finish({"message": "Interval after missing"})
                        return

                    if previous_act_id:
                        if previous_act_id == act_id:
                            self.set_status(400)
                            await self.finish(
                                {"message": "Previous act cannot be current act"}
                            )
                            return

                        previous_act: Act = get_in_show(
                            session, Act, previous_act_id, show.id
                        )
                        if not previous_act:
                            self.set_status(400)
                            await self.finish({"message": "Previous act not found"})
                            return

                        if forms_loop(entry.id, previous_act, "previous_act"):
                            self.set_status(400)
                            await self.finish(
                                {
                                    "message": "Previous act cannot form a circular "
                                    "dependency between acts"
                                }
                            )
                            return

                        # Only for a new link, so an already forked act can still
                        # be edited
                        if previous_act_id != entry.previous_act_id and has_successor(
                            session, Act.previous_act_id, previous_act_id
                        ):
                            self.set_status(400)
                            await self.finish({"message": ERROR_PREVIOUS_ACT_FOLLOWED})
                            return

                        # Walks from the first act would miss whatever came before
                        # it. A stored link is left, so that the act can still be
                        # edited
                        if (
                            previous_act_id != entry.previous_act_id
                            and show.first_act_id == entry.id
                        ):
                            self.set_status(400)
                            await self.finish(
                                {
                                    "message": "The show's first act cannot have a "
                                    "previous act"
                                }
                            )
                            return

                    if previous_act_id != entry.previous_act_id:
                        if script_in_use(
                            session, self.application.room_manager, show.id
                        ):
                            self.set_status(409)
                            await self.finish({"message": ERROR_SCRIPT_IN_USE})
                            return
                        # Taking it out of the order can't contradict anything
                        if previous_act_id is not None:
                            acts = session.scalars(
                                select(Act).where(Act.show_id == show.id)
                            ).all()
                            order = {a.id: a.previous_act_id for a in acts}
                            reversal = order_reversal(
                                session,
                                show.id,
                                "act_id",
                                order,
                                {**order, entry.id: previous_act_id},
                            )
                            if reversal:
                                revisions, earlier, later = reversal
                                self.set_status(409)
                                await self.finish(
                                    {
                                        "message": order_reversal_error(
                                            "act",
                                            revisions,
                                            session.get(Act, earlier).name,
                                            session.get(Act, later).name,
                                        )
                                    }
                                )
                                return
                    entry.name = name
                    entry.interval_after = interval_after
                    entry.previous_act_id = previous_act_id

                    session.commit()

                    self.set_status(200)
                    await self.finish({"message": "Successfully updated act"})

                    await self.application.ws_send_to_all("NOOP", "GET_ACT_LIST", {})
                else:
                    self.set_status(404)
                    await self.finish({"message": ERROR_ACT_NOT_FOUND})
                    return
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

                entry: Act = get_in_show(session, Act, act_id, show.id)
                if entry:
                    revisions = revisions_with_lines(session, lines_in_act(entry.id))
                    if revisions:
                        self.set_status(409)
                        await self.finish(
                            {"message": lines_in_use_error("act", revisions)}
                        )
                        return
                    # A draft can use a scene which no saved line does
                    if self.application.room_manager.has_open_draft(session, show.id):
                        self.set_status(409)
                        await self.finish({"message": ERROR_SCRIPT_IN_USE})
                        return

                    # A stored self-link is not a previous act
                    if entry.previous_act_id == entry.id:
                        entry.previous_act_id = None
                        session.flush()
                    previous = (
                        get_in_show(session, Act, entry.previous_act_id, show.id)
                        if entry.previous_act_id
                        else None
                    )
                    successors = self._relink_successors(session, entry, previous)

                    was_first = show.first_act_id == entry.id
                    if was_first:
                        if previous:
                            # The deleted first act was part way through a chain,
                            # so the start of that chain takes over
                            session.flush()
                            show.first_act = list(walk_chain(previous, "previous_act"))[
                                -1
                            ]
                        else:
                            show.first_act = (
                                successors[0] if len(successors) == 1 else None
                            )

                    # Had next_act been loaded before the re-link, deleting would
                    # null that act's previous_act_id
                    session.flush()
                    session.expire(entry, ["next_act"])
                    session.delete(entry)
                    session.commit()

                    self.set_status(200)
                    await self.finish({"message": "Successfully deleted act"})

                    await self.application.ws_send_to_all("NOOP", "GET_ACT_LIST", {})
                    # Its scenes were deleted with it
                    await self.application.ws_send_to_all("NOOP", "GET_SCENE_LIST", {})
                    if was_first:
                        await self.application.ws_send_to_all(
                            "NOOP", "GET_SHOW_DETAILS", {}
                        )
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

                try:
                    act_id = parse_optional_id(data.get("act_id"))
                    scene_id = parse_optional_id(data.get("scene_id"))
                except ValueError:
                    self.set_status(400)
                    await self.finish({"message": ERROR_INVALID_ID})
                    return
                if not act_id:
                    self.set_status(400)
                    await self.finish({"message": ERROR_ACT_ID_MISSING})
                    return

                if "scene_id" not in data:
                    self.set_status(400)
                    await self.finish({"message": ERROR_SCENE_ID_MISSING})
                    return

                act: Act = get_in_show(session, Act, act_id, show.id)
                if not act:
                    self.set_status(404)
                    await self.finish({"message": ERROR_ACT_NOT_FOUND})
                    return

                if scene_id:
                    scene: Scene = session.get(Scene, scene_id)
                    if not scene:
                        self.set_status(404)
                        await self.finish({"message": ERROR_SCENE_NOT_FOUND})
                        return
                    if scene.act_id != act.id:
                        self.set_status(400)
                        await self.finish(
                            {"message": "First scene must belong to the act"}
                        )
                        return
                    if scene.previous_scene_id:
                        self.set_status(400)
                        await self.finish(
                            {
                                "message": "First scene cannot already have previous scene"
                            }
                        )
                        return

                act.first_scene_id = scene_id
                session.commit()

                self.set_status(200)
                await self.finish({"message": "Successfully set first scene"})

                await self.application.ws_send_to_all("NOOP", "GET_ACT_LIST", {})

            else:
                self.set_status(404)
                await self.finish({"message": ERROR_SHOW_NOT_FOUND})
