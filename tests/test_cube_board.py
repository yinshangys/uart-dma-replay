"""F103 UART/DMA HAL and FreeRTOS board evidence. No hardware or SDK required."""
import contextlib
from hashlib import sha256
import io
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bench.f103.cube import capture, check, cases, sdk


class CubeBoard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = check.check_archive()
        cls.rows = {r["name"]: r for r in cls.records}

    def test_equal_input_pairs(self):
        self.assertEqual((len(cases.MATRIX), len(cases.HOLDS)), (56, 12))
        regular = [self.rows[k] for k in cases.MATRIX]
        self.assertEqual(sum(r["nbytes"] for r in regular), 400732)
        self.assertEqual(sum(r["frames"] for r in regular), 12532)
        self.assertEqual(sum(r["crc"] for r in regular), 4)
        self.assertEqual(sum(r["malformed"] for r in regular), 4)
        for k, (v, _) in cases.ALL.items():
            if k.startswith("checked"):
                twin = k.replace("checked-", "cursor-")
                self.assertEqual(cases.ALL[twin][0], v)
                if k in cases.MATRIX:
                    for field in ("frames", "crc", "malformed", "nbytes"):
                        self.assertEqual(self.rows[k][field], self.rows[twin][field])

    def test_masked_overwrite(self):
        for k in cases.HOLDS:
            r = self.rows[k]
            self.assertEqual((r["overwritten"], r["release_ndtr"]), (32, 96))
            self.assertEqual(r["events"], "0x321231")
            result = (r["admitted"], r["gaps"], r["refused"], r["seq"])
            if r["receiver"] == "checked":
                self.assertEqual(result, (96, 1, 2, [6, 7]))
            else:
                self.assertEqual(result, (384, 0, 0, [4, 1, 2, 3]*2+[4, 5, 6, 7]))

    def test_costs_use_only_the_repeated_stream(self):
        table = {(r["baud"], r["receiver"]): r for r in check.summary(self.records)}
        self.assertEqual(len(table), 4)
        for (baud, path), stats in table.items():
            rows = [self.rows[f"{path}-stream32k-{baud}-r{i}"] for i in range(1, 4)]
            shares = sorted((r["irq_cycles"]+r["task_cycles"])*100/r["cycles"] for r in rows)
            self.assertEqual(stats["median_pct"], shares[1])
            self.assertEqual(stats["peak_slots"], 64)
        self.assertAlmostEqual(table[1000000, "checked"]["median_pct"], 22.52, places=2)
        self.assertAlmostEqual(table[1000000, "cursor"]["median_pct"], 22.01, places=2)

    def test_changed_hardware_or_measurement_rejected(self):
        for name, func, indices in (
                ("checked-stream32k-1000000-r3", check.analyze,
                 [2, 5, 12, 18, 24, 25, 28, 31, 32, 39, 46, 51, 54, 56, 58, 59, 61]),
                ("cursor-hold-115200-r1", check.analyze_hold,
                 [3, 8, 19, 24, 31, 39, 41, 46, 48, 52, 53, 54, 55, 56, 57, 58, 59, 62])):
            raw = (check.DATA/name/"report.bin").read_bytes()
            for j in indices:
                with self.subTest(name=name, word=j), self.assertRaises(ValueError):
                    words = list(check.HEAD.unpack(raw))
                    words[j] = 0
                    func(name, check.HEAD.pack(*words))

    def test_log_requires_valid_task_stack(self):
        name = "checked-tail30-115200-r1"
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)/name
            shutil.copytree(check.DATA/name, folder)
            f = folder/"run.log"
            log = f.read_bytes()
            for text in [b"msp: 0x20003800", b"psp: 0x20004ee0", b"psp: 0x20000100"]:
                f.write_bytes(re.sub(rb"psp: 0x[0-9a-f]+", text, log))
                with self.assertRaises(ValueError):
                    check.check_case(folder)

    def test_missing_or_corrupt_evidence_rejected(self):
        name = "cursor-hold-115200-r1"
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)/name
            shutil.copytree(check.DATA/name, folder)
            with self.assertRaises(ValueError):
                check.check_archive(tmp)
            for key in ("config.bin", "firmware.bin", "wire.bin", "readback.bin", "report.bin"):
                path = folder/key
                old = path.read_bytes()
                path.write_bytes(old[:-1])
                with self.assertRaises(ValueError):
                    check.check_case(folder)
                path.write_bytes(old)

    def test_sram_only_and_image_binding(self):
        name = "checked-edge63-1000000-r1"
        hold = "cursor-hold-1000000-r1"
        for target, other in [(name, hold), (hold, name)]:
            image = (check.DATA/target/"firmware.bin").read_bytes()
            plan = capture.plan(target, image)
            self.assertIn("reset run", plan)
            self.assertEqual([s for s in plan if s.startswith("load_image ")], [
                "load_image firmware.bin 0x20000000 bin", "load_image config.bin 0x20004ee0 bin"])
            self.assertFalse(any("flash" in x.lower() for x in plan))
            for wrong in (other, "other"):
                with self.assertRaises(ValueError):
                    capture.plan(wrong, image)

    def test_preview_and_guards_do_not_start_debugger(self):
        case = "checked-tail30-115200-r1"
        with patch.object(capture, "execute") as launch, patch.object(capture, "send") as send:
            with patch.object(Path, "read_bytes", return_value=(check.DATA/case/"firmware.bin").read_bytes()):
                with contextlib.redirect_stdout(io.StringIO()) as text:
                    capture.main([case])
                self.assertIn("Preview only", text.getvalue())
            for args in [["--execute", "--port", "COM7"], ["--execute", "--f103c8"], ["--exec"]]:
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    capture.main([case]+args)
            launch.assert_not_called()
            send.assert_not_called()

    def test_compilation_sees_only_checked_files(self):
        pin = ("f1hal/uart.h", "unused", sha256(b"real").hexdigest())
        with TemporaryDirectory() as tmp, patch.object(sdk, "manifest", return_value=[pin]):
            src = Path(tmp)/"f1hal"
            src.mkdir()
            (src/"uart.h").write_bytes(b"real")
            (src/"shadow.h").write_bytes(b"unexpected")
            with sdk.prepared(tmp) as isolated:
                self.assertFalse((isolated/"f1hal/shadow.h").exists())
                self.assertEqual((isolated/"f1hal/uart.h").read_bytes(), b"real")
            self.assertFalse(isolated.exists())

    def test_footprints_and_pinned_sdk_inputs(self):
        for spec in (check.IMAGE, check.HOLD):
            self.assertEqual(spec["bytes"]+spec["bss"]+spec["msp"]+32+256, 20480)
        self.assertEqual(check.IMAGE["bss"]+8, 4168)
        pins = list(sdk.manifest())
        self.assertEqual(len({k for k, _, _ in pins}), 19)
        with TemporaryDirectory() as tmp, patch.object(sdk, "urlopen") as fetch:
            with self.assertRaises(ValueError):
                sdk.check(tmp)
            f = Path(tmp)/pins[0][0]
            f.parent.mkdir()
            f.write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                sdk.check(tmp, fetch=True)
            fetch.assert_not_called()
