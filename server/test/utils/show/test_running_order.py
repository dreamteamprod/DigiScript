"""Tests for the pure running-order engine (``utils/show/running_order.py``)."""

import random
import unittest

from utils.show.running_order import (
    KIND_CHANGE_OF_ACT,
    KIND_OTHER_REVISION,
    KIND_SCRIPT_ORDER,
    STATUS_ADDED_CREATED,
    STATUS_ADDED_SCRIPT,
    STATUS_IN_ORDER,
    STATUS_MOVED,
    ActLink,
    ChainSnapshot,
    NoCleanOrder,
    NoCleanPosition,
    OrderedAct,
    OrderStructureError,
    PositionError,
    RevisionScript,
    SceneLink,
    ScriptContext,
    Suggestion,
    Violation,
    add_to_order,
    check_structure,
    flatten,
    insert_act,
    insert_scene,
    move_scene_to_act,
    moved_scenes,
    order_token,
    plan_scene_act_change,
    rebuild_snapshot,
    remove_items,
    suggest_clean_order,
    suggest_order,
    to_ordered,
    validate_change,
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


def script(*revisions, current=None):
    """Build a ScriptContext from ``(id, [scene ids])`` revisions."""
    revs = [
        RevisionScript(
            rid,
            rid,
            tuple(scene_ids),
            {s: (i + 1, i + 1) for i, s in enumerate(scene_ids)},
        )
        for rid, scene_ids in revisions
    ]
    return ScriptContext(revs, current if current is not None else revisions[-1][0])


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


class TestOrderToken(unittest.TestCase):
    def test_stable_and_sensitive_to_order(self):
        a = linked([(1, [10, 11]), (2, [12])])
        b = linked([(1, [10, 11]), (2, [12])])
        c = linked([(1, [11, 10]), (2, [12])])
        d = linked([(2, [12]), (1, [10, 11])])
        self.assertEqual(order_token(a), order_token(b))
        self.assertNotEqual(order_token(a), order_token(c))
        self.assertNotEqual(order_token(a), order_token(d))


class TestScriptContext(unittest.TestCase):
    def test_all_revisions_agree(self):
        ctx = script((1, [1, 2]), (2, [1, 2]), current=2)
        req = ctx.requirement(2, 1)
        self.assertEqual((1, 2, "current"), (req.earlier, req.later, req.source))

    def test_conflict_current_decides(self):
        ctx = script((1, [2, 1]), (2, [1, 2]), current=2)
        req = ctx.requirement(1, 2)
        self.assertEqual(
            (1, 2, "current", (2,)),
            (req.earlier, req.later, req.source, req.revision_ids),
        )

    def test_current_lacks_pair_others_agree(self):
        ctx = script((1, [1, 2]), (2, [1, 2]), (3, [1]), current=3)
        req = ctx.requirement(2, 1)
        self.assertEqual(
            (1, 2, "other_revision", (1, 2)),
            (req.earlier, req.later, req.source, req.revision_ids),
        )

    def test_current_lacks_pair_others_conflict(self):
        ctx = script((1, [1, 2]), (2, [2, 1]), (3, [5]), current=3)
        self.assertIsNone(ctx.requirement(1, 2))

    def test_no_revision_has_both(self):
        ctx = script((1, [1]), (2, [2]), current=2)
        self.assertIsNone(ctx.requirement(1, 2))

    def test_scenes_in_script(self):
        ctx = script((1, [1, 2]), (2, [3]), current=2)
        self.assertEqual({1, 2, 3}, ctx.scenes_in_script)

    def test_is_read_only(self):
        ctx = script((1, [1, 2]), current=1)
        for name, value in (
            ("revisions", ()),
            ("current_revision_id", 5),
            ("scenes_in_script", frozenset()),
        ):
            with self.subTest(name), self.assertRaises(AttributeError):
                setattr(ctx, name, value)
        self.assertIsInstance(ctx.revisions, tuple)


class TestViolation(unittest.TestCase):
    def test_fixed_keys_win_over_details(self):
        violation = Violation(
            KIND_SCRIPT_ORDER, (1, 2), {"kind": "other", "scene_ids": [], "extra": 3}
        )
        self.assertEqual(
            {"kind": KIND_SCRIPT_ORDER, "scene_ids": [1, 2], "extra": 3},
            violation.to_dict(),
        )

    def test_is_frozen(self):
        violation = Violation(KIND_SCRIPT_ORDER, (1, 2))
        with self.assertRaises(AttributeError):
            violation.kind = KIND_CHANGE_OF_ACT


S1, S2, S3, X = 1, 2, 3, 9


class TestValidateChange(unittest.TestCase):
    """The worked cases of the script-order rules, plus acts and revisions."""

    ctx = script((1, [S1, S2, S3]), current=1)

    def check(self, old, new, ctx=None, expected=None):
        old_acts = {s: a for a, ss in old for s in ss}
        # scenes not listed in old but persisted keep their persisted act
        old_acts.update({s: a for a, ss in new for s in ss if s not in old_acts})
        violations = validate_change(
            ordered(old), ordered(new), old_acts, ctx or self.ctx
        )
        self.assertEqual(expected, [v.kind for v in violations][:1] or None)
        return violations

    def test_section_2_4_table(self):
        rows = [
            (
                "S3 above S2",
                [(1, [S1, S2, S3])],
                [(1, [S1, S3, S2])],
                KIND_SCRIPT_ORDER,
            ),
            ("X above S2", [(1, [S1, S2, X, S3])], [(1, [S1, X, S2, S3])], None),
            ("S2 above S3 fixes it", [(1, [S1, S3, S2])], [(1, [S1, S2, S3])], None),
            (
                "S3 above S1 new disagreement",
                [(1, [S1, S3, S2])],
                [(1, [S3, S1, S2])],
                KIND_SCRIPT_ORDER,
            ),
            ("add X at the start", [(1, [S1, S3, S2])], [(1, [X, S1, S3, S2])], None),
            ("add X in the middle", [(1, [S1, S3, S2])], [(1, [S1, X, S3, S2])], None),
            ("add X at the end", [(1, [S1, S3, S2])], [(1, [S1, S3, S2, X])], None),
            (
                "S2 to another act",
                [(1, [S1, S2]), (2, [])],
                [(1, [S1]), (2, [S2])],
                KIND_CHANGE_OF_ACT,
            ),
            ("X to another act", [(1, [S1, X]), (2, [])], [(1, [S1]), (2, [X])], None),
        ]
        for name, old, new, expected in rows:
            with self.subTest(name):
                self.check(old, new, expected=[expected] if expected else None)

    def test_older_revision_disagrees_current_decides(self):
        ctx = script((1, [S2, S1]), (2, [S1, S2]), current=2)
        violations = self.check(
            [(1, [S1, S2])], [(1, [S2, S1])], ctx, [KIND_SCRIPT_ORDER]
        )
        self.assertEqual((S2, S1), violations[0].scene_ids)
        self.assertEqual(S1, violations[0].details["required_earlier"])

    def test_other_revision_requires_when_current_lacks_scene(self):
        ctx = script((1, [S1, S2]), (2, [S1]), current=2)
        violations = self.check(
            [(1, [S1, S2])], [(1, [S2, S1])], ctx, [KIND_OTHER_REVISION]
        )
        self.assertEqual([1], violations[0].details["revision_ids"])
        self.assertEqual([{"id": 1, "revision": 1}], violations[0].details["revisions"])

    def test_current_lacks_both_and_others_conflict_means_no_requirement(self):
        ctx = script((1, [S1, S2]), (2, [S2, S1]), (3, []), current=3)
        self.check([(1, [S1, S2])], [(1, [S2, S1])], ctx, None)

    def test_acts_are_judged_by_flattened_scenes(self):
        old = [(1, [S1]), (2, [S2]), (3, [S3])]
        self.check(old, [(2, [S2]), (1, [S1]), (3, [S3])], expected=[KIND_SCRIPT_ORDER])
        self.check(old, [(1, [S1]), (2, [S2]), (3, [S3])], expected=None)

    def test_acts_with_only_unscripted_scenes_move_freely(self):
        old = [(1, [S1]), (2, [X]), (3, [S2])]
        self.check(old, [(2, [X]), (1, [S1]), (3, [S2])], expected=None)
        self.check(old, [(1, [S1]), (3, [S2]), (2, [X])], expected=None)

    def test_scenes_with_no_script_move_freely_between_acts(self):
        ctx = ScriptContext.empty()
        self.check(
            [(1, [S1, S2]), (2, [S3])],
            [(1, [S1]), (2, [S3, S2])],
            ctx,
            None,
        )

    def test_reassigned_unlisted_scene_in_script_is_a_change_of_act(self):
        violations = validate_change(
            ordered([(1, [S1])]),
            ordered([(1, [S1])]),
            {S1: 1, S2: 1},
            self.ctx,
            {S2: 2},
        )
        self.assertEqual([KIND_CHANGE_OF_ACT], [v.kind for v in violations])

    def test_moves_that_reduce_disagreement_without_adding_are_allowed(self):
        # [S3, S1, S2] disagrees on (S3, S1) and (S3, S2); [S1, S3, S2] only on (S3, S2)
        self.check([(1, [S3, S1, S2])], [(1, [S1, S3, S2])], expected=None)

    def test_existing_disagreement_does_not_block_unrelated_moves(self):
        self.check([(1, [S2, S1, X])], [(1, [X, S2, S1])], expected=None)

    def test_violation_serialises_pages(self):
        violations = self.check(
            [(1, [S1, S2, S3])], [(1, [S1, S3, S2])], expected=[KIND_SCRIPT_ORDER]
        )
        payload = violations[0].to_dict()
        self.assertEqual(
            {"revision_id": 1, "first": 3, "last": 3}, payload["pages"]["3"]
        )


class TestSuggestOrder(unittest.TestCase):
    def test_clean_order_is_unchanged(self):
        snap = linked([(1, [10, 11]), (2, [12])])
        result = suggest_order(snap, ScriptContext.empty())
        self.assertEqual(
            [(1, [10, 11]), (2, [12])], [(a, s) for a, s in _plain(result)]
        )
        self.assertTrue(all(a.status == STATUS_IN_ORDER for a in result.acts))
        self.assertTrue(
            all(s.status == STATUS_IN_ORDER for a in result.acts for s in a.scenes)
        )

    def test_items_left_out_come_after_in_creation_order(self):
        snap = raw(
            1,
            {1: (None, 10), 2: (None, None), 3: (None, None)},
            {10: (1, None), 11: (1, None), 12: (1, None)},
        )
        result = suggest_order(snap, ScriptContext.empty())
        self.assertEqual([(1, [10, 11, 12]), (2, []), (3, [])], _plain(result))
        self.assertEqual(
            [STATUS_IN_ORDER, STATUS_ADDED_CREATED, STATUS_ADDED_CREATED],
            [a.status for a in result.acts],
        )

    def test_linked_items_stay_together(self):
        # 5 follows 7 by a link although it was created first
        snap = raw(None, {5: (7, None), 6: (None, None), 7: (None, None)}, {})
        result = suggest_order(snap, ScriptContext.empty())
        self.assertEqual([6, 7, 5], [a.id for a in result.acts])

    def test_loop_with_no_head_is_included_once(self):
        snap = raw(None, {1: (3, None), 2: (1, None), 3: (2, None)}, {})
        result = suggest_order(snap, ScriptContext.empty())
        self.assertEqual([1, 2, 3], [a.id for a in result.acts])

    def test_script_puts_scenes_in_required_order(self):
        snap = linked([(1, [S3, S1, S2])])
        ctx = script((1, [S1, S2, S3]), current=1)
        result = suggest_order(snap, ctx)
        self.assertEqual([(1, [S1, S2, S3])], _plain(result))
        statuses = {s.id: s.status for s in result.acts[0].scenes}
        # only S3 changes place relative to the others
        self.assertEqual(
            {S1: STATUS_IN_ORDER, S2: STATUS_IN_ORDER, S3: STATUS_MOVED}, statuses
        )

    def test_statuses_mix_in_order_and_moved(self):
        snap = linked([(1, [S1, S3, S2])])
        result = suggest_order(snap, script((1, [S1, S2, S3]), current=1))
        statuses = {s.id: s.status for s in result.acts[0].scenes}
        # S2 and S3 swap places, which moves both; S1 stays put
        self.assertEqual(
            {S1: STATUS_IN_ORDER, S2: STATUS_MOVED, S3: STATUS_MOVED}, statuses
        )

    def test_added_scene_is_placed_by_the_script_and_unscripted_follow_predecessor(
        self,
    ):
        # Scene 4 is not in the order and is in the script between S1 and S2; 20 is
        # not in the script and was created after S1 originally listed.
        snap = raw(
            1,
            {1: (None, S1)},
            {S1: (1, None), 20: (1, S1), S2: (1, 20), 4: (1, None)},
        )
        ctx = script((1, [S1, 4, S2]), current=1)
        result = suggest_order(snap, ctx)
        self.assertEqual([(1, [S1, 20, 4, S2])], _plain(result))
        statuses = {s.id: s.status for s in result.acts[0].scenes}
        self.assertEqual(STATUS_ADDED_SCRIPT, statuses[4])
        self.assertEqual(STATUS_IN_ORDER, statuses[20])
        self.assertEqual(2, result.acts[0].scenes[2].page)

    def test_acts_are_sorted_by_flattened_script_order(self):
        snap = linked([(1, [S2]), (2, [S1]), (3, [X])])
        ctx = script((1, [S1, S2]), current=1)
        result = suggest_order(snap, ctx)
        self.assertEqual([2, 3, 1], [a.id for a in result.acts])
        self.assertEqual(
            [(2, STATUS_IN_ORDER, 1), (3, STATUS_IN_ORDER, None), (1, STATUS_MOVED, 2)],
            [(a.id, a.status, a.page) for a in result.acts],
        )

    def test_an_acts_page_is_where_the_script_first_reaches_it(self):
        snap = linked([(1, [S1, S2]), (2, [S3])])
        result = suggest_order(snap, script((1, [S1, S2, S3]), current=1))
        first, second = result.acts
        self.assertEqual([1, 2], [s.page for s in first.scenes])
        self.assertEqual((1, 3), (first.page, second.page))

    def test_suggestion_has_no_disagreements(self):
        snap = linked([(1, [S3, S2]), (2, [S1, X])])
        ctx = script((1, [S1, S2, S3]), current=1)
        flat = flatten(suggest_order(snap, ctx).ordered())
        self.assertEqual([], ctx.disagreements(flat))

    def test_scenes_of_acts_out_of_order_are_added(self):
        snap = raw(1, {1: (None, None), 2: (None, 20)}, {20: (2, None)})
        result = suggest_order(snap, ScriptContext.empty())
        act = result.acts[1]
        self.assertEqual(STATUS_ADDED_CREATED, act.status)
        self.assertEqual(STATUS_ADDED_CREATED, act.scenes[0].status)

    def test_suggestion_satisfies_a_consistent_script_across_revisions(self):
        """Random shows whose script is satisfiable always get a suggestion without
        disagreements, however many revisions see parts of it (each revision is a
        subsequence of one global order, the acts are contiguous in it)."""
        rng = random.Random(2026)
        for _ in range(200):
            scene_ids = list(range(10, 10 + rng.randint(2, 12)))
            global_order = scene_ids[:]
            rng.shuffle(global_order)
            cuts = sorted(
                rng.sample(
                    range(1, len(global_order)),
                    rng.randint(0, min(2, len(global_order) - 1)),
                )
            )
            chunks = [global_order[i:j] for i, j in zip([0, *cuts], [*cuts, None])]
            act_ids = list(range(1, len(chunks) + 1))
            scene_act = {s: a for a, chunk in zip(act_ids, chunks) for s in chunk}
            unscripted = [100 + i for i in range(rng.randint(0, 3))]
            for i, s in enumerate(unscripted):
                scene_act[s] = rng.choice(act_ids)

            # the stored order is a random mess
            listed = list(scene_act)
            rng.shuffle(listed)
            shuffled_acts = act_ids[:]
            rng.shuffle(shuffled_acts)
            snap = rebuild_snapshot(
                ChainSnapshot(
                    None,
                    {a: ActLink(None, None) for a in act_ids},
                    {s: SceneLink(a, None) for s, a in scene_act.items()},
                ),
                [
                    OrderedAct(a, [s for s in listed if scene_act[s] == a])
                    for a in shuffled_acts
                ],
            )

            revisions = []
            for rid in range(1, rng.randint(2, 4)):
                keep = [s for s in global_order if rng.random() < 0.7]
                revisions.append((rid, keep))
            revisions.append((9, global_order))  # the current revision sees it all
            ctx = script(*revisions, current=rng.choice([r[0] for r in revisions]))

            result = suggest_clean_order(snap, ctx)
            self.assertIsInstance(result, Suggestion, (revisions, snap))
            self.assertEqual(
                [], ctx.disagreements(flatten(result.ordered())), (revisions, snap)
            )
            old = to_ordered(walk_order(snap))
            acts = {s: link.act_id for s, link in snap.scenes.items()}
            self.assertEqual([], validate_change(old, result.ordered(), acts, ctx))

    def test_suggestion_is_always_a_complete_partition(self):
        rng = random.Random(99)
        for _ in range(100):
            act_ids = list(range(1, rng.randint(2, 6)))
            scene_ids = list(range(10, 10 + rng.randint(0, 8)))
            acts = {
                a: (rng.choice([None, *act_ids]), rng.choice([None, *scene_ids]))
                for a in act_ids
            }
            scenes = {
                s: (rng.choice(act_ids), rng.choice([None, *scene_ids]))
                for s in scene_ids
            }
            snap = raw(rng.choice([None, *act_ids]), acts, scenes)
            shuffled = scene_ids[:]
            rng.shuffle(shuffled)
            ctx = script((1, shuffled[: len(shuffled) // 2]), current=1)
            result = suggest_order(snap, ctx)
            self.assertEqual(sorted(acts), sorted(a.id for a in result.acts))
            self.assertEqual(
                sorted(scenes),
                sorted(s.id for a in result.acts for s in a.scenes),
            )
            # and it can be written and walked back
            rebuilt = rebuild_snapshot(snap, result.ordered())
            self.assertEqual([(a, s) for a, s in _plain(result)], walked(rebuilt))


def _plain(suggestion):
    return [(a.id, [s.id for s in a.scenes]) for a in suggestion.acts]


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


class TestCheckStructure(unittest.TestCase):
    snap = raw(
        1,
        {1: (None, 10), 2: (None, None)},
        {10: (1, None), 11: (1, 10), 20: (2, None)},
    )

    def test_accepts_complete_order_and_leaving_out_items_not_in_order(self):
        current = walk_order(self.snap)
        check_structure(self.snap, ordered([(1, [10, 11])]), current)
        check_structure(self.snap, ordered([(1, [11, 10]), (2, [20])]), current)

    def test_rejections(self):
        current = walk_order(self.snap)
        cases = {
            "unknown": ordered([(1, [10, 11, 77])]),
            "unknown act": ordered([(1, [10, 11]), (9, [])]),
            "duplicate scene": ordered([(1, [10, 11, 11])]),
            "duplicate act": ordered([(1, [10, 11]), (1, [])]),
            "omitted in-order scene": ordered([(1, [10])]),
            "omitted in-order act": [],
        }
        for name, structure in cases.items():
            with self.subTest(name), self.assertRaises(OrderStructureError):
                check_structure(self.snap, structure, current)


class TestSuggestCleanOrder(unittest.TestCase):
    def test_clean_when_possible(self):
        snap = linked([(1, [S3, S1, S2])])
        result = suggest_clean_order(snap, script((1, [S1, S2, S3]), current=1))
        self.assertIsInstance(result, Suggestion)
        self.assertEqual([(1, [S1, S2, S3])], _plain(result))

    def test_non_transitive_revisions_have_no_clean_order(self):
        # 1<2, 2<3 and 3<1 are each required by a different old revision; the current
        # revision has none of them, so nothing arbitrates.
        snap = linked([(1, [1, 2, 3])])
        ctx = script((1, [1, 2]), (2, [2, 3]), (3, [3, 1]), (4, [9]), current=4)
        result = suggest_clean_order(snap, ctx)
        self.assertIsInstance(result, NoCleanOrder)
        payload = result.to_payload()
        self.assertIsNone(payload["suggestion"])
        self.assertEqual("no_clean_order", payload["reason"])
        conflict = payload["conflicts"][0]
        self.assertEqual("other_revision", conflict["source"])
        self.assertLessEqual(set(conflict["scene_ids"]), {1, 2, 3})
        self.assertTrue(conflict["revision_ids"])
        self.assertEqual(
            {
                "id": conflict["revision_ids"][0],
                "revision": conflict["revision_ids"][0],
            },
            conflict["revisions"][0],
        )

    def test_interleaved_acts_have_no_clean_order(self):
        # the script reaches act 1, then act 2, then act 1 again
        snap = linked([(1, [S1, S3]), (2, [S2])])
        result = suggest_clean_order(snap, script((1, [S1, S2, S3]), current=1))
        self.assertIsInstance(result, NoCleanOrder)
        conflicts = result.to_payload()["conflicts"]
        self.assertTrue(conflicts)
        self.assertEqual([1, 2], sorted(conflicts[0]["act_ids"]))

    def test_whatever_is_returned_is_clean_and_can_be_saved(self):
        rng = random.Random(55)
        for _ in range(300):
            scene_ids = list(range(10, 10 + rng.randint(2, 8)))
            act_ids = list(range(1, rng.randint(2, 4)))
            scene_act = {s: rng.choice(act_ids) for s in scene_ids}
            snap = rebuild_snapshot(
                ChainSnapshot(
                    None,
                    {a: ActLink(None, None) for a in act_ids},
                    {s: SceneLink(a, None) for s, a in scene_act.items()},
                ),
                [
                    OrderedAct(a, [s for s in scene_ids if scene_act[s] == a])
                    for a in act_ids
                ],
            )
            revisions = []
            for rid in range(1, rng.randint(2, 4)):
                keep = [s for s in scene_ids if rng.random() < 0.7]
                rng.shuffle(keep)
                revisions.append((rid, keep))
            ctx = script(*revisions, current=rng.choice([r[0] for r in revisions]))
            result = suggest_clean_order(snap, ctx)
            if isinstance(result, NoCleanOrder):
                self.assertTrue(result.conflicts)
                continue
            self.assertEqual([], ctx.disagreements(flatten(result.ordered())))
            old = to_ordered(walk_order(snap))
            acts = {s: link.act_id for s, link in snap.scenes.items()}
            self.assertEqual([], validate_change(old, result.ordered(), acts, ctx))


class TestAddToOrder(unittest.TestCase):
    ctx = script((1, [S1, S2, S3]), current=1)

    def snapshot(self, in_order, extra_acts=(), extra_scenes=()):
        """An in-order structure plus unlinked acts/scenes ``(id, ...)`` left out."""
        acts = {a: ActLink(None, None) for a, _ in in_order}
        scenes = {s: SceneLink(a, None) for a, ss in in_order for s in ss}
        acts.update({a: ActLink(None, None) for a in extra_acts})
        scenes.update({s: SceneLink(a, None) for s, a in extra_scenes})
        built = rebuild_snapshot(
            ChainSnapshot(None, acts, scenes),
            [OrderedAct(a, list(ss)) for a, ss in in_order],
        )
        return built

    def test_scene_table(self):
        rows = [
            (
                "scripted scene goes before the first the script places after it",
                [(1, [S1, S3])],
                S2,
                [(1, [S1, S2, S3])],
            ),
            (
                "scripted scene with nothing after goes last",
                [(1, [S1, X])],
                S3,
                [(1, [S1, X, S3])],
            ),
            (
                "scripted scene first in the script goes first",
                [(1, [S2, S3])],
                S1,
                [(1, [S1, S2, S3])],
            ),
            ("unscripted scene goes last", [(1, [S1, S2])], X, [(1, [S1, S2, X])]),
        ]
        for name, in_order, scene, expected in rows:
            with self.subTest(name):
                act_id = in_order[0][0]
                snap = self.snapshot(in_order, extra_scenes=[(scene, act_id)])
                result = add_to_order(snap, self.ctx, scene_id=scene)
                self.assertEqual(expected, [(a.id, a.scenes) for a in result])

    def test_act_brings_its_scenes_in_script_order(self):
        snap = self.snapshot(
            [(1, [S1]), (2, [])],
            extra_acts=[5],
            extra_scenes=[(S2, 5), (S3, 5)],
        )
        # the script order is the reverse of id order, so only the script can sort
        # the loose act's (unlinked) scenes like this
        ctx = script((1, [S1, S3, S2]), current=1)
        result = add_to_order(snap, ctx, act_id=5)
        self.assertEqual([1, 2, 5], [a.id for a in result])
        self.assertEqual([S3, S2], result[2].scenes)

    def test_scripted_act_goes_before_the_first_act_the_script_places_after_it(self):
        ctx = script((1, [S1, S2, S3]), current=1)
        snap = self.snapshot(
            [(1, [S1]), (2, [S3])], extra_acts=[5], extra_scenes=[(S2, 5)]
        )
        result = add_to_order(snap, ctx, act_id=5)
        self.assertEqual([1, 5, 2], [a.id for a in result])

    def test_unscripted_act_goes_last(self):
        snap = self.snapshot(
            [(1, [S1]), (2, [])], extra_acts=[5], extra_scenes=[(X, 5)]
        )
        result = add_to_order(snap, self.ctx, act_id=5)
        self.assertEqual([1, 2, 5], [a.id for a in result])
        self.assertEqual([X], result[2].scenes)

    def test_other_items_stay_out(self):
        snap = self.snapshot([(1, [S1])], extra_acts=[5, 6])
        result = add_to_order(snap, self.ctx, act_id=5)
        self.assertEqual([1, 5], [a.id for a in result])

    def test_no_clean_position(self):
        # act 1 comes before act 2, but scene S3 (in act 1) must come after S2 (act 2)
        ctx = script((1, [S1, S2, S3]), current=1)
        snap = self.snapshot([(1, [S1]), (2, [S2])], extra_scenes=[(S3, 1)])
        with self.assertRaises(NoCleanPosition) as caught:
            add_to_order(snap, ctx, scene_id=S3)
        (conflict,) = caught.exception.conflicts
        self.assertEqual([S3, S2], conflict["scene_ids"])
        self.assertEqual([1, 2], conflict["act_ids"])
        self.assertEqual(S2, conflict["required_earlier"])

    def test_no_clean_position_for_an_act(self):
        # 1<2, 2<3 and 3<1 come from different revisions, so the loose act's scenes
        # cannot be ordered cleanly
        ctx = script((1, [1, 2]), (2, [2, 3]), (3, [3, 1]), (4, [9]), current=4)
        snap = self.snapshot(
            [(1, [])], extra_acts=[5], extra_scenes=[(1, 5), (2, 5), (3, 5)]
        )
        with self.assertRaises(NoCleanPosition) as caught:
            add_to_order(snap, ctx, act_id=5)
        self.assertTrue(caught.exception.conflicts)
        self.assertEqual(
            {5}, {a for c in caught.exception.conflicts for a in c["act_ids"]}
        )

    def test_existing_disagreements_do_not_block_adding(self):
        # the existing order already disagrees (S3 before S2); S1 still goes first
        ctx = script((1, [S1, S2, S3]), current=1)
        snap = self.snapshot([(1, [S3, S2])], extra_scenes=[(S1, 1)])
        result = add_to_order(snap, ctx, scene_id=S1)
        self.assertEqual([S1, S3, S2], result[0].scenes)

    def test_errors(self):
        snap = self.snapshot([(1, [S1])], extra_acts=[5], extra_scenes=[(S2, 5)])
        cases = [
            ("unknown act", {"act_id": 99}),
            ("unknown scene", {"scene_id": 99}),
            ("act already in the order", {"act_id": 1}),
            ("scene already in the order", {"scene_id": S1}),
            ("scene whose act is not in the order", {"scene_id": S2}),
            ("nothing given", {}),
        ]
        for name, kwargs in cases:
            with self.subTest(name), self.assertRaises(PositionError):
                add_to_order(snap, self.ctx, **kwargs)


class TestMovedScenes(unittest.TestCase):
    def test_table(self):
        rows = [
            ("unchanged", [(1, [1, 2, 3])], [(1, [1, 2, 3])], set()),
            ("one scene dragged down", [(1, [1, 2, 3, 4])], [(1, [2, 3, 4, 1])], {1}),
            ("one scene dragged up", [(1, [1, 2, 3, 4])], [(1, [4, 1, 2, 3])], {4}),
            ("adjacent swap moves both", [(1, [1, 2, 3])], [(1, [2, 1, 3])], {1, 2}),
            ("reversal moves all", [(1, [1, 2, 3])], [(1, [3, 2, 1])], {1, 2, 3}),
            (
                "scene changes act",
                [(1, [1, 2]), (2, [3])],
                [(1, [1]), (2, [3, 2])],
                {2},
            ),
            (
                "act moved carries its scenes without moving them",
                [(1, [1, 2]), (2, [3, 4])],
                [(2, [3, 4]), (1, [1, 2])],
                set(),
            ),
            (
                "two separate moves in one act",
                [(1, [1, 2, 3, 4, 5, 6])],
                [(1, [2, 1, 3, 4, 6, 5])],
                {1, 2, 5, 6},
            ),
            (
                "one scene dragged across two others moves only it",
                [(1, [1, 2, 3, 4])],
                [(1, [2, 3, 1, 4])],
                {1},
            ),
            (
                "scene inserted or removed elsewhere moves nothing",
                [(1, [1, 2, 3])],
                [(1, [1, 9, 3])],
                set(),
            ),
        ]
        for name, old, new, expected in rows:
            with self.subTest(name):
                self.assertEqual(expected, moved_scenes(ordered(old), ordered(new)))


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
