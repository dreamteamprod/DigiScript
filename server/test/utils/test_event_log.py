"""Unit tests for :mod:`utils.event_log` (made-up channels only)."""

import unittest

from utils.event_log import RETENTION, EventLog


class TestEventLog(unittest.TestCase):
    def setUp(self):
        self.log = EventLog()

    def test_versions_are_monotonic_per_channel(self):
        self.assertEqual(1, self.log.record("a", "X", {}).version)
        self.assertEqual(2, self.log.record("a", "X", {}).version)
        self.assertEqual(1, self.log.record("b", "X", {}).version)
        self.assertEqual((self.log.epoch, 2), self.log.current("a"))
        self.assertEqual((self.log.epoch, 0), self.log.current("unused"))

    def test_event_carries_envelope_fields(self):
        event = self.log.record("a", "ACT", {"k": 1}, scope="7")
        self.assertEqual(
            ("a", self.log.epoch, 1, "NOOP", "ACT", {"k": 1}, "7", None),
            (
                event.channel,
                event.epoch,
                event.version,
                event.op,
                event.action,
                event.data,
                event.scope,
                event.audience_user_id,
            ),
        )

    def test_epoch_differs_between_instances(self):
        self.assertNotEqual(self.log.epoch, EventLog().epoch)

    def test_position(self):
        self.log.record("a", "X", {})
        self.assertEqual(
            {"channel": "a", "epoch": self.log.epoch, "version": 1},
            self.log.position("a"),
        )
        self.assertEqual(0, self.log.position("never")["version"])

    def test_since_semantics(self):
        self.assertIsNone(self.log.since("a", 0))  # unknown channel
        for _ in range(3):
            self.log.record("a", "X", {})
        self.assertEqual([], self.log.since("a", 3))
        self.assertEqual([], self.log.since("a", 99))
        self.assertEqual([2, 3], [e.version for e in self.log.since("a", 1)])
        self.assertEqual([1, 2, 3], [e.version for e in self.log.since("a", 0)])

    def test_eviction_ages_out_old_ranges_but_keeps_counting(self):
        log = EventLog(retention=3)
        for _ in range(5):
            log.record("a", "X", {})
        self.assertIsNone(log.since("a", 0))
        self.assertIsNone(log.since("a", 1))
        self.assertEqual([3, 4, 5], [e.version for e in log.since("a", 2)])
        self.assertEqual(6, log.record("a", "X", {}).version)

    def test_default_retention(self):
        for _ in range(RETENTION + 5):
            self.log.record("a", "X", {})
        self.assertIsNone(self.log.since("a", 0))
        self.assertEqual(RETENTION, len(self.log.since("a", 5)))

    def test_audience_channel_is_namespaced(self):
        event = self.log.record("s", "X", {}, audience_user=4)
        self.assertEqual("s@user:4", event.channel)
        self.assertEqual((True, 4), self.log.audience("s@user:4"))
        self.assertEqual((False, None), self.log.audience("s"))
        self.assertEqual("s@user:4", self.log.position("s", audience_user=4)["channel"])

    def test_shared_channel_audience_is_none(self):
        self.log.record("a", "X", {})
        self.assertEqual((True, None), self.log.audience("a"))

    def test_changing_a_channels_audience_raises(self):
        self.log.record("a", "X", {}, audience_user=1)
        # Reaching the per-user channel by its full name without an audience.
        with self.assertRaises(ValueError):
            self.log.record("a@user:1", "X", {})
        # And a shared channel cannot later gain an audience.
        self.log.record("b@user:2", "X", {})
        with self.assertRaises(ValueError):
            self.log.record("b", "X", {}, audience_user=2)

    def test_clear_user_events_keeps_counter(self):
        self.log.record("s", "X", {}, audience_user=4)
        self.log.record("s", "X", {}, audience_user=4)
        self.log.record("s", "X", {}, audience_user=5)
        self.log.record("shared", "X", {})
        self.log.clear_user_events(4)
        # Buffer gone: a replay from before the clear cannot be served.
        self.assertIsNone(self.log.since("s@user:4", 0))
        self.assertEqual(2, self.log.current("s@user:4")[1])
        self.assertEqual(3, self.log.record("s", "X", {}, audience_user=4).version)
        # Other users and shared channels are untouched.
        self.assertEqual([1], [e.version for e in self.log.since("s@user:5", 0)])
        self.assertEqual([1], [e.version for e in self.log.since("shared", 0)])
