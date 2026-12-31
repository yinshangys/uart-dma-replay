"""Capacity boundaries, overload and independent checks against offline captures."""
import csv
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sizing


EXAMPLE = dict(baud=1000000, irq_us=8, copy_us=125, block_us=7598, release_us=901)


def plan(**params):
    return sizing.estimate(**(EXAMPLE | params))


class SizingTests(unittest.TestCase):
    def test_half_is_strict_and_exact(self):
        def boundary(t):
            return plan(irq_us=t, copy_us="0.1", margin_pct=0)
        self.assertTrue(boundary("639.899999")["ring_ok"])
        exact = boundary("639.9")
        self.assertFalse(exact["ring_ok"])
        self.assertEqual((exact["ring_min"], exact["ring_suggested"], exact["half"]),
                         (130, 256, 128))
        self.assertEqual(boundary("639.900001")["ring_min"], 130)
        self.assertEqual(plan(irq_us=575, copy_us=25)["ring_min"], 122)
        self.assertFalse(plan(irq_us=575, copy_us=25)["ring_ok"])

    def test_budget_and_atomic_rounding(self):
        p = plan()
        self.assertEqual((p["ring_min"], p["ring_with_margin"], p["ring_suggested"]),
                         (28, 30, 128))
        self.assertEqual((p["fifo_min"], p["fifo_aligned"], p["fifo_suggested"]),
                         (915, 1024, 1024))
        self.assertEqual(p["throughput"], "unknown")
        self.assertEqual(plan(margin_pct=0)["fifo_aligned"], 960)
        self.assertEqual(plan(release_us=0)["fifo_min"], 825)
        for t, expected in (("640", 128), ("640.00001", 192)):
            self.assertEqual(plan(irq_us=0, copy_us=0, block_us=t, release_us=0,
                                  margin_pct=0)["fifo_aligned"], expected)
        self.assertEqual(plan(ring=200)["fifo_aligned"] % 100, 0)
        self.assertEqual(plan(baud=115200, bits=12)["input_Bps"], 9600)

    def test_consumer_and_representation_limits(self):
        for speed, state in [(0, "deficit"), (99999, "deficit"), (100000, "equal"),
                             (100001, "surplus")]:
            p = plan(consumer_bps=speed)
            self.assertEqual(p["throughput"], state)
            self.assertEqual(p["fifo_suggested"] is None, speed < 100000)
        self.assertEqual(plan(irq_us=327660, copy_us=0, margin_pct=0)["ring_suggested"], 65534)
        too_late = plan(irq_us=327670, copy_us=0, margin_pct=0)
        self.assertEqual(too_late["status"], "ring_limit")
        self.assertIsNone(too_late["fifo_suggested"])
        huge = plan(baud=10**9, block_us=10**9)
        self.assertEqual(huge["status"], "fifo_limit")
        self.assertIsNone(huge["fifo_suggested"])

    def test_tagged_slots_and_storage(self):
        self.assertEqual(plan()["udr3_storage_bytes"], 2048)
        def example(t):
            return plan(irq_us=0, block_us=t, release_us=0, margin_pct=0)
        top = example(654720)
        self.assertEqual(top["udr1_storage_bytes"], 65536)
        self.assertEqual(top["udr3_status"], "candidate")
        self.assertEqual(top["udr3_storage_bytes"], 131072)
        over = example(654721)
        self.assertEqual(over["udr1_storage_bytes"], 131072)
        self.assertEqual(over["udr3_status"], "slot_limit")
        self.assertIsNone(over["udr3_storage_bytes"])
        self.assertIsNone(plan(consumer_bps=0)["udr3_storage_bytes"])

    def test_invalid_parameters(self):
        for key, value in (("baud", 0), ("baud", True), ("bits", 1.5), ("bits", 0),
                           ("margin_pct", -1), ("irq_us", float("nan")), ("copy_us", "inf"),
                           ("block_us", "1e999999999"), ("release_us", -0.1),
                           ("consumer_bps", -1), ("ring", 127), ("ring", 65536)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                plan(**{key: value})

    def test_cli_overload_and_input_error(self):
        args = ["estimate", "--baud", "1000000", "--irq-us", "8", "--copy-us", "125",
                "--block-us", "7598", "--release-us", "901"]
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(sizing.main(args + ["--out", folder, "--consumer-bps", "90000"]), 1)
            data = json.loads(stream.getvalue())
            self.assertEqual(json.loads((Path(folder)/"estimate.json").read_bytes()), data)
            self.assertEqual(data["status"], "overload")
            self.assertIsNone(data["fifo_suggested"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            sizing.main(args + ["--margin-pct", "NaN"])
        self.assertEqual(error.exception.code, 2)

    def test_archives_and_counterexamples(self):
        with tempfile.TemporaryDirectory() as folder, patch("subprocess.run") as run, \
                redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(sizing.main(["check", "--out", folder]), 0)
            data = json.loads(stream.getvalue())
            run.assert_not_called()
            self.assertEqual(json.loads((Path(folder)/"evidence.json").read_bytes()), data)
            for name, count in [("loads", 18), ("gates", 3)]:
                with (Path(folder)/(name + ".csv")).open(encoding="utf8", newline="") as f:
                    self.assertEqual(len(list(csv.DictReader(f))), count)
        load = next(r for r in data["loads"] if r["baud"] == 1000000 and r["delay"] == 736)
        self.assertEqual((load["exact_512"], load["dropped_512_max"], load["exact_1024"]),
                         (0, 320, 3))
        self.assertEqual((load["first_got"], load["peak"], load["verified_fifo"]),
                         (768, 896, 1024))
        self.assertEqual((load["first_wait_us"], load["release_upper_us"]),
                         (7597.0625, 900.6875))
        self.assertLess(load["wait_only"], load["peak"])
        self.assertEqual(sum(g["lost_runs"] for g in data["gates"]), 39)
        gate = next(g for g in data["gates"] if g["baud"] == 1000000)
        self.assertEqual(gate["below_half_losses"], 3)
        self.assertLess(gate["first_loss_us"], gate["frame_us"] * 64)
        self.assertGreater(gate["service_us_max"], gate["first_loss_us"])
        self.assertEqual(gate["copy_us_max"], 122.1875)
