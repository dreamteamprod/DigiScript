"""
Database side of the running-order engine.

:mod:`utils.show.running_order` is pure; this module loads its input from the database
(the persisted chains) and writes its output back (the rewritten chains). It is the
only place that writes ``first_act_id`` / ``previous_act_id`` / ``first_scene_id`` /
``previous_scene_id``.

None of the functions here commit: the caller owns the transaction, so that a change is
all-or-nothing.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from digi_server.logger import get_logger
from models.show import Act, Scene, Show
from utils.show.running_order import (
    ActLink,
    ChainSnapshot,
    OrderedAct,
    OrderStructureError,
    PositionError,
    SceneLink,
    insert_act,
    insert_scene,
    plan_scene_act_change,
    rebuild_snapshot,
    remove_items,
    to_ordered,
    walk_order,
)


# =============================================================================
# Request helpers shared by the act, scene and order endpoints
# =============================================================================


async def notify_order_changed(application) -> None:
    """
    Tell connected clients that the running order changed.

    The act list, scene list and show details (which carries the first act) all hold
    chain pointers, so all three are refreshed.

    :param application: The Tornado application
    """
    for action in ("GET_ACT_LIST", "GET_SCENE_LIST", "GET_SHOW_DETAILS"):
        await application.ws_send_to_all("NOOP", action, {})


def is_whole_number(value: Any) -> bool:
    """
    Say whether a decoded JSON value is an integer (``true`` / ``false`` are not).

    Ids need this check at the request: SQLite resolves ``"10"`` to row 10, so a
    string id would get past the lookups and fail later.

    :param value: The decoded value
    :returns: Whether it can be used as an id or index
    """
    return isinstance(value, int) and not isinstance(value, bool)


def parse_position(
    data: Dict[str, Any], after_key: str
) -> Tuple[Optional[int], Optional[int]]:
    """
    Read the optional insert position from a request body.

    :param data: The decoded JSON body
    :param after_key: ``after_act_id`` or ``after_scene_id``
    :returns: ``(index, after_id)``; both ``None`` means "at the end"
    :raises PositionError: if a value is not a whole number, or both are given
    """
    values = []
    for key in ("index", after_key):
        value = data.get(key)
        if value is not None and not is_whole_number(value):
            raise PositionError(f"{key} must be a whole number")
        values.append(value)
    if values[0] is not None and values[1] is not None:
        raise PositionError("Give either an index or an item to insert after, not both")
    return values[0], values[1]


def load_snapshot(session: Session, show: Show) -> ChainSnapshot:
    """
    Load the persisted chains of a show.

    :param session: Database session
    :param show: The show
    :returns: A plain-data copy of the chains
    """
    acts = {
        act_id: ActLink(previous, first_scene)
        for act_id, previous, first_scene in session.execute(
            select(Act.id, Act.previous_act_id, Act.first_scene_id).where(
                Act.show_id == show.id
            )
        )
    }
    scenes = {
        scene_id: SceneLink(act_id, previous)
        for scene_id, act_id, previous in session.execute(
            select(Scene.id, Scene.act_id, Scene.previous_scene_id).where(
                or_(Scene.show_id == show.id, Scene.act_id.in_(list(acts)))
            )
        )
    }
    return ChainSnapshot(show.first_act_id, acts, scenes)


class ChainRewriteError(RuntimeError):
    """The chains could not be written as the engine computed them.

    This means an invariant was broken (a row vanished mid-change, or the rewritten
    chains do not walk back to the requested order). :func:`commit_order` logs it with
    the show id.
    """


def write_chains(session: Session, show: Show, new: ChainSnapshot) -> None:
    """
    Write the differences between the database and *new* to the chain columns.

    :param session: Database session
    :param show: The show
    :param new: The chains to persist
    :raises ChainRewriteError: if an act or scene in *new* no longer exists
    """
    show.first_act_id = new.first_act_id
    for act_id, link in new.acts.items():
        act = session.get(Act, act_id)
        if act is None:
            raise ChainRewriteError(f"Act {act_id} vanished while rewriting the order")
        if act.previous_act_id != link.previous_act_id:
            act.previous_act_id = link.previous_act_id
        if act.first_scene_id != link.first_scene_id:
            act.first_scene_id = link.first_scene_id
    for scene_id, link in new.scenes.items():
        scene = session.get(Scene, scene_id)
        if scene is None:
            raise ChainRewriteError(
                f"Scene {scene_id} vanished while rewriting the order"
            )
        if scene.act_id != link.act_id:
            scene.act_id = link.act_id
        if scene.previous_scene_id != link.previous_scene_id:
            scene.previous_scene_id = link.previous_scene_id
    session.flush()


def commit_order(
    session: Session,
    show: Show,
    old: ChainSnapshot,
    ordered: List[OrderedAct],
    removed_acts: Iterable[int] = (),
    removed_scenes: Iterable[int] = (),
    append_to_detached: Optional[Dict[int, List[int]]] = None,
    reassign_acts: Optional[Dict[int, int]] = None,
) -> None:
    """
    Persist a new running order inside the caller's transaction.

    Rewrites the chains from *ordered*, checks that they walk back to *ordered*, writes
    them, and then expires the session (``session.expire_all()``) so ORM relationships
    reload from the new pointers. Nothing is committed here.

    :param session: Database session
    :param show: The show
    :param old: The chains before the change
    :param ordered: The complete new in-order structure
    :param removed_acts: Acts about to be deleted by the caller (with their scenes)
    :param removed_scenes: Scenes about to be deleted by the caller
    :param append_to_detached: Scenes to add to the end of acts that are not in the
        order (act id to scene ids)
    :param reassign_acts: Scenes that change act without being listed in *ordered*
        (scene id to new act id); they stay out of the order
    :raises OrderStructureError: if *ordered* or a side input is not a legal
        arrangement of the show's items
    :raises ChainRewriteError: if the rewritten chains do not walk back to *ordered*,
        or a row vanished while writing
    """
    try:
        new = rebuild_snapshot(
            old,
            ordered,
            removed_acts,
            removed_scenes,
            append_to_detached,
            reassign_acts,
        )
        walked = walk_order(new)
        expected = [(a.id, list(a.scenes)) for a in ordered]
        if [(a.id, list(a.scenes)) for a in walked.acts] != expected:
            raise ChainRewriteError(
                "Rewritten chains do not reproduce the requested order"
            )
        write_chains(session, show, new)
    except (OrderStructureError, ChainRewriteError):
        get_logger().error(
            f"Running order rewrite failed for show {show.id}", exc_info=True
        )
        raise
    session.expire_all()


# =============================================================================
# Changes made by the act and scene endpoints
# =============================================================================

#: Stand-in id used to check an insert position before the new row exists.
_NEW_ITEM = -1


def add_act_to_order(
    session: Session,
    show: Show,
    act: Act,
    index: Optional[int] = None,
    after_id: Optional[int] = None,
) -> None:
    """
    Add a new act to the session and place it in the running order.

    The position is checked before anything is written.

    :param session: Database session
    :param show: The show
    :param act: The new, unsaved act
    :param index: Zero based position (clamped to the end)
    :param after_id: Place it straight after this in-order act
    :raises PositionError: if the position is invalid (nothing is written)
    """
    current = to_ordered(walk_order(load_snapshot(session, show)))
    insert_act(current, _NEW_ITEM, index, after_id)
    session.add(act)
    session.flush()
    snapshot = load_snapshot(session, show)
    ordered = insert_act(to_ordered(walk_order(snapshot)), act.id, index, after_id)
    commit_order(session, show, snapshot, ordered)


def add_scene_to_order(
    session: Session,
    show: Show,
    scene: Scene,
    index: Optional[int] = None,
    after_id: Optional[int] = None,
) -> None:
    """
    Add a new scene to the session and place it in its act.

    If the act is not in the running order the scene joins the end of the act's own
    chain and stays out of the order with it; a position cannot be given then. The
    position is checked before anything is written.

    :param session: Database session
    :param show: The show
    :param scene: The new, unsaved scene (with its ``act_id`` set)
    :param index: Zero based position within the act (clamped to the end)
    :param after_id: Place it straight after this scene of the same act
    :raises PositionError: if the position is invalid (nothing is written)
    """
    current = walk_order(load_snapshot(session, show))
    detached = scene.act_id in current.not_in_order_acts
    if detached and (index is not None or after_id is not None):
        raise PositionError(
            "The act is not in the running order, so its new scene cannot be given "
            "a position"
        )
    if not detached:
        insert_scene(to_ordered(current), scene.act_id, _NEW_ITEM, index, after_id)
    session.add(scene)
    session.flush()
    snapshot = load_snapshot(session, show)
    ordered = to_ordered(walk_order(snapshot))
    if detached:
        commit_order(
            session,
            show,
            snapshot,
            ordered,
            append_to_detached={scene.act_id: [scene.id]},
        )
    else:
        ordered = insert_scene(ordered, scene.act_id, scene.id, index, after_id)
        commit_order(session, show, snapshot, ordered)


def remove_from_order(
    session: Session,
    show: Show,
    act_ids: Iterable[int] = (),
    scene_ids: Iterable[int] = (),
) -> None:
    """
    Rewrite the order without some acts (and their scenes) and scenes.

    Call it before deleting the rows, in the same transaction: the order is joined up
    around the removed items, and the next act or scene becomes first if a first one
    is removed.

    :param session: Database session
    :param show: The show
    :param act_ids: Acts about to be deleted
    :param scene_ids: Scenes about to be deleted
    """
    act_ids, scene_ids = list(act_ids), list(scene_ids)
    snapshot = load_snapshot(session, show)
    ordered = remove_items(
        to_ordered(walk_order(snapshot)), act_ids=act_ids, scene_ids=scene_ids
    )
    commit_order(
        session, show, snapshot, ordered, removed_acts=act_ids, removed_scenes=scene_ids
    )


def change_scene_act(session: Session, show: Show, scene_id: int, act_id: int) -> None:
    """
    Move a scene to another act, rewriting both acts' chains together.

    See :func:`utils.show.running_order.plan_scene_act_change` for where it goes.

    :param session: Database session
    :param show: The show
    :param scene_id: The scene
    :param act_id: Its new act (in this show)
    """
    snapshot = load_snapshot(session, show)
    ordered, reassign, detached = plan_scene_act_change(
        walk_order(snapshot), scene_id, act_id
    )
    commit_order(
        session,
        show,
        snapshot,
        ordered,
        reassign_acts=reassign,
        append_to_detached=detached,
    )


def move_scene_to_front(
    session: Session, show: Show, act_id: int, scene_id: int
) -> None:
    """
    Make a scene the first scene of its act by moving it to the front.

    :param session: Database session
    :param show: The show
    :param act_id: The act
    :param scene_id: A scene of that act
    :raises PositionError: if the act, or the scene, is not in the running order
    """
    snapshot = load_snapshot(session, show)
    ordered = to_ordered(walk_order(snapshot))
    target = next((a for a in ordered if a.id == act_id), None)
    if target is None:
        raise PositionError("Act is not in the running order")
    if scene_id not in target.scenes:
        raise PositionError("Scene is not in the running order")
    target.scenes.remove(scene_id)
    target.scenes.insert(0, scene_id)
    commit_order(session, show, snapshot, ordered)
