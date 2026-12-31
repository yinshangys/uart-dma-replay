"""Pair OpenOCD evidence offline. Never contact a probe or edit the archive."""
import csv
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import rtos
from bench.openocd import verify_log


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.elf = rtos.DATA / "rtos-115200-1.elf"
        cls.image, _ = rtos.load_image(cls.elf)
        cls.log = (rtos.DATA / "115200-r1.log").read_bytes()
        cls.report = (rtos.DATA / "115200-r1.bin").read_bytes()

    def verify(self, log, report=None, voltage="3.230279"):
        return verify_log(log, self.report if report is None else report,
                          len(self.image), probe_v=voltage)

    def test_check_rejects_swapped_logs_even_with_refreshed_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "captures"
            shutil.copytree(rtos.DATA, folder)
            manifest = folder / "sessions.csv"
            with manifest.open(encoding="utf8", newline="") as f:
                rows = list(csv.DictReader(f))
            names = ("115200-r1", "460800-r1")
            self.assertEqual(len({r["bytes"] for r in rows if r["session"] in names}), 1)
            for key, other in zip(names, reversed(names)):
                log = (rtos.DATA / (other + ".log")).read_bytes()
                (folder / (key + ".log")).write_bytes(log)
                next(r for r in rows if r["session"] == key)["log_sha256"] = rtos.sha(log)
            with manifest.open("w", encoding="utf8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
            with patch.object(rtos, "DATA", folder), patch("sys.argv", ["rtos.py", "check"]):
                with self.assertRaisesRegex(ValueError, "115200-r1: header word 6"):
                    rtos.main()

    def test_all_32_header_words_compared(self):
        self.assertEqual(self.verify(self.log), "3.230279")
        for i in range(32):
            data = bytearray(self.report)
            data[4*i] ^= 1
            with self.subTest(word=i), self.assertRaisesRegex(ValueError, f"header word {i} "):
                self.verify(self.log, data)

    def test_voltage_faults_lengths_and_restart(self):
        fault = b"0xe000ed28: 00000000 00000000 00000000"
        for before, after in [
            (b"Target voltage:", b"Voltage:"),
            (b"3.230279", b"3.230278"),
            (b"0x20008040:", b"0x20008020:"),
            (fault, b""),
            (fault, fault + b"\n" + fault),
            (b"7268 bytes written", b"7267 bytes written"),
            (b"downloaded 7268", b"downloaded 7267"),
            (b"verified 7268", b"verified 7267"),
            (b"dumped 7268", b"dumped 7267"),
            (b"dumped 97928", b"dumped 97927"),
            (b"running", b"halted"),
        ]:
            self.assertIn(before, self.log)
            with self.subTest(field=before), self.assertRaises(ValueError):
                self.verify(self.log.replace(before, after))
        for i in range(3):
            fields = fault.split()
            fields[1+i] = b"00000001"
            with self.subTest(register=i), self.assertRaisesRegex(ValueError, "fault registers"):
                self.verify(self.log.replace(fault, b" ".join(fields)))
        for value in ("", "NaN", "3.230278"):
            with self.subTest(voltage=value), self.assertRaisesRegex(ValueError, "voltage"):
                self.verify(self.log, voltage=value)

    def test_measure_checks_log_against_new_capture(self):
        def fake(command, *, cwd, **kwargs):
            (cwd / "readback.bin").write_bytes(self.image)
            (cwd / "capture.bin").write_bytes(self.report)
            return subprocess.CompletedProcess(command, 0, (rtos.DATA / "460800-r1.log").read_bytes())

        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            with patch.object(rtos.sp, "run", side_effect=fake) as run:
                with self.assertRaisesRegex(ValueError, "header word"):
                    rtos.measure("mock", self.elf, Path(tmp) / "run", 115200, 1)
                run.assert_called_once()

    def test_timeout_keeps_partial_log_and_warns_without_retry(self):
        for partial in (None, b"partial", b"line\r\nunfinished\xff"):
            error = subprocess.TimeoutExpired("mock", 2, output=partial)
            stderr = io.StringIO()
            with self.subTest(partial=partial), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / "run"
                with patch.object(rtos.sp, "run", side_effect=error) as run, \
                        redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                    with self.assertRaises(subprocess.TimeoutExpired):
                        rtos.measure("mock", self.elf, folder, 115200, 1)
                    run.assert_called_once()
                self.assertEqual((folder / "openocd.log").read_bytes(), partial or b"")
                self.assertIn("Target state unknown", stderr.getvalue())
                self.assertIn("openocd.log", stderr.getvalue())
