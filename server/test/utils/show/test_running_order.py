"""Tests for the pure running-order engine (``utils/show/running_order.py``)."""

import random
import unittest

from utils.show.running_order import (
    ActLink,
    ChainSnapshot,
    OrderedAct,
    OrderStructureError,
    PositionError,
    SceneLink,
    insert_act,
    insert_scene,
    move_scene_to_act,
    plan_scene_act_change,
    rebuild_snapshot,
    remove_items,
    to_ordered,
    walk_order,
)


def raw(first, acts, scenes):
    """Build a snapshot from ``{act: (prev, first_scene)}`` / ``{scene: (act, prev)}``."""
    return ChainSnapshot(
        first,
        {i: ActLink(*v) for i, v in acts.items()},
        {i: SceneLink(*v) for i, v in scenes.items()},
    )


def linked(order):
    """Build a clean, fully linked snapshot from ``[(act_id, [scene_ids])]``."""
    acts = {a: ActLink(None, None) for a, _ in order}
    scenes = {s: SceneLink(a, None) for a, ss in order for s in ss}
    return rebuild_snapshot(
        ChainSnapshot(None, acts, scenes), [OrderedAct(a, list(ss)) for a, ss in order]
    )


def ordered(order):
    return [OrderedAct(a, list(ss)) for a, ss in order]


def walked(snapshot):
    return [(a.id, a.scenes) for a in walk_order(snapshot).acts]


class TestWalkOrder(unittest.TestCase):
    def test_clean_chain(self):
        order = [(1, [10, 11]), (2, [12]), (3, [])]
        result = walk_order(linked(order))
        self.assertEqual(order, [(a.id, a.scenes) for a in result.acts])
        self.assertEqual([], result.not_in_order_acts)
        self.assertEqual([], result.not_in_order_scenes)

    def test_empty(self):
        result = walk_order(ChainSnapshot(None, {}, {}))
        self.assertEqual([], result.acts)

    def test_no_first_act_means_nothing_in_order(self):
        snap = raw(None, {1: (None, None), 2: (1, None)}, {5: (1, None)})
        result = walk_order(snap)
        self.assertEqual([], result.acts)
        self.assertEqual([1, 2], result.not_in_order_acts)
        self.assertEqual([5], result.not_in_order_scenes)

    def test_unknown_first_act(self):
        result = walk_order(raw(99, {1: (None, None)}, {}))
        self.assertEqual([], result.acts)
        self.assertEqual([1], result.not_in_order_acts)

    def test_act_loop_does_not_hang_and_lists_each_once(self):
        # 1 -> 2 -> 3 -> 1
        snap = raw(
            1,
            {1: (3, None), 2: (1, None), 3: (2, None)},
            {},
        )
        result = walk_order(snap)
        self.assertEqual([1, 2, 3], [a.id for a in result.acts])
        self.assertEqual([], result.not_in_order_acts)

    def test_self_loop(self):
        result = walk_order(raw(1, {1: (1, None)}, {}))
        self.assertEqual([1], [a.id for a in result.acts])

    def test_scene_loop(self):
        snap = raw(
            1,
            {1: (None, 10)},
            {10: (1, 12), 11: (1, 10), 12: (1, 11)},
        )
        self.assertEqual([(1, [10, 11, 12])], walked(snap))

    def test_fork_takes_earliest_created(self):
        snap = raw(
            1,
            {1: (None, 10), 2: (1, None), 3: (1, None)},
            {10: (1, None), 11: (1, 10), 12: (1, 10)},
        )
        result = walk_order(snap)
        self.assertEqual([(1, [10, 11]), (2, [])], walked(snap))
        self.assertEqual([3], result.not_in_order_acts)
        self.assertEqual([12], result.not_in_order_scenes)

    def test_first_act_in_the_middle(self):
        # 1 <- 2 <- 3 but the show's first act is 2
        snap = raw(2, {1: (None, None), 2: (1, None), 3: (2, None)}, {})
        result = walk_order(snap)
        self.assertEqual([2, 3], [a.id for a in result.acts])
        self.assertEqual([1], result.not_in_order_acts)

    def test_link_to_scene_in_another_act_is_tolerated(self):
        # Scene 21 (act 2) is linked after scene 10 (act 1) and is not act 2's first.
        snap = raw(
            1,
            {1: (None, 10), 2: (1, 20)},
            {10: (1, None), 20: (2, None), 21: (2, 10)},
        )
        result = walk_order(snap)
        self.assertEqual([(1, [10]), (2, [20])], walked(snap))
        self.assertEqual([21], result.not_in_order_scenes)

    def test_first_scene_in_another_act_is_ignored(self):
        snap = raw(1, {1: (None, 20), 2: (1, 20)}, {20: (2, None)})
        result = walk_order(snap)
        self.assertEqual([(1, []), (2, [20])], walked(snap))
        self.assertEqual([], result.not_in_order_scenes)

    def test_scenes_of_acts_not_in_order_are_reported(self):
        snap = raw(1, {1: (None, None), 2: (None, 20)}, {20: (2, None), 21: (2, 20)})
        result = walk_order(snap)
        self.assertEqual([2], result.not_in_order_acts)
        self.assertEqual([20, 21], result.not_in_order_scenes)
        self.assertEqual({2: [20, 21]}, result.detached_scene_walks)

    def test_every_item_is_listed_exactly_once_on_random_bad_data(self):
        rng = random.Random(1234)
        for _ in range(300):
            act_ids = list(range(1, rng.randint(1, 6)))
            scene_ids = list(range(10, 10 + rng.randint(0, 8)))
            acts = {
                a: (rng.choice([None, *act_ids]), rng.choice([None, *scene_ids]))
                for a in act_ids
            }
            scenes = {
                s: (rng.choice(act_ids or [None]), rng.choice([None, *scene_ids]))
                for s in scene_ids
            }
            snap = raw(rng.choice([None, *act_ids]), acts, scenes)
            result = walk_order(snap)
            listed_acts = [a.id for a in result.acts] + result.not_in_order_acts
            listed_scenes = result.flat_scenes() + result.not_in_order_scenes
            self.assertEqual(sorted(acts), sorted(listed_acts))
            self.assertEqual(sorted(scenes), sorted(listed_scenes))


S1, S2, S3, X = 1, 2, 3, 9


class TestRebuildSnapshot(unittest.TestCase):
    def test_round_trip_on_random_orders(self):
        rng = random.Random(7)
        for _ in range(100):
            act_ids = list(range(1, rng.randint(2, 6)))
            scene_ids = list(range(10, 10 + rng.randint(0, 10)))
            rng.shuffle(scene_ids)
            order = []
            for index, act_id in enumerate(act_ids):
                take = scene_ids[index :: len(act_ids)]
                order.append((act_id, take))
            snap = linked(order)
            self.assertEqual(order, walked(snap))
            self.assertEqual(act_ids[0], snap.first_act_id)
            self.assertEqual(order, walked(rebuild_snapshot(snap, ordered(order))))

    def test_move_scene_between_acts_updates_act_id(self):
        snap = linked([(1, [10, 11]), (2, [12])])
        new = rebuild_snapshot(snap, ordered([(1, [10]), (2, [12, 11])]))
        self.assertEqual(2, new.scenes[11].act_id)
        self.assertEqual([(1, [10]), (2, [12, 11])], walked(new))

    def test_omitted_items_are_detached_not_forked(self):
        # Act 3 and scene 12 are out of the order but linked after listed items.
        snap = raw(
            1,
            {1: (None, 10), 2: (1, None), 3: (1, None)},
            {10: (1, None), 11: (1, 10), 12: (1, 10)},
        )
        new = rebuild_snapshot(snap, ordered([(1, [10, 11]), (2, [])]))
        self.assertIsNone(new.acts[3].previous_act_id)
        self.assertIsNone(new.scenes[12].previous_scene_id)
        result = walk_order(new)
        self.assertEqual([3], result.not_in_order_acts)
        self.assertEqual([12], result.not_in_order_scenes)

    def test_omitted_chain_of_scenes_keeps_its_internal_links(self):
        snap = raw(
            1,
            {1: (None, 10)},
            {10: (1, None), 12: (1, 99), 13: (1, 12), 99: (1, 13)},
        )
        new = rebuild_snapshot(snap, ordered([(1, [10])]))
        self.assertEqual(13, new.scenes[99].previous_scene_id)
        self.assertEqual(12, new.scenes[13].previous_scene_id)

    def test_removing_first_act_promotes_next(self):
        snap = linked([(1, [10]), (2, [11]), (3, [])])
        new = rebuild_snapshot(
            snap,
            remove_items(to_ordered(walk_order(snap)), act_ids=[1]),
            removed_acts=[1],
        )
        self.assertEqual(2, new.first_act_id)
        self.assertEqual([(2, [11]), (3, [])], walked(new))
        self.assertNotIn(1, new.acts)
        self.assertNotIn(10, new.scenes)

    def test_removing_first_scene_promotes_next(self):
        snap = linked([(1, [10, 11, 12])])
        new = rebuild_snapshot(
            snap,
            remove_items(to_ordered(walk_order(snap)), scene_ids=[10]),
            removed_scenes=[10],
        )
        self.assertEqual(11, new.acts[1].first_scene_id)
        self.assertEqual([(1, [11, 12])], walked(new))

    def test_removing_all_acts_empties_the_order(self):
        snap = linked([(1, [10])])
        new = rebuild_snapshot(snap, [], removed_acts=[1])
        self.assertIsNone(new.first_act_id)
        self.assertEqual({}, dict(new.acts))

    def test_pointers_into_removed_items_are_repaired_in_unlisted_acts(self):
        snap = raw(
            1,
            {1: (None, None), 2: (None, 20)},
            {20: (2, None), 21: (2, 20), 22: (2, 21)},
        )
        new = rebuild_snapshot(snap, ordered([(1, [])]), removed_scenes=[20])
        self.assertEqual(21, new.acts[2].first_scene_id)
        self.assertIsNone(new.scenes[21].previous_scene_id)

    def test_reassigned_unlisted_scene_changes_act_and_detaches(self):
        snap = raw(
            1,
            {1: (None, 10), 2: (1, None)},
            {10: (1, None), 11: (1, 10), 12: (1, 11)},
        )
        new = rebuild_snapshot(
            snap, ordered([(1, [10]), (2, [])]), reassign_acts={11: 2}
        )
        self.assertEqual(2, new.scenes[11].act_id)
        self.assertIsNone(new.scenes[11].previous_scene_id)
        # a scene that followed the moved one is not left linked across acts
        self.assertIsNone(new.scenes[12].previous_scene_id)

    def test_refuses_unknown_and_duplicate_ids(self):
        snap = linked([(1, [10])])
        duplicate = ordered([(1, [10, 10])])
        unknown = ordered([(1, [10]), (5, [])])
        with self.assertRaises(OrderStructureError) as raised:
            rebuild_snapshot(snap, duplicate)
        self.assertEqual(
            {"duplicates": {"acts": [], "scenes": [10]}}, raised.exception.details
        )
        with self.assertRaises(OrderStructureError) as raised:
            rebuild_snapshot(snap, unknown)
        self.assertEqual(
            {"unknown": {"acts": [5], "scenes": []}}, raised.exception.details
        )

    def test_appends_only_a_scene_that_ends_up_in_that_act_and_is_not_there(self):
        # act 1 is in the order; acts 2 and 3 are not. Scene 20 is act 2's chain,
        # scene 30 belongs to act 2 but is not linked into it.
        snap = raw(
            1,
            {1: (None, 10), 2: (None, 20), 3: (None, None)},
            {10: (1, None), 20: (2, None), 30: (2, None)},
        )
        listed = ordered([(1, [10])])
        refused = {
            "already in the act's chain": {"append_to_detached": {2: [20]}},
            "belongs to another act": {"append_to_detached": {3: [30]}},
            "reassigned elsewhere": {
                "append_to_detached": {2: [30]},
                "reassign_acts": {30: 3},
            },
        }
        for name, kwargs in refused.items():
            with self.subTest(name), self.assertRaises(OrderStructureError):
                rebuild_snapshot(snap, listed, **kwargs)
        appended = rebuild_snapshot(snap, listed, append_to_detached={2: [30]})
        self.assertEqual(20, appended.scenes[30].previous_scene_id)
        moved = rebuild_snapshot(
            snap, listed, append_to_detached={3: [30]}, reassign_acts={30: 3}
        )
        self.assertEqual(30, moved.acts[3].first_scene_id)

    def test_refuses_side_inputs_that_are_not_outside_the_order(self):
        # act 1 with scene 10 is in the order; act 2 with scene 20 is out of it
        snap = raw(1, {1: (None, 10), 2: (None, 20)}, {10: (1, None), 20: (2, None)})
        listed = ordered([(1, [10])])
        cases = {
            "append to an act in the order": {"append_to_detached": {1: [20]}},
            "append to an unknown act": {"append_to_detached": {9: [20]}},
            "append a scene that is listed": {"append_to_detached": {2: [10]}},
            "append an unknown scene": {"append_to_detached": {2: [99]}},
            "reassign a listed scene": {"reassign_acts": {10: 2}},
            "reassign an unknown scene": {"reassign_acts": {99: 2}},
            "reassign to an unknown act": {"reassign_acts": {20: 9}},
            "reassign to a removed act": {
                "reassign_acts": {20: 1},
                "removed_acts": [1],
            },
        }
        for name, kwargs in cases.items():
            order = [] if kwargs.get("removed_acts") else listed
            with self.subTest(name), self.assertRaises(OrderStructureError):
                rebuild_snapshot(snap, order, **kwargs)


class TestPlanSceneActChange(unittest.TestCase):
    def plan(self, current, scene_id, act_id):
        return plan_scene_act_change(walk_order(current), scene_id, act_id)

    def test_in_order_scene_to_in_order_act_goes_to_its_end(self):
        snap = linked([(1, [10, 11]), (2, [20])])
        self.assertEqual(
            (ordered([(1, [11]), (2, [20, 10])]), None, None), self.plan(snap, 10, 2)
        )

    def test_scene_out_of_the_order_changes_act_and_stays_out(self):
        snap = raw(
            1,
            {1: (None, 10), 2: (1, 20)},
            {10: (1, None), 20: (2, None), 30: (1, None)},
        )
        self.assertEqual(
            (ordered([(1, [10]), (2, [20])]), {30: 2}, None), self.plan(snap, 30, 2)
        )

    def test_scene_into_an_act_out_of_the_order_leaves_the_order(self):
        snap = raw(1, {1: (None, 10), 2: (None, None)}, {10: (1, None), 11: (1, 10)})
        self.assertEqual(
            (ordered([(1, [10])]), {11: 2}, {2: [11]}), self.plan(snap, 11, 2)
        )


class TestInsertHelpers(unittest.TestCase):
    base = [OrderedAct(1, [10, 11]), OrderedAct(2, [])]

    def test_insert_act(self):
        self.assertEqual([1, 2, 5], [a.id for a in insert_act(self.base, 5)])
        self.assertEqual([5, 1, 2], [a.id for a in insert_act(self.base, 5, index=0)])
        self.assertEqual(
            [1, 5, 2], [a.id for a in insert_act(self.base, 5, after_id=1)]
        )
        self.assertEqual([1, 2, 5], [a.id for a in insert_act(self.base, 5, index=99)])
        self.assertEqual([OrderedAct(1, [10, 11]), OrderedAct(2, [])], self.base)

    def test_insert_act_errors(self):
        for kwargs in ({"index": -1}, {"after_id": 77}, {"index": 0, "after_id": 1}):
            with self.subTest(kwargs), self.assertRaises(PositionError):
                insert_act(self.base, 5, **kwargs)

    def test_insert_scene(self):
        self.assertEqual([10, 11, 7], insert_scene(self.base, 1, 7)[0].scenes)
        self.assertEqual([7, 10, 11], insert_scene(self.base, 1, 7, index=0)[0].scenes)
        self.assertEqual(
            [10, 7, 11], insert_scene(self.base, 1, 7, after_id=10)[0].scenes
        )
        self.assertEqual([7], insert_scene(self.base, 2, 7)[1].scenes)

    def test_insert_scene_errors(self):
        for args, kwargs in (
            ((9, 7), {}),
            ((1, 7), {"after_id": 77}),
            ((2, 7), {"after_id": 10}),
        ):
            with (
                self.subTest(args=args, kwargs=kwargs),
                self.assertRaises(PositionError),
            ):
                insert_scene(self.base, *args, **kwargs)

    def test_move_scene_to_act_appends(self):
        moved = move_scene_to_act(self.base, 10, 2)
        self.assertEqual([(1, [11]), (2, [10])], [(a.id, a.scenes) for a in moved])
        with self.assertRaises(PositionError):
            move_scene_to_act(self.base, 10, 9)


if __name__ == "__main__":
    unittest.main()
