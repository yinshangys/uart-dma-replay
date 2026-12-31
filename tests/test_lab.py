"""Validate archived speed/size controls, failure handling and preview isolation."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import csv
import shutil

import lab
from bench.perf_decode import summarize


class LaboratoryTests(unittest.TestCase):
    def test_optimization_control(self):
        small, fast = [summarize(lab.archive(k)) for k in ("perf", "fast")]
        self.assertEqual(len(fast), 15)
        self.assertEqual([r["exact"] for r in small[-5:]], [2, 0, 3, 3, 3])
        self.assertEqual(sum(r["exact"] for r in fast), 45)
        for a, b in zip(small, fast):
            for k in ("mode", "baud", "tx_bytes", "buffer_bytes", "repeats"):
                self.assertEqual(a[k], b[k])
        self.assertEqual(round(fast[-1]["cpu_pct"], 2), 84.39)
        with self.assertRaises(ValueError):
            lab.decode("perf", (lab.DATA/"fast"/"1000000.bin").read_bytes(), 1000000)

    def test_no_probe_in_preview(self):
        with redirect_stdout(StringIO()) as out, patch("rtos.run_logged", side_effect=AssertionError):
            lab.main(["capture", "soak", "--target", "f407", "--baud", "1000000", "--preview"])
        self.assertIn("sleep 115000", out.getvalue())
        self.assertIn("reset run", out.getvalue())
        with self.assertRaises(ValueError):
            lab.main(["build", "soak", "--baud", "115200"])

    def test_invalid_log_and_missing_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp)/"fast"
            shutil.copytree(lab.DATA/"fast", copy)
            shutil.copyfile(copy/"115200.log", copy/"1000000.log")
            with self.assertRaisesRegex(ValueError, "evidence differs"):
                lab.archive("fast", copy)
            (copy/"1000000.bin").unlink()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                lab.archive("fast", copy)

    def test_incident_export(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            root = Path(tmp)
            lab.export("resilience", lab.archive("resilience"), root)
            with (root/"incidents.csv").open(encoding="utf8", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 162)
            self.assertEqual(sum(r["source"] == "register" for r in rows), 90)
            self.assertTrue(all(int(r["resume"]) == int(r["seq"])+1 for r in rows))
