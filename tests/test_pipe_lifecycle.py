"""Offline controls for repeat, close notifications, reader timing and the viewer."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engine import read_json, ROOT
from incidents.zephyrpipe import lifecycle as life
from incidents.zephyrpipe.predict import predict


class LifeTests(unittest.TestCase):
    def setUp(self):
        self.data = read_json(life.RESULT)

    def test_no_download_and_no_compilation_for_saved_facts(self):
        with patch.object(life.zp, "_libraries", side_effect=AssertionError):
            life.check(self.data)
            with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
                dst = Path(tmp) / "report.json"
                self.assertEqual(life.main(["check", "--out", str(dst)]), 0)
                self.assertEqual(read_json(dst), self.data)

    def test_previous_two_round_matrix(self):
        self.assertEqual(self.data["split"]["trials"], 4110)
        self.data["split"]["trials"] -= 1
        with self.assertRaises(ValueError):
            life.check(self.data)

    def test_repeated_open_controls(self):
        counts = dict(upstream=(19102, 319, 528, 0), purge=(19102, 319, 495, 485),
                      drain=(106491, 0, 495, 0), candidate=(106491, 0, 0, 0),
                      guarded=(106491, 0, 0, 0))
        for key, expected in counts.items():
            r = self.data["repeat"][key]
            self.assertEqual(r["sequences"], 770)
            self.assertEqual(tuple(r[x] for x in ("attempts", "failed", "stale", "lost")), expected)
            self.assertTrue(all(row["opened"] and not row["stale"] and not row["refs"]
                                for row in r["samples"]["3"]))
        self.assertEqual(sum(r["attempts"] for r in self.data["repeat"].values()), 357677)

    def test_late_disabled_is_distinct_from_buffer_release(self):
        for key, rows in self.data["delayed"].items():
            self.assertEqual(len(rows), 32)
            guarded = key == "guarded"
            self.assertEqual(sum(r["after_second"] > 0 for r in rows), 0 if guarded else 24)
            for row in rows:
                self.assertEqual(row["at_return"], 0)
                self.assertEqual(row["total"], 1 if guarded else 1 + row["mask"].bit_count())
                self.assertEqual(row["final_refs"], 0)
                if guarded:
                    self.assertEqual((row["refs"], row["bytes"]), (0, "4e4557"))

    def test_open_cleanup_vs_close_cleanup(self):
        rows = self.data["repeat"]
        for key in ("upstream", "purge"):
            items = rows[key]["samples"]["1"]
            self.assertEqual(len(items), 6)
            self.assertEqual(items[-1]["opened"], 0)
        self.assertEqual(rows["drain"]["samples"]["1"][-1]["stale"], 2)
        for key in ("guarded", "candidate"):
            items = rows[key]["samples"]["1"]
            self.assertEqual(items[-1]["bytes"], "080808")
            self.assertEqual(items[0]["refs"], int(key == "candidate"))
            self.assertEqual(items[-1]["refs"], 0)

    def test_last_block_needs_a_whole_read(self):
        for key in life.CLOSE_POLICIES:
            self.assertEqual(self.data["close"][key]["trials"], 229)
            for take in range(49):
                r = life.example(self.data, key, 48, take, "serial")
                ok = key == "guarded" or take >= 12
                self.assertEqual((r["closed"], r["open_success"], r["running"]), (int(ok), 1, int(ok)))
                if not ok:
                    self.assertEqual((r["close_result"], r["refs"], r["final_refs"]), (1, 4, 4))
                elif key != "upstream":
                    self.assertEqual(bytes.fromhex(r["bytes"]), b"NEW")
        self.assertEqual(life.example(self.data, "upstream", 48, 12, "serial")["length"], 39)

    def test_reader_and_recovery_are_distinct(self):
        for key in life.CLOSE_POLICIES:
            rows = self.data["close"][key]["rows"]
            on = key == "guarded"
            self.assertEqual(sum(r["during_read"] for r in rows), 0 if on else 66)
            self.assertEqual(sum(r["before_disabled"] for r in rows), 0 if on else 217)
            self.assertEqual(sum(r["close_result"] == 2 for r in rows), 103 if on else 0)
            for r in rows:
                if r["point"] == "in_recovery":
                    self.assertEqual((r["close_result"], r["closed"]), (2 if on else 1, 1))
                if on:
                    self.assertEqual((r["refs"], r["final_refs"], r["bytes"]), (0, 0, "4e4557"))

    def test_tampering_is_visible_even_if_counts_are_preserved(self):
        for obj, key in ((self.data["repeat"]["guarded"], "sweep_sha256"),
                         (self.data["close"]["upstream"]["rows"][0], "refs"),
                         (self.data, "candidate_sha256")):
            original = obj[key]
            obj[key] = False
            with self.assertRaises(ValueError):
                life.check(self.data)
            obj[key] = original

    def test_bad_reference_inputs(self):
        for args in (("other", 1, 1, 3), ("guarded", 12, 0, 5), ("candidate", 1, 2, 4),
                     ("upstream", 1, 0, 0)):
            with self.assertRaises(ValueError):
                list(predict(*args))

    def test_viewer_contains_exact_archive(self):
        text = (ROOT / "modem-pipe.html").read_text(encoding="utf8")
        facts = text.split('<script type="application/json" id="facts">')[1].split("</script>")[0]
        self.assertEqual(json.loads(facts), self.data)
        self.assertNotIn("<script src=", text)
        self.assertNotIn("innerHTML", text)
