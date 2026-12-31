"""Host C model. No physical devices, no archived board results read or written."""
import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile
import unittest

from bench.f103.idle import check
from bench.f103.idle.vectors import MATRIX, vector

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "bench/f103/idle/model/host.c"
SEPARATE, MERGE, LATE_TASK, FORCE_ORE, FORCE_TE, OMIT_LAST_IDLE = range(6)
SPACING = 5 + 384 + 5120


def encode(sched, v):
    return (struct.pack("<III", sched, len(v.chunks), v.pause_ms) + v.config
            + struct.pack(f"<{len(v.chunks)}I", *v.chunks) + v.wire)


class IdleModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep compiler outputs out of both source and capture folders.
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        exe = Path(tmp.name) / ("model.exe" if os.name == "nt" else "model")
        cc = [s.strip('"') for s in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
        subprocess.run([*cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                        "-I", str(ROOT/"firmware"), str(SOURCE), "-o", str(exe)],
                       cwd=tmp.name, check=True)
        tail = vector("tail30", 1000000)
        cases = [(s, v) for s in (SEPARATE, MERGE, LATE_TASK) for v in MATRIX.values()]
        cases += [(s, tail) for s in (FORCE_ORE, FORCE_TE, OMIT_LAST_IDLE)]
        cases.append((OMIT_LAST_IDLE, vector("edge65", 1000000)))
        result = subprocess.run([str(exe)], input=b"".join(encode(*case) for case in cases),
                                cwd=tmp.name, check=True, stdout=subprocess.PIPE, timeout=20)
        if len(result.stdout) != SPACING*len(cases):
            raise AssertionError("truncated model result")
        cls.records = {}
        for i, (s, v) in enumerate(cases):
            block = result.stdout[i*SPACING:(i+1)*SPACING]
            if block[:5] != b"MODEL":
                raise AssertionError("model marker missing")
            cls.records[s, v.case] = block[5:389], block[389:]

    def replay(self, sched, v):
        report, trace = self.records[sched, v.case]
        h = check._report(v, v.config, report)
        return h, check._events(v, h, trace)

    def test_all_schedules_with_the_board_auditor(self):
        for v in MATRIX.values():
            for sched in (SEPARATE, MERGE, LATE_TASK):
                with self.subTest(case=v.case, schedule=sched):
                    self.replay(sched, v)

    def test_boundary_and_idle_share_one_admission(self):
        for n, flags in ((64, 5), (65, 5), (128, 6), (129, 6)):
            v = vector(f"edge{n}", 1000000)
            separate, _ = self.replay(SEPARATE, v)
            merged, events = self.replay(MERGE, v)
            self.assertEqual(separate[26:28], merged[26:28])
            self.assertEqual(separate[28], int(n%64 == 0))
            self.assertEqual(merged[28], 0)
            self.assertEqual(merged[32]+1, separate[32])
            irq = [e for e in events if e["tag"] == 1][-1]
            self.assertEqual((irq["a"] & 7, irq["b"]), (flags, n))
            self.assertEqual(irq["c"] >> 24, 53)

    def test_consumer_delay_is_not_a_dma_gap(self):
        v = vector("control", 115200)
        fast, _ = self.replay(SEPARATE, v)
        late, _ = self.replay(LATE_TASK, v)
        self.assertEqual((fast[48], late[48]), (64, 128))
        self.assertEqual(late[39:42], (0, 0, 0))
        self.assertEqual(fast[26:28], late[26:28])
        lost, events = self.replay(MERGE, vector("delayed", 115200))
        self.assertEqual((lost[39], lost[40], lost[50]), (1, 1, 5))
        self.assertEqual(next(e["a"] & 7 for e in events if e["tag"] == 1), 7)

    def test_faults_and_missing_terminal_idle_cannot_pass(self):
        v = vector("tail30", 1000000)
        for sched, error in ((FORCE_ORE, 4), (FORCE_TE, 5), (OMIT_LAST_IDLE, 9)):
            raw, _ = self.records[sched, v.case]
            h = check.HEAD.unpack_from(raw)
            self.assertEqual(h[:2], (0xbad00001, error))
            self.assertEqual(h[36:39], (0, 0, 0))
            if sched == OMIT_LAST_IDLE:
                self.assertEqual(raw[256:286], v.wire)
                self.assertGreaterEqual((h[54]-h[63]) & 0xffffffff, 25*check.CLOCK)
            with self.assertRaises(ValueError):
                check._report(v, v.config, raw)

    def test_last_byte_after_ht_cannot_be_silently_flushed(self):
        v = vector("edge65", 1000000)
        raw, _ = self.records[OMIT_LAST_IDLE, v.case]
        h = check.HEAD.unpack_from(raw)
        self.assertEqual(h[:2], (0xbad00001, 9))
        self.assertEqual((h[31], h[32], h[60]), (63, 1, 0))
        self.assertEqual(h[36:39], (64, 64, 1))
        self.assertEqual(raw[256:321], v.wire)
        self.assertGreaterEqual((h[54]-h[61]) & 0xffffffff, 3*check.CLOCK)


if __name__ == "__main__":
    unittest.main()
