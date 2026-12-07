"""
The running-order engine for acts and scenes.

DigiScript stores the order of acts and scenes as linked lists
(``Show.first_act_id``, ``Act.previous_act_id``, ``Act.first_scene_id`` and
``Scene.previous_scene_id``). Rather than letting callers edit those pointers, every
reader and writer goes through this module, which

* walks the chains robustly (loops, forks, a first act in the middle of a chain and
  links to scenes in other acts never hang or break; every act and scene is listed
  exactly once, either "in the order" or "not in the order"),
* rewrites the chains from an ordered structure, so the pointers are only ever written
  from a complete, consistent order, and
* inserts, removes and moves items within that ordered structure.

This module is deliberately pure: it works on plain data (:class:`ChainSnapshot`) and
imports neither Tornado nor SQLAlchemy models. The database side lives in
:mod:`services.running_order_service`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Set


# =============================================================================
# Data
# =============================================================================


class ActLink(NamedTuple):
    """The persisted chain pointers of one act."""

    previous_act_id: Optional[int]
    first_scene_id: Optional[int]


class SceneLink(NamedTuple):
    """The persisted chain pointers of one scene."""

    act_id: Optional[int]
    previous_scene_id: Optional[int]


@dataclass(frozen=True)
class ChainSnapshot:
    """
    A plain-data copy of the persisted chains.

    :param first_act_id: ``Show.first_act_id``
    :param acts: act id to :class:`ActLink`
    :param scenes: scene id to :class:`SceneLink`
    """

    first_act_id: Optional[int]
    acts: Mapping[int, ActLink]
    scenes: Mapping[int, SceneLink]


@dataclass
class OrderedAct:
    """An act and its scenes, in order."""

    id: int
    scenes: List[int] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "scenes": list(self.scenes)}


@dataclass
class RunningOrder:
    """
    The result of walking a :class:`ChainSnapshot`.

    :param acts: acts reached from the first act, each with its reached scenes
    :param not_in_order_acts: ids of acts that were not reached, ascending
    :param not_in_order_scenes: ids of scenes not listed under an in-order act,
        ascending (this includes every scene of an act that is not in the order)
    :param detached_scene_walks: for acts that are not in the order, the scenes
        reached by walking from the act's own first scene
    """

    acts: List[OrderedAct]
    not_in_order_acts: List[int]
    not_in_order_scenes: List[int]
    detached_scene_walks: Dict[int, List[int]] = field(default_factory=dict)

    def flat_scenes(self) -> List[int]:
        """Return every in-order scene id, in running order."""
        return [scene_id for act in self.acts for scene_id in act.scenes]


class OrderStructureError(ValueError):
    """
    A proposed order is structurally invalid (unknown ids, duplicates, omissions).

    :param message: human readable description
    :param details: machine readable description, with the keys ``unknown``,
        ``duplicates`` and ``missing`` where relevant
    """

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class PositionError(ValueError):
    """An insert position (index / after id) is invalid."""


# =============================================================================
# Snapshots
# =============================================================================


def snapshot_from_show(show: Any) -> ChainSnapshot:
    """
    Build a :class:`ChainSnapshot` from a ``Show`` object (duck typed).

    :param show: an object with ``first_act_id``, ``act_list`` and ``scene_list``
    :returns: the snapshot
    """
    acts: Dict[int, ActLink] = {}
    scenes: Dict[int, SceneLink] = {}
    for act in show.act_list:
        acts[act.id] = ActLink(act.previous_act_id, act.first_scene_id)
        for scene in act.scene_list:
            scenes[scene.id] = SceneLink(scene.act_id, scene.previous_scene_id)
    for scene in show.scene_list:
        scenes[scene.id] = SceneLink(scene.act_id, scene.previous_scene_id)
    return ChainSnapshot(show.first_act_id, acts, scenes)


# =============================================================================
# Walking
# =============================================================================


def _follow(start: Optional[int], children: Mapping[int, List[int]]) -> List[int]:
    """Follow a chain from *start*, taking the earliest-created child each step."""
    out: List[int] = []
    seen: Set[int] = set()
    current = start
    while current is not None and current not in seen:
        seen.add(current)
        out.append(current)
        current = next((c for c in children.get(current, ()) if c not in seen), None)
    return out


def _act_children(snapshot: ChainSnapshot) -> Dict[int, List[int]]:
    children: Dict[int, List[int]] = defaultdict(list)
    for act_id in sorted(snapshot.acts):
        previous = snapshot.acts[act_id].previous_act_id
        if previous is None or previous == act_id or previous not in snapshot.acts:
            continue
        children[previous].append(act_id)
    return children


def _scene_children(snapshot: ChainSnapshot) -> Dict[int, List[int]]:
    """Scene chain children; a link to a scene in another act is ignored."""
    children: Dict[int, List[int]] = defaultdict(list)
    for scene_id in sorted(snapshot.scenes):
        link = snapshot.scenes[scene_id]
        previous = link.previous_scene_id
        if previous is None or previous == scene_id:
            continue
        previous_link = snapshot.scenes.get(previous)
        if previous_link is None or previous_link.act_id != link.act_id:
            continue
        children[previous].append(scene_id)
    return children


def _walk_act_scenes(
    snapshot: ChainSnapshot, act_id: int, children: Mapping[int, List[int]]
) -> List[int]:
    first = snapshot.acts[act_id].first_scene_id
    link = snapshot.scenes.get(first) if first is not None else None
    if link is None or link.act_id != act_id:
        return []
    return _follow(first, children)


def walk_order(snapshot: ChainSnapshot) -> RunningOrder:
    """
    Walk the chains into an ordered structure, tolerating bad data.

    Acts are reached by following ``previous_act_id`` links forwards from the show's
    first act. Scenes are reached from each act's first scene. Where several items
    follow the same one, the earliest created (lowest id) is taken. Loops end the walk,
    a first scene belonging to another act is ignored, and a scene linked after a scene
    in another act is not reached through that link. Anything not reached is reported
    as not in the order. Each act and scene appears exactly once overall.

    :param snapshot: the persisted chains
    :returns: the running order
    """
    act_children = _act_children(snapshot)
    scene_children = _scene_children(snapshot)

    first = snapshot.first_act_id if snapshot.first_act_id in snapshot.acts else None
    walked_act_ids = _follow(first, act_children)

    acts = [
        OrderedAct(act_id, _walk_act_scenes(snapshot, act_id, scene_children))
        for act_id in walked_act_ids
    ]
    walked_set = set(walked_act_ids)
    not_in_order_acts = sorted(set(snapshot.acts) - walked_set)
    detached = {
        act_id: _walk_act_scenes(snapshot, act_id, scene_children)
        for act_id in not_in_order_acts
    }
    listed = {scene_id for act in acts for scene_id in act.scenes}
    return RunningOrder(
        acts=acts,
        not_in_order_acts=not_in_order_acts,
        not_in_order_scenes=sorted(set(snapshot.scenes) - listed),
        detached_scene_walks=detached,
    )


# =============================================================================
# Chain rewriting
# =============================================================================


def rebuild_snapshot(
    snapshot: ChainSnapshot,
    ordered: List[OrderedAct],
    removed_acts: Iterable[int] = (),
    removed_scenes: Iterable[int] = (),
    append_to_detached: Optional[Mapping[int, List[int]]] = None,
    reassign_acts: Optional[Mapping[int, int]] = None,
) -> ChainSnapshot:
    """
    Compute the chains that represent *ordered*.

    Listed acts and scenes are linked in the order given (a scene takes the act it is
    listed under). Items not listed stay out of the order: their pointers are kept only
    where they cannot make a fork or a cross-act link, otherwise cleared. Removed items
    are dropped, and any pointer that referred to one is repaired.

    :param snapshot: the persisted chains
    :param ordered: the in-order structure to write
    :param removed_acts: acts that are being deleted
    :param removed_scenes: scenes that are being deleted (scenes of removed acts are
        removed too)
    :param append_to_detached: scenes to add to the end of an act that is not in the
        order (act id to scene ids), so a scene can be added to such an act
    :returns: the new chains
    :raises OrderStructureError: if *ordered* refers to unknown or removed items, or
        lists an item twice
    """
    gone_acts = set(removed_acts)
    gone_scenes = set(removed_scenes)
    for act_id in gone_acts:
        gone_scenes.update(
            s for s, link in snapshot.scenes.items() if link.act_id == act_id
        )

    # Detached walks must be taken before anything is removed.
    previous_walk = walk_order(snapshot)
    walks: Dict[int, List[int]] = {a.id: list(a.scenes) for a in previous_walk.acts}
    walks.update({a: list(s) for a, s in previous_walk.detached_scene_walks.items()})

    listed_acts = [a.id for a in ordered]
    listed_scene_ids = [s for a in ordered for s in a.scenes]
    if len(set(listed_acts)) != len(listed_acts) or len(set(listed_scene_ids)) != len(
        listed_scene_ids
    ):
        raise OrderStructureError("The order lists an act or scene more than once")
    bad = [a for a in listed_acts if a not in snapshot.acts or a in gone_acts] + [
        s for s in listed_scene_ids if s not in snapshot.scenes or s in gone_scenes
    ]
    if bad:
        raise OrderStructureError(
            "The order refers to acts or scenes that do not exist",
            {"unknown": {"ids": sorted(set(bad))}},
        )

    listed_scene_set = set(listed_scene_ids)
    survivors_acts = [a for a in snapshot.acts if a not in gone_acts]
    unlisted_acts = {a for a in survivors_acts if a not in set(listed_acts)}

    new_acts: Dict[int, ActLink] = {}
    new_scenes: Dict[int, SceneLink] = {}
    placed_scenes: Set[int] = set()

    def link_scenes(act_id: int, scene_ids: List[int]) -> Optional[int]:
        previous = None
        for scene_id in scene_ids:
            new_scenes[scene_id] = SceneLink(act_id, previous)
            placed_scenes.add(scene_id)
            previous = scene_id
        return scene_ids[0] if scene_ids else None

    previous_act: Optional[int] = None
    for act in ordered:
        first_scene = link_scenes(act.id, list(act.scenes))
        new_acts[act.id] = ActLink(previous_act, first_scene)
        previous_act = act.id

    for act_id in sorted(unlisted_acts):
        old_link = snapshot.acts[act_id]
        previous = old_link.previous_act_id
        keep_previous = (
            previous is not None and previous != act_id and previous in unlisted_acts
        )
        kept = [
            s
            for s in walks.get(act_id, [])
            + list((append_to_detached or {}).get(act_id, []))
            if s not in gone_scenes
            and s not in listed_scene_set
            and (reassign_acts or {}).get(s, act_id) == act_id
        ]
        first_scene = link_scenes(act_id, kept)
        new_acts[act_id] = ActLink(previous if keep_previous else None, first_scene)

    for scene_id, link in snapshot.scenes.items():
        if scene_id in gone_scenes or scene_id in placed_scenes:
            continue
        moved = reassign_acts or {}
        act_id = moved.get(scene_id, link.act_id)
        previous = link.previous_scene_id
        previous_link = snapshot.scenes.get(previous) if previous is not None else None
        keep = (
            previous_link is not None
            and previous not in gone_scenes
            and previous not in placed_scenes
            and moved.get(previous, previous_link.act_id) == act_id
            and previous != scene_id
        )
        new_scenes[scene_id] = SceneLink(act_id, previous if keep else None)

    first_act = ordered[0].id if ordered else None
    return ChainSnapshot(first_act, new_acts, new_scenes)


def to_ordered(order: RunningOrder) -> List[OrderedAct]:
    """Return a copy of the in-order structure of *order*."""
    return [OrderedAct(a.id, list(a.scenes)) for a in order.acts]


# =============================================================================
# Inserting
# =============================================================================


def _insert_index(
    items: List[int], index: Optional[int], after_id: Optional[int], what: str
) -> int:
    if index is not None and after_id is not None:
        raise PositionError("Give either an index or an item to insert after, not both")
    if after_id is not None:
        if after_id not in items:
            raise PositionError(f"The {what} to insert after is not in the order")
        return items.index(after_id) + 1
    if index is None:
        return len(items)
    if index < 0:
        raise PositionError("The index cannot be negative")
    return min(index, len(items))


def insert_act(
    ordered: List[OrderedAct],
    act_id: int,
    index: Optional[int] = None,
    after_id: Optional[int] = None,
) -> List[OrderedAct]:
    """
    Return *ordered* with a new act inserted.

    :param ordered: the in-order structure
    :param act_id: the new act
    :param index: zero based position to insert at (clamped to the end)
    :param after_id: insert straight after this in-order act
    :returns: a new structure; with neither argument the act goes last
    :raises PositionError: if the position is invalid
    """
    position = _insert_index([a.id for a in ordered], index, after_id, "act")
    result = [OrderedAct(a.id, list(a.scenes)) for a in ordered]
    result.insert(position, OrderedAct(act_id, []))
    return result


def insert_scene(
    ordered: List[OrderedAct],
    act_id: int,
    scene_id: int,
    index: Optional[int] = None,
    after_id: Optional[int] = None,
) -> List[OrderedAct]:
    """
    Return *ordered* with a new scene inserted into an act.

    :param ordered: the in-order structure
    :param act_id: the act the scene joins; it must be in *ordered*
    :param scene_id: the new scene
    :param index: zero based position within the act (clamped to the end)
    :param after_id: insert straight after this scene of the same act
    :returns: a new structure; with neither argument the scene goes last in its act
    :raises PositionError: if the act is not in the order or the position is invalid
    """
    result = [OrderedAct(a.id, list(a.scenes)) for a in ordered]
    target = next((a for a in result if a.id == act_id), None)
    if target is None:
        raise PositionError("The act is not in the running order")
    position = _insert_index(target.scenes, index, after_id, "scene")
    target.scenes.insert(position, scene_id)
    return result


def remove_items(
    ordered: List[OrderedAct],
    act_ids: Iterable[int] = (),
    scene_ids: Iterable[int] = (),
) -> List[OrderedAct]:
    """Return *ordered* without the given acts (and their scenes) and scenes."""
    gone_acts, gone_scenes = set(act_ids), set(scene_ids)
    return [
        OrderedAct(a.id, [s for s in a.scenes if s not in gone_scenes])
        for a in ordered
        if a.id not in gone_acts
    ]


def move_scene_to_act(
    ordered: List[OrderedAct], scene_id: int, act_id: int
) -> List[OrderedAct]:
    """Return *ordered* with a scene moved to the end of another act."""
    result = [OrderedAct(a.id, [s for s in a.scenes if s != scene_id]) for a in ordered]
    target = next((a for a in result if a.id == act_id), None)
    if target is None:
        raise PositionError("The act is not in the running order")
    target.scenes.append(scene_id)
    return result
