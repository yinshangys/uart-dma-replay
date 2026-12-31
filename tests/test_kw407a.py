"""Offline regression checks for the KW407A hardware recordings."""
import contextlib
import csv
import hashlib
import io
import struct
import unittest
from unittest.mock import patch

import board
from bench.dump import BAUDS, checksum, decode, matches_reference
from bench.page import render


def digest(data):
    return hashlib.sha256(data).hexdigest()


class HardwareReplayTests(unittest.TestCase):
    def setUp(self):
        self.data = (board.HARDWARE / "19200-r1.bin").read_bytes()

    def test_manifest_and_image_bytes(self):
        folder = board.HARDWARE
        with (folder / "sessions.csv").open(encoding="utf8", newline="") as f:
            rows = list(csv.DictReader(f))
        keys = {f"{baud}-r{i}" for baud in BAUDS for i in (1, 2, 3)}
        self.assertEqual(len(rows), len(keys))
        self.assertEqual({row["session"] for row in rows}, keys)
        self.assertEqual({p.stem for p in folder.glob("*.bin")}, keys)
        self.assertEqual({p.stem for p in (folder / "logs").glob("*.log")}, keys)
        self.assertEqual(len({row["log_sha256"] for row in rows}), len(keys))
        for row in rows:
            key = row["session"]
            baud = int(key.split("-")[0])
            with self.subTest(key=key):
                image, _ = board.image((folder / f"pb6-{baud}.elf").read_bytes())
                self.assertEqual(len(image), int(row["image_bytes"]))
                self.assertEqual(digest(image), row["image_and_readback_sha256"])
                self.assertEqual(digest((folder / "logs" / (key + ".log")).read_bytes()),
                                 row["log_sha256"])
                data = (folder / (key + ".bin")).read_bytes()
                self.assertEqual(digest(data), row["capture_sha256"])
                self.assertEqual(decode(data)["brr"], int(row["BRR"]))

    def test_replay_all_rates_and_repeats(self):
        hashes = set()
        totals = [0, 0, 0, 0]
        for baud in BAUDS:
            samples = [(board.HARDWARE / f"{baud}-r{i}.bin").read_bytes() for i in (1, 2, 3)]
            self.assertEqual(len(set(samples)), 1)
            hashes.add(digest(samples[0]))
            for sample in samples:
                r = decode(sample)
                self.assertEqual((r["chip"], r["baud"], r["simulated"], r["timing"]),
                                 ("0x100f6413", baud, False, True))
                self.assertTrue(matches_reference(r))
                self.assertEqual(len(r["events"]), 48)
                self.assertEqual(len(r["traces"]), 32)
                self.assertEqual(r["totals"]["size_failures"], 6)
                self.assertEqual(r["totals"]["ndtr_failures"], 0)
                self.assertEqual([row["size_rx"] for row in r["trials"][1::2]],
                                 [10, 30, 30, 20, 40, 40, 50, 60])
                for i, row in enumerate(r["trials"]):
                    if not i % 2:
                        self.assertEqual(row["size_verdict"], "pass")
                    self.assertEqual(row["ndtr_rx"], row["checked"])
                    for j, name in enumerate(("tx", "size_rx", "ndtr_rx", "irq_count")):
                        totals[j] += row[name]
        self.assertEqual(len(hashes), 5)
        self.assertEqual(totals, [5040, 6720, 5040, 720])

    def altered(self, offset, word):
        data = bytearray(self.data)
        struct.pack_into("<I", data, offset, word)
        struct.pack_into("<I", data, 36, checksum(data[64:]))
        return bytes(data)

    def test_reject_changed_registers_even_with_valid_checksum(self):
        for offset, value in ((24, 834), (28, 0xfeed0413), (44, 9600), (60, 1),
                              (64+48, 0x40), (64+60, 9), (64+240+36, 9)):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                decode(self.altered(offset, value))

    def test_delivery_checked_independently_of_size(self):
        changed = self.altered(64+176, 0)
        r = decode(changed)
        self.assertEqual(r["totals"]["ndtr_failures"], 1)
        self.assertFalse(matches_reference(r))

    def test_published_page(self):
        self.assertEqual(render(decode(self.data)).encode("utf8"),
                         (board.ROOT / "kw407a.html").read_bytes())

    def test_preview_protects_sram_and_sets_final_state(self):
        for extra, end in ((["--baud", "19200"], "reset run"), ([], "reset halt")):
            output = io.StringIO()
            args = ["board.py", "capture", "--target", "f407", "--preview"] + extra
            with patch("sys.argv", args), patch("subprocess.run") as run, \
                    contextlib.redirect_stdout(output):
                self.assertEqual(board.main(), 0)
                run.assert_not_called()
            plan = output.getvalue()
            self.assertLess(plan.index("set WORKAREASIZE 0"), plan.index("target/stm32f4x.cfg"))
            self.assertLess(plan.index("Unexpected MCU ID"), plan.index("reset halt"))
            self.assertIn("dump_image firmware-readback.bin 0x20000000", plan)
            self.assertEqual(plan.splitlines()[-2:], [end, "shutdown"])
            self.assertNotIn("flash", plan.lower())

    def test_reject_unsupported_single_wire_target(self):
        args = ["board.py", "capture", "--target", "f446", "--baud", "19200", "--preview"]
        with patch("sys.argv", args), self.assertRaisesRegex(ValueError, "KW407A"):
            board.main()
