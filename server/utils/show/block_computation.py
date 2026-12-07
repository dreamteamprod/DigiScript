"""
Utility functions for computing allocation blocks from scene-by-scene allocations.

A "block" is a consecutive sequence of scenes where an item (prop or scenery) is allocated.
Blocks are computed per-act and never span act boundaries.

For each block:
- The first scene is the SET boundary (where the item is brought on stage)
- The last scene is the STRIKE boundary (where the item is removed)
- Single-scene blocks have both SET and STRIKE on the same scene
"""

from dataclasses import dataclass
from typing import Dict, Iterable, List, Sequence, Set, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.show import Scene, Show
from models.stage import (
    Crew,
    CrewAssignment,
    Props,
    PropsAllocation,
    Scenery,
    SceneryAllocation,
)
from utils.show.running_order import (
    OrderedAct,
    moved_scenes,
    scenes_by_id,
    snapshot_from_show,
    walk_order,
)


@dataclass
class Block:
    """
    Represents a consecutive allocation block for an item within an act.

    :param act_id: ID of the act containing this block
    :param scene_ids: List of scene IDs in this block, in order
    :param set_scene_id: ID of the scene where the item is SET (first scene)
    :param strike_scene_id: ID of the scene where the item is STRUCK (last scene)
    """

    act_id: int
    scene_ids: List[int]
    set_scene_id: int
    strike_scene_id: int

    @property
    def is_single_scene(self) -> bool:
        """Return True if this block contains only one scene."""
        return len(self.scene_ids) == 1


def get_ordered_scenes_by_act(show: Show) -> dict[int, List[Scene]]:
    """
    Get all scenes in a show, grouped by act and ordered within each act.

    The order is walked with the running-order engine, so loops, forks and bad links in
    the stored chains cannot hang or duplicate anything. Items that are not in the
    running order are left out.

    :param show: The show to get scenes for
    :returns: Dictionary mapping act_id to list of scenes in order (acts with no
        scenes are omitted)
    """
    order = walk_order(snapshot_from_show(show))
    scene_by_id: dict[int, Scene] = scenes_by_id(show)

    return {
        act.id: [scene_by_id[scene_id] for scene_id in act.scenes]
        for act in order.acts
        if act.scenes
    }


def compute_blocks_for_prop(prop: Props, show: Show) -> List[Block]:
    """
    Compute allocation blocks for a prop.

    :param prop: The prop to compute blocks for
    :param show: The show containing the prop
    :returns: List of Block objects representing consecutive allocations
    """
    # Get all scene IDs where this prop is allocated
    allocated_scene_ids: Set[int] = {alloc.scene_id for alloc in prop.scene_allocations}

    return _compute_blocks(show, allocated_scene_ids)


def compute_blocks_for_scenery(scenery: Scenery, show: Show) -> List[Block]:
    """
    Compute allocation blocks for a scenery item.

    :param scenery: The scenery item to compute blocks for
    :param show: The show containing the scenery
    :returns: List of Block objects representing consecutive allocations
    """
    # Get all scene IDs where this scenery is allocated
    allocated_scene_ids: Set[int] = {
        alloc.scene_id for alloc in scenery.scene_allocations
    }

    return _compute_blocks(show, allocated_scene_ids)


def compute_blocks_from_order(
    ordered: Sequence[OrderedAct], allocated_scene_ids: Iterable[int]
) -> List[Block]:
    """
    Compute allocation blocks for a given running order.

    :param ordered: The running order, as acts with their scene ids in order
    :param allocated_scene_ids: Scene IDs where the item is allocated
    :returns: List of Block objects (never spanning acts)
    """
    allocated = set(allocated_scene_ids)
    blocks: List[Block] = []
    if not allocated:
        return blocks

    for act in ordered:
        current: List[int] = []
        for scene_id in act.scenes:
            if scene_id in allocated:
                current.append(scene_id)
            elif current:
                blocks.append(_make_block(act.id, current))
                current = []
        if current:
            blocks.append(_make_block(act.id, current))
    return blocks


def _make_block(act_id: int, scene_ids: List[int]) -> Block:
    return Block(
        act_id=act_id,
        scene_ids=scene_ids.copy(),
        set_scene_id=scene_ids[0],
        strike_scene_id=scene_ids[-1],
    )


def _compute_blocks(show: Show, allocated_scene_ids: Set[int]) -> List[Block]:
    """
    Internal function to compute blocks from a set of allocated scene IDs.

    :param show: The show to compute blocks for
    :param allocated_scene_ids: Set of scene IDs where the item is allocated
    :returns: List of Block objects
    """
    if not allocated_scene_ids:
        return []

    order = walk_order(snapshot_from_show(show))
    return compute_blocks_from_order(order.acts, allocated_scene_ids)


REASON_SCENE_MOVED = "scene_moved"
REASON_NOT_ON_BOUNDARY = "not_on_boundary"
REASON_BLOCK_CHANGED = "block_changed"

ItemKey = Tuple[str, int]


def assignment_item_key(assignment: CrewAssignment) -> ItemKey:
    """Return ``("prop", id)`` or ``("scenery", id)`` for a crew assignment's item."""
    if assignment.prop_id is not None:
        return ("prop", assignment.prop_id)
    return ("scenery", assignment.scenery_id)


def _block_containing(blocks: List[Block], scene_id: int) -> Block | None:
    return next((b for b in blocks if scene_id in b.scene_ids), None)


class _ItemBlocks:
    """The boundaries of one item before and after a change, and the ones it disturbs."""

    def __init__(
        self,
        allocated: Set[int],
        old_order: Sequence[OrderedAct],
        new_order: Sequence[OrderedAct],
        disturbed: Set[int],
    ):
        old_blocks = compute_blocks_from_order(old_order, allocated)
        new_blocks = compute_blocks_from_order(new_order, allocated)
        self.valid_before = (
            {b.set_scene_id for b in old_blocks},
            {b.strike_scene_id for b in old_blocks},
        )
        self.valid_after = (
            {b.set_scene_id for b in new_blocks},
            {b.strike_scene_id for b in new_blocks},
        )
        touched = [
            block
            for scene_id in allocated & disturbed
            for block in (
                _block_containing(old_blocks, scene_id),
                _block_containing(new_blocks, scene_id),
            )
            if block is not None
        ]
        self.related = (
            {b.set_scene_id for b in touched},
            {b.strike_scene_id for b in touched},
        )

    def reason(self, assignment: CrewAssignment, moved: Set[int]) -> str | None:
        """Return why the assignment is invalidated, or ``None`` if it survives."""
        kinds = ("set", "strike")
        if assignment.assignment_type not in kinds:
            raise ValueError(
                f"Unknown crew assignment type {assignment.assignment_type!r}"
            )
        index = kinds.index(assignment.assignment_type)
        scene_id = assignment.scene_id
        if scene_id in moved:
            return REASON_SCENE_MOVED
        if (
            scene_id in self.valid_before[index]
            and scene_id not in self.valid_after[index]
        ):
            return REASON_NOT_ON_BOUNDARY
        if scene_id in self.related[index]:
            return REASON_BLOCK_CHANGED
        return None


def _load_allocations(session: Session, show: Show) -> Dict[ItemKey, Set[int]]:
    """Return the scenes each of the show's props and scenery items is allocated to."""
    allocations: Dict[ItemKey, Set[int]] = {}
    for props_id, scene_id in session.execute(
        select(PropsAllocation.props_id, PropsAllocation.scene_id)
        .join(Props, Props.id == PropsAllocation.props_id)
        .where(Props.show_id == show.id)
    ):
        allocations.setdefault(("prop", props_id), set()).add(scene_id)
    for scenery_id, scene_id in session.execute(
        select(SceneryAllocation.scenery_id, SceneryAllocation.scene_id)
        .join(Scenery, Scenery.id == SceneryAllocation.scenery_id)
        .where(Scenery.show_id == show.id)
    ):
        allocations.setdefault(("scenery", scenery_id), set()).add(scene_id)
    return allocations


def find_affected_crew_assignments(
    session: Session,
    show: Show,
    old_order: Sequence[OrderedAct],
    new_order: Sequence[OrderedAct],
    ignore_scene_ids: Iterable[int] = (),
) -> List[Tuple[CrewAssignment, str]]:
    """
    Find the crew assignments a change of running order invalidates.

    An assignment is removed, with a reason, when any of these holds (checked in this
    order):

    * ``scene_moved``: it sits on a scene that moved (see
      :func:`utils.show.running_order.moved_scenes`);
    * ``not_on_boundary``: it was on a block boundary (SET on the first scene, STRIKE
      on the last) before the change and is not after;
    * ``block_changed``: it sits on the boundary (SET first, STRIKE last) of a block,
      before (outgoing) or after (incoming) the change, that contains a moved or
      deleted scene the item is allocated to.

    Assignments on scenes in *ignore_scene_ids* (scenes being deleted, which take their
    own assignments with them) are never reported, but those scenes still count as
    moved for the ``block_changed`` rule, using the blocks they leave. Scenes that are
    new in *new_order* never cause anything.

    :param session: Database session
    :param show: The show
    :param old_order: The running order before the change
    :param new_order: The proposed running order
    :param ignore_scene_ids: Scene IDs being deleted
    :returns: ``(assignment, reason)`` pairs (assignments are not deleted here)
    """
    gone = set(ignore_scene_ids)
    assignments = session.scalars(
        select(CrewAssignment)
        .join(Crew, Crew.id == CrewAssignment.crew_id)
        .where(Crew.show_id == show.id)
    ).all()
    if not assignments:
        return []

    moved = moved_scenes(list(old_order), list(new_order))
    disturbed = moved | {s for a in old_order for s in a.scenes if s in gone}
    allocations = _load_allocations(session, show)

    cache: Dict[ItemKey, _ItemBlocks] = {}
    affected: List[Tuple[CrewAssignment, str]] = []
    for assignment in assignments:
        if assignment.scene_id in gone:
            continue
        item = assignment_item_key(assignment)
        if item not in cache:
            cache[item] = _ItemBlocks(
                allocations.get(item, set()), old_order, new_order, disturbed
            )
        reason = cache[item].reason(assignment, moved)
        if reason:
            affected.append((assignment, reason))
    return affected


def is_valid_set_boundary(
    session: Session,
    scene_id: int,
    prop_id: int | None,
    scenery_id: int | None,
    show: Show,
) -> bool:
    """
    Check if a scene is a valid SET boundary for an item.

    A scene is a valid SET boundary if it's the first scene of a block
    (i.e., the item is allocated to this scene and either it's the first
    scene in the act or the previous scene doesn't have the item allocated).

    :param session: Database session
    :param scene_id: Scene ID to check
    :param prop_id: Prop ID (if checking a prop)
    :param scenery_id: Scenery ID (if checking scenery)
    :param show: The show
    :returns: True if the scene is a valid SET boundary
    """
    if prop_id is not None:
        prop = session.get(Props, prop_id)
        if not prop:
            return False
        blocks = compute_blocks_for_prop(prop, show)
    elif scenery_id is not None:
        scenery = session.get(Scenery, scenery_id)
        if not scenery:
            return False
        blocks = compute_blocks_for_scenery(scenery, show)
    else:
        return False

    return any(block.set_scene_id == scene_id for block in blocks)


def is_valid_strike_boundary(
    session: Session,
    scene_id: int,
    prop_id: int | None,
    scenery_id: int | None,
    show: Show,
) -> bool:
    """
    Check if a scene is a valid STRIKE boundary for an item.

    A scene is a valid STRIKE boundary if it's the last scene of a block.

    :param session: Database session
    :param scene_id: Scene ID to check
    :param prop_id: Prop ID (if checking a prop)
    :param scenery_id: Scenery ID (if checking scenery)
    :param show: The show
    :returns: True if the scene is a valid STRIKE boundary
    """
    if prop_id is not None:
        prop = session.get(Props, prop_id)
        if not prop:
            return False
        blocks = compute_blocks_for_prop(prop, show)
    elif scenery_id is not None:
        scenery = session.get(Scenery, scenery_id)
        if not scenery:
            return False
        blocks = compute_blocks_for_scenery(scenery, show)
    else:
        return False

    return any(block.strike_scene_id == scene_id for block in blocks)


def is_valid_boundary(
    session: Session,
    scene_id: int,
    assignment_type: str,
    prop_id: int | None,
    scenery_id: int | None,
    show: Show,
) -> bool:
    """
    Check if a scene is a valid boundary for a crew assignment.

    :param session: Database session
    :param scene_id: Scene ID to check
    :param assignment_type: 'set' or 'strike'
    :param prop_id: Prop ID (if checking a prop)
    :param scenery_id: Scenery ID (if checking scenery)
    :param show: The show
    :returns: True if the scene is a valid boundary for the assignment type
    """
    if assignment_type == "set":
        return is_valid_set_boundary(session, scene_id, prop_id, scenery_id, show)
    elif assignment_type == "strike":
        return is_valid_strike_boundary(session, scene_id, prop_id, scenery_id, show)
    else:
        return False


def find_orphaned_assignments_for_prop(
    session: Session, prop: Props, show: Show
) -> List[CrewAssignment]:
    """
    Find crew assignments for a prop that are no longer on valid block boundaries.

    :param session: Database session
    :param prop: The prop to check
    :param show: The show
    :returns: List of orphaned CrewAssignment objects
    """
    blocks = compute_blocks_for_prop(prop, show)
    valid_set_scenes = {block.set_scene_id for block in blocks}
    valid_strike_scenes = {block.strike_scene_id for block in blocks}

    # Get all crew assignments for this prop
    assignments = session.scalars(
        select(CrewAssignment).where(CrewAssignment.prop_id == prop.id)
    ).all()

    orphaned = []
    for assignment in assignments:
        if assignment.assignment_type == "set":
            if assignment.scene_id not in valid_set_scenes:
                orphaned.append(assignment)
        elif assignment.assignment_type == "strike":
            if assignment.scene_id not in valid_strike_scenes:
                orphaned.append(assignment)

    return orphaned


def find_orphaned_assignments_for_scenery(
    session: Session, scenery: Scenery, show: Show
) -> List[CrewAssignment]:
    """
    Find crew assignments for a scenery item that are no longer on valid block boundaries.

    :param session: Database session
    :param scenery: The scenery item to check
    :param show: The show
    :returns: List of orphaned CrewAssignment objects
    """
    blocks = compute_blocks_for_scenery(scenery, show)
    valid_set_scenes = {block.set_scene_id for block in blocks}
    valid_strike_scenes = {block.strike_scene_id for block in blocks}

    # Get all crew assignments for this scenery
    assignments = session.scalars(
        select(CrewAssignment).where(CrewAssignment.scenery_id == scenery.id)
    ).all()

    orphaned = []
    for assignment in assignments:
        if assignment.assignment_type == "set":
            if assignment.scene_id not in valid_set_scenes:
                orphaned.append(assignment)
        elif assignment.assignment_type == "strike":
            if assignment.scene_id not in valid_strike_scenes:
                orphaned.append(assignment)

    return orphaned


def delete_orphaned_assignments_for_prop(
    session: Session, prop: Props, show: Show
) -> List[int]:
    """
    Delete crew assignments for a prop that are no longer on valid block boundaries.

    :param session: Database session
    :param prop: The prop to check
    :param show: The show
    :returns: List of IDs of deleted assignments
    """
    orphaned = find_orphaned_assignments_for_prop(session, prop, show)
    deleted_ids = [a.id for a in orphaned]

    for assignment in orphaned:
        session.delete(assignment)

    return deleted_ids


def delete_orphaned_assignments_for_scenery(
    session: Session, scenery: Scenery, show: Show
) -> List[int]:
    """
    Delete crew assignments for a scenery item that are no longer on valid block boundaries.

    :param session: Database session
    :param scenery: The scenery item to check
    :param show: The show
    :returns: List of IDs of deleted assignments
    """
    orphaned = find_orphaned_assignments_for_scenery(session, scenery, show)
    deleted_ids = [a.id for a in orphaned]

    for assignment in orphaned:
        session.delete(assignment)

    return deleted_ids
