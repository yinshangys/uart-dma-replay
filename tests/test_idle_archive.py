"""A single stale artifact must invalidate the full two-rate matrix."""
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import unittest

from bench.f103.idle.check import check_archive

DATA = Path(__file__).resolve().parents[1] / "bench/f103/idle/data"


class IdleEvidence(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "evidence"
        shutil.copytree(DATA, self.root)

    def folder(self, case, rate=115200):
        choices = [p for p in self.root.iterdir() if case in p.name and str(rate) in p.name]
        self.assertEqual(len(choices), 1)
        return choices[0]

    def rejects(self):
        with self.assertRaises(ValueError):
            check_archive(self.root)

    def test_both_rates_complete(self):
        self.assertEqual(len(check_archive(self.root)), 32)

    def test_missing_control(self):
        shutil.rmtree(self.folder("blind30"))
        self.rejects()

    def test_swapped_controls(self):
        shutil.copyfile(self.folder("control") / "trace.bin", self.folder("delayed") / "trace.bin")
        self.rejects()

    def test_swapped_speed(self):
        shutil.copyfile(self.folder("edge65", 1000000) / "host.json",
                        self.folder("edge65") / "host.json")
        self.rejects()

    def test_modified_event(self):
        path = self.folder("damaged") / "trace.bin"
        data = bytearray(path.read_bytes())
        data[24] ^= 1
        path.write_bytes(data)
        self.rejects()

    def test_truncated_trace(self):
        path = self.folder("tail30") / "trace.bin"
        path.write_bytes(path.read_bytes()[:-4])
        self.rejects()

    def test_changed_debugger_readback(self):
        path = self.folder("edge129") / "run.log"
        data = path.read_bytes()
        first = re.search(rb"(?mi)^0x20002000:\s+(?:0x)?([0-9a-f]{8})", data)
        self.assertIsNotNone(first)
        a, b = first.span(1)
        path.write_bytes(data[:a] + b"ffffffff" + data[b:])
        self.rejects()

    def test_image_identity(self):
        path = self.folder("split") / "firmware.bin"
        data = bytearray(path.read_bytes())
        data[16] ^= 1
        path.write_bytes(data)
        self.rejects()
