"""F4 #34. Check the notification contract separately from byte equality."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine import read_json, validate
from incidents import f4


class F4Incident(unittest.TestCase):
    def setUp(self):
        self.data = read_json(f4.RESULT)
        self.boundary = self.data["cases"][1]

    def test_report_and_two_neighbours(self):
        with patch("ports.loader.read_url", side_effect=AssertionError("network")), \
                patch("ports.events.compile_lib", side_effect=AssertionError("compiler")):
            f4.check(self.data)
        for row in self.data["cases"]:
            for label in ("before", "after"):
                trace = row[label]["trace"]
                self.assertEqual(bytes.fromhex("".join(e["out"] for e in trace["events"])),
                                 bytes.fromhex(trace["tx"]))
            self.assertEqual(row["before"]["missing_idle"],
                             [256] if row["bursts"] == [128, 128] else [])
            self.assertEqual(row["after"]["missing_idle"], [])
        extra = self.boundary["after"]["trace"]["events"][-1]
        self.assertEqual(extra, {"at": 256, "irq": "IDLE", "pos": 256, "out": ""})

    def test_bytes_alone_cannot_identify_the_regression(self):
        new = self.boundary["after"]
        new["trace"]["events"].pop()
        new["missing_idle"] = [256]
        validate(new["trace"])  # all bytes are still in the correct order
        with self.assertRaises(ValueError):
            f4.check(self.data)

    def test_moving_the_missing_notification_fails(self):
        # Same number of idle callbacks, but the missed pause is now at 128.
        old = self.boundary["before"]
        old["trace"]["events"].pop(1)
        old["trace"]["events"].append({"at": 256, "irq": "IDLE", "pos": 256, "out": ""})
        old["missing_idle"] = [128]
        validate(old["trace"])
        with self.assertRaises(ValueError):
            f4.check(self.data)

    def test_detects_a_falsified_control(self):
        self.data["cases"][0]["before"]["trace"]["events"][-1]["pos"] = 254
        with self.assertRaises(ValueError):
            f4.check(self.data)

    def test_sweep_rejects_partial_results(self):
        self.data["sweep_1_to_512"]["before"]["missing_idle"].remove(512)
        with self.assertRaises(ValueError):
            f4.check(self.data)

    def test_exact_types_and_pins(self):
        self.data["cases"][2]["after"]["trace"]["events"][-1]["pos"] = True
        with self.assertRaises(ValueError):
            f4.check(self.data)
        self.data = read_json(f4.RESULT)
        self.data["revisions"]["before"]["commit"] = self.data["revisions"]["after"]["commit"]
        with self.assertRaises(ValueError):
            f4.check(self.data)

    def test_offline_rejects_missing_or_wrong_source_before_compiling(self):
        with tempfile.TemporaryDirectory() as d, patch.object(f4, "CACHE", Path(d)), \
                patch("ports.loader.read_url", side_effect=AssertionError("network")), \
                patch.object(f4, "_compile", side_effect=AssertionError("compiler")):
            with self.assertRaisesRegex(ValueError, "offline source missing"):
                f4.run(offline=True)
            (Path(d) / "before" / "stm32f4xx_hal_uart.c").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "unexpected source bytes"):
                f4.run(offline=True)
