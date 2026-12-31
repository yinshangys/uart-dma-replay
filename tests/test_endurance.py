"""Exercise the evidence checker, including mutations of real captures."""
from pathlib import Path
import json
import re
import struct
import shutil
from tempfile import TemporaryDirectory
import unittest

from bench.f103.endurance.check import check_archive

DATA = Path(__file__).resolve().parents[1] / "bench/f103/endurance/data"


class EnduranceEvidence(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "evidence"
        shutil.copytree(DATA, self.root)
        self.long = self.root / "endurance-80"
        self.trial = self.root / "endurance-2"

    def rejects(self):
        with self.assertRaises(ValueError):
            check_archive(self.root)

    def test_both_runs(self):
        self.assertEqual(len(check_archive(self.root)), 2)

    def test_preflight_cannot_replace_long_capture(self):
        shutil.copyfile(self.trial / "host.json", self.long / "host.json")
        self.rejects()

    def test_progress_cannot_reverse(self):
        log = self.long / "run.log"
        raw = log.read_bytes()
        samples = list(re.finditer(rb"(?m)^RX=(\d+)", raw))
        self.assertGreater(len(samples), 5)
        a, b = samples[-2].span(1)
        log.write_bytes(raw[:a] + b"0" + raw[b:])
        self.rejects()

    def test_progress_is_required(self):
        log = self.long / "run.log"
        raw = log.read_bytes()
        log.write_bytes(re.sub(rb"(?m)^RX=\d+\r?\n", b"", raw))
        self.rejects()

    def test_progress_needs_an_actual_run(self):
        log = self.long / "run.log"
        raw = log.read_bytes()
        lines = raw.splitlines(keepends=True)
        samples = [line for line in lines if line.startswith(b"RX=")]
        other = [line for line in lines if not line.startswith(b"RX=")]
        log.write_bytes(b"".join(samples + other))
        self.rejects()

    def test_plausible_order_is_insufficient(self):
        log = self.long / "run.log"
        counter = iter(range(1000))
        log.write_bytes(re.sub(rb"(?m)^RX=\d+", lambda _: b"RX=%d" % next(counter),
                               log.read_bytes()))
        self.rejects()

    def test_unmatched_extra_sample(self):
        log = self.long / "run.log"
        log.write_bytes(log.read_bytes().replace(b"RX=0\n", b"RX=0\nRX=unreadable\n"))
        self.rejects()

    def test_extra_dwt_wrap_even_with_matching_debugger_dump(self):
        report, log = self.long / "report.bin", self.long / "run.log"
        data = bytearray(report.read_bytes())
        high = struct.unpack_from("<I", data, 55*4)[0]
        struct.pack_into("<I", data, 55*4, high+1)
        report.write_bytes(data)
        # Word 55 is the last word in the 32-byte row at +0xc0.
        raw = log.read_bytes()
        old = struct.pack("<I", high)[::-1].hex().encode()
        new = struct.pack("<I", high+1)[::-1].hex().encode()
        key = rb"(?m)^(0x200040c0:(?:\s+[0-9a-f]{8}){7}\s+)" + old
        updated, n = re.subn(key, lambda m:m.group(1)+new, raw)
        self.assertEqual(n, 1)
        log.write_bytes(updated)
        with self.assertRaisesRegex(ValueError, "write duration vs DWT"):
            check_archive(self.root)

    def test_milestone_sizes(self):
        path = self.long / "host.json"
        value = json.loads(path.read_bytes())
        value["milestones"][20][0] += 32
        path.write_text(json.dumps(value), encoding="ascii")
        self.rejects()

    def test_mutated_image(self):
        image = self.long / "firmware.bin"
        data = bytearray(image.read_bytes())
        data[-1] ^= 1
        image.write_bytes(data)
        self.rejects()

    def test_truncated_log(self):
        log = self.long / "run.log"
        log.write_bytes(log.read_bytes().split(b"RX=", 1)[0])
        self.rejects()
