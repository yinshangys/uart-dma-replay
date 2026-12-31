from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine import (Case, DEFAULT, ROOT, capture, make_trace, pattern, read_trace,
                    replay, save_trace, validate, verdict)
from device_csv import analyze, from_csv
from search_cases import search, minimize, variants


class EngineTests(unittest.TestCase):
    def test_transfer_then_idle(self):
        self.assertEqual(capture(Case(128, (64, 64))),
                         [(64, 1, 64), (64, 3, 64), (128, 2, 128), (128, 3, 128)])

    def test_adjacent_laps(self):
        for n in range(8, 513, 2):
            tx = pattern(3 * n, n)
            self.assertTrue(all(a != b for a, b in zip(tx, tx[n:])))

    def test_delay_clamped_at_idle(self):
        self.assertEqual(capture(Case(8, (5, 4), 2, 2)),
                         [(5, 1, 5), (5, 3, 5), (9, 2, 1), (9, 3, 1)])

    def test_bad_settings(self):
        for case in [(7, (3,)), (9, (4,)), (8, ()), (8, (0,)), (8, (3,), 4),
                     (8, (3,), 0, -1), (8, (65536,)), (True, (3,))]:
            with self.assertRaises(ValueError):
                Case(*case)

    def test_result(self):
        for rx, kind, diff in [(b"abc", "pass", None), (b"ab", "short", 2),
                               (b"abcd", "extra", 3), (b"axx", "mismatch", 1),
                               (b"ac", "mismatch", 1)]:
            self.assertEqual(verdict(b"abc", rx), dict(kind=kind, offset=diff, received=len(rx)))

    def test_replay_validated(self):
        obj = make_trace(Case(32, (15, 2, 32, 7), 1, 2))
        self.assertEqual(obj["result"]["kind"], "pass")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.json"
            save_trace(path, obj)
            fresh, drift = replay(read_trace(path))
            self.assertEqual(obj, fresh)
            self.assertIsNone(drift)

    def test_do_not_load_adapter_from_trace(self):
        obj = make_trace(Case(8, (2,)))
        obj["adapter"] = "../arbitrary.c"
        new, drift = replay(obj)
        self.assertIsNone(drift)
        self.assertEqual(new["adapter"], "receiver.c")

    def test_reject_inconsistent_metadata(self):
        obj = make_trace(Case(8, (4, 7)))
        for k, v in [("tx", "GG"), ("result", {"kind": "pass"}),
                     ("bursts", [10]), ("schema", "bad"), ("ring", 3), ("events", [])]:
            with self.assertRaises(ValueError):
                validate(dict(obj, **{k: v}))
        for k, v in [("irq", "foo"), ("at", -1), ("pos", 9), ("out", "01"), ("at", True)]:
            data = deepcopy(obj)
            data["events"][1][k] = v
            with self.assertRaises(ValueError):
                validate(data)

    def test_fixed_receiver_grid(self):
        for n in (8, 10, 32, 128, 256, 512):
            for c in variants(n, 3, 2, 20, 5):
                self.assertEqual(make_trace(c)["result"]["kind"], "pass")
            case = Case(n, (n - 1, n + 1, n // 2, 1, 8), n // 2 - 1, n // 2 - 1)
            self.assertEqual(make_trace(case)["result"]["kind"], "pass")

    def test_find_and_replay_four_errors(self):
        for name, bursts, delay in [("length", (64,), 0), ("wrap", (128,), 0),
                                     ("tc", (129,), 1), ("idle", (1, 1), 0)]:
            adapter = ROOT / "examples" / f"bad_{name}.c"
            trials = 128 if name == "idle" else 0
            case, counts = search(128, 192, 1, trials, 407, adapter, "model")
            self.assertEqual(case, Case(128, bursts, delay))
            if name == "idle":
                self.assertEqual(counts["failed_single"], 0)
            obj = make_trace(case, adapter)
            self.assertNotEqual(obj["result"]["kind"], "pass")
            self.assertIsNone(replay(obj, adapter)[1])
            fixed, drift = replay(obj, DEFAULT)
            self.assertEqual(fixed["result"]["kind"], "pass")
            self.assertIsNotNone(drift)

    def test_shrink_multi(self):
        case = Case(32, (12, 23, 4, 88), 3, 2)
        best, checks, complete = minimize(case, lambda c: len(c.bursts) >= 2)
        self.assertTrue(complete)
        self.assertGreater(checks, 0)
        self.assertEqual(best, Case(32, (1, 1)))
        self.assertFalse(minimize(case, lambda c: True, 0)[2])

    def test_saved_cases(self):
        paths = list((ROOT / "samples").glob("*.json"))
        self.assertGreaterEqual(len(paths), 6)
        examples = {p.name: p for p in (ROOT / "examples").glob("bad_*.c")}
        for p in paths:
            t = read_trace(p)
            _, drift = replay(t, examples.get(t["adapter"], DEFAULT))
            self.assertIsNone(drift, p)


class CsvTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "events.csv"
        self.binary = self.path.with_suffix(".bin")
        self.binary.write_bytes(pattern(8))

    def write(self, *rows):
        text = "tick,irq,pos,ndtr,at,dropped\n" + "\n".join(rows) + "\n"
        self.path.write_text(text, encoding="utf-8")

    def test_rollover(self):
        self.write("4294967295,1,4,4,4,0", "0,2,8,8,8,0", "0,3,8,8,8,0")
        report, obj = from_csv(self.path, 8, self.binary, DEFAULT)
        self.assertEqual(report["tick_wraps"], 1)
        self.assertEqual(obj["result"]["kind"], "pass")

    def test_missing_evidence(self):
        for row in ["1,2,8,8,,0", "1,2,8,8,8,1", "1,2,8,7,8,0", "1,2,8,1,7,0"]:
            self.write(row)
            report, obj = from_csv(self.path, 8, self.binary, DEFAULT)
            self.assertEqual(report["status"], "metadata-only")
            self.assertIsNone(obj)
        self.write("1,2,8,8,8,0")
        self.assertEqual(analyze(self.path, 8)[0]["status"], "metadata-only")

    def test_invalid(self):
        for row in ["4,1,4,4,4,0\n3,2,8,8,8,0", "3,1,8,0,8,0\n4,1,4,4,4,0",
                    "2,9,8,0,8,0", "2,1,9,0,8,0", "1,1,4,4,4,1\n2,2,8,8,8,0"]:
            self.write(row)
            with self.assertRaises(ValueError):
                analyze(self.path, 8, self.binary)


if __name__ == "__main__":
    unittest.main()
