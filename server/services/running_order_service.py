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

from models.show import Act, Scene, Show
from utils.show.running_order import (
    ActLink,
    ChainSnapshot,
    OrderedAct,
    SceneLink,
    rebuild_snapshot,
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


def write_chains(session: Session, show: Show, new: ChainSnapshot) -> None:
    """
    Write the differences between the database and *new* to the chain columns.

    :param session: Database session
    :param show: The show
    :param new: The chains to persist
    """
    show.first_act_id = new.first_act_id
    for act_id, link in new.acts.items():
        act = session.get(Act, act_id)
        if act is None:
            continue
        if act.previous_act_id != link.previous_act_id:
            act.previous_act_id = link.previous_act_id
        if act.first_scene_id != link.first_scene_id:
            act.first_scene_id = link.first_scene_id
    for scene_id, link in new.scenes.items():
        scene = session.get(Scene, scene_id)
        if scene is None:
            continue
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

    Rewrites the chains from *ordered*. Nothing is committed here.

    :param session: Database session
    :param show: The show
    :param old: The chains before the change
    :param ordered: The complete new in-order structure
    :param removed_acts: Acts about to be deleted by the caller
    :param removed_scenes: Scenes about to be deleted by the caller
    :param append_to_detached: Scenes to add to the end of acts that are not in the
        order (act id to scene ids)
    :param reassign_acts: Scenes that change act without being listed in *ordered*
        (scene id to new act id); they stay out of the order
    :raises RuntimeError: if the rewritten chains do not walk back to *ordered*
    """
    gone_acts = set(removed_acts)
    gone_scenes = set(removed_scenes)
    gone_scenes.update(s for s, link in old.scenes.items() if link.act_id in gone_acts)

    new = rebuild_snapshot(
        old, ordered, gone_acts, gone_scenes, append_to_detached, reassign_acts
    )
    walked = walk_order(new)
    expected = [(a.id, list(a.scenes)) for a in ordered]
    if [(a.id, list(a.scenes)) for a in walked.acts] != expected:
        raise RuntimeError("Rewritten chains do not reproduce the requested order")

    write_chains(session, show, new)
    # The chain columns were written directly; make the ORM relationships reload.
    session.expire_all()
