"""Offline producer-state and queue preservation checks."""
from pathlib import Path
import unittest
import os
import shlex
import subprocess
import tempfile


class FaultTests(unittest.TestCase):
    def test_all_cause_masks_and_retry_budgets(self):
        cc = [s.strip('"') for s in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
        source = Path(__file__).resolve().parents[1]/"firmware"/"test_rx_fault.c"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/("fault.exe" if os.name == "nt" else "fault")
            subprocess.run([*cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(source), "-o", str(exe)], cwd=tmp, check=True)
            subprocess.run([str(exe)], cwd=tmp, check=True)
