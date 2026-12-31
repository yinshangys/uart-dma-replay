"""The historical saturation counterexample must remain separate from a pass."""
import csv
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

from bench.port_compare import DATA, compare, verify_before
from bench.soak_decode import decode


FIRST = 128 + 41984
END = FIRST + 256*64


class PortComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = (DATA/"port_before"/"1000000.bin").read_bytes()
        cls.after = (DATA/"port"/"1000000.bin").read_bytes()

    def test_both_archives(self):
        first, rows = compare()
        self.assertEqual(first, verify_before(self.before))
        self.assertEqual((first["state"], first["error"], first["periods"]), (3, 9, 1))
        self.assertEqual((first["refusals"], first["peak_slots"], first["frames"]), (51, 512, 970))
        self.assertEqual((first["irq"], first["reads"], first["markers"]), (715, 98, 50))
        self.assertAlmostEqual(first["cycles_per_byte"], 7322721/41984)
        self.assertEqual(len(rows), 256)
        self.assertEqual(max(r["peak_slots"] for r in rows), 65)
        self.assertEqual(sum(r["bytes"] for r in rows), 10747904)
        self.assertEqual(sum(r["frames"] for r in rows), 260864)
        self.assertEqual(sum(r["recovered"] for r in rows), 768)

    def test_no_cross_acceptance(self):
        with self.assertRaises(ValueError):
            decode(self.before, kind="port")
        with self.assertRaises(ValueError):
            verify_before(self.after)
        with self.assertRaises(ValueError):
            verify_before(self.before[:-1])

    def test_partial_semantics(self):
        # No payload checksum is available for this incomplete experiment.
        # Each mutation must fail a structural or physical consistency check.
        for base, index, value in [
                (0, 2, 2), (0, 3, 2), (0, 4, 5), (0, 7, 17), (0, 12, 1), (0, 25, 300),
                (128, 0, 0), (FIRST, 1, 1), (FIRST, 2, 41983), (FIRST, 3, 1019),
                (FIRST, 6, 0), (FIRST, 7, 0), (FIRST, 8, 0), (FIRST, 9, 656),
                (FIRST, 10, 1), (FIRST, 10, 715), (FIRST, 11, 128), (FIRST, 12, 52),
                (FIRST, 13, 1), (FIRST, 14, 0), (FIRST, 15, 8), (FIRST+64, 0, 1),
                (END, 0, 1), (END, 1, 2000), (END, 11, 0), (END, 15, 0), (END+64, 0, 42)]:
            with self.subTest(base=base, index=index):
                buf = bytearray(self.before)
                struct.pack_into("<I", buf, base+4*index, value)
                with self.assertRaises(ValueError):
                    verify_before(buf)

    def test_archive_substitution(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            for name in ("port_before", "port"):
                shutil.copytree(DATA/name, archive/name)
            report = archive/"port_before"/"1000000.bin"
            changed = bytearray(self.before)
            changed[FIRST+7*4] ^= 1
            # A different plausible partial hash cannot be disproved from
            # the partial report itself. Verify file identity separately.
            verify_before(changed)
            report.write_bytes(changed)
            with self.assertRaisesRegex(ValueError, "archived evidence differs"):
                compare(archive)
            report.write_bytes(self.before)
            log = archive/"port"/"1000000.log"
            wrong_log = (archive/"port_before"/log.name).read_bytes()
            log.write_bytes(wrong_log)
            manifest = log.parent/"sessions.csv"
            with manifest.open(encoding="utf8", newline="") as f:
                row, = csv.DictReader(f)
            row["log_sha256"] = hashlib.sha256(wrong_log).hexdigest()
            with manifest.open("w", encoding="utf8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=row.keys())
                writer.writeheader()
                writer.writerow(row)
            with self.assertRaisesRegex(ValueError, "bad evidence"):
                compare(archive)

    def test_cli_runs_without_hardware(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = subprocess.check_output([sys.executable, DATA.parent/"port_compare.py"],
                                           cwd=tmp, text=True)
        self.assertIn("archived failure confirmed", text)
        self.assertIn("51 FIFO refusals", text)
        self.assertIn("256/256 complete periods", text)
        self.assertIn("0 FIFO refusals", text)


if __name__ == "__main__":
    unittest.main()
