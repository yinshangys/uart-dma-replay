"""Offline reference, partial writes and .NET memory-sink tests. No real ports."""
import io
import os
import struct
import sys
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch, MagicMock

from bench.f103.external import stream


class SimulatedTimeout(Exception):
    pass


def fake_driver():
    serial = types.SimpleNamespace(Serial=MagicMock(), SerialTimeoutException=SimulatedTimeout)
    device = serial.Serial.return_value
    device.out_waiting = 0
    return serial, device


class ExternalTests(unittest.TestCase):
    def test_reference_and_independent_frame_decode(self):
        expected = dict(nbytes=32768, frames=1024,
                        sha256="26cc2c18a5cf5604926a73f295fef9f23a7151d04ca9096de5cc3e92b2e4ba81")
        self.assertEqual(stream.reference(), expected)
        data = stream.make_stream(1048576)
        self.assertEqual(len(data), 1048576)
        self.assertEqual(data.count(b"\x00"), 32768)
        for seq in (0, 1, 127, 255, 256, 1023, 32767):
            chunk = data[32*seq:32*(seq+1)]
            self.assertEqual(chunk[-1], 0)
            pos, raw = 0, bytearray()
            while pos < 31:
                n = chunk[pos]
                self.assertGreater(n, 0)
                raw.extend(chunk[pos+1:pos+n])
                pos += n
                if pos < 31:
                    raw.append(0)
            self.assertEqual(pos, 31)
            self.assertEqual(raw[:4], struct.pack("<BHB", 0xa5, seq, 24))
            self.assertEqual(raw[4:-2], bytes((19*seq+73*j) % 11 for j in range(24)))
            crc = 0xffff
            for byte in raw[:-2]:
                crc ^= byte << 8
                for _ in range(8):
                    crc = ((crc << 1) ^ (0x1021 if crc & 0x8000 else 0)) & 0xffff
            self.assertEqual(raw[-2:], struct.pack("<H", crc))

    def test_reject_before_open(self):
        serial, _ = fake_driver()
        with patch.dict(sys.modules, {"serial": serial}), patch.object(stream, "_write_windows") as ps:
            for port in ("COM1", "com1", "COM01", "COM0", "COM1 ", "COM2:", "", None,
                         "COM2\n", "COM2|COM3", r"\\.\COM1", "/dev/ttyS0", "loop://"):
                with self.subTest(port=port), self.assertRaises(ValueError):
                    stream.send(port)
            for n in (True, 0, 3968, 4097, 1048704, 4096.0):
                with self.subTest(n=n), self.assertRaises(ValueError):
                    stream.send("COM5", nbytes=n)
            for b in (9600, 115200.0, True, "250000", 921600):
                with self.subTest(b=b), self.assertRaises(ValueError):
                    stream.send("COM5", baud=b)
            with self.assertRaises(ValueError):
                stream.send("COM5", backend="guess")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(stream.main(["reference"]), 0)
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                stream.main(["send"])
            serial.Serial.assert_not_called()
            ps.assert_not_called()

    def test_split_writes_and_drain(self):
        serial, device = fake_driver()
        got = bytearray()

        def short_write(block):
            n = min(len(block), 2011)
            got.extend(block[:n])
            return n

        device.write.side_effect = short_write
        with patch.dict(sys.modules, {"serial": serial}):
            report = stream.send("com11", 500000, 65536)
        self.assertEqual(bytes(got), stream.make_stream(65536))
        self.assertEqual(report["written"], 65536)
        self.assertEqual(report["port"], "COM11")
        self.assertEqual(report["backend"], "pyserial")
        self.assertTrue(report["host_complete"])
        self.assertFalse(report["board_verified"])
        self.assertEqual(report["sha256"], stream.reference(65536)["sha256"])
        self.assertEqual((device.dtr, device.rts), (False, False))
        self.assertEqual(device.port, "COM11")
        device.open.assert_called_once()
        device.read.assert_not_called()
        device.close.assert_called_once()

    def test_no_success_or_backend_retry_on_failure(self):
        for bad in (0, None, -1, 4097, True, OSError("detached"), SimulatedTimeout()):
            serial, device = fake_driver()
            device.write.side_effect = [bad]
            with patch.dict(sys.modules, {"serial": serial}), patch.object(stream, "_write_windows") as ps:
                with self.subTest(result=bad), self.assertRaises((RuntimeError, TimeoutError)):
                    stream.send("COM7", 1000000, 4096)
                device.close.assert_called_once()
                ps.assert_not_called()
        serial, device = fake_driver()
        device.write.return_value = 4096
        device.out_waiting = 5
        with patch.dict(sys.modules, {"serial": serial}), \
                patch.object(stream.time, "monotonic", side_effect=[0, 0, 0, 6]), \
                self.assertRaises(TimeoutError):
            stream.send("COM7", 250000, 4096)
        device.close.assert_called_once()

    def test_cli_never_prints_a_success_receipt_on_failure(self):
        output = io.StringIO()
        with patch.object(stream, "send", side_effect=TimeoutError("timeout")), \
                redirect_stderr(io.StringIO()), redirect_stdout(output):
            self.assertEqual(stream.main(["send", "--port", "COM8"]), 2)
        self.assertEqual(output.getvalue(), "")

    @unittest.skipUnless(os.name == "nt", "Windows host backend")
    def test_powershell_memory_sink_binary_transport(self):
        # Replace the whole SerialPort constructor before spawning PowerShell.
        # A short first write would also be caught by the independent sink digest.
        sink = """
$link = [pscustomobject]@{
    Buffer=[System.IO.MemoryStream]::new()
    WriteTimeout=0
    BytesToWrite=0
}
$link | Add-Member -MemberType ScriptMethod -Name Open -Value {}
$link | Add-Member -MemberType ScriptMethod -Name Write -Value {
    param([byte[]]$block, [int]$start, [int]$length)
    $this.Buffer.Write($block,$start,$length)
}
$link | Add-Member -MemberType ScriptMethod -Name Dispose -Value {
    $hash = [System.Security.Cryptography.SHA256]::Create()
    $digest = [BitConverter]::ToString($hash.ComputeHash($this.Buffer.ToArray())).Replace('-','')
    if ($digest -ne $env:UDR_SHA256) { throw 'wrong sink digest' }
    $hash.Dispose()
    $this.Buffer.Dispose()
}
"""
        with patch.object(stream, "_PS_LINK", sink), patch.dict(sys.modules, {"serial": None}):
            self.assertNotIn("SerialPort]::new", stream._PS_INIT + stream._PS_LINK + stream._PS_TX)
            receipt = stream.send("COM72", 500000, 65536)
        self.assertTrue(receipt["host_complete"])
        self.assertFalse(receipt["board_verified"])
        self.assertEqual(receipt["written"], 65536)
        self.assertEqual(receipt["backend"], "powershell")

    @unittest.skipUnless(os.name == "nt", "Windows host backend")
    def test_powershell_deadline_and_receipt_failures(self):
        for failure, error in ((22, TimeoutError), (21, RuntimeError), (1, RuntimeError),
                               (0, RuntimeError)):
            result = types.SimpleNamespace(returncode=failure, stdout=b"short or damaged")
            with patch.object(stream.subprocess, "run", return_value=result), self.assertRaises(error):
                stream.send("COM72", 115200, 4096, backend="powershell")
        with patch.object(stream.subprocess, "run", side_effect=stream.subprocess.TimeoutExpired("ps", 5)), \
                self.assertRaises(TimeoutError):
            stream.send("COM72", 115200, 4096, backend="powershell")


if __name__ == "__main__":
    unittest.main()
