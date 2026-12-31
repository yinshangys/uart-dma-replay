"""Offline diagnosis, including cases in which position skew is harmless."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import itertools
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bench.dump import decode
from diagnose import diagnose_bytes, diagnose_trace, main
from engine import ROOT, verdict


class DiagnosisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.board = decode((ROOT/"bench/kw407a/19200-r1.bin").read_bytes())["traces"]

    def test_byte_categories(self):
        for tx, rx, kind, offset in (
                (b"", b"", "insufficient", -1), (b"", b"?", "insufficient", 0),
                (b"abc", b"abc", "pass", -1), (b"abc", b"ac", "loss", 1),
                (b"abc", b"", "loss", 0), (b"abc", b"abcabc", "duplicate", 3),
                (b"abc", b"ab?c", "extra", 2), (b"abc", b"abc!", "extra", 3),
                (b"abc", b"bac", "changed", 0), (b"abc", b"a?", "mixed", 1)):
            with self.subTest(rx=rx):
                answer = diagnose_bytes(tx, rx)
                self.assertEqual((answer["kind"], answer["first_diff"]), (kind, offset))
                self.assertTrue(answer["summary"] and answer["next"])

    def test_start_interval_against_exhaustive_deletions(self):
        # Verify both the bounded-time algorithm and ambiguity on periodic data.
        words = [bytes(x) for n in range(1, 6) for x in itertools.product((0, 1), repeat=n)]
        for tx, rx in itertools.product(words, repeat=2):
            if len(tx) == len(rx):
                continue
            a, b = sorted((tx, rx), key=len)
            width = len(b)-len(a)
            offsets = [i for i in range(len(a)+1) if b[:i]+b[i+width:] == a]
            result = diagnose_bytes(tx, rx)
            if offsets:
                lo, hi = result["span_start_range"]
                self.assertEqual(list(range(lo, hi+1)), offsets)
                if len(tx) < len(rx):
                    double = any(i >= width and rx[i-width:i] == rx[i:i+width] for i in offsets)
                    self.assertEqual(result["kind"], "duplicate" if double else "extra")
            else:
                self.assertIsNone(result["span_start_range"])
                self.assertEqual(result["kind"], "mixed")

    def test_whole_lap_is_a_hint_not_a_cause(self):
        r = diagnose_bytes(b"A"*60, b"A"*20, 20)
        self.assertEqual((r["kind"], r["first_diff"]), ("loss", 20))
        self.assertEqual(r["span_start_range"], [0, 20])
        self.assertEqual(r["missing_laps"], 2)
        self.assertEqual(diagnose_bytes(b"abc", b"x", 2)["missing_laps"], 0)
        for ring in (-1, 65536, True, 2.0):
            with self.assertRaises(ValueError):
                diagnose_bytes(b"A", b"A", ring)

    def test_legacy_cases(self):
        reports = [diagnose_trace(json.loads(p.read_text(encoding="utf8")))
                   for p in sorted((ROOT/"samples").glob("0[1-8]-*.json"))]
        self.assertEqual([r["kind"] for r in reports],
                         ["loss", "pass", "loss", "pass", "loss", "duplicate", "loss", "duplicate"])
        self.assertIn("full_ring", reports[0]["signals"])
        self.assertNotIn("overwrite_risk", reports[0]["signals"])
        self.assertIn("overwrite_risk", reports[2]["signals"])
        self.assertIn("late_drain", reports[3]["signals"])
        self.assertIn("extra_without_progress", reports[7]["signals"])

    def test_actual_callbacks_and_no_execution(self):
        with patch("subprocess.run") as run:
            for key, trace in self.board.items():
                trace = dict(trace, adapter="untrusted/file.c")
                r = diagnose_trace(trace)
                expected = ("callback_order" if key.endswith("idle-first-size")
                            and trace["bursts"][0] % 10 else "pass")
                self.assertEqual(r["kind"], expected, key)
            run.assert_not_called()
        self.assertIn("position_skew", diagnose_trace(self.board["11-idle-first-ndtr"])["signals"])
        self.assertNotIn("stale_boundary", diagnose_trace(self.board["11-idle-first-ndtr"])["signals"])

    def test_inconsistent_and_spurious_metadata(self):
        for field, value in (("ndtr", 8), ("reported_size", False)):
            t = deepcopy(self.board["11-idle-first-size"])
            t["events"][1][field] = value
            with self.assertRaises(ValueError):
                diagnose_trace(t)
        t = deepcopy(self.board["31-idle-first-size"])
        t["events"][-1]["out"] = "01"*19
        self.assertEqual(diagnose_trace(t)["kind"], "extra")
        t["result"]["received"] += 1
        with self.assertRaises(ValueError):
            diagnose_trace(t)

    def test_exact_lap_gap_and_recovery(self):
        trace = dict(self.board["10-dma-first-size"], ring=10)
        trace["events"] = [dict(irq="TC", at=10, pos=10, ndtr=10, reported_size=10, out=trace["tx"])]
        report = diagnose_trace(trace)
        self.assertEqual(report["kind"], "pass")
        self.assertIn("sample_gap", report["signals"])
        trace["events"][0]["out"] = ""
        trace["result"] = verdict(bytes.fromhex(trace["tx"]), b"")
        self.assertEqual(diagnose_trace(trace)["missing_laps"], 1)

    def test_cli(self):
        def check(status, *args):
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                self.assertEqual(main([*map(str, args), "--json"]), status)
            if status != 2:
                return json.loads(out.getvalue())
        check(0, ROOT/"samples/04-rescue.json")
        check(1, ROOT/"samples/05-tc.json")
        self.assertEqual(check(1, ROOT/"ports/results/comparison.json", "--case",
                               "cube-0-idle-first")["kind"], "callback_order")
        r = check(3, "--csv", ROOT/"samples/unknown.csv", "--ring", "128")
        self.assertIsNone(r["first_diff"])
        self.assertEqual(r["metadata"]["events"], 4)
        with TemporaryDirectory() as folder:
            left = Path(folder)/"tx"
            right = Path(folder)/"rx"
            left.write_bytes(b"\x00\xff\x10")
            right.write_bytes(b"\x00\x10")
            check(1, "--tx", left, "--rx", right)
            check(2, "--tx", left)
            check(2, "--tx", left, "--rx", right, "--ring", "-8")
            left.write_bytes(b'{"schema":"other","schema":"uart-dma/v1"}')
            check(2, left)
