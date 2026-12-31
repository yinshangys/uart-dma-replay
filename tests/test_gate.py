"""UDR2 regressions. Mutation tests recompute FNV to exercise semantic checks."""
from collections import Counter
from contextlib import redirect_stdout
import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gate
from bench.dump import checksum
from bench.gate_decode import decode
from bench.rtos.gate_audit import audit
from bench.rtos_decode import decode as decode_udr1
from ports.campaign import _model


class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = gate.archive()
        cls.data = (gate.DATA/"1000000-p0.bin").read_bytes()

    def test_frozen_matrix(self):
        self.assertEqual(Counter(r["outcome"] for r in self.rows),
                         Counter(exact=123, split=5, joined=34))
        self.assertEqual(len({(r["hold"], r["baud"], r["phase"]) for r in self.rows}), 162)
        for field, expected in (("rx",161382), ("tx",166374), ("dropped",0), ("lost_cursor",4992),
                                ("irq_count",2720), ("read_count",2529)):
            self.assertEqual(sum(r[field] for r in self.rows), expected)
        for r in self.rows:
            self.assertEqual(r["rx"]+r["lost_cursor"], 1027)
            self.assertEqual(r["first_diff"], 0 if r["lost_cursor"] else -1)

    def test_split_and_combined(self):
        r = decode(self.data)
        self.assertEqual([(x["hold"], x["flags"], x["ndtr"], x["first_bytes"], x["rx"])
                          for x in r[11:14]], [(63,1,1,127,1027), (63.25,1,128,0,899),
                                               (63.5,3,128,0,899)])
        self.assertEqual(r[12]["rx_hex"], r[11]["rx_hex"][256:])
        self.assertEqual(r[12]["irq_count"], 17)
        self.assertEqual(r[13]["irq_count"], 16)

    def test_fresh_checksum_bad_evidence(self):
        a = 128+12*1792
        # Entire fields, including the peripheral snapshot and a task read.
        for field in (a+20*4, a+1156+4, a+1156+8, a+1156+16,
                      a+1496+8, a+1712, a+1712+24, a+1712+40, 32384, 48772):
            b = bytearray(self.data)
            b[field] ^= 1
            struct.pack_into("<I", b, 48, checksum(b[128:]))
            for fn in (audit, decode):
                with self.subTest(offset=field, path=fn.__name__), self.assertRaises(ValueError):
                    fn(bytes(b))

    def test_unexplained_output_fails_export(self):
        # A swapped byte can leave the on-board mismatch count unchanged
        # after a lap. Preserve the observation for diagnosis, but fail check.
        b = bytearray(self.data)
        b[128+12*1792+128] ^= 1
        struct.pack_into("<I", b, 48, checksum(b[128:]))
        rows = decode(bytes(b))
        self.assertEqual(rows[12]["outcome"], "copy_difference")
        with tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()):
            self.assertEqual(gate.export(rows, Path(d)), 1)
        with self.assertRaises(ValueError):
            audit(bytes(b))

    def test_run_identity(self):
        for wrong in (self.data[:-1], self.data + b"x",
                      (gate.rtos.DATA/"1000000-r1.bin").read_bytes()):
            with self.assertRaises(ValueError):
                decode(wrong)
        for options in ({"baud":115200}, {"phase":1}):
            with self.assertRaises(ValueError):
                decode(self.data, **options)
        with self.assertRaises(ValueError):
            decode_udr1(self.data)

    def test_check_and_single_record(self):
        with tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()):
            out = Path(d)
            self.assertEqual(gate.export(self.rows+gate.archive(gate.MONITOR, monitor=True), out), 0)
            self.assertEqual((out/"gate.html").read_bytes(), (gate.rtos.ROOT/"gate.html").read_bytes())
            self.assertEqual(gate.main(["analyze",str(gate.DATA/"460800-p1.bin"),"--out",d]), 0)
            self.assertEqual(len((out/"trials.csv").read_bytes().splitlines()),19)

    def test_preview_no_hardware(self):
        with patch("subprocess.run") as run, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(gate.main(["capture","--target","f407","--baud","1000000",
                                        "--phase","0","--preview"]), 0)
            run.assert_not_called()
        plan = output.getvalue()
        self.assertIn("reset run", plan)
        self.assertIn("dump_image capture.bin 0x20008000 97928", plan)
        self.assertNotIn("flash", plan.lower())
        self.assertLess(plan.index("Unexpected MCU ID"), plan.index("reset halt"))

    def test_on_target_monitor(self):
        rows = gate.archive(gate.MONITOR, monitor=True)
        self.assertEqual(Counter(r["outcome"] for r in rows), Counter(exact=41, split=1, joined=12))
        self.assertEqual(Counter(r["baud"] for r in rows if r["alarm"]),
                         {230400:3, 500000:4, 921600:6})
        self.assertTrue(all(r["first_alarm"] == (1 if r["rx"] < r["tx"] else None) for r in rows))
        self.assertTrue(all(r["dropped"] == 0 for r in rows))

    def test_missing_checks_and_missed_alarms(self):
        original = (gate.MONITOR/"921600-p1.bin").read_bytes()
        base = 128+12*1792+1712
        for word, value in [(10, 1), (11, 2), (11, 65535)]:
            data = bytearray(original)
            struct.pack_into("<I", data, base+word*4, value)
            struct.pack_into("<I", data, 48, checksum(data[128:]))
            with self.subTest(field=word, value=value):
                if value == 65535:
                    # Consistent mask, wrong decision. Surface it in the results.
                    with tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()):
                        self.assertEqual(gate.export(decode(data), Path(d)), 1)
                else:
                    with self.assertRaises(ValueError):
                        decode(data)

    def test_historical_comparison_keeps_model(self):
        source = (gate.rtos.ROOT/"engine.py").read_text(encoding="utf8")
        old = (gate.rtos.ROOT/"ports/reference/engine-v0.5.txt").read_text(encoding="utf8")
        self.assertEqual(_model(source), _model(old))
        self.assertNotEqual(_model(source.replace("LIMIT = 65535", "LIMIT = 8")), _model(old))
