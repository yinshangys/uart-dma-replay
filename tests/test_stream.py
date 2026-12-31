"""Full matrix and negative tests for hardware captures, without target access."""
from contextlib import redirect_stdout
import io
import struct
import unittest
from unittest.mock import patch

import board
from bench.dump import checksum
from bench.stream import BAUDS, budget, decode
from bench.stream_audit import audit
from bench.stress_page import render
import stress


class StressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.long, cls.events = stress.archived()
        cls.raw = (stress.DATA/"115200-r1.bin").read_bytes()

    def test_matrix(self):
        self.assertEqual((len(self.rows), len(self.long), len(self.events)), (594, 18, 8334))
        self.assertEqual(sum(s["tx"] for s in self.rows), 144342)
        self.assertEqual(sum(s["rx"] for s in self.rows), 127422)
        self.assertEqual(sum(s["tx"] for s in self.long), 294894)
        self.assertEqual(sum(s["irq_count"] for s in self.long), 29502)
        self.assertTrue(all(s["matches_model"] for s in self.rows+self.long))
        self.assertTrue(all(s["first_diff"] == -1 for s in self.long))
        unique = {(s["baud"], s["ring"], s["delay"]) for s in self.rows if s["first_diff"] >= 0}
        self.assertEqual(len(unique), 108)
        for s in self.rows:
            self.assertEqual(s["first_diff"] == -1, s["delay"] < s["ring"]//2)
            self.assertEqual(s["first_flags"], 1 if s["first_diff"] == -1 else 3)

    def test_repeats_and_independent_check(self):
        for rate in BAUDS:
            binaries = {(stress.DATA/f"{rate}-r{i}.bin").read_bytes() for i in (1, 2, 3)}
            self.assertEqual(len(binaries), 1)
            observed, counts = audit(binaries.pop())
            self.assertEqual((observed, counts["failed"], counts["long_bytes"]), (rate, 18, 16383))

    def test_boundary(self):
        for rate in BAUDS:
            group = {(r["ring"], r["delay"]): r for r in self.rows
                     if r["baud"] == rate and r["repeat"] == 1}
            for n in (20, 40, 80):
                before, at, after = [group[n, n//2+i] for i in (-1, 0, 1)]
                self.assertEqual([s["first_copied"] for s in (before, at, after)], [n-1, 0, 1])
                self.assertEqual([s["rx"] for s in (before, at, after)], [243, 243-n, 243-n])
                self.assertEqual(at["rx_hex"], at["tx_hex"][2*n:])
            self.assertEqual([group[n, 15]["rx"] for n in (20, 40, 80)], [223, 243, 243])
            self.assertEqual([group[n, 30]["rx"] for n in (20, 40, 80)], [203, 203, 243])

    def test_busy_cpu_does_not_freeze_tx_dma(self):
        ev = [e for e in self.events if e["baud"] == 1000000 and e["ring"] == 80 and
              e["repeat"] == 1 and e["delay"] == 39]
        self.assertEqual(ev[0]["progress"], 79)
        self.assertGreater(ev[1]["progress"], 80)
        self.assertEqual(b"".join(bytes.fromhex(e["payload"]) for e in ev),
                         bytes((19+73*k) & 255 for k in range(243)))

    def damaged(self, offset):
        raw = bytearray(self.raw)
        raw[offset] ^= 1
        struct.pack_into("<I", raw, 36, checksum(raw[128:]))
        return bytes(raw)

    def test_bad_capture(self):
        for offset in (0, 12, 24, 44, 128+4*9, 128+4*14, 128+4*15,
                       128+4*22, 128+768+4, 128+768+12, 128+128+512):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                decode(self.damaged(offset))
        with self.assertRaises(ValueError):
            decode(self.raw[:-1])
        with self.assertRaises(ValueError):
            decode(self.raw, baud=1000000)

    def test_payload_corruption_is_not_an_expected_loss(self):
        for offset in (128+128+256, 128+33*1536+128+16384):
            raw = self.damaged(offset)
            rows, long_run, _ = decode(raw)
            self.assertFalse(all(r["matches_model"] for r in rows+[long_run]))
            with self.assertRaises(ValueError):
                audit(raw)

    def test_sizing_strict_even(self):
        self.assertTrue(budget(1000000, 99, 20)["fits"])
        self.assertEqual(budget(1000000, 100, 20), dict(minimum_even=22, fits=False, half_us=100.0))
        self.assertEqual(budget(115200, 1000, 20)["minimum_even"], 24)
        for args in ((0, 1, 20), (9600, -1, 20), (115200, 25, 19), (115200, 25, 65536)):
            with self.assertRaises(ValueError):
                budget(*args)

    def test_preview(self):
        text = io.StringIO()
        args = ["stress.py", "capture", "--target", "f407", "--baud", "1000000", "--preview"]
        with patch("sys.argv", args), patch("subprocess.run") as run, redirect_stdout(text):
            self.assertEqual(stress.main(), 0)
            run.assert_not_called()
        script = text.getvalue()
        self.assertNotIn("flash", script.lower())
        self.assertIn("dump_image capture.bin 0x20008000 83840", script)
        self.assertIn("reset run", script)
        self.assertLess(script.index("set WORKAREASIZE"), script.index("target/stm32f4x"))
        image = (stress.DATA/"pb6-1000000.elf").read_bytes()
        with self.assertRaises(ValueError):
            board.image(image)

    def test_viewer_reproducible(self):
        self.assertEqual(render(self.rows, self.long).encode("utf8"),
                         (board.ROOT/"stress.html").read_bytes())
