"""Offline contract tests for the pinned receiver comparison."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engine import ROOT, Case, HT, IDLE, TC
from portcheck import check_demo, evidence, read_results, write_results
from ports.campaign import event_list, pending, split_holdout
from ports.events import paired
from ports.loader import pinned


class PortTests(unittest.TestCase):
    def test_snapshot(self):
        matrix, examples = read_results()
        with contextlib.redirect_stdout(io.StringIO()):
            evidence(matrix, examples)
        self.assertEqual(len(examples), 18)
        self.assertEqual(sum(row["unique_paired"] for row in matrix.values()), 70435)
        groups = [group for row in matrix.values()
                  for group in (row["primary"]["paired"], row["split"])]
        self.assertEqual(sum(g["total"] for g in groups), 88092)
        self.assertEqual(sum(g["offset_disagrees"] for g in groups), 9958)
        for port, failures in (("cube", 96), ("g071", 85)):
            source = matrix[port]["primary"]
            self.assertEqual(source["before"]["failed"], failures)
            self.assertEqual(source["after"]["failed"], 0)
        with tempfile.TemporaryDirectory() as d:
            write_results(matrix, examples, Path(d))
            self.assertEqual((Path(d) / "matrix.csv").read_text(encoding="utf8"),
                             (ROOT / "ports/results/matrix.csv").read_text(encoding="utf8"))

    def test_comparison_page_is_current(self):
        html = (ROOT / "compare.html").read_text(encoding="utf8")
        for key, expected in zip(("COUNTS", "RECORDS"), read_results()):
            start = "/* " + key + " */"
            end = "/* END-" + key + " */"
            self.assertEqual(html.count(start), 1)
            self.assertEqual(html.count(end), 1)
            self.assertEqual(json.loads(html.split(start)[1].split(end)[0]), expected)

    def test_wrong_event_fails_even_with_unchanged_bytes(self):
        _, records = read_results()
        key = "cube-1-idle-first"
        sample = records[key]
        sample["events"][-1]["pos"] = 11
        with self.assertRaises(ValueError):
            check_demo(key, sample)

    def test_wrong_control_rejected(self):
        matrix, records = read_results()
        matrix["cube"]["pending"]["idle-first"]["failed"] -= 1
        with self.assertRaises(ValueError):
            evidence(matrix, records)

    def test_ll_observes_the_same_position_for_both_orders(self):
        case = Case(64, (33,), ht_delay=1)
        self.assertEqual(event_list("majerle", case, "paired", True), [(33, HT, 33), (33, IDLE, 33)])
        self.assertEqual(event_list("majerle", case, "idle-first", True),
                         [(33, IDLE, 33), (33, HT, 33)])
        with self.assertRaises(ValueError):
            event_list("majerle", case, "before", True)

    def test_exact_lap_callbacks(self):
        with patch("ports.events.build_hal") as mock:
            mock.return_value.hal_event.side_effect = [8, 16, -1]
            self.assertEqual(paired(Case(16, (16,)), "g071", True),
                             [(8, HT, 8), (16, TC, 16)])
            mock.return_value.hal_event.side_effect = [10, 20, 20]
            self.assertEqual(paired(Case(20, (20,)), "cube", True),
                             [(10, HT, 10), (20, TC, 20), (20, IDLE, 20)])

    def test_full_grid(self):
        for n in (16, 20, 64):
            self.assertEqual(len(set(pending(n))), 15)
            cases = set(split_holdout(n))
            self.assertEqual(len(cases), n*(2*n-1)*9)
            self.assertIn(Case(n, (1, 2*n-1), 2, 1), cases)

    def test_cached_source_checked_before_use(self):
        with tempfile.TemporaryDirectory() as d, patch("ports.loader.read_url") as net:
            path = Path(d) / "input.c"
            src = b"/* pinned */\r\n"
            digest = hashlib.sha256(src).hexdigest()
            with self.assertRaisesRegex(ValueError, "missing"):
                pinned(path, "test", digest, True)
            path.write_bytes(src)
            self.assertEqual(pinned(path, "test", digest, True), "/* pinned */\n")
            path.write_bytes(src + b"\n")
            with self.assertRaisesRegex(ValueError, "unexpected source"):
                pinned(path, "test", digest)
            net.assert_not_called()
