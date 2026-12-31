"""Native smoke tests of the public C11 API and callback adapters."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware"
EXAMPLES = FIRMWARE / "examples"


class PortTests(unittest.TestCase):
    def build_run(self, *files, mock=False):
        compiler = [s.strip('"') for s in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / ("run.exe" if os.name == "nt" else "run")
            flags = ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(FIRMWARE)]
            if mock:
                flags += ["-I", str(EXAMPLES / "mock")]
            sources = [str(EXAMPLES / f) for f in files]
            subprocess.run([*compiler, *flags, *sources, "-o", str(target)], cwd=tmp, check=True)
            return subprocess.check_output([target], cwd=tmp, text=True)

    def test_bare(self):
        self.assertEqual(self.build_run("bare_metal.c").splitlines(),
                         [f"frame {i}, payload 4 B" for i in range(3)])

    def test_protocol_and_hardware_state(self):
        self.assertIn("port API checks passed", self.build_run("test_port.c"))

    def test_hal_adapter_with_mock_driver(self):
        log = self.build_run("test_hal.c", "stm32f4_hal.c", mock=True)
        self.assertIn("HAL adapter model passed", log)


if __name__ == "__main__":
    unittest.main()
