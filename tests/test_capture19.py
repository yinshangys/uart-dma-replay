"""Exercise SRAM-only opt-in and the external host guard without a probe."""
import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from bench.f103.idle import capture as idle
from bench.f103.endurance import capture as endurance

ROOT = Path(__file__).resolve().parents[1]/"bench/f103"


class PreviewTests(unittest.TestCase):
    def run_cli(self, module, mode, execute=False):
        short = module is idle
        case = "edge65-115200-r1" if short else "endurance-80"
        image = (ROOT / ("idle" if short else "endurance") / "data" / case / "firmware.bin").read_bytes()
        argv = ["edge65"] if short else ["--blocks", "80"]
        if execute:
            argv.append("--execute")
        if mode == "changed":
            image = image[:-1] + bytes([image[-1]^1])
        out = io.StringIO()
        with patch.object(sys, "argv", ["capture", *argv]), \
             patch.object(Path, "read_bytes", return_value=image), \
             patch.object(module, "execute") as launch, \
             patch.object(module, "send") as send, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                module.main()
            finally:
                launch.assert_not_called()
                send.assert_not_called()
        return out.getvalue()

    def test_preview_only_with_exact_map(self):
        for module in (idle, endurance):
            result = self.run_cli(module, "normal")
            self.assertIn("Preview only", result)
            self.assertIn("load_image firmware.bin 0x20000000 bin", result)
            self.assertIn("load_image config.bin 0x20003fe0 bin", result)
            self.assertIn("WrongDevice", result)
            self.assertIn("WrongSize", result)
            self.assertIn("reset run", result)
            self.assertNotIn("flash write", result.lower())
            self.assertEqual("dump_image trace.bin" in result, module is idle)
            self.assertEqual("RX=%d" in result, module is endurance)

    def test_no_implicit_target_or_port(self):
        for module in (idle, endurance):
            with self.assertRaises(SystemExit) as abort:
                self.run_cli(module, "normal", execute=True)
            self.assertEqual(abort.exception.code, 2)

    def test_changed_image_never_launched(self):
        for module in (idle, endurance):
            with self.assertRaisesRegex(ValueError, "reviewed build"):
                self.run_cli(module, "changed", execute=True)
