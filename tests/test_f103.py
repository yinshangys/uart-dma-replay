"""Exercise the archived F103 evidence only. Never attach to a probe."""
from pathlib import Path
import shutil
import tempfile
import unittest

from bench.f103 import check


class F103EvidenceTests(unittest.TestCase):
    def copy(self, name):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return shutil.copytree(check.DATA / name, Path(tmp.name) / name)

    def test_archived_matrix(self):
        rows = check.check_archive(check.DATA)
        self.assertEqual([r["case"] for r in rows], list(check.CASES))
        self.assertEqual(len(rows), 9)
        for r in rows:
            if r["case"].startswith("core-"):
                self.assertEqual((r["frames"], r["bytes"], r["gaps"]), (4096, 130782, 0))
            else:
                self.assertEqual((r["normal_frames"], r["recovery_frames"],
                                  r["first_recovered"], r["dma_bytes"]), (512, 509, 259, 32768))
                if r["case"].startswith("uart-"):
                    self.assertEqual((r["brr"], r["bias_writes"], r["uart_errors"]), (69, 393216, 0))

    def test_missing_extra_and_cloned_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = shutil.copytree(check.DATA, Path(tmp) / "data")
            session = root / "core-r3"
            session.rename(root / "spare")
            with self.assertRaisesRegex(ValueError, "missing or unexpected"):
                check.check_archive(root)
            (root / "spare").rename(session)
            (root / "backup").mkdir()
            with self.assertRaisesRegex(ValueError, "missing or unexpected"):
                check.check_archive(root)
            (root / "backup").rmdir()
            duplicate = (root / "core-r2" / "run.log").read_bytes()
            (session / "run.log").write_bytes(duplicate)
            with self.assertRaisesRegex(ValueError, "case=core-r3"):
                check.check_archive(root)
            (session / "run.log").write_bytes(duplicate.replace(b"core-r2", b"core-r3"))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                check.check_archive(root)

    def test_image_transfer_and_firmware_pin(self):
        folder = self.copy("core-r1")
        saved, readback = folder / "firmware.bin", folder / "readback.bin"
        bad = bytearray(saved.read_bytes())
        bad[-1] ^= 1
        readback.write_bytes(bad)
        with self.assertRaisesRegex(ValueError, "readback"):
            check.check_case(folder)
        saved.write_bytes(bad)
        with self.assertRaisesRegex(ValueError, "firmware"):
            check.check_case(folder)
        bad[4] &= 0xfe
        for file in (saved, readback):
            file.write_bytes(bad)
        with self.assertRaisesRegex(ValueError, "vector"):
            check.check_case(folder, pinned=False)

    def test_log_binds_target_transfer_result_and_restart(self):
        folder = self.copy("core-r1")
        path = folder / "run.log"
        raw = path.read_bytes()
        for old, new in (
            (b"Target voltage:", b"Voltage:"),
            (b"411fc231", b"410fc241"),
            (b"20036410", b"100f6413"),
            (b"0x1ffff7e0: 0040", b"0x1ffff7e0: 0080"),
            (b"8192 bytes written", b"8191 bytes written"),
            (b"verified 8192", b"verified 4096"),
            (b"dumped 8192", b"dumped 4096"),
            (b"0x200018c0:", b"0x200018c4:"),
            (b"0001fede", b"0001fedd"),
            (b"0xe000ed28: 00000000", b"0xe000ed28: 00000001"),
            (b"dumped 20 bytes", b"dumped 16 bytes"),
            (b"running", b"halted"),
            (b"running", b"Error: failed\nrunning"),
            (b"shutdown command invoked", b""),
        ):
            self.assertIn(old, raw)
            with self.subTest(field=old, value=new), self.assertRaises(ValueError):
                path.write_bytes(raw.replace(old, new))
                check.check_case(folder)

    def test_each_report_word_checked_independently_of_log(self):
        for mode in check.IMAGES:
            name = "core.bin" if mode == "core" else "dma.bin"
            raw = (check.DATA / (mode + "-r1") / name).read_bytes()
            check._report(mode, raw)
            for i in range(0, len(raw), 4):
                data = bytearray(raw)
                data[i] ^= 1
                with self.subTest(mode=mode, word=i // 4), self.assertRaises(ValueError):
                    check._report(mode, data)
            for data in (raw[:-1], raw + b"\0"):
                with self.assertRaises(ValueError):
                    check._report(mode, data)

    def test_dma_log_continuations_and_tail(self):
        folder = self.copy("timer-r1")
        path = folder / "run.log"
        raw = path.read_bytes()
        rows = [line for line in raw.splitlines() if line.startswith(b"0x20003")]
        self.assertGreater(len(rows), 1)
        faults = next(line for line in raw.splitlines() if line.startswith(b"0xe000ed28:"))
        # Moving a complete line preserves all the bytes but breaks event ordering.
        path.write_bytes(raw.replace(rows[-1], b"").replace(faults, faults + b"\n" + rows[-1]))
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            check.check_case(folder)
        for before, after in ((rows[1], rows[0]), (rows[-1], b""),
                              (rows[-1], rows[-1] + b" 00000000")):
            with self.subTest(change=after), self.assertRaises(ValueError):
                path.write_bytes(raw.replace(before, after))
                check.check_case(folder)

    def test_uart_stimulus_requires_the_rx_source_and_its_own_log(self):
        folder = self.copy("uart-r1")
        timer = (check.DATA / "timer-r1" / "dma.bin").read_bytes()
        uart = (folder / "dma.bin").read_bytes()
        # Reusing the timer capture and appending genuine stimulus words is invalid.
        with self.assertRaisesRegex(ValueError, "configuration"):
            check._report("uart", timer + uart[384:])
        with self.assertRaisesRegex(ValueError, "configuration"):
            check._report("timer", uart[:384])
        with self.assertRaisesRegex(ValueError, "size"):
            check._report("uart", uart[:384])
        log = folder / "run.log"
        raw = log.read_bytes()
        for before, after in ((b"00008000 00060000", b"00008000 00060001"),
                              (b"40010810", b"40010814"), (b"0x200031a0:", b"0x20003180:"),
                              (b"dumped 448", b"dumped 384")):
            self.assertIn(before, raw)
            log.write_bytes(raw.replace(before, after))
            with self.subTest(field=before), self.assertRaises(ValueError):
                check.check_case(folder)


if __name__ == "__main__":
    unittest.main()
