"""Offline F103 continuous-stream checks. No compiler, serial port or probe."""
import hashlib
import json
import re
from pathlib import Path
import shutil
import tempfile
import unittest

from bench.f103.external.stream import make_stream
from bench.f103.stream import check


class StreamEvidenceTests(unittest.TestCase):
    def copy_case(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        name = next(k for k in check.CASES if k.startswith("local-"))
        return shutil.copytree(check.DATA / name, Path(tmp.name) / name)

    def test_complete_archive(self):
        rows = check.check_archive()
        self.assertEqual([r["case"] for r in rows], list(check.CASES))
        self.assertEqual(len(rows), 29)
        self.assertEqual(sum(r['bytes'] for r in rows), 15728640)
        self.assertEqual(sum(r["cycles"] >= 2**32 for r in rows), 2)
        for row in rows:
            with self.subTest(case=row["case"]):
                self.assertEqual(row["bytes"], row["frames"] * 32)
                self.assertEqual(row["timed_bytes"], 64 * (row["irqs"] - 1))
                self.assertAlmostEqual(row["elapsed_s"] * check.CLOCK, row["cycles"])
                self.assertEqual((row["uart_errors"], row["dma_errors"]), (0, 0))

    def test_archive_matrix_and_repeated_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = shutil.copytree(check.DATA, Path(tmp) / "data")
            name = check.CASES[0]
            (root/name).rename(root/"unused")
            with self.assertRaisesRegex(ValueError, "missing or unexpected"):
                check.check_archive(root)
            (root/"unused").rename(root/name)
            (root/"extra").mkdir()
            with self.assertRaisesRegex(ValueError, "missing or unexpected"):
                check.check_archive(root)
            (root/"extra").rmdir()
            # Duplicate only the PC transfer timings. Even with two valid
            # capture bodies and folder names, copied log evidence is suspect.
            files = [root/k/"run.log" for k in check.CASES[:2]]
            pattern = rb"(?<=bytes in )[0-9.]+s"
            times = iter(re.findall(pattern, files[0].read_bytes()))
            files[1].write_bytes(re.sub(pattern, lambda _: next(times), files[1].read_bytes()))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                check.check_archive(root)

    def test_each_word_bound_to_the_transcript(self):
        folder = self.copy_case()
        raw = (folder / "run.log").read_bytes()
        blobs = [(folder/f).read_bytes() for f in ("config.bin", "report.bin")]
        for which, item in enumerate(blobs):
            for i in range(0, len(item), 4):
                changed = list(blobs)
                data = bytearray(item)
                data[i] ^= 1
                changed[which] = data
                with self.subTest(region=which, word=i//4), self.assertRaisesRegex(
                        ValueError, "differs from binary"):
                    check._log(raw, folder.name, *changed, external=False)

    def test_hardware_transfer_and_restart(self):
        folder = self.copy_case()
        path = folder/"run.log"
        raw = path.read_bytes()
        for before, after in (
            (b"0x1ba01477", b"0x2ba01477"), (b"411fc231", b"410fc241"),
            (b"0x1ffff7e0: 0040", b"0x1ffff7e0: 0080"), (b"Target voltage:", b"V:"),
            (b"verified 8192", b"verified 4096"), (b"verified 32", b"verified 64"),
            (b"dumped 8192", b"dumped 8191"), (b"dumped 384", b"dumped 380"),
            (b"0x20003fe0:", b"0x20003fe4:"), (b"0x20004000:", b"0x20004004:"),
            (b"0xe000ed28: 00000000", b"0xe000ed28: 00000001"),
            (b"running", b"halted"), (b"running", b"Error: failed\nrunning"),
            (b"running", b"STREAM_READY\nrunning"), (b"shutdown command invoked", b""),
        ):
            self.assertIn(before, raw)
            with self.subTest(field=before, new=after), self.assertRaises(ValueError):
                path.write_bytes(raw.replace(before, after))
                check.check_case(folder)

    def test_images_and_config(self):
        folder = self.copy_case()
        image, readback = folder/"firmware.bin", folder/"readback.bin"
        wrong = bytearray(image.read_bytes())
        wrong[-1] ^= 1
        readback.write_bytes(wrong)
        with self.assertRaisesRegex(ValueError, "readback"):
            check.check_case(folder)
        image.write_bytes(wrong)
        with self.assertRaisesRegex(ValueError, "firmware"):
            check.check_case(folder)
        wrong[4] &= 0xfe
        for path in image, readback:
            path.write_bytes(wrong)
        with self.assertRaisesRegex(ValueError, "vectors"):
            check.check_case(folder, pinned=False)
        cfg = (folder/"config.bin").read_bytes()
        for i in range(8):
            changed = bytearray(cfg)
            changed[4*i] ^= 1
            with self.subTest(word=i), self.assertRaises(ValueError):
                check._config(folder.name, changed)

    def test_reject_consistent_log_but_impossible_report(self):
        folder = self.copy_case()
        blob = (folder/"report.bin").read_bytes()
        config = check.CONFIG.unpack((folder/"config.bin").read_bytes())
        words = list(check.HEAD.unpack_from(blob))
        for i in range(54):
            changed = list(words)
            changed[i] = 513 if i == 48 else changed[i] ^ 1
            with self.subTest(word=i), self.assertRaises(ValueError):
                check._report(config, check.HEAD.pack(*changed)+blob[256:])
        for i in range(54, 64):
            changed = list(words)
            changed[i] ^= 1 << 31
            with self.subTest(word=i), self.assertRaises(ValueError):
                check._report(config, check.HEAD.pack(*changed)+blob[256:])
        for data in (blob[:-1], blob+b"\0", blob[:-1]+b"\1"):
            with self.assertRaises(ValueError):
                check._report(config, data)

    def test_dwt_wrap_and_absent_first_half(self):
        # Construct an interval spanning a counter wrap, without board access.
        n = 1048576
        cfg = [0x1731F103, 1, 115200, n, 556, 556, 1, 0]
        for field in cfg[:-1]:
            cfg[-1] ^= field
        config = check._config("local-115200-1048576-556-r1", check.CONFIG.pack(*cfg))
        words = list(check.HEAD.unpack_from((self.copy_case()/"report.bin").read_bytes()))
        words[8:16] = cfg
        words[18] = cfg[4]
        words[24] = cfg[5]-1
        words[32:39] = [n//64, n//128, n//128, 0, n, n, n//32]
        words[49] = n//32
        half = 64*10*556
        cycles = (n//64-1)*half
        first = 1 + half
        words[54:] = [cycles & 0xffffffff, cycles >> 32, half, half, half, 1280,
                      0, (first+cycles) & 0xffffffff, first, 1]
        tail = make_stream(4096)[:128]
        result = check._report(config, check.HEAD.pack(*words)+tail)
        self.assertEqual(result["cycles"], cycles)
        self.assertEqual(result["timed_bytes"], n-64)
        words[55] = 0
        with self.assertRaises(ValueError):
            check._report(config, check.HEAD.pack(*words)+tail)

    def test_reject_local_capture_labeled_external(self):
        # Synthesize only the receiver-side format. No USB device is involved.
        folder = self.copy_case()
        config = list(check.CONFIG.unpack((folder/"config.bin").read_bytes()))
        words = list(check.HEAD.unpack_from((folder/"report.bin").read_bytes()))
        config[1] = 2
        config[5] = config[7] = 0
        for field in config[:-1]:
            config[-1] ^= field
        n = config[3]
        config = check._config(f"external-{config[2]}-{n}-0-r1", check.CONFIG.pack(*config))
        words[8:16] = config
        wire = make_stream(n)
        tail = wire[-128:]
        with self.assertRaisesRegex(ValueError, "configuration"):
            check._report(config, check.HEAD.pack(*words)+tail)
        words[16:18] = [4, 0]
        words[24:29] = [0]*5
        words[51] = n//32-1
        words[59] = 0
        blob = check.HEAD.pack(*words)
        self.assertEqual(check._report(config, blob+tail)["mode"], "external")
        with self.assertRaisesRegex(ValueError, "halves"):
            check._report(config, blob+wire[:128])

    def test_external_sequence_and_mock_host_receipt(self):
        # Generated fixture only. A host write alone cannot validate reception.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"host.json"
            data = make_stream(4096)
            host = dict(host_complete=True, board_verified=False, port="COM7",
                        backend="pyserial", baud=115200, nbytes=4096, frames=128,
                        written=4096, sha256=hashlib.sha256(data).hexdigest(), elapsed_ms=410)
            path.write_text(json.dumps(host))
            self.assertEqual(check._host(path, 115200, 4096)["host_bytes"], len(data))
            for key, value in (("written", 4095), ("sha256", "00"*32), ("port", "COM1"),
                               ("board_verified", True), ("elapsed_ms", 0), ("baud", 500000)):
                path.write_text(json.dumps(dict(host, **{key:value})))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    check._host(path, 115200, 4096)


if __name__ == "__main__":
    unittest.main()
