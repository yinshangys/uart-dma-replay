"""UDRP performance records: real samples, aggregation and repaired-checksum edits."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from statistics import median
from struct import pack_into
import unittest

from bench import perf_decode as perf
from bench.dump import checksum
from serial_link import make_stream


class PerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.captures = {b: (perf.ARCHIVE/f"{b}.bin").read_bytes() for b in perf.RATES}
        cls.sample = cls.captures[1000000]
        cls.rows = [r for b, raw in cls.captures.items() for r in perf.decode(raw, b)]

    def test_sweeps_and_units(self):
        self.assertEqual(len(self.rows), len(perf.RATES)*15)
        for row in self.rows:
            raw = self.captures[row["baud"]]
            start = 128 + row["trial"]*6400
            m = perf.META.unpack_from(raw, start)
            rx = raw[start+1228:start+1228+row["rx_bytes"]]
            self.assertEqual(raw[start+160:start+1226], make_stream())
            self.assertEqual(row["exact"], rx == make_stream())
            self.assertEqual(row["rx_bytes"] + row["missing_bytes"], 1066)
            self.assertEqual(row["elapsed_us"], (m[6]-m[5])/16)
            self.assertEqual(row["irq_max_us"], m[10]/16)
            self.assertAlmostEqual(row["irq_pct"], 100*m[9]/(m[6]-m[5]), places=5)
            self.assertAlmostEqual(row["goodput_Bps"],
                                   row["valid_frames"]*33*1e6/row["elapsed_us"], places=2)
            self.assertTrue(0 <= row["cpu_pct"] <= 100)
            if row["mode"] == "poll":
                self.assertEqual((row["cpu_pct"], row["irq_count"]), (100, 0))
            if row["mode"] == "framed":
                self.assertLessEqual(row["app_frames"], row["valid_frames"])
            else:
                self.assertIsNone(row["app_frames"])

    def test_summaries(self):
        summary = perf.summarize(self.rows)
        self.assertEqual(summary, perf.summarize(reversed(self.rows)))
        self.assertEqual(len(summary), 5*len(perf.RATES))
        for row in summary:
            batch = [r for r in self.rows if r["mode"] == row["mode"] and r["baud"] == row["baud"]]
            self.assertEqual(len(batch), 3)
            self.assertEqual(row["exact"], sum(r["exact"] for r in batch))
            self.assertEqual(row["tx_bytes"], 3198)
            self.assertEqual(row["irq_max_us"], max(r["irq_max_us"] for r in batch))
            self.assertEqual(row["cpu_pct"], median(r["cpu_pct"] for r in batch))
            self.assertEqual(row["valid_frames"], sum(r["valid_frames"] for r in batch))
            self.assertLessEqual(row["cpu_pct_min"], row["cpu_pct"])
            self.assertLessEqual(row["cpu_pct"], row["cpu_pct_max"])
        for bad in ([], self.rows[:-1], self.rows+[self.rows[0]], self.rows[1:]+[self.rows[1]]):
            with self.assertRaises(ValueError):
                perf.summarize(bad)

    def test_host_frame_count_is_in_order_and_complete(self):
        tx = make_stream()
        self.assertEqual(perf._sequences(tx), list(range(26)))
        self.assertEqual(perf._sequences(tx[:41]*2 + tx), list(range(26)))
        self.assertEqual(perf._sequences(tx[41:82]+tx[:41]), [1])
        self.assertEqual(perf._sequences(tx[:-1]), list(range(25)))
        self.assertEqual(perf._sequences(make_stream("crc", 0)), list(range(1, 26)))
        self.assertEqual(perf._sequences(make_stream("delimiter", 0)), list(range(2, 26)))

    def test_observed_deletions_without_extrapolating_to_other_boards(self):
        faults = [r for r in self.rows if not r["exact"]]
        self.assertEqual([r["trial"] for r in faults], [1, 6, 10, 11])
        for r in faults:
            self.assertEqual((r["baud"], r["uart_errors"], r["timeout"]), (1000000, 8, 0))
            offsets = [int(x) for x in r["deletion_offsets"].split()]
            expected = list(range(71, 1000, 100)) if r["mode"] == "poll" else [1, 5]
            self.assertEqual(offsets, expected)
            self.assertEqual(r["ore_count"], len(offsets))
            self.assertEqual(r["first_diff"], offsets[0])
            start = 128 + r["trial"]*6400 + 1228
            rx = self.sample[start:start+r["rx_bytes"]]
            self.assertEqual(bytes(v for i, v in enumerate(make_stream()) if i not in offsets), rx)
        self.assertIsNone(perf._offsets(b"\\x00"))
        self.assertIsNone(perf._offsets(b"\\xff"*1066))
        self.assertIsNone(perf._offsets(make_stream()))

    def test_byte_difference_is_not_a_verified_reception(self):
        raw = bytearray(self.sample)
        raw[128+1228+20] ^= 1
        pack_into("<I", raw, 48, checksum(raw[128:]))
        t = perf.decode(raw)[0]
        self.assertFalse(t["exact"])
        self.assertEqual((t["first_diff"], t["missing_bytes"], t["valid_frames"]), (20, 0, 25))
        self.assertIsNone(t["deletion_offsets"])

    def test_bad_headers_and_checksum(self):
        for offset in (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 64, 88, 104, 108, 112,
                       124, 128+1228):
            changed = bytearray(self.sample)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                perf.decode(changed)
        with self.assertRaises(ValueError):
            perf.decode(self.sample[:-1])
        with self.assertRaises(ValueError):
            perf.decode(self.sample, 115200)

    def test_rehashed_impossible_records(self):
        edits = {
            0: [0, 4, 8, 12, 20+3, 24+3, 28, 32, 36, 40, 44, 48, 52, 56, 60, 72, 76, 80,
                84, 88, 92, 96+2, 100, 104, 108, 112, 116, 120, 124, 136, 140, 148, 152, 156,
                160, 1227, 2295, 2296, 4536, 6399],
            1: [32, 36, 40, 44, 2296],
            2: [48, 56, 104, 112, 2296],
            3: [60+2, 136, 148],
            4: [80, 84, 88, 152, 4536, 4538, 4539],
        }
        for trial, offsets in edits.items():
            for offset in offsets:
                changed = bytearray(self.sample)
                changed[128+6400*trial+offset] ^= 1
                pack_into("<I", changed, 48, checksum(changed[128:]))
                with self.subTest(trial=trial, offset=offset), self.assertRaises(ValueError):
                    perf.decode(changed)

    def test_cli(self):
        with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
            self.assertEqual(perf.main([]), 0)
            self.assertEqual(perf.main([str(perf.ARCHIVE/"1000000.bin")]), 0)
            self.assertEqual(perf.main([str(perf.ARCHIVE/"absent.bin")]), 1)
        self.assertIn("Validated 15 trial records.", output.getvalue())


if __name__ == "__main__":
    unittest.main()
