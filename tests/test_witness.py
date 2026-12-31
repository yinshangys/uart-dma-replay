"""No hardware. Simulated UART bytes are deliberately labelled as such."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import witness


REPORT = witness.ARCHIVE / "1000000.bin"
RAW = REPORT.read_bytes()
# Test fixture from the captured TX regions, never an external observation.
WIRE = b"".join(RAW[start:start+1066] for start in range(256, 256+16*5120, 5120))


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = witness.main(list(args))
    return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()


class ComparisonTests(unittest.TestCase):
    def test_offline_report_and_archive(self):
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, {"serial": None}):
            path = Path(tmp)/"mock.bin"
            path.write_bytes(WIRE)
            for option, source in (("--report", str(REPORT)), ("--archive", "115200")):
                code, report, _ = cli("compare", str(path), option, source, "--simulated")
                self.assertEqual(code, 0)
                self.assertEqual(report["input"], "simulated")
                self.assertTrue(report["match"])
                self.assertEqual(report["observed_bytes"], 17056)
                self.assertIsNone(report["first_difference"])
            path.write_bytes(WIRE[1:])
            code, report, _ = cli("compare", str(path), "--archive", "1000000")
            self.assertEqual(code, 1)
            self.assertEqual(report["input"], "unverified_file")

    def test_no_trimming_or_realignment(self):
        for data, offset in [(b"", 0), (b"\0"+WIRE, 0), (WIRE+b"\0", 17056),
                             (WIRE[:-1], 17055), (WIRE+WIRE, 17056)]:
            result = witness.compare(data, RAW, simulated=True)
            self.assertFalse(result["match"])
            diff = result["first_difference"]
            self.assertEqual(diff["offset"], offset)
            if offset == 17056:
                self.assertIsNone(diff["trial"])
                self.assertIsNone(diff["expected"])
            elif offset == len(data):
                self.assertIsNone(diff["observed"])

    def test_first_bad_byte_and_repaired_fault(self):
        data = bytearray(WIRE)
        index = 7*1066 + 12*41 + 39
        data[index] ^= 1  # "repairing" a deliberate wire error must fail
        data[-2] ^= 1
        diff = witness.compare(data, RAW, simulated=True)["first_difference"]
        self.assertEqual((diff["offset"], diff["trial"], diff["frame"], diff["byte"]),
                         (index, 7, 12, 39))

    def test_invalid_report_with_matching_tx_rejected(self):
        broken = bytearray(RAW)
        broken[128+1196] ^= 1
        with self.assertRaisesRegex(ValueError, "checksum"):
            witness.compare(WIRE, broken, simulated=True)


class FakeSerial:
    """Scripted byte arrivals at absolute seconds, on a deterministic clock."""
    def __init__(self, *events):
        self.events = list(events)
        self.now = 0
        self.timeout = 0.05
        self.is_open = False

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False

    def read(self, size):
        if not self.is_open:
            raise AssertionError("read before open")
        end = self.now + self.timeout
        if not self.events or self.events[0][0] > end:
            self.now = end
            return b""
        self.now, data = self.events.pop(0)
        if isinstance(data, Exception):
            raise data
        if len(data) > size:
            self.events.insert(0, (self.now, data[size:]))
        return data[:size]


class ListenTests(unittest.TestCase):
    def test_timeout_and_tail_boundary(self):
        for events, status, observed in [
            ([], "empty_timeout", b""),
            ([(1, b"ab")], "partial_timeout", b"ab"),
            ([(0.75, WIRE)], "length_only", WIRE),
            ([(0.751, WIRE)], "tail_timeout", WIRE),
            ([(0, WIRE[:-1]), (1, WIRE[-1:])], "tail_timeout", WIRE),
            ([(0, WIRE), (0.25, b"x")], "extra_bytes", WIRE+b"x"),
            ([(0.125, WIRE+b"x"), (0.25, b"yz")], "extra_bytes", WIRE+b"xyz"),
        ]:
            with self.subTest(status=status):
                link, out = FakeSerial(*events), io.BytesIO()
                link.open()
                result = witness.collect(link, out, 1, 0.25, lambda: link.now)
                self.assertEqual((result, out.getvalue()), (status, observed))
                self.assertLessEqual(link.now, 1)

    def test_only_explicit_listen(self):
        serial = Mock()
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, {"serial": serial}):
            path = str(Path(tmp)/"tap.bin")
            for args in ([], ["listen"], ["listen", "--port", "fake", "--baud", "1000000"],
                         ["listen", "--port", "fake", "--out", path],
                         ["listen", "--baud", "1000000", "--out", path]):
                with self.assertRaises(SystemExit):
                    cli(*args)
            base = ("listen", "--port", "fake", "--baud", "1000000", "--out", path)
            for options in (("--timeout", "nan"), ("--timeout", "inf"), ("--quiet", "0"),
                            ("--timeout", "0.5", "--quiet", "0.5")):
                self.assertEqual(cli(*base, *options)[0], 2)
            Path(path).write_bytes(b"protected")
            self.assertEqual(cli(*base)[0], 2)
            self.assertEqual(Path(path).read_bytes(), b"protected")
            serial.Serial.assert_not_called()

    def test_cli_read_only_and_preserves_partial_evidence(self):
        collect = witness.collect
        for data, error, status, code in [
            (WIRE, None, "length_only", 0),
            (WIRE+b"\0", None, "extra_bytes", 1),
            (WIRE[:42], None, "partial_timeout", 1),
            (b"abc", OSError("disconnected"), "io_error", 2),
        ]:
            link = FakeSerial((0, data))
            if error:
                link.events.append((0.1, error))
            serial = Mock()
            serial.Serial.return_value = link
            with TemporaryDirectory() as tmp, patch.dict(sys.modules, {"serial": serial}), \
                    patch.object(witness, "collect", lambda *a: collect(*a, clock=lambda: link.now)):
                path = Path(tmp)/"tap.bin"
                rc, report, err = cli("listen", "--port", "fake", "--baud", "1000000",
                                      "--out", str(path), "--timeout", "1")
                self.assertIn("READY", err)
                self.assertEqual((rc, report["status"]), (code, status))
                self.assertEqual(report["observed_bytes"], len(data))
                self.assertEqual(path.read_bytes(), data)
                self.assertFalse(link.is_open or link.dtr or link.rts)
                self.assertEqual(link.port, "fake")
                self.assertEqual(serial.Serial.call_args.kwargs["baudrate"], 1000000)


if __name__ == "__main__":
    unittest.main()
