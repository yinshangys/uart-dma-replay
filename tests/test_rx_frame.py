"""Cross-check the C frame codec against an independent wire-format oracle."""
import binascii
import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def reference_frame(seq, payload):
    body = struct.pack("<BHB", 0xa5, seq, len(payload)) + payload
    raw = body + struct.pack("<H", binascii.crc_hqx(body, 0xffff))
    # All legal runs are shorter than 254, even with a full payload.
    return b"".join(bytes([len(run)+1]) + run for run in raw.split(b"\0")) + b"\0"


class FrameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.exe = Path(temp.name)/("frame.exe" if os.name == "nt" else "frame")
        compiler = [s.strip('"') for s in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
        subprocess.run(compiler + ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                                   str(ROOT/"firmware"/"test_rx_frame.c"), "-o", str(cls.exe)],
                       cwd=temp.name, check=True)

    def test_boundaries_errors_and_resynchronization(self):
        result = subprocess.check_output([self.exe], text=True)
        self.assertIn("65536 sequences, lengths 0..48", result)

    def test_wire_bytes(self):
        self.assertEqual(reference_frame(0x1234, bytes.fromhex("00ff001100")),
                         bytes.fromhex("05a534120502ff021103395100"))
        self.assertEqual(reference_frame(0xbf04, b""), bytes.fromhex("04a504bf01010100"))
        lines = subprocess.check_output([self.exe, "--vectors"], text=True).splitlines()
        sequences = [*range(256), *range(65280, 65536)]
        for seq, line in zip(sequences, lines, strict=True):
            payload = bytes((seq + 73*i) % 256 for i in range(seq % 49))
            self.assertEqual(bytes.fromhex(line), reference_frame(seq, payload), seq)


if __name__ == "__main__":
    unittest.main()
