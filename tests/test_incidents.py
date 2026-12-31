"""Public STM32 cases: test the offline evidence and opt-in notification boundary."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engine import ROOT, read_json, validate
from incidents import f4, h7, idle
from incidents.reports import collect
from incidents.__main__ import main
from incidents.cards import cards
from incidents.view import render


class H7Tests(unittest.TestCase):
    def setUp(self):
        self.data = read_json(h7.RESULT)

    def test_factorial_controls(self):
        with patch("ports.loader.read_url", side_effect=AssertionError), \
                patch.object(h7, "_compile", side_effect=AssertionError):
            h7.check(self.data)
        rows = self.data["cases"]
        self.assertEqual(len(rows), 24)
        self.assertEqual(sum(r["trials"] for r in rows), 25752)
        self.assertEqual(sum(r["wrong_size"] for r in rows), 4292)
        self.assertEqual(sum(r["extra_complete"] for r in rows), 4292)
        for row in rows:
            sample = row["sample"]
            n, k = row["capacity"], row["arrived"]
            self.assertIn((n, k), ((2048, 500), (100, 24)))
            anomaly = row["route"] == "preempt" and row["dma"] == "new"
            self.assertEqual(sample["size"], n if anomaly else k)
            self.assertEqual(sample["before"], n - k)
            self.assertEqual(sample["after"], 0 if anomaly else n - k)
            self.assertEqual(sample["complete"], int(anomaly))
            self.assertEqual(sample["idle"], 1)

    def test_counts_cannot_hide_a_different_sweep_or_mutated_sample(self):
        for key, value in (("sweep_sha256", "0" * 64), ("trials", 2046), ("dma", "base"),
                           ("route", "defer"), ("arrived", 501)):
            data = deepcopy(self.data)
            data["cases"][2][key] = value
            with self.subTest(field=key), self.assertRaises(ValueError):
                h7.check(data)
        for key, value in (("after", 1548), ("complete", 0), ("idle", True), ("size", 500)):
            data = deepcopy(self.data)
            data["cases"][2]["sample"][key] = value
            with self.subTest(field=key), self.assertRaises(ValueError):
                h7.check(data)

    def test_swapped_version_or_missing_control(self):
        changed = deepcopy(self.data)
        changed["revisions"]["base"]["dma"] = changed["revisions"]["new"]["dma"]
        with self.assertRaises(ValueError):
            h7.check(changed)
        self.data["cases"].pop()
        with self.assertRaises(ValueError):
            h7.check(self.data)

    def test_missing_or_changed_cache_never_reaches_compiler(self):
        with TemporaryDirectory() as d, patch.object(h7, "CACHE", Path(d)), \
                patch("ports.loader.read_url", side_effect=AssertionError), \
                patch.object(h7, "_compile", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "offline source missing"):
                h7.run(offline=True)
            (Path(d) / "base" / "stm32h7xx_hal_uart.c").write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "unexpected source bytes"):
                h7.run(offline=True)


class IdleTests(unittest.TestCase):
    def setUp(self):
        pair = read_json(f4.RESULT)["cases"][1]
        self.old, self.new = (pair[key]["trace"] for key in ("before", "after"))

    def test_payload_pass_needs_a_separate_stop_check(self):
        result = idle.inspect(self.old, (128, 128))
        self.assertEqual((result["bytes"], result["missing"], idle.status(result)),
                         ("pass", [256], 1))
        self.assertEqual(idle.status(idle.inspect(self.new, (128, 128))), 0)

    def test_duplicate_at_another_stop_cannot_cancel_a_missing_stop(self):
        self.new["events"].pop()
        self.new["events"].insert(1, deepcopy(self.new["events"][1]))
        r = idle.inspect(self.new, (128, 128))
        self.assertEqual(r["expected"], r["observed"])
        self.assertEqual((r["missing"], r["extra"], idle.status(r)), ([256], [128], 1))

    def test_reference_is_independent_of_the_trace(self):
        r = idle.inspect(self.new, (127, 129))
        self.assertEqual((r["missing"], r["extra"]), ([127], [128]))
        for invalid in ((128,), (0, 256), (), (True, 255)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                idle.inspect(self.new, invalid)

    def test_bad_bytes_with_both_stops_still_fail(self):
        self.new["events"][0]["out"] = "ff" + self.new["events"][0]["out"][2:]
        self.new["result"].update(kind="mismatch", offset=0)
        r = idle.inspect(self.new, (128, 128))
        self.assertEqual((r["missing"], r["extra"], idle.status(r)), ([], [], 1))

    def test_replayed_capture_divergence_has_priority(self):
        trace = self.new
        trace.update(timing="observed", capture="UDR9", capture_adapter="size",
                     captured_result={"kind": "mismatch", "offset": 0, "received": 256},
                     output_origin="host-replay")
        for e in trace["events"]:
            e.update(captured_out=e["out"], reported_size=e["pos"], ndtr=256 - e["at"] % 256)
        trace["events"][0]["captured_out"] = "ff" + trace["events"][0]["out"][2:]
        report = idle.inspect(trace, (128, 128))
        self.assertEqual((report["capture_drift"], idle.status(report)), (1, 3))


class PublicationTests(unittest.TestCase):
    def test_offline_report_matches_source_page(self):
        with patch("ports.loader.read_url", side_effect=AssertionError):
            data = collect()
        display = cards(data)
        self.assertEqual([[r["value"] for r in item["runs"]] for item in display],
                         [[2048, 500, 500], [1, 2], [1, 0],
                          [32, 160, 160], [0, 7, 7], [0, 1011, 1013],
                          [0, 0, 3, 3], [2, 2, 2, 0]])
        self.assertEqual(render(display).encode(), (ROOT / "incidents.html").read_bytes())

    def test_report_labels_are_inert(self):
        display = cards(collect())
        display[0]["title"] = "</script><i>test</i>"
        self.assertNotIn(display[0]["title"], render(display))
        display[0]["url"] = "javascript:void(0)"
        with self.assertRaises(ValueError):
            render(display)

    def test_export_reuse_and_exit_codes(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            folder = Path(tmp) / "reports"
            cmd = ["check", "--out", str(folder)]
            self.assertEqual(main(cmd), 0)
            self.assertEqual(main(cmd), 2)
            for suffix, code in (("before", 1), ("after", 0)):
                path = folder / f"f4-{suffix}.json"
                validate(read_json(path))
                self.assertEqual(main(["idle", str(path), "--bursts", "128,128"]), code)
                self.assertEqual(main(["idle", str(path), "--bursts", "128,127"]), 2)
            bad = folder / "bad.json"
            bad.write_bytes(b'{"ring":256,"ring":256}')
            self.assertEqual(main(["idle", str(bad), "--bursts", "128,128"]), 2)

    def test_new_native_report_must_match_stored_data(self):
        data = read_json(h7.RESULT)
        data["cases"][2]["sample"]["size"] = 500
        with patch.object(h7, "run", return_value=data), self.assertRaises(ValueError):
            collect(native=True, offline=True)
