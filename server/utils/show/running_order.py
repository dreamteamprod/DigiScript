"""
The running-order engine for acts and scenes.

DigiScript stores the order of acts and scenes as linked lists
(``Show.first_act_id``, ``Act.previous_act_id``, ``Act.first_scene_id`` and
``Scene.previous_scene_id``). Rather than letting callers edit those pointers, every
reader and writer goes through this module, which

* walks the chains robustly (loops, forks, a first act in the middle of a chain and
  links to scenes in other acts never hang or break; every act and scene is listed
  exactly once, either "in the order" or "not in the order"),
* knows what the script requires (the order in which every script revision first
  reaches each scene) and judges proposed changes against it,
* proposes a repaired order for any show, bringing in items left out of the order
  and putting items in the script into their required order (:func:`suggest_order`),
  and adds single items where the script puts them (:func:`add_to_order`),
* rewrites the chains from an ordered structure, so the pointers are only ever written
  from a complete, consistent order,
* inserts, removes and moves items within that ordered structure
  (:func:`insert_act`, :func:`insert_scene`, :func:`remove_items`,
  :func:`move_scene_to_act`, :func:`plan_scene_act_change`), and
* works out which scenes a change moved (:func:`moved_scenes`), for the crew
  assignment rules.

This module is deliberately pure: it works on plain data (:class:`ChainSnapshot`,
:class:`ScriptContext`) and imports neither Tornado nor SQLAlchemy models. The database
side lives in :mod:`services.running_order_service`.

Terminology:

* A scene is **in the script** if any revision has a line in it.
* A revision's **script order** is the order in which its linked line list first reaches
  each scene.
* For two scenes in the script, the **required order** is the one every revision
  containing both agrees on. If revisions conflict, the current revision decides; if the
  current revision does not contain both, there is no requirement for that pair.
* A **disagreement** is a pair listed in the running order the opposite way round from
  its required order. Acts are judged by the flattened order of their scenes.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from typing import (
    Any,
    Dict,
    FrozenSet,
    Iterable,
    Iterator,
    List,
    Literal,
    Mapping,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)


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

    def to_payload(self) -> Dict[str, Any]:
        """Return the ``acts`` / ``not_in_order`` part of the API payload."""
        return {
            "acts": [act.to_dict() for act in self.acts],
            "not_in_order": {
                "acts": list(self.not_in_order_acts),
                "scenes": list(self.not_in_order_scenes),
            },
        }


class OrderStructureError(ValueError):
    """
    A proposed order is structurally invalid (unknown or duplicate ids).

    :param message: human readable description
    :param details: machine readable description: ``unknown`` (the ids that do not
        exist, were removed, or may not be used there), ``duplicates`` (``acts`` /
        ``scenes`` listed more than once) or, from :func:`check_structure`,
        ``missing`` (in-order ``acts`` / ``scenes`` left out)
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


def order_token(snapshot: ChainSnapshot) -> str:
    """
    Return a stable token identifying the persisted order.

    The token covers every chain pointer (first act, each act's previous act and first
    scene, each scene's act and previous scene) and nothing else, so renaming an item
    does not change it but any reorder, add or delete does.

    :param snapshot: the persisted chains
    :returns: a 16 character hex digest
    """
    payload = {
        "first": snapshot.first_act_id,
        "acts": sorted([i, *link] for i, link in snapshot.acts.items()),
        "scenes": sorted([i, *link] for i, link in snapshot.scenes.items()),
    }
    digest = hashlib.sha256(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return digest[:16]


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
# Script knowledge
# =============================================================================


@dataclass(frozen=True)
class RevisionScript:
    """
    What one script revision says about scenes.

    :param id: revision id
    :param number: the revision number shown to users
    :param scene_order: scene ids in the order the revision's linked line list first
        reaches them
    :param pages: scene id to ``(first page, last page)`` over the scene's lines
    """

    id: int
    number: Optional[int]
    scene_order: Tuple[int, ...]
    pages: Mapping[int, Tuple[int, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class Requirement:
    """
    The script requires *earlier* to come before *later*.

    :param source: ``"current"`` when the current revision contains both scenes (so it
        decides), ``"other_revision"`` when it does not and the other revisions that
        contain both agree
    :param revision_ids: the revisions the requirement comes from
    """

    earlier: int
    later: int
    source: str
    revision_ids: Tuple[int, ...]


@dataclass(frozen=True)
class Disagreement:
    """A pair listed *first* then *second* that the script requires the other way."""

    first: int
    second: int
    source: str
    revision_ids: Tuple[int, ...]

    @property
    def key(self) -> Tuple[int, int]:
        return (self.first, self.second)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "first_scene_id": self.first,
            "second_scene_id": self.second,
            "source": self.source,
            "revision_ids": list(self.revision_ids),
        }


class ScriptContext:
    """
    The script's knowledge of scene order across every revision.

    :param revisions: one :class:`RevisionScript` per revision
    :param current_revision_id: the id of the current revision, if any
    """

    def __init__(
        self,
        revisions: Iterable[RevisionScript],
        current_revision_id: Optional[int] = None,
    ):
        self._revisions: Tuple[RevisionScript, ...] = tuple(revisions)
        self._current_revision_id = current_revision_id
        self._ranks: Dict[int, Dict[int, int]] = {
            rev.id: {scene: i for i, scene in enumerate(rev.scene_order)}
            for rev in self._revisions
        }
        self._by_id = {rev.id: rev for rev in self._revisions}
        # Scenes that have lines but that the linked list never reaches still count as
        # "in the script"; they just have no position.
        self._scenes_in_script: FrozenSet[int] = frozenset(
            scene for rev in self._revisions for scene in (*rev.scene_order, *rev.pages)
        )

    @property
    def revisions(self) -> Tuple[RevisionScript, ...]:
        """The revisions, read-only (the lookups below are built from them)."""
        return self._revisions

    @property
    def current_revision_id(self) -> Optional[int]:
        """The id of the current revision, if any."""
        return self._current_revision_id

    @property
    def scenes_in_script(self) -> FrozenSet[int]:
        """The scenes any revision has a line in."""
        return self._scenes_in_script

    @classmethod
    def empty(cls) -> "ScriptContext":
        """Return a context for a show with no script lines."""
        return cls([], None)

    def requirement(self, a: int, b: int) -> Optional[Requirement]:
        """
        Return what the script requires of the pair *a*, *b*, if anything.

        :param a: a scene id
        :param b: a different scene id
        :returns: the requirement, or ``None`` if the script requires no order
        """
        verdicts: Dict[int, bool] = {}
        for rev in self.revisions:
            ranks = self._ranks[rev.id]
            if a in ranks and b in ranks:
                verdicts[rev.id] = ranks[a] < ranks[b]
        if not verdicts:
            return None

        if self.current_revision_id in verdicts:
            a_first = verdicts[self.current_revision_id]
            source = "current"
            revision_ids: Tuple[int, ...] = (self.current_revision_id,)
        else:
            values = set(verdicts.values())
            if len(values) > 1:
                return None
            a_first = values.pop()
            source = "other_revision"
            revision_ids = tuple(sorted(verdicts))
        earlier, later = (a, b) if a_first else (b, a)
        return Requirement(earlier, later, source, revision_ids)

    def disagreements(self, flat_scenes: List[int]) -> List[Disagreement]:
        """
        Return every pair in *flat_scenes* that is listed against the script.

        :param flat_scenes: scene ids in running order
        :returns: the disagreements, in running order
        """
        scripted = [s for s in flat_scenes if s in self.scenes_in_script]
        found: List[Disagreement] = []
        for i, first in enumerate(scripted):
            for second in scripted[i + 1 :]:
                req = self.requirement(first, second)
                if req and req.earlier == second:
                    found.append(
                        Disagreement(first, second, req.source, req.revision_ids)
                    )
        return found

    def pages_for(
        self, scene_id: int, preferred: Iterable[int] = ()
    ) -> Optional[Dict[str, int]]:
        """
        Return the page range of a scene, preferring the given revisions.

        :param scene_id: the scene
        :param preferred: revision ids to try first (the current revision is always
            tried before the others)
        :returns: ``{"revision_id", "first", "last"}`` or ``None``
        """
        candidates = list(preferred)
        if self.current_revision_id is not None:
            candidates.append(self.current_revision_id)
        candidates.extend(rev.id for rev in self.revisions)
        for rev_id in candidates:
            rev = self._by_id.get(rev_id)
            if rev and scene_id in rev.pages:
                first, last = rev.pages[scene_id]
                return {"revision_id": rev.id, "first": first, "last": last}
        return None

    def revisions_with_scene(self, scene_id: int) -> List[int]:
        """Return the ids of the revisions that have lines in *scene_id*."""
        return [rev.id for rev in self.revisions if scene_id in rev.pages]

    def revision_numbers(self, revision_ids: Iterable[int]) -> List[Dict[str, Any]]:
        """Return ``{"id", "revision"}`` for each revision id."""
        return [
            {"id": rid, "revision": self._by_id[rid].number}
            for rid in revision_ids
            if rid in self._by_id
        ]


# =============================================================================
# Validation (rules 1-5)
# =============================================================================

ViolationKind = Literal["script_order", "change_of_act", "other_revision"]

KIND_SCRIPT_ORDER: ViolationKind = "script_order"
KIND_CHANGE_OF_ACT: ViolationKind = "change_of_act"
KIND_OTHER_REVISION: ViolationKind = "other_revision"


@dataclass(frozen=True)
class Violation:
    """
    A reason a proposed change is refused.

    :param kind: ``script_order``, ``change_of_act`` or ``other_revision``
    :param scene_ids: the scenes involved
    :param details: kind specific details, JSON serialisable
    """

    kind: ViolationKind
    scene_ids: Tuple[int, ...]
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Serialise; ``kind`` and ``scene_ids`` always win over a details key."""
        return {**self.details, "kind": self.kind, "scene_ids": list(self.scene_ids)}


def flatten(order: Iterable[OrderedAct]) -> List[int]:
    """Return the scene ids of an ordered structure, in order."""
    return [scene_id for act in order for scene_id in act.scenes]


def validate_change(
    old: List[OrderedAct],
    new: List[OrderedAct],
    old_scene_acts: Mapping[int, Optional[int]],
    context: ScriptContext,
    reassign_acts: Optional[Mapping[int, int]] = None,
) -> List[Violation]:
    """
    Judge a change of order against the script-order rules.

    1. A change is refused if it creates a disagreement that was not there before.
    2. A scene in the script cannot change act.
    3. Scenes not in the script, and acts whose scenes are all outside it, move freely.
    4. An interval belongs to its act and moves with it (nothing to check: the
       interval is a property of the act).
    5. Moves that reduce disagreement and add none are allowed.

    :param old: the current in-order structure
    :param new: the proposed in-order structure
    :param old_scene_acts: each scene's persisted act id (including scenes not in the
        order)
    :param context: the script knowledge
    :param reassign_acts: scenes that change act without being listed in *new*
        (scene id to its new act id)
    :returns: the violations; empty means the change is allowed
    """
    violations: List[Violation] = []

    new_acts: Dict[int, int] = {s: a.id for a in new for s in a.scenes}
    new_acts.update(reassign_acts or {})
    for scene_id, to_act in new_acts.items():
        old_act = old_scene_acts.get(scene_id)
        if (
            old_act is not None
            and old_act != to_act
            and scene_id in context.scenes_in_script
        ):
            violations.append(
                Violation(
                    KIND_CHANGE_OF_ACT,
                    (scene_id,),
                    {
                        "from_act_id": old_act,
                        "to_act_id": to_act,
                        "pages": {str(scene_id): context.pages_for(scene_id)},
                        "revision_ids": context.revisions_with_scene(scene_id),
                    },
                )
            )

    existing = {d.key for d in context.disagreements(flatten(old))}
    for dis in context.disagreements(flatten(new)):
        if dis.key in existing:
            continue
        kind = KIND_SCRIPT_ORDER if dis.source == "current" else KIND_OTHER_REVISION
        violations.append(
            Violation(
                kind,
                (dis.first, dis.second),
                {
                    "required_earlier": dis.second,
                    "required_later": dis.first,
                    "revision_ids": list(dis.revision_ids),
                    "revisions": context.revision_numbers(dis.revision_ids),
                    "pages": {
                        str(s): context.pages_for(s, dis.revision_ids)
                        for s in (dis.first, dis.second)
                    },
                },
            )
        )
    return violations


# =============================================================================
# Structure checks and chain rewriting
# =============================================================================


def check_structure(
    snapshot: ChainSnapshot, ordered: List[OrderedAct], current: RunningOrder
) -> None:
    """
    Check that a proposed order is a legal arrangement of the show's items.

    Every act and scene must exist and be listed at most once, and every item that is
    currently in the order must be listed (items that are not in the order may be left
    out, and then stay out).

    :param snapshot: the persisted chains
    :param ordered: the proposed structure
    :param current: the current walk of *snapshot*
    :raises OrderStructureError: if the structure is not acceptable
    """
    act_ids = [a.id for a in ordered]
    scene_ids = [s for a in ordered for s in a.scenes]
    unknown = {
        "acts": sorted({a for a in act_ids if a not in snapshot.acts}),
        "scenes": sorted({s for s in scene_ids if s not in snapshot.scenes}),
    }
    act_counts, scene_counts = Counter(act_ids), Counter(scene_ids)
    duplicates = {
        "acts": sorted(a for a, n in act_counts.items() if n > 1),
        "scenes": sorted(s for s, n in scene_counts.items() if n > 1),
    }
    missing = {
        "acts": sorted({a.id for a in current.acts} - set(act_ids)),
        "scenes": sorted(set(current.flat_scenes()) - set(scene_ids)),
    }
    if any(unknown.values()):
        raise OrderStructureError(
            "The order refers to acts or scenes that do not exist", {"unknown": unknown}
        )
    if any(duplicates.values()):
        raise OrderStructureError(
            "The order lists an act or scene more than once",
            {"duplicates": duplicates},
        )
    if any(missing.values()):
        raise OrderStructureError(
            "The order leaves out acts or scenes that are in the running order",
            {"missing": missing},
        )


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


def copy_order(ordered: Iterable[OrderedAct]) -> List[OrderedAct]:
    """Return a copy of an in-order structure that can be changed freely."""
    return [OrderedAct(a.id, list(a.scenes)) for a in ordered]


def to_ordered(order: RunningOrder) -> List[OrderedAct]:
    """Return a copy of the in-order structure of *order*."""
    return copy_order(order.acts)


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
    result = copy_order(ordered)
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
    result = copy_order(ordered)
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


def _always_in_longest_increasing(values: List[int]) -> Set[int]:
    """Return the indices that belong to *every* longest increasing subsequence."""
    count = len(values)
    ending = [1] * count
    starting = [1] * count
    for i in range(count):
        for j in range(i):
            if values[j] < values[i]:
                ending[i] = max(ending[i], ending[j] + 1)
    for i in range(count - 1, -1, -1):
        for j in range(i + 1, count):
            if values[j] > values[i]:
                starting[i] = max(starting[i], starting[j] + 1)
    best = max(ending, default=0)
    on_some = [i for i in range(count) if ending[i] + starting[i] - 1 == best]
    return {i for i in on_some if sum(ending[j] == ending[i] for j in on_some) == 1}


def moved_scenes(old: List[OrderedAct], new: List[OrderedAct]) -> Set[int]:
    """
    Return the scenes a change of order moved.

    A scene that changes act has moved. Within an act, scenes that keep their act are
    compared by their old order: a scene stayed put if it belongs to *every* longest
    subsequence of scenes still in their old relative order (not necessarily next to
    each other); the others moved. So dragging a scene across two or more others moves
    just that scene, while swapping two neighbours (dragging one by a single place) is
    ambiguous and moves both. Moving a whole act, or inserting or removing a scene
    elsewhere, moves none of the scenes that keep their relative order. Scenes that are
    new, or no longer listed, are not reported.

    :param old: the in-order structure before the change
    :param new: the in-order structure after the change
    :returns: the ids of the scenes that moved
    """
    old_act = {s: a.id for a in old for s in a.scenes}
    old_index = {s: i for a in old for i, s in enumerate(a.scenes)}
    moved: Set[int] = set()
    for act in new:
        stayers = []
        for scene_id in act.scenes:
            if scene_id not in old_act:
                continue
            if old_act[scene_id] != act.id:
                moved.add(scene_id)
            else:
                stayers.append(scene_id)
        stable = _always_in_longest_increasing([old_index[s] for s in stayers])
        moved.update(s for i, s in enumerate(stayers) if i not in stable)
    return moved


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


# =============================================================================
# Suggested order
# =============================================================================

SuggestedStatus = Literal["in_order", "moved", "added_script", "added_created"]

#: Was in the order, and keeps its place relative to the other items that were.
STATUS_IN_ORDER: SuggestedStatus = "in_order"
#: Was in the order, and the suggestion moves it (see :func:`_moved_items`).
STATUS_MOVED: SuggestedStatus = "moved"
#: Was not in the order; placed where the script puts it.
STATUS_ADDED_SCRIPT: SuggestedStatus = "added_script"
#: Was not in the order and has no script lines; placed by creation order and links.
STATUS_ADDED_CREATED: SuggestedStatus = "added_created"


@dataclass(frozen=True)
class SuggestedScene:
    """A scene in a suggested order, with why it is where it is."""

    id: int
    status: SuggestedStatus
    page: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "status": self.status, "page": self.page}


@dataclass(frozen=True)
class SuggestedAct:
    """An act in a suggested order, with why it is where it is."""

    id: int
    status: SuggestedStatus
    page: Optional[int] = None
    scenes: Tuple[SuggestedScene, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "page": self.page,
            "scenes": [s.to_dict() for s in self.scenes],
        }


@dataclass(frozen=True)
class Suggestion:
    """A proposed complete order."""

    acts: Tuple[SuggestedAct, ...]

    def ordered(self) -> List[OrderedAct]:
        """Return the suggestion as a plain ordered structure."""
        return [OrderedAct(a.id, [s.id for s in a.scenes]) for a in self.acts]

    def to_payload(self) -> Dict[str, Any]:
        return {"acts": [a.to_dict() for a in self.acts]}


def _complete(
    walked: List[int],
    everything: Iterable[int],
    previous_of: Mapping[int, Optional[int]],
) -> List[int]:
    """
    Append the items the walk did not reach, in creation order.

    Chains of linked items are kept together: an unplaced item whose previous item is
    already placed starts a chain that is followed link by link. Where several items
    name the same previous item (a fork), only the lowest id follows it directly; the
    others come later, in id order, so a fork sibling of a walked item is not
    necessarily straight after it.
    """
    ids = set(everything)
    placed: List[int] = list(walked)
    seen: Set[int] = set(walked)
    children: Dict[int, List[int]] = defaultdict(list)
    for item in sorted(ids):
        prev = previous_of.get(item)
        if prev is not None and prev in ids and prev != item:
            children[prev].append(item)

    def follow(start: int) -> None:
        current: Optional[int] = start
        while current is not None and current not in seen:
            seen.add(current)
            placed.append(current)
            current = next((c for c in children[current] if c not in seen), None)

    def starts_a_chain(item: int) -> bool:
        prev = previous_of.get(item)
        return prev is None or prev not in ids or prev in seen or prev == item

    for item in sorted(ids):
        if item not in seen and starts_a_chain(item):
            follow(item)
    for item in sorted(ids):  # pure loops with no head
        if item not in seen:
            follow(item)
    return placed


def _topological(base: List[int], edges: Set[Tuple[int, int]]) -> List[int]:
    """
    Sort *base* so edges ``(x, y)`` put x before y, otherwise keeping base order.

    If the edges form a cycle, the earliest remaining item is taken anyway, so some
    edges are broken; callers must check the result.
    """
    remaining = list(base)
    incoming: Dict[int, Set[int]] = defaultdict(set)
    for x, y in edges:
        if x in base and y in base and x != y:
            incoming[y].add(x)
    result: List[int] = []
    done: Set[int] = set()
    while remaining:
        pick = next((i for i in remaining if incoming[i] <= done), remaining[0])
        remaining.remove(pick)
        done.add(pick)
        result.append(pick)
    return result


def _sort_by_script(
    base: List[int], scripted: Set[int], edges: Set[Tuple[int, int]]
) -> List[int]:
    """
    Put scripted items into their required order.

    Each item outside the script stays after whatever preceded it in *base*.
    """
    head: List[int] = []
    tails: Dict[int, List[int]] = {}
    current: Optional[int] = None
    for item in base:
        if item in scripted:
            current = item
            tails[item] = []
        elif current is None:
            head.append(item)
        else:
            tails[current].append(item)
    ordered = _topological([i for i in base if i in scripted], edges)
    out = list(head)
    for item in ordered:
        out.append(item)
        out.extend(tails[item])
    return out


def _requirements(
    context: ScriptContext, scene_ids: Iterable[int]
) -> Iterator[Requirement]:
    """Yield what the script requires of each pair of the scenes."""
    for a, b in combinations(sorted(scene_ids), 2):
        requirement = context.requirement(a, b)
        if requirement is not None:
            yield requirement


def _scene_order_for_act(
    snapshot: ChainSnapshot,
    context: ScriptContext,
    act_id: int,
    walked: List[int],
) -> List[int]:
    """
    Order one act's scenes.

    The walked scenes come first, then the act's other scenes (see :func:`_complete`).
    The scenes that are in the script are then sorted into their required order, and
    each other scene stays after whatever preceded it (see :func:`_sort_by_script`).
    """
    own = [s for s, link in snapshot.scenes.items() if link.act_id == act_id]
    previous = {s: snapshot.scenes[s].previous_scene_id for s in own}
    base = _complete(walked, own, previous)
    scripted = {s for s in own if s in context.scenes_in_script}
    edges = {(r.earlier, r.later) for r in _requirements(context, scripted)}
    return _sort_by_script(base, scripted, edges)


def _act_edges(
    snapshot: ChainSnapshot, context: ScriptContext
) -> Tuple[Set[int], Set[Tuple[int, int]]]:
    """Return the acts with script lines, and the act pairs the script orders."""
    scene_act = {
        s: snapshot.scenes[s].act_id
        for s in context.scenes_in_script
        if s in snapshot.scenes and snapshot.scenes[s].act_id in snapshot.acts
    }
    edges = {
        (scene_act[r.earlier], scene_act[r.later])
        for r in _requirements(context, scene_act)
        if scene_act[r.earlier] != scene_act[r.later]
    }
    return set(scene_act.values()), edges


def _moved_items(walked: List[int], final: List[int]) -> Set[int]:
    """
    Return the walked items the suggestion moves.

    Like :func:`moved_scenes`: an item keeps its place if it belongs to every longest
    subsequence of walked items still in their walked order; jumping one item over
    two or more others moves only that item (swapping two neighbours moves both).
    """
    rank = {item: i for i, item in enumerate(walked)}
    kept = [item for item in final if item in rank]
    stable = _always_in_longest_increasing([rank[item] for item in kept])
    return {item for i, item in enumerate(kept) if i not in stable}


def _status(
    item: int, walked: Set[int], moved: Set[int], scripted: bool
) -> SuggestedStatus:
    if item not in walked:
        return STATUS_ADDED_SCRIPT if scripted else STATUS_ADDED_CREATED
    return STATUS_MOVED if item in moved else STATUS_IN_ORDER


def _first_page(context: ScriptContext, scene_ids: Iterable[int]) -> Optional[int]:
    pages = [
        p["first"] for p in (context.pages_for(s) for s in scene_ids) if p is not None
    ]
    return min(pages) if pages else None


def suggest_order(snapshot: ChainSnapshot, context: ScriptContext) -> Suggestion:
    """
    Build a complete proposed order for any show.

    Items left out of the order are brought in, and items in the script are put into
    their required order (which can move items that are in the order). For acts, and
    for the scenes in each act:

    1. take the walked order, then the rest in the order they were created, keeping
       chains of linked items together (see :func:`_complete`);
    2. put the items in the script into their required order; each item outside the
       script stays after whatever preceded it.

    The result can still disagree with the script when the requirements form a cycle
    (see :func:`_topological`); use :func:`suggest_clean_order` for a result that is
    guaranteed to be clean.

    :param snapshot: the persisted chains
    :param context: the script knowledge
    :returns: the suggestion, with a status and page for each item
    """
    current = walk_order(snapshot)
    walked_acts = [a.id for a in current.acts]
    walked_act_set = set(walked_acts)
    scene_walks = {a.id: list(a.scenes) for a in current.acts}
    scene_walks.update(current.detached_scene_walks)

    scripted_acts, act_edges = _act_edges(snapshot, context)
    act_prev = {a: snapshot.acts[a].previous_act_id for a in snapshot.acts}
    final_acts = _sort_by_script(
        _complete(walked_acts, snapshot.acts, act_prev), scripted_acts, act_edges
    )
    moved_acts = _moved_items(walked_acts, final_acts)

    suggested: List[SuggestedAct] = []
    for act_id in final_acts:
        # scenes of an act that was not in the order were not in the order either
        walked_here = scene_walks.get(act_id, []) if act_id in walked_act_set else []
        final = _scene_order_for_act(
            snapshot, context, act_id, scene_walks.get(act_id, [])
        )
        moved = _moved_items(walked_here, final)
        scenes = tuple(
            SuggestedScene(
                s,
                _status(s, set(walked_here), moved, s in context.scenes_in_script),
                _first_page(context, [s]),
            )
            for s in final
        )
        suggested.append(
            SuggestedAct(
                act_id,
                _status(act_id, walked_act_set, moved_acts, act_id in scripted_acts),
                _first_page(
                    context, [s for s in final if s in context.scenes_in_script]
                ),
                scenes,
            )
        )
    return Suggestion(tuple(suggested))


# =============================================================================
# Clean suggestions and "add to order"
# =============================================================================

REASON_NO_CLEAN_ORDER = "no_clean_order"
REASON_NO_CLEAN_POSITION = "no_clean_position"


def describe_conflict(
    disagreement: Disagreement,
    context: ScriptContext,
    scene_acts: Mapping[int, int],
) -> Dict[str, Any]:
    """
    Describe a pair of scenes listed the opposite way round from the script.

    :param disagreement: the pair as the order lists it
    :param context: the script knowledge
    :param scene_acts: each scene's act id
    :returns: JSON-serialisable description: the scenes, their acts, which must come
        first, and the revisions the requirement comes from
    """
    return {
        "scene_ids": [disagreement.first, disagreement.second],
        "act_ids": [scene_acts[disagreement.first], scene_acts[disagreement.second]],
        "required_earlier": disagreement.second,
        "required_later": disagreement.first,
        "source": disagreement.source,
        "revision_ids": list(disagreement.revision_ids),
        "revisions": context.revision_numbers(disagreement.revision_ids),
        "pages": {
            str(s): context.pages_for(s, disagreement.revision_ids)
            for s in (disagreement.first, disagreement.second)
        },
    }


def _describe_all(
    disagreements: Iterable[Disagreement],
    context: ScriptContext,
    ordered: Sequence[OrderedAct],
) -> List[Dict[str, Any]]:
    scene_acts = {s: a.id for a in ordered for s in a.scenes}
    return [describe_conflict(d, context, scene_acts) for d in disagreements]


class NoCleanOrder:
    """
    No complete order avoids every disagreement with the script.

    :param conflicts: the pairs the best attempt still lists the wrong way round,
        described by :func:`describe_conflict`
    """

    def __init__(self, conflicts: List[Dict[str, Any]]):
        self.conflicts = conflicts

    def to_payload(self) -> Dict[str, Any]:
        return {
            "suggestion": None,
            "reason": REASON_NO_CLEAN_ORDER,
            "conflicts": self.conflicts,
        }


def suggest_clean_order(
    snapshot: ChainSnapshot, context: ScriptContext
) -> Suggestion | NoCleanOrder:
    """
    Return a suggested order only if it has no disagreement with the script.

    When revisions require inconsistent orders, or the script interleaves acts, no
    order satisfies every pair; the user then has to decide by hand, so no suggestion is
    offered and the conflicting pairs are returned instead.

    :param snapshot: the persisted chains
    :param context: the script knowledge
    :returns: a :class:`Suggestion` that a ``PUT`` would accept, or :class:`NoCleanOrder`
    """
    suggestion = suggest_order(snapshot, context)
    ordered = suggestion.ordered()
    bad = context.disagreements(flatten(ordered))
    if not bad:
        return suggestion
    return NoCleanOrder(_describe_all(bad, context, ordered))


class NoCleanPosition(Exception):
    """
    Placing an item where the script puts it would create a disagreement.

    :param conflicts: the new disagreements, described by :func:`describe_conflict`
    """

    def __init__(self, conflicts: List[Dict[str, Any]]):
        super().__init__("No position avoids disagreeing with the script")
        self.conflicts = conflicts


def _first_required_after(
    context: ScriptContext,
    items: List[int],
    scenes_of: Mapping[int, List[int]],
    new: int,
) -> int:
    """Index of the first item whose scenes the script places after *new*'s."""
    for index, other in enumerate(items):
        for mine in scenes_of[new]:
            if any(
                (req := context.requirement(mine, theirs)) and req.earlier == mine
                for theirs in scenes_of[other]
            ):
                return index
    return len(items)


def _place_act(
    snapshot: ChainSnapshot,
    context: ScriptContext,
    current: RunningOrder,
    act_id: int,
) -> List[OrderedAct]:
    if act_id not in snapshot.acts:
        raise PositionError("The act does not exist")
    if act_id in {a.id for a in current.acts}:
        raise PositionError("The act is already in the running order")
    ordered = to_ordered(current)
    scenes = _scene_order_for_act(
        snapshot, context, act_id, current.detached_scene_walks.get(act_id, [])
    )
    scenes_of = {a.id: a.scenes for a in ordered}
    scenes_of[act_id] = scenes
    position = _first_required_after(
        context, [a.id for a in ordered], scenes_of, act_id
    )
    ordered.insert(position, OrderedAct(act_id, scenes))
    return ordered


def _place_scene(
    snapshot: ChainSnapshot,
    context: ScriptContext,
    current: RunningOrder,
    scene_id: Optional[int],
) -> List[OrderedAct]:
    if scene_id is None or scene_id not in snapshot.scenes:
        raise PositionError("The scene does not exist")
    if scene_id in current.flat_scenes():
        raise PositionError("The scene is already in the running order")
    ordered = to_ordered(current)
    target = next(
        (a for a in ordered if a.id == snapshot.scenes[scene_id].act_id), None
    )
    if target is None:
        raise PositionError("The scene's act is not in the running order")
    scenes_of = {s: [s] for s in [*target.scenes, scene_id]}
    position = _first_required_after(context, target.scenes, scenes_of, scene_id)
    target.scenes.insert(position, scene_id)
    return ordered


def add_to_order(
    snapshot: ChainSnapshot,
    context: ScriptContext,
    act_id: Optional[int] = None,
    scene_id: Optional[int] = None,
) -> List[OrderedAct]:
    """
    Put an item that is not in the order into it, where the script puts it.

    The item goes before the first item the script places after it, otherwise at the
    end; an act brings its scenes. If that position creates a disagreement that was not
    there before, the item is refused: no other position could avoid it, because any
    later position puts the item after something the script requires after it, and any
    earlier position keeps every disagreement the preferred one has.

    :param snapshot: the persisted chains
    :param context: the script knowledge
    :param act_id: the act to add (give this or *scene_id*)
    :param scene_id: the scene to add; its act must already be in the order
    :returns: the new complete in-order structure
    :raises PositionError: if the item is unknown, already in the order, or a scene's
        act is not in the order
    :raises NoCleanPosition: if the position creates a new disagreement
    """
    current = walk_order(snapshot)
    known = {d.key for d in context.disagreements(current.flat_scenes())}
    if act_id is not None:
        ordered = _place_act(snapshot, context, current, act_id)
    else:
        ordered = _place_scene(snapshot, context, current, scene_id)
    new_bad = [d for d in context.disagreements(flatten(ordered)) if d.key not in known]
    if new_bad:
        raise NoCleanPosition(_describe_all(new_bad, context, ordered))
    return ordered
