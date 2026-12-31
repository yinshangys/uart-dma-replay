"""Continuous-TX ORE evidence, including the pre-drain end-timestamp regression."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from statistics import median
from struct import pack_into, unpack_from
import unittest

from bench import live_decode as audit
from bench.dump import checksum
from serial_link import make_stream


class ContinuousTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = {b: (audit.ARCHIVE/f"{b}.bin").read_bytes() for b in audit.RATES}
        cls.rows = [r for baud, report in cls.reports.items() for r in audit.decode(report, baud)]
        cls.raw = cls.reports[1000000]

    def test_complete_matrix(self):
        self.assertEqual([(r["baud"], r["trial"]) for r in self.rows],
                         [(b, j) for b in (115200, 460800, 1000000) for j in range(48)])
        self.assertEqual(Counter(len(r["incidents"]) for r in self.rows), {0: 48, 1: 48, 2: 48})
        self.assertEqual([sum(r[k] for r in self.rows) for k in (
            "tx", "rx", "packets", "restarts", "markers", "retries", "irq", "pops")],
            [153504, 152640, 3591, 144, 144, 0, 2304, 2448])
        self.assertEqual(sum(r["packets"] == 26 for r in self.rows), 48)

    def test_rebuild_stream_from_wire_intervals(self):
        wire = make_stream()
        for r in self.rows:
            gaps = r["incidents"]
            lo = 0
            expected = bytearray()
            retained = []
            for e in gaps:
                stop = e["gap_start"]
                self.assertGreater(stop, lo)
                expected.extend(wire[lo:stop])
                self.assertEqual(len(expected), e["admitted_before"])
                retained.extend(range(lo//41 + int(lo > 0), stop//41))
                lo = e["gap_end"]
                self.assertEqual(e["lost_bytes"], lo-stop)
                self.assertEqual((e["first"], e["resume"]), (stop//41, lo//41+1))
            expected.extend(wire[lo:])
            retained.extend(range(lo//41 + int(lo > 0), 26))
            data = self.reports[r["baud"]]
            base = 128+2000*r["trial"]
            self.assertEqual(data[base+256:base+256+r["rx"]], expected)
            actual = [unpack_from("<I", data, base+1328+12*j)[0] for j in range(r["packets"])]
            self.assertEqual(retained, actual)

    def test_ore_timing_and_hardware_status(self):
        fast = []
        for r in self.rows:
            previous = 0
            for e in r["incidents"]:
                self.assertEqual((e["kind"], e["source"]), ("ORE", "register"))
                self.assertEqual((e["sr"] & 0x2f, e["ndtr"], e["attempts"]), (0x28, 128, 1))
                self.assertEqual(e["after"] & 15, 0)
                self.assertTrue(e["startleft"] > e["oreleft"] >= e["armleft"] > 0)
                self.assertTrue(previous < e["trigger_us"] < e["observed_us"] < e["armed_us"]
                                < e["resume_us"] < r["elapsed_us"])
                self.assertEqual(e["rearm_us"], e["armed_us"]-e["observed_us"])
                self.assertEqual(e["latency_us"], e["resume_us"]-e["observed_us"])
                self.assertEqual(e["lost_bytes"], {115200: 2, 460800: 5, 1000000: 11}[r["baud"]])
                if r["baud"] == 1000000:
                    fast.append(e)
                previous = e["resume_us"]
        self.assertEqual(Counter(e["resume"]-e["first"] for e in fast), {1: 39, 2: 9})
        self.assertEqual(Counter(e["backlog"] for e in fast), {1: 20, 2: 28})
        self.assertEqual(Counter(e["backlog"] for r in self.rows for e in r["incidents"]),
                         {1: 55, 2: 89})
        delays = [e["latency_us"] for e in fast]
        self.assertEqual((min(delays), median(delays), max(delays)), (1023.5, 1254.8125, 1510.5625))
        self.assertEqual(median(e["rearm_us"] for e in fast), 18.3125)

    def test_header_and_truncation(self):
        for field in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 16, 17, 18, 19, 20,
                      21, 22, 23, 25, 26, 27, 28, 30, 31):
            data = bytearray(self.raw)
            data[field*4] ^= 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit.decode(data)
        for bad in (self.raw[:-1], self.raw+bytes(1), self.raw[:-1]+bytes([1])):
            with self.assertRaises(ValueError):
                audit.decode(bad)
        with self.assertRaises(ValueError):
            audit.decode(self.raw, 115200)

    def test_reject_end_timestamp_before_final_delivery(self):
        # A task notification alone does not prove that the consumer has run.
        # Reproduce a premature end while keeping its cycle total consistent.
        data = bytearray(self.raw)
        start = unpack_from("<I", data, 128+8)[0]
        last = unpack_from("<I", data, 128+1324+25*12)[0]
        pack_into("<I", data, 128+12, last-1)
        pack_into("<I", data, 128+120, last-1-start)
        pack_into("<I", data, 48, checksum(data[128:]))
        with self.assertRaisesRegex(ValueError, "packet time or order"):
            audit.decode(data)

    def test_repaired_checksum_edits(self):
        positions = [4*k for k in (0, 1, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16,
                                    18, 19, 20, 21, 22, 23, 26, 27, 28, 29, 30, 31)]
        for index in range(2):
            for k in range(16):
                # A few time or TXLEFT units of jitter may be physically valid.
                delta = 2 if k in (3, 4, 7) else 1 if k in (10, 11, 12) else 0
                positions.append(128+64*index+4*k+delta)
        positions.extend((256, 300, 1323, 1324+2, 1324+4, 1324+8, 1999))
        for offset in positions:
            data = bytearray(self.raw)
            data[128+2*2000+offset] ^= 1
            pack_into("<I", data, 48, checksum(data[128:]))
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                audit.decode(data)

    def test_command_line(self):
        with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
            self.assertEqual(audit.main([]), 0)
            self.assertEqual(audit.main([str(audit.ARCHIVE/"1000000.bin")]), 0)
            self.assertEqual(audit.main([str(audit.ARCHIVE/"absent.bin")]), 1)
        self.assertIn("Validated 144 trials, 144 incidents", output.getvalue())


if __name__ == "__main__":
    unittest.main()
