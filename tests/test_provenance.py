"""Independent tests of the callback Size cursor, with no compiler or board."""
import json
import random
import unittest

from engine import LIMIT, MAX_EVENTS, Case, NAMES, capture, pattern
from provenance import trace_cursor


HOLD = [(160, "HT", 64), (160, "IDLE", 32), (160, "TC", 128),
        (192, "HT", 64), (256, "TC", 128), (256, "IDLE", 128)]


class CursorProvenance(unittest.TestCase):
    def test_controlled_overwrite(self):
        tx = bytes(range(256))
        result = trace_cursor(128, tx, HOLD)
        blocks = [4, 1, 2, 3]*2 + [4, 5, 6, 7]
        self.assertEqual(bytes.fromhex(result["rx"]), b"".join(tx[32*i:32*i+32] for i in blocks))
        self.assertEqual(result["missing_ranges"], [[0, 32]])
        self.assertEqual([result[k] for k in ("unique", "repeated", "missing", "unwritten")],
                         [224, 160, 32, 0])
        self.assertEqual(result["first_repeat"], dict(event=2, tx=128, rx=128, previous_event=1))
        steps = result["steps"]
        self.assertEqual([s["count"] for s in steps], [64, 96, 96, 64, 64, 0])
        self.assertEqual([s["repeat"] for s in steps], [0, 32, 96, 32, 0, 0])
        self.assertEqual(steps[1]["spans"], [
            dict(rx=[64, 128], tx=[64, 128], previous_event=None),
            dict(rx=[128, 160], tx=[128, 160], previous_event=1)])
        self.assertEqual(steps[3]["spans"][0], dict(rx=[256, 288], tx=[128, 160], previous_event=2))
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_all_equal_bytes_do_not_hide_repeated_sources(self):
        result = trace_cursor(128, bytes(256), HOLD)
        self.assertEqual(result["rx"], bytes(384).hex())
        self.assertEqual(result["repeated"], 160)
        self.assertEqual(result["missing"], 32)
        self.assertEqual(result["unwritten"], 0)

    def test_unwritten_is_distinct_from_tx_zero_and_repetition(self):
        events = [(1, "HT", 4), (1, "TC", 8), (1, "HT", 4)]
        result = trace_cursor(8, bytes(1), events)
        self.assertEqual(result["rx"], "00"*12)
        self.assertEqual(result["unwritten"], 10)
        self.assertEqual(result["repeated"], 1)
        self.assertEqual(result["first_repeat"], dict(event=3, tx=0, rx=8, previous_event=1))
        self.assertEqual(result["steps"][0]["spans"][1],
                         dict(rx=[1, 4], tx=None, previous_event=None))

    def test_full_laps_at_equal_positions_emit_nothing(self):
        result = trace_cursor(8, bytes(24), [(8, "TC", 8), (24, "IDLE", 0)])
        self.assertEqual(result["rx"], "")
        self.assertEqual(result["missing_ranges"], [[0, 24]])
        self.assertIsNone(result["first_repeat"])
        self.assertEqual(result["steps"][1]["spans"], [])

    def test_v1_model_wraps(self):
        for n in (8, 14, 128, 512):
            case = Case(n, (n+1, n-1, n//2+1), delay=1, ht_delay=1)
            tx = pattern(sum(case.bursts), n)
            result = trace_cursor(n, tx, [(a, NAMES[k], p) for a, k, p in capture(case)])
            self.assertEqual(result["rx"], tx.hex())
            self.assertEqual(result["unique"], len(tx))
            self.assertEqual(result["missing_ranges"], [])
            self.assertIsNone(result["first_repeat"])

    def test_independent_slot_simulation(self):
        rng = random.Random(407)
        for n in (8, 18, 128):
            tx = bytes(rng.randrange(3) for _ in range(n*7))
            events = [(a, rng.choice(["HT", "TC", "IDLE"]), rng.randrange(n+1))
                      for a in sorted(rng.choices(range(len(tx)+1), k=40)+[len(tx)])]
            ring = [None]*n
            cursor = written = 0
            expected = []
            for at, _, pos in events:
                while written < at:
                    ring[written % n] = written
                    written += 1
                while cursor != pos % n:
                    expected.append(ring[cursor])
                    cursor = (cursor+1) % n
            result = trace_cursor(n, tx, events)
            got = []
            seen = {}
            for number, step in enumerate(result["steps"], 1):
                for span in step["spans"]:
                    lo, hi = span["rx"]
                    self.assertEqual(lo, len(got))
                    offsets = range(*span["tx"]) if span["tx"] is not None else [None]*(hi-lo)
                    self.assertEqual(len(offsets), hi-lo)
                    for src in offsets:
                        self.assertEqual(span["previous_event"], seen.get(src))
                        if src is not None:
                            seen[src] = number
                        got.append(src)
            self.assertEqual(got, expected)
            self.assertEqual(result["rx"], bytes(0 if x is None else tx[x] for x in expected).hex())
            self.assertEqual([x for pair in result["missing_ranges"] for x in range(*pair)],
                             sorted(set(range(len(tx)))-set(expected)))

    def test_bad_inputs(self):
        for ring, tx, events in [
                (7, b"a", [(1, "IDLE", 1)]), (8, b"", [(0, "HT", 4)]),
                (8, "a", [(1, "HT", 4)]), (8, b"a", []), (8, b"a", [None]),
                (8, b"a", [(1, "bad", 0)]), (8, b"a", [(1, [], 0)]),
                (8, b"a", [(True, "HT", 1)]), (8, b"a", [(1, "TC", False)]),
                (8, b"a", [(1, "TC", 9)]), (8, b"a", [(2, "IDLE", 2)]),
                (8, b"a", [(0, "IDLE", 0)]),
                (8, b"a", [(1, "HT", 1), (0, "HT", 1), (1, "TC", 1)])]:
            with self.subTest(ring=ring, tx=tx, events=events), self.assertRaises(ValueError):
                trace_cursor(ring, tx, events)

    def test_limits(self):
        with self.assertRaises(ValueError):
            trace_cursor(8, bytes(LIMIT+1), [(LIMIT+1, "TC", 8)])
        with self.assertRaises(ValueError):
            trace_cursor(8, b"a", [(1, "IDLE", 1)]*(MAX_EVENTS+1))
        with self.assertRaisesRegex(ValueError, "RX trace"):
            trace_cursor(512, b"a", [(1, "HT", 256), (1, "TC", 512)]*128)
        tx = bytes(LIMIT)
        callbacks = [(i, "IDLE", i % 512) for i in range(256, LIMIT, 256)]
        result = trace_cursor(512, tx, callbacks + [(LIMIT, "IDLE", LIMIT % 512)])
        self.assertEqual(result["rx"], tx.hex())
        self.assertEqual(result["unique"], LIMIT)
