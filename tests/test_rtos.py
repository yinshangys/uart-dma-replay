"""Board-independent regression checks, including deliberate failure cases."""
import io
import struct
from contextlib import redirect_stdout
import unittest
from unittest.mock import patch

import rtos
from bench.dump import checksum
from bench.rtos_decode import decode
from bench.rtos_page import render


class RtosTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.segments = rtos.snapshot()
        cls.raw = (rtos.DATA/"1000000-r1.bin").read_bytes()

    def test_exact_matrix(self):
        self.assertEqual(len(self.rows), 216)
        self.assertEqual(len({(r["mode"], r["baud"], r["delay"]) for r in self.rows}), 72)
        self.assertTrue(all(r["explained"] for r in self.rows))
        self.assertEqual(sum(r["irq_count"] for r in self.rows), 3672)
        for mode, exact, lost in (("notify", 18, 14976), ("fifo128", 24, 11136),
                                  ("fifo512", 42, 2688), ("fifo1024", 54, 0)):
            cases = [r for r in self.rows if r["mode"] == mode]
            self.assertEqual(len(cases), 54)
            self.assertEqual(sum(r["first_diff"] < 0 for r in cases), exact)
            self.assertEqual(sum(r["tx"]-r["rx"] for r in cases), lost)
            self.assertEqual(sum(r["dropped"] for r in cases), lost if mode != "notify" else 0)
            self.assertTrue(all(sum(e["got"] for e in r["reads"]) == r["rx"] for r in cases))

    def test_measured_high_load(self):
        cases = {r["mode"]: r for r in self.rows
                 if r["baud"] == 1000000 and r["delay"] == 736 and r["repeat"] == 1}
        self.assertEqual([cases[m]["rx"] for m in ("notify", "fifo128", "fifo512", "fifo1024")],
                         [259, 323, 707, 1027])
        self.assertEqual(cases["fifo1024"]["peak"], 896)
        self.assertEqual(cases["fifo512"]["dropped"], 320)
        self.assertEqual(cases["notify"]["dropped"], 0)
        self.assertEqual(cases["notify"]["first_diff"], 0)
        self.assertEqual(cases["fifo512"]["first_diff"], 512)

    def test_segmented_run(self):
        self.assertEqual(len(self.segments), 521)
        study = [s for s in self.segments if s["repeat"] == 0]
        self.assertEqual(len(study), 512)
        self.assertEqual(sum(s["tx"] for s in study), 8390144)
        self.assertEqual(sum(s["irq_count"] for s in study), 131584)
        self.assertEqual(max(s["peak"] for s in study), 321)
        self.assertEqual(sum(s["tx"] for s in self.segments), 8537627)
        self.assertTrue(all(s["errors"] == s["dropped"] == 0 and s["tx"] == s["rx"]
                            for s in self.segments))

    def mutate(self, offset):
        b = bytearray(self.raw)
        b[offset] ^= 1
        struct.pack_into("<I", b, 48, checksum(b[128:]))
        return bytes(b)

    def test_corrupt_evidence_with_valid_checksum(self):
        for offset in (12, 24, 28, 44, 64, 84, 128+4*13, 128+128, 128+1156+4,
                       128+1496+8, 32384, 48772, 65160+40, 65160+64):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                decode(self.mutate(offset))
        for data in (self.raw[:-1], self.raw+b"0", self.raw[:128]+bytes(len(self.raw)-128)):
            with self.assertRaises(ValueError):
                decode(data)

    def test_reject_wrong_provenance(self):
        for options in (dict(baud=115200), dict(loops=512), dict(capacity=1024)):
            with self.assertRaises(ValueError):
                decode(self.raw, **options)

    def test_no_hardware_on_preview(self):
        for extra in ([], ["--soak"], ["--capacity", "1024"]):
            args = ["rtos.py","capture","--target","f407","--baud","1000000","--preview"]+extra
            result = io.StringIO()
            with patch("sys.argv", args), patch("subprocess.run") as run, redirect_stdout(result):
                self.assertEqual(rtos.main(), 0)
                run.assert_not_called()
            plan = result.getvalue()
            self.assertIn("dump_image capture.bin 0x20008000 97928", plan)
            self.assertNotIn("flash", plan.lower())
            self.assertLess(plan.index("Unexpected MCU ID"), plan.index("reset halt"))
            self.assertLess(plan.index("set WORKAREASIZE 0"), plan.index("target/stm32f4x.cfg"))
            self.assertIn("reset run", plan)

    def test_page(self):
        self.assertEqual(render(self.rows,self.segments).encode("utf8"),
                         (rtos.ROOT/"index.html").read_bytes())
