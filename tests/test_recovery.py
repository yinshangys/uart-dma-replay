"""Exercise the complete SRAM reports, firmware-to-host contract and offline replay."""
import contextlib
import csv
import io
import json
from collections import Counter
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

import recovery
from bench.dump import checksum
from bench.recovery_decode import RATES, decode
from bench.rtos.recovery_audit import audit


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = recovery.archive()
        cls.data = (recovery.DATA/"1000000.bin").read_bytes()

    def test_coverage_and_loss_accounting(self):
        self.assertEqual([(r["baud"], r["trial"]) for r in self.rows],
                         [(b, i) for b in RATES for i in range(16)])
        self.assertEqual(Counter(f["state"] for r in self.rows for f in r["frames"]),
                         dict(ok=2144, dma=186, fifo=106, crc=36, delimiter=24))
        for r in self.rows:
            self.assertEqual(r["packets"] == 26, r["trial"] in (0, 1, 15))
            self.assertEqual(r["rx"]+r["dma_bytes"]+r["fifo_bytes"], 1066)
            self.assertEqual(sum(g["resume"]-g["first"] for g in r["gaps"]), r["omitted"])
            self.assertEqual(r["frames"][-1]["state"], "ok")
        self.assertEqual([sum(r[k] for r in self.rows) for k in (
            "tx", "rx", "dma_bytes", "fifo_bytes", "alerts", "refusals", "markers", "invalid")],
            [102336, 92290, 6334, 3712, 42, 58, 60, 48])
        gaps = [g for r in self.rows for g in r["gaps"]]
        self.assertEqual(len(gaps), 102)
        self.assertEqual(sum(g["latency_us"] is not None for g in gaps), 60)

    def test_frame_before_gap_is_not_a_resumption(self):
        r = self.rows[-16+5]
        a, b = r["gaps"]
        self.assertEqual((a["resume"], b["resume"]), (6, 18))
        self.assertEqual(b["backlog"], 1)
        self.assertGreater(r["frames"][13]["us"], b["alarm_us"])
        self.assertEqual(b["latency_us"], 1421.0625)
        self.assertEqual(b["resume_us"], r["frames"][18]["us"])
        self.assertEqual([f["seq"] for f in r["frames"] if f["us"] is not None],
                         [0, *range(6, 14), *range(18, 26)])

    def test_fifo_rejections_are_coalesced(self):
        r = self.rows[-16+10]
        self.assertGreater(r["refusals"], 1)
        self.assertEqual((r["markers"], r["recoveries"]), (1, 1))
        self.assertEqual((r["gaps"][0]["backlog"], r["gaps"][0]["resume"]), (6, 11))
        self.assertEqual(r["peak"], 256)

    def test_missing_delimiter_and_crc_do_not_invent_irq_time(self):
        self.assertEqual([g["resume"] for g in self.rows[-2]["gaps"]], [5, 16])
        for g in self.rows[-2]["gaps"]:
            self.assertIsNone(g["alarm_us"])
            self.assertIsNone(g["latency_us"])

    def test_reject_counters_offsets_and_packet_corruption_after_rehash(self):
        mutations = {
            0: [0, 4, 8, 20, 24, 28, 36, 44, 56, 76, 104, 116, 128, 1196, 2264+2,
                2264+12, 2264+16, 2264+28, 3032+12, 3416+3, 3416+4, 3416+8, 5119],
            5: [2264+32+20, 2264+64+21, 2264+32+8, 2264+32+24],
            7: [128+12*41+39], 9: [128+12*41+40], 10: [96+2, 2264+32*4+20],
        }
        for trial, offsets in mutations.items():
            for offset in offsets:
                with self.subTest(trial=trial, offset=offset):
                    data = bytearray(self.data)
                    data[128+5120*trial+offset] ^= 1
                    struct.pack_into("<I", data, 48, checksum(data[128:]))
                    with self.assertRaises(ValueError):
                        audit(data)

    def test_incomplete_report(self):
        for offset in (0, 8, 28, 44, 48, 120):
            bad = bytearray(self.data)
            bad[offset] ^= 1
            with self.assertRaises(ValueError):
                decode(bad)
        with self.assertRaises(ValueError):
            decode(self.data[:-1])
        with self.assertRaises(ValueError):
            decode(self.data, 115200)

    def test_paired_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"data"
            shutil.copytree(recovery.DATA, root)
            # A one-cycle jitter is physically plausible. The session digest,
            # not the timing bounds, must catch this edit after FNV repair.
            raw = bytearray(self.data)
            raw[128+2264] ^= 1
            struct.pack_into("<I", raw, 48, checksum(raw[128:]))
            audit(raw)
            (root/"1000000.bin").write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "evidence differs: 1000000"):
                recovery.archive(root)
            (root/"1000000.bin").write_bytes(self.data)
            shutil.copyfile(root/"500000.log", root/"115200.log")
            with self.assertRaisesRegex(ValueError, "evidence differs"):
                recovery.archive(root)
            (root/"115200.bin").unlink()
            with self.assertRaisesRegex(ValueError, "incomplete UDR3"):
                recovery.archive(root)

    def test_preview_never_executes_openocd(self):
        with patch("rtos.run_logged", side_effect=AssertionError), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(recovery.main(["capture", "--target", "f407", "--baud", "115200", "--preview"]), 0)
        self.assertIn("dump_image capture.bin 0x20008000 97928", out.getvalue())
        self.assertNotIn("flash write", out.getvalue())

    def test_single_report_export(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            folder = Path(tmp)
            self.assertEqual(recovery.main(["analyze", str(recovery.DATA/"1000000.bin"), "--out", tmp]), 0)
            self.assertEqual(json.loads((folder/"recovery.json").read_bytes()), self.rows[-16:])
            html = (folder/"recovery.html").read_text(encoding="utf8")
            self.assertNotIn("@ROWS@", html)
            self.assertNotIn("<script src=", html)
            self.assertIn('id="budget"', html)
            for key, size in (("frames", 416), ("trials", 16), ("gaps", 17)):
                with (folder/(key+".csv")).open(encoding="utf8", newline="") as f:
                    self.assertEqual(len(list(csv.DictReader(f))), size)


if __name__ == "__main__":
    unittest.main()
