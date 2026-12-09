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

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple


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
    A proposed order is structurally invalid (unknown or duplicate ids).

    :param message: human readable description
    :param details: machine readable description: ``unknown`` (the ids that do not
        exist, were removed, or may not be used there) or ``duplicates`` (``acts`` /
        ``scenes`` listed more than once)
    """

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class PositionError(ValueError):
    """
    A requested position or move is not possible.

    Raised for an invalid insert position (index / after id), and for a move whose
    act or scene is not where the move needs it (for example, not in the order).
    """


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


def scenes_by_id(show: Any) -> Dict[int, Any]:
    """
    Map every scene :func:`snapshot_from_show` can see to its object (duck typed).

    Scenes are collected from the show and from each of its acts, so a scene attached
    to one of the show's acts but not to the show itself (old data) is still found
    when the walk lists it.

    :param show: an object with ``act_list`` and ``scene_list``
    :returns: scene id to scene
    """
    found = {scene.id: scene for scene in show.scene_list}
    for act in show.act_list:
        for scene in act.scene_list:
            found.setdefault(scene.id, scene)
    return found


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


def _gone_scenes(
    snapshot: ChainSnapshot, gone_acts: Set[int], removed_scenes: Iterable[int]
) -> Set[int]:
    """Return the removed scenes plus every scene of a removed act."""
    gone = set(removed_scenes)
    gone.update(s for s, link in snapshot.scenes.items() if link.act_id in gone_acts)
    return gone


def _check_listed(
    snapshot: ChainSnapshot,
    ordered: List[OrderedAct],
    gone_acts: Set[int],
    gone_scenes: Set[int],
) -> None:
    """Refuse an order that lists an item twice, or an unknown or removed item."""
    listed_acts = [a.id for a in ordered]
    listed_scenes = [s for a in ordered for s in a.scenes]
    duplicates = {
        "acts": sorted(a for a, n in Counter(listed_acts).items() if n > 1),
        "scenes": sorted(s for s, n in Counter(listed_scenes).items() if n > 1),
    }
    if any(duplicates.values()):
        raise OrderStructureError(
            "The order lists an act or scene more than once",
            {"duplicates": duplicates},
        )
    unknown = {
        "acts": sorted(set(listed_acts) - (set(snapshot.acts) - gone_acts)),
        "scenes": sorted(set(listed_scenes) - (set(snapshot.scenes) - gone_scenes)),
    }
    if any(unknown.values()):
        raise OrderStructureError(
            "The order refers to acts or scenes that do not exist", {"unknown": unknown}
        )


def _misplaced_appends(
    snapshot: ChainSnapshot,
    append_to_detached: Mapping[int, List[int]],
    reassign_acts: Mapping[int, int],
) -> Set[int]:
    """
    Return the scenes that cannot be appended where ``append_to_detached`` says.

    A scene must end up in that act (after any reassignment) and must not already be
    in the act's chain.
    """
    chains = walk_order(snapshot).detached_scene_walks
    return {
        scene_id
        for act_id, scene_ids in append_to_detached.items()
        for scene_id in scene_ids
        if scene_id in snapshot.scenes
        and (
            reassign_acts.get(scene_id, snapshot.scenes[scene_id].act_id) != act_id
            or scene_id in chains.get(act_id, ())
        )
    }


def _check_side_inputs(
    snapshot: ChainSnapshot,
    listed_acts: Set[int],
    listed_scenes: Set[int],
    gone_acts: Set[int],
    gone_scenes: Set[int],
    append_to_detached: Mapping[int, List[int]],
    reassign_acts: Mapping[int, int],
) -> None:
    """
    Refuse side inputs that do not describe items outside the order.

    ``append_to_detached`` must name surviving acts that are not listed, and surviving
    scenes that are not listed, belong to that act and are not already in its chain;
    ``reassign_acts`` must move surviving, unlisted scenes to surviving acts (which
    may be listed).
    """
    live_acts = set(snapshot.acts) - gone_acts
    live_scenes = set(snapshot.scenes) - gone_scenes
    bad_acts = {a for a in append_to_detached if a not in live_acts or a in listed_acts}
    bad_acts.update(a for a in reassign_acts.values() if a not in live_acts)
    bad_scenes = {
        s
        for scenes in append_to_detached.values()
        for s in scenes
        if s not in live_scenes or s in listed_scenes
    }
    bad_scenes.update(
        s for s in reassign_acts if s not in live_scenes or s in listed_scenes
    )
    bad_scenes.update(_misplaced_appends(snapshot, append_to_detached, reassign_acts))
    if bad_acts or bad_scenes:
        raise OrderStructureError(
            "Items placed outside the order must exist and not be in the order",
            {"unknown": {"acts": sorted(bad_acts), "scenes": sorted(bad_scenes)}},
        )


def _relinked_scene(
    snapshot: ChainSnapshot,
    scene_id: int,
    act_id: int,
    excluded: Set[int],
    reassign_acts: Mapping[int, int],
) -> SceneLink:
    """
    Return the link of a scene that is left outside the order.

    Its previous scene is kept only if that scene is also outside the order, survives,
    and ends up in the same act, so no cross-act link or link into the order can be
    made. A fork that already exists between scenes outside the order is left as it is.
    """
    previous = snapshot.scenes[scene_id].previous_scene_id
    previous_link = snapshot.scenes.get(previous) if previous is not None else None
    keep = (
        previous_link is not None
        and previous not in excluded
        and reassign_acts.get(previous, previous_link.act_id) == act_id
        and previous != scene_id
    )
    return SceneLink(act_id, previous if keep else None)


def _kept_in_detached_act(
    act_id: int,
    scene_ids: List[int],
    excluded: Set[int],
    reassign_acts: Mapping[int, int],
) -> List[int]:
    """Return the scenes that stay in a detached act's chain, in order."""
    return [
        s
        for s in scene_ids
        if s not in excluded and reassign_acts.get(s, act_id) == act_id
    ]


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
    :param reassign_acts: scenes that change act without being listed in *ordered*
        (scene id to new act id); they stay out of the order
    :returns: the new chains
    :raises OrderStructureError: if *ordered* refers to unknown or removed items or
        lists an item twice; if a side input names an unknown or removed item, or a
        scene that is listed in *ordered*; or if ``append_to_detached`` names a listed
        act, or a scene that would not be in that act or is already in its chain
        (a ``reassign_acts`` target may be a listed act)
    """
    append_to_detached = append_to_detached or {}
    reassign_acts = reassign_acts or {}
    gone_acts = set(removed_acts)
    gone_scenes = _gone_scenes(snapshot, gone_acts, removed_scenes)
    _check_listed(snapshot, ordered, gone_acts, gone_scenes)
    listed_acts = {a.id for a in ordered}
    listed_scenes = {s for a in ordered for s in a.scenes}
    _check_side_inputs(
        snapshot,
        listed_acts,
        listed_scenes,
        gone_acts,
        gone_scenes,
        append_to_detached,
        reassign_acts,
    )

    # Detached walks must be taken before anything is removed.
    previous_walk = walk_order(snapshot)
    walks: Dict[int, List[int]] = {a.id: list(a.scenes) for a in previous_walk.acts}
    walks.update({a: list(s) for a, s in previous_walk.detached_scene_walks.items()})

    new_acts: Dict[int, ActLink] = {}
    new_scenes: Dict[int, SceneLink] = {}

    def link_scenes(act_id: int, scene_ids: List[int]) -> Optional[int]:
        previous = None
        for scene_id in scene_ids:
            new_scenes[scene_id] = SceneLink(act_id, previous)
            previous = scene_id
        return scene_ids[0] if scene_ids else None

    previous_act: Optional[int] = None
    for act in ordered:
        new_acts[act.id] = ActLink(previous_act, link_scenes(act.id, list(act.scenes)))
        previous_act = act.id

    unlisted_acts = set(snapshot.acts) - gone_acts - listed_acts
    for act_id in sorted(unlisted_acts):
        previous = snapshot.acts[act_id].previous_act_id
        keep_previous = previous != act_id and previous in unlisted_acts
        candidates = walks.get(act_id, []) + list(append_to_detached.get(act_id, []))
        kept = _kept_in_detached_act(
            act_id, candidates, gone_scenes | listed_scenes, reassign_acts
        )
        new_acts[act_id] = ActLink(
            previous if keep_previous else None, link_scenes(act_id, kept)
        )

    excluded = gone_scenes | set(new_scenes)
    for scene_id, link in snapshot.scenes.items():
        if scene_id in excluded:
            continue
        act_id = reassign_acts.get(scene_id, link.act_id)
        new_scenes[scene_id] = _relinked_scene(
            snapshot, scene_id, act_id, excluded, reassign_acts
        )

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


def plan_scene_act_change(
    current: RunningOrder, scene_id: int, act_id: int
) -> Tuple[List[OrderedAct], Optional[Dict[int, int]], Optional[Dict[int, List[int]]]]:
    """
    Work out the order for moving a scene to another act.

    If the scene and its new act are both in the order, the scene goes to the end of
    the new act. Otherwise it changes act and ends up outside the order: a scene that
    was already outside stays there, and a scene that was in the order leaves it
    because its new act is not in the order. If the new act is outside the order, the
    scene joins the end of that act's own chain.

    :param current: the walk of the persisted chains
    :param scene_id: the scene that changes act
    :param act_id: its new act
    :returns: ``(ordered, reassign_acts, append_to_detached)``, the arguments for
        rewriting the chains
    """
    ordered = to_ordered(current)
    in_order_acts = {a.id for a in current.acts}
    if scene_id in current.flat_scenes() and act_id in in_order_acts:
        return move_scene_to_act(ordered, scene_id, act_id), None, None
    detached = {act_id: [scene_id]} if act_id not in in_order_acts else None
    return remove_items(ordered, scene_ids=[scene_id]), {scene_id: act_id}, detached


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
