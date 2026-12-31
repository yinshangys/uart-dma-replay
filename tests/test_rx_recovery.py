"""Check recovery using absolute byte positions and a linear queue."""
import os
from pathlib import Path
import random
import shlex
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.exe = Path(temp.name)/("recovery.exe" if os.name == "nt" else "recovery")
        compiler = [s.strip('"') for s in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
        subprocess.run(compiler + ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                                   str(ROOT/"firmware"/"test_rx_recovery.c"), "-o", str(cls.exe)],
                       cwd=temp.name, check=True)

    def test_order_pressure_and_wrap(self):
        self.assertIn("Recovery checks passed", subprocess.check_output([self.exe], text=True))

    def test_against_absolute_progress(self):
        rng = random.Random(0x407a)
        instructions, expected = [], []
        queue = []
        at = pending = 0
        for step in range(4097):
            # A 30-byte DMA crosses a half boundary every 15 bytes. Deliver
            # one interrupt after 1..5 crossings, or a final partial IDLE.
            if step == 4096:
                end, flags, limit = at + (14-at%15), 4, 32
            else:
                crossings = rng.choice([1, 1, 1, 1, 1, 2, 3, 5])
                end = (at//15 + crossings)*15 + rng.randrange(15)
                flags = 3 if crossings > 1 else (1 if end//15 % 2 else 2)
                limit = rng.choice([0, 1, 4, 8, 16, 32])
            instructions.append(f"{end-at} {flags} {limit}")
            event = accepted = marker = 0
            if flags == 3:
                event = 1
            elif len(queue) + end-at > 32:
                event = 2
            elif end > at:
                marker, pending = pending, 0
                accepted = end-at
                queue.extend((i % 256) | (marker << 8 if i == at else 0) for i in range(at, end))
            pending |= event
            expected.append([event, accepted, len(queue), marker, *queue[:limit]])
            del queue[:limit]
            at = end
        output = subprocess.check_output([self.exe, "--replay"], text=True,
                                         input="\n".join(instructions))
        self.assertEqual({line[3] for line in expected}, {0, 1, 2, 3})
        for i, (line, want) in enumerate(zip(output.splitlines(), expected, strict=True)):
            self.assertEqual(list(map(int, line.split())), want, (i, instructions[i]))


if __name__ == "__main__":
    unittest.main()
