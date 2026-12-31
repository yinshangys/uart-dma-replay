"""No probe or compiler used here. Test isolation before any device access."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bench.f103 import capture, check


class F103CaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("core", "timer", "uart"):
            file = "emulated_sram.bin" if name == "core" else "firmware.bin"
            folder = self.root / "build" / ("f103-" + name)
            folder.mkdir(parents=True)
            shutil.copyfile(check.DATA / (name+"-r1") / "firmware.bin", folder / file)
        config = patch.object(capture, "ROOT", self.root)
        config.start()
        self.addCleanup(config.stop)
        probe = patch.object(capture.subprocess, "run", side_effect=AssertionError("probe accessed"))
        self.runner = probe.start()
        self.addCleanup(probe.stop)

    def test_preview_restricts_addresses_and_order(self):
        for mode in ("core", "timer", "uart"):
            with self.subTest(mode=mode), redirect_stdout(StringIO()) as out:
                capture.main([mode+"-r1"])
                plan = out.getvalue()
                self.assertLess(plan.index("WrongDevice"), plan.index("reset halt"))
                self.assertLess(plan.index("WrongSize"), plan.index("reset halt"))
                self.assertLess(plan.index("BootMapping"), plan.index("reset halt"))
                self.assertLess(plan.index("verify_image"), plan.index("resume "))
                self.assertIn("load_image firmware.bin 0x20000000 bin", plan)
                self.assertIn("reset run", plan)
                self.assertNotRegex(plan, r"(?im)^(?:flash|program|mww 0x08|erase)")
        self.runner.assert_not_called()
        self.assertFalse((self.root / "build/f103-runs").exists())

    def test_no_inferred_consent_or_abbreviations(self):
        groups = [
            ["core-r1", "--execute"],
            ["timer-r1", "--exec", "--f103c8"],
            ["uart-r1", "--execute", "--f103c8"],
            ["uart-r1", "--execute", "--pa10-free"],
            ["uart-r1", "--execute", "--f103c8", "--pa10"],
        ]
        for args in groups:
            with self.subTest(args=args), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                capture.main(args)
        self.runner.assert_not_called()

    def test_reject_swapped_images_even_if_stack_matches(self):
        data = (self.root/"build/f103-uart/firmware.bin").read_bytes()
        for case, raw in [
            ("timer-r1", data), ("uart-r1", data[:-1]), ("uart-r1", bytes(8192)),
            ("../uart-r1", data), ("uart-r1", data[:-1]+bytes([data[-1]^1])),
        ]:
            with self.subTest(case=case), self.assertRaises(ValueError):
                capture.plan(case, raw)

    def test_existing_session_never_overwritten(self):
        (self.root / "build/f103-runs/timer-r1").mkdir(parents=True)
        with self.assertRaises(FileExistsError):
            capture.main(["timer-r1", "--execute", "--f103c8"])
        self.runner.assert_not_called()
