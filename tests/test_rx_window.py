"""Compare the C service-window decisions with retained UDR2 RX bytes offline."""
from collections import Counter
import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile
import unittest

from bench.dump import checksum


ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT/"bench"/"rtos"/"gate"
EVENT = struct.Struct("<5I")


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.exe = Path(temp.name)/("window.exe" if os.name == "nt" else "window")
        compiler = [s.strip('"') for s in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
        subprocess.run(compiler + ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                                   str(ROOT/"firmware"/"test_rx_window.c"), "-o", str(cls.exe)],
                       cwd=temp.name, check=True)

    def test_c_boundaries_and_latch(self):
        result = subprocess.check_output([self.exe], text=True)
        self.assertIn("1060864 cases passed", result)

    def trials(self):
        for baud in (115200, 460800, 1000000):
            for phase in range(3):
                path = GATE/f"{baud}-p{phase}.bin"
                data = path.read_bytes()
                h = struct.unpack_from("<32I", data)
                self.assertEqual(h[:5], (0x32524455, 1, 2, 18, 0))
                self.assertEqual((h[6], h[30], h[9], len(data)), (baud, phase, 97928, 97928))
                self.assertEqual(h[12], checksum(data[128:]))
                tx = data[32384:32384+1027]
                self.assertEqual(tx, bytes((19+73*i+13*(i//256)) % 256 for i in range(1027)))
                for i in range(18):
                    a = 128+1792*i
                    meta = struct.unpack_from("<32I", data, a)
                    self.assertEqual((meta[:3], meta[12]), ((512, 0, 1027), 0))
                    self.assertIn(meta[4], (16, 17))
                    events = [EVENT.unpack_from(data, a+1156+20*j) for j in range(meta[4])]
                    self.assertEqual(events[-1][1:4], (4, 125, 0))  # IDLE stays outside the guard
                    rx = data[a+128:a+128+meta[3]]
                    # Reconstruct the diagnostic image's unchecked NDTR
                    # output, including the last IDLE. TXLEFT was sampled
                    # after NDTR, so the TX lead may advance from 2 to 3.
                    delivered = bytearray()
                    previous = 0
                    for j, (_, flags, ndtr, left, packed) in enumerate(events):
                        if j == len(events)-1:
                            at = len(tx)
                        else:
                            self.assertIn(flags, (1, 2, 3))
                            positions = [len(tx)-left-lead for lead in (2, 3)]
                            at, = [p for p in positions if (p+ndtr) % 128 == 0]
                        self.assertLessEqual(previous, at)
                        count = (at-previous) % 128
                        self.assertEqual(packed & 65535, count)
                        delivered.extend(tx[at-count:at])
                        previous = at
                    self.assertEqual(delivered, rx)
                    self.assertIn(rx, (tx, tx[128:]))
                    dma = [(e[1], e[2]) for e in events[:-1]]
                    yield (path.name, i), dma, rx == tx

    def test_all_recorded_dma_events(self):
        trials = list(self.trials())
        self.assertEqual(len(trials), 162)
        self.assertEqual(sum(len(dma) for _, dma, _ in trials), 2558)
        # The C program sees only flags and NDTR, never RX or an expected
        # verdict. Continue past any first rejection to test sticky faults.
        lines = [f"{len(dma)} " + " ".join(f"{f} {r}" for f, r in dma) for _, dma, _ in trials]
        decisions = subprocess.check_output([self.exe, "--replay"], input="\n".join(lines), text=True)
        results = Counter()
        for (trial, dma, exact), bits in zip(trials, decisions.splitlines(), strict=True):
            self.assertEqual(bits, ("1" if exact else "0") * len(dma), trial)
            if bits[0] == "1":
                results["complete"] += 1
            elif dma[0][0] == 3:
                results["HT+TC"] += 1
            else:
                self.assertEqual(dma[0], (1, 128))
                results["late HT"] += 1
        self.assertEqual(results, {"complete": 123, "HT+TC": 34, "late HT": 5})
