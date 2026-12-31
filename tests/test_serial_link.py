"""Framing and explicit TX tests. No network, hardware or pyserial required."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import serial_link as link


class FramingTests(unittest.TestCase):
    def test_reference(self):
        burst = link.make_stream()
        self.assertEqual(len(burst), 1066)
        self.assertEqual(hashlib.sha256(burst).hexdigest(),
                         "67e6ab8cb3f61483802eec9d69bd30934b534b57bbb1b32cca565c18f7897e5a")
        self.assertEqual(burst.count(b"\0"), 26)
        self.assertTrue(link.audit_stream(burst)["ok"])
        for i in range(26):
            frame = burst[i*41:(i+1)*41]
            self.assertEqual(frame[-1], 0)
            seq, payload = link.decode_frame(frame[:-1])
            self.assertEqual(seq, i)
            self.assertEqual(payload, bytes((19 + 73*j + 31*i) % 256 for j in range(33)))

    def test_high_sequence_byte(self):
        packet = bytes.fromhex(
            "02a52601211a63acf53e87d01962abf43d86cf1861aaf33c85ce1760a9f23b84cd165fa8f13abee9")
        seq, payload = link.decode_frame(packet)
        self.assertEqual((seq, payload[0]), (256, 26))

    def test_malformed_frames(self):
        good = link.make_stream()[:40]
        for packet in (b"", good[:-1], good + b"\0", b"\0" + good[1:],
                       b"\xff" + good[1:], b"\x02\x01" + good[2:]):
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                link.decode_frame(packet)

    def test_good_crc_wrong_payload(self):
        # Recompute CRC with a bitwise implementation independent of crc_hqx.
        packet = bytearray(link.make_stream()[:40])
        packet[5] ^= 1
        crc = 0xFFFF
        for byte in b"\xa5\0\0" + packet[4:-2]:
            crc ^= byte << 8
            for _ in range(8):
                crc = ((crc << 1) ^ (0x1021 if crc & 0x8000 else 0)) & 0xFFFF
        packet[-2:] = crc.to_bytes(2, "little")
        with self.assertRaisesRegex(ValueError, "payload"):
            link.decode_frame(packet)

    def test_fault_recovery(self):
        for fault, length, missing, reason in [
            ("crc", 1066, [12], "CRC"), ("delimiter", 1065, [12, 13], "encoded length")
        ]:
            report = link.audit_stream(link.make_stream(fault))
            self.assertFalse(report["ok"])
            self.assertEqual(report["bytes"], length)
            self.assertEqual(report["missing"], missing)
            self.assertEqual(report["valid_frames"], 26 - len(missing))
            self.assertEqual(report["sequences"][-1], 25)
            self.assertEqual(report["errors"][0]["error"], reason)
            self.assertEqual(report["errors"][0]["offset"], 492)
        tail = link.audit_stream(link.make_stream("delimiter", 25))
        self.assertEqual(tail["missing"], [25])
        self.assertEqual(tail["errors"][0]["error"], "missing final delimiter")

    def test_whole_stream_integrity(self):
        data = link.make_stream()
        for bad in (b"", data[:-1], data[41:], data + b"\0", data + data,
                    data[:41] + data[:-41], data[41:82] + data[:41] + data[82:]):
            self.assertFalse(link.audit_stream(bad)["ok"])


class CommandTests(unittest.TestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = link.main(list(args))
        return code, json.loads(out.getvalue()) if out.getvalue() else None

    def test_offline_only(self):
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, {"serial": None}):
            path = str(Path(tmp) / "reference.bin")
            self.assertEqual(self.run_cli("generate", path)[1]["generated_bytes"], 1066)
            self.assertEqual(self.run_cli("generate", path, "--fault", "crc")[0], 2)
            self.assertEqual(self.run_cli("audit", path)[0], 0)
            path = str(Path(tmp) / "fault.bin")
            self.assertEqual(self.run_cli("generate", path, "--fault", "crc", "--frame", "0")[0], 0)
            self.assertEqual(self.run_cli("audit", path)[0], 1)
            self.assertEqual(self.run_cli("send", "--port", "fake", "--baud", "115200"), (2, None))

    def test_require_explicit_port_and_rate(self):
        serial = MagicMock()
        with patch.dict(sys.modules, {"serial": serial}):
            for args in ([], ["send"], ["send", "--baud", "9600"], ["send", "--port", "fake"]):
                with self.assertRaises(SystemExit):
                    self.run_cli(*args)
            for port, baud, frame in (("", "9600", "0"), ("fake", "0", "1"), ("fake", "9600", "26")):
                self.assertEqual(self.run_cli("send", "--port", port, "--baud", baud,
                                              "--frame", frame), (2, None))
            serial.Serial.assert_not_called()

    def test_short_write_and_tx_only(self):
        serial = MagicMock()
        port = serial.Serial.return_value.__enter__.return_value
        port.write.side_effect = [73, 992]
        with patch.dict(sys.modules, {"serial": serial}):
            code, report = self.run_cli("send", "--port", "fake", "--baud", "115200",
                                        "--fault", "delimiter")
        self.assertEqual((code, report["host_written_bytes"]), (0, 1065))
        self.assertFalse(report["receiver_verified"])
        options = serial.Serial.call_args.kwargs
        self.assertEqual((options["port"], options["baudrate"]), ("fake", 115200))
        data = link.make_stream("delimiter")
        self.assertEqual([call.args[0] for call in port.write.call_args_list], [data, data[73:]])
        port.flush.assert_called_once_with()
        port.read.assert_not_called()
        serial.Serial.return_value.__exit__.assert_called_once()

    def test_no_success_report_on_io_error(self):
        for count, flush_error in [(0, None), (None, None), (1066, OSError("disconnected"))]:
            serial = MagicMock()
            port = serial.Serial.return_value.__enter__.return_value
            port.write.return_value = count
            port.flush.side_effect = flush_error
            with patch.dict(sys.modules, {"serial": serial}):
                self.assertEqual(self.run_cli("send", "--port", "fake", "--baud", "9600"), (2, None))
            serial.Serial.return_value.__exit__.assert_called_once()


if __name__ == "__main__":
    unittest.main()
