"""Both real C adapters under a host-side HAL/notification model."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

FW = Path(__file__).resolve().parents[1] / "firmware"
CUBE = FW / "integration"
MODEL = CUBE / "test"


class CubeTests(unittest.TestCase):
    def exercise(self, part):
        cc = [v.strip('"') for v in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / ("cube.exe" if os.name == "nt" else "cube")
            includes = [FW, CUBE, MODEL/"hal", MODEL/"os"]
            cmd = [*cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-D"+part,
                   *("-I"+str(p) for p in includes), str(CUBE/"cube_rx.c"),
                   str(CUBE/"receiver.c"), str(CUBE/"demo.c"), str(MODEL/"model.c"),
                   str(MODEL/"native.c"), "-o", str(binary)]
            subprocess.run(cmd, cwd=folder, check=True)
            result = subprocess.check_output([str(binary)], cwd=folder, text=True, timeout=20)
            self.assertIn("Cube event, task and recovery tests passed", result)

    def test_f103_channel(self):
        self.exercise("STM32F103xB")

    def test_f407_stream(self):
        self.exercise("STM32F407xx")


if __name__ == "__main__":
    unittest.main()
