"""Cross-check independent sender, probe and board evidence without hardware."""
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest

from bench.f103.external import audit
from bench.f103.stream.check import check_case


class ExternalArchiveTests(unittest.TestCase):
    def copy_archive(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return shutil.copytree(audit.DATA, Path(temp.name) / "data")

    def test_complete_archive(self):
        rows = audit.check_archive()
        self.assertEqual([r["case"] for r in rows], list(audit.CASES))
        self.assertEqual(len(rows), 18)
        self.assertEqual(sum(r["bytes"] for r in rows), 6684672)
        self.assertEqual(sum(r["frames"] for r in rows), 208896)
        self.assertTrue(any(r["cycles"] >= 2**32 for r in rows))
        for row in rows:
            self.assertEqual(row["mode"], "external")
            self.assertEqual(row["bytes"], row["host_bytes"])
            self.assertEqual(row["timed_bytes"], (row["irqs"] - 1) * 64)

    def test_exact_matrix(self):
        root = self.copy_archive()
        (root / audit.CASES[-1]).rename(root / "extra")
        with self.assertRaisesRegex(ValueError, "missing or unexpected"):
            audit.check_archive(root)
        (root / "extra").rename(root.parent / "extra")
        with self.assertRaisesRegex(ValueError, "missing or unexpected"):
            audit.check_archive(root)

    def test_receipt_and_handshake(self):
        root = self.copy_archive()
        case = root / audit.CASES[1]
        receipt = case / "host.json"
        raw = receipt.read_bytes()
        original = json.loads(raw)
        for key, value, error in (("sha256", "0"*64, "stream"),
                                  ("written", 32767, "transfer size"),
                                  ("frames", 1024.0, "counter type"),
                                  ("port", "COM999", "transport changed")):
            receipt.write_bytes(json.dumps(dict(original, **{key: value})).encode())
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, error):
                audit.check_archive(root)
        receipt.write_bytes(raw.replace(b"{", b'{"written":0,', 1))
        with self.assertRaisesRegex(ValueError, "duplicate host"):
            audit.check_archive(root)
        receipt.write_bytes(raw)
        log = case / "run.log"
        log.write_bytes(log.read_bytes().replace(b"STREAM_READY", b""))
        with self.assertRaisesRegex(ValueError, "stream_ready"):
            audit.check_archive(root)
        (case / "report.bin").rename(root.parent / "report.bin")
        with self.assertRaisesRegex(ValueError, "session files"):
            audit.check_archive(root)

    def test_reused_probe_and_board_times(self):
        root = self.copy_archive()
        first, second = [root / name for name in audit.CASES[:2]]
        src = (first / "run.log").read_bytes()
        log = second / "run.log"
        dst = log.read_bytes()
        pattern = rb"(?<=bytes in )[0-9.]+s"
        times = iter(re.findall(pattern, src))
        log.write_bytes(re.sub(pattern, lambda _: next(times), dst))
        check_case(second)
        with self.assertRaisesRegex(ValueError, "probe times"):
            audit.check_archive(root)
        # Copy the board timing block and its exact log transcript together.
        # The modified run still passes in isolation, but duplicates its peer.
        report = second / "report.bin"
        report.write_bytes(report.read_bytes()[:192] + (first / "report.bin").read_bytes()[192:])
        boundary = b"0x200040c0:"
        end = b"0x20004100:"
        log.write_bytes(dst[:dst.index(boundary)] + src[src.index(boundary):src.index(end)]
                        + dst[dst.index(end):])
        check_case(second)
        with self.assertRaisesRegex(ValueError, "DWT measurements"):
            audit.check_archive(root)


if __name__ == "__main__":
    unittest.main()
