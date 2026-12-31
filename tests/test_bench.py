"""Offline evidence and firmware-image checks. No board access."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import board
from bench.dump import decode, matches_reference, checksum, export
from engine import read_trace


class BenchTests(unittest.TestCase):
    def setUp(self):
        self.data = (board.SAMPLES / "model.bin").read_bytes()

    def alter(self, offset, word):
        data = bytearray(self.data)
        struct.pack_into("<I", data, offset, word)
        struct.pack_into("<I", data, 36, checksum(data[64:]))
        return bytes(data)

    def test_expected(self):
        r = decode(self.data)
        self.assertTrue(r["simulated"])
        self.assertFalse(r["timing"])
        self.assertTrue(matches_reference(r))
        self.assertEqual(r["totals"], {"size_failures": 6, "ndtr_failures": 0})
        self.assertEqual(len(r["events"]), 48)
        self.assertEqual([row["size_rx"] for row in r["trials"][1::2]],
                         [10, 30, 30, 20, 40, 40, 50, 60])
        t = r["traces"]["31-idle-first-size"]
        self.assertEqual(t["result"]["received"], 50)
        tx = bytes.fromhex(t["tx"])
        self.assertEqual(bytes.fromhex(t["events"][-1]["out"]), tx[11:20] + tx[20:30])

    def test_bad_capture(self):
        bad = bytearray(self.data)
        bad[-1] ^= 1
        for data in (bad, bad[:-1], self.alter(8, 1), self.alter(12, 15), self.alter(64+20, 0),
                     self.alter(64+24, 0), self.alter(64+28, 0), self.alter(64+36, 32),
                     self.alter(64+240+4, 2), self.alter(64+240+16, 7), self.alter(64+480, 0)):
            with self.assertRaises(ValueError):
                decode(data)

    def test_actual_bytes_not_inferred(self):
        data = self.alter(64+176, 0)
        report = decode(data)
        self.assertEqual(report["totals"]["ndtr_failures"], 1)
        self.assertFalse(matches_reference(report))
        self.assertEqual(report["traces"]["10-dma-first-ndtr"]["result"]["offset"], 0)

    def test_shipped_page(self):
        from bench.page import render
        html = render(decode(self.data))
        self.assertEqual(html, (board.ROOT / "replay.html").read_text(encoding="utf8"))
        self.assertEqual(html.count('"capture":"UDR8"'), 32)

    def test_cable_off(self):
        with self.assertRaisesRegex(ValueError, "RX timeout"):
            decode((board.SAMPLES/"disconnected.bin").read_bytes())

    def test_no_simulated_clock_claims(self):
        for dwt in (0, 1):
            report = decode(self.alter(32, dwt))
            self.assertFalse(report["timing"])
            self.assertIsNone(report["events"][0]["size_cycles"])
        with tempfile.TemporaryDirectory() as d, self.assertRaisesRegex(ValueError, "simulated"):
            board.analyze(board.SAMPLES / "model.bin", Path(d), "f407")

    def test_all_traces_round_trip(self):
        r = decode(self.data)
        with tempfile.TemporaryDirectory() as d:
            export(r, d)
            for k, v in r["traces"].items():
                self.assertEqual(read_trace(Path(d) / "traces" / (k + ".json")), v)

    def test_ram_only_image(self):
        elf = (board.SAMPLES / "f4.elf").read_bytes()
        payload, entry = board.image(elf)
        self.assertEqual(struct.unpack_from("<II", payload), (0x20008000, entry | 1))
        self.assertLessEqual(len(payload), 0x6000)
        ph, = struct.unpack_from("<I", elf, 28)
        invalid = bytearray(elf)
        struct.pack_into("<II", invalid, ph+8, 0x08000000, 0x08000000)
        for b in (invalid, elf[:50], elf[:512]):
            with self.assertRaises(ValueError):
                board.image(b)

    def test_preview_uses_no_process(self):
        for target in board.TARGETS:
            commands = board.ocd_commands(target, 0x20000200)
            self.assertIn("load_image f4.bin 0x20000000 bin", commands)
            self.assertIn("dump_image capture.bin 0x20008000 8256", commands)
            self.assertFalse(any("flash" in cmd for cmd in commands))
            with patch("sys.argv", ["board.py", "capture", "--target", target, "--preview"]), \
                    patch("builtins.print"), patch("subprocess.run") as run:
                self.assertEqual(board.main(), 0)
                run.assert_not_called()
