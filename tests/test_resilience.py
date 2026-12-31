"""Independent UDR4 replay, evidence validation and source classification."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from statistics import median
from struct import pack_into
import unittest

from bench import resilience_decode as audit
from bench.dump import checksum
from serial_link import make_stream


class ResilienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = {b: (audit.ARCHIVE/f"{b}.bin").read_bytes() for b in audit.RATES}
        cls.rows = [row for baud, data in cls.reports.items() for row in audit.decode(data, baud)]
        cls.raw = cls.reports[1000000]

    def test_matrix_and_restarts(self):
        self.assertEqual(audit.TX, make_stream())
        self.assertEqual([(r["baud"], r["trial"]) for r in self.rows],
                         [(b, i) for b in (115200, 460800, 1000000) for i in range(48)])
        self.assertEqual(Counter(len(r["incidents"]) for r in self.rows), {0: 18, 1: 90, 2: 36})
        for r in self.rows:
            faults = r["incidents"]
            self.assertEqual(r["packets"]+len(faults), 26)
            self.assertEqual(r["restarts"], len(faults))
            self.assertEqual(r["markers"], len(faults))
            self.assertEqual(r["pops"], r["irq"]+len(faults)+1)
            self.assertEqual(r["rx"]+sum(e["discarded"] for e in faults), 1066)
            self.assertEqual(r["retries"], sum(e["attempts"]-1 for e in faults))
        self.assertEqual([sum(r[k] for r in self.rows) for k in (
            "packets", "rx", "restarts", "retries", "irq", "pops")],
            [3582, 153342, 162, 36, 2237, 2543])

    def test_registers_vs_simulated_sources(self):
        events = [e for r in self.rows for e in r["incidents"]]
        self.assertEqual(Counter((e["source"], e["kind"]) for e in events),
                         {("register", "ORE"): 54, ("register", "FE"): 36,
                          ("silence", "TIMEOUT"): 18,
                          ("injected", "DMA"): 36, ("injected", "NE"): 18})
        for e in events:
            self.assertEqual(e["sr"] & 15, {"ORE": 8, "FE": 2}.get(e["kind"], 0))
            self.assertEqual((e["dma_status"], e["ndtr"], e["after"] & 15), (0, 128, 0))
            self.assertEqual(e["discarded"], 3 if e["kind"] == "ORE" else 0)
            if e["kind"] == "TIMEOUT":
                self.assertGreaterEqual(e["stimulus_us"], 5000)
            if e["kind"] == "ORE":
                self.assertEqual(e["dr"], make_stream()[e["split"]])

    def test_resumption_timestamps(self):
        latencies = []
        for r in self.rows:
            last = 0
            for e in r["incidents"]:
                self.assertEqual(e["seq"], e["split"]//41)
                self.assertEqual(e["resume"], e["seq"]+1)
                self.assertTrue(last < e["before_us"] < e["observed_us"] < e["armed_us"]
                                < e["resume_us"] < r["elapsed_us"])
                self.assertEqual(e["rearm_us"], e["armed_us"]-e["observed_us"])
                self.assertEqual(e["latency_us"], e["resume_us"]-e["observed_us"])
                if r["baud"] == 1000000:
                    latencies.append(e["latency_us"])
                last = e["resume_us"]
        self.assertEqual((min(latencies), median(latencies), max(latencies)),
                         (1143.125, 1184.0625, 1664.5))

    def test_bad_header_and_missing_checksum(self):
        for k in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 16, 17, 18, 19, 20, 21,
                  22, 23, 25, 26, 27, 28, 30, 31):
            data = bytearray(self.raw)
            data[4*k] ^= 1
            with self.subTest(field=k), self.assertRaises(ValueError):
                audit.decode(data)
        for bad in (self.raw[:-1], self.raw+b"\0", self.raw[:-1]+b"\1"):
            with self.assertRaises(ValueError):
                audit.decode(bad)
        with self.assertRaises(ValueError):
            audit.decode(self.raw, 115200)

    def assert_edit_rejected(self, trial, offset):
        data = bytearray(self.raw)
        data[128+2000*trial+offset] ^= 1
        pack_into("<I", data, 48, checksum(data[128:]))
        with self.subTest(trial=trial, offset=offset), self.assertRaises(ValueError):
            audit.decode(data)

    def test_repaired_fnv_cannot_mask_bad_registers_or_injection_schedule(self):
        # ORE, FE, DMA, NE, silence and the first of a two-incident retry pair.
        for trial in (1, 2, 3, 4, 5, 7):
            for field in (0, 1, 2, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15):
                self.assert_edit_rejected(trial, 128+4*field)
        for field in (3, 4, 7):
            self.assert_edit_rejected(7, 192+4*field+2)
        self.assert_edit_rejected(6, 192+4*15)

    def test_repaired_fnv_cannot_mask_missing_frames_or_bad_counters(self):
        for field in (0, 1, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
                      16, 18, 19, 20, 21, 22, 23, 26, 27, 28, 29, 30, 31):
            self.assert_edit_rejected(7, 4*field)
        # RX bytes, late or missing packet, packet order, digest, padding.
        for offset in (256, 256+1063, 1324+2, 1324+4, 1324+8, 1324+24*12, 1999):
            self.assert_edit_rejected(7, offset)
        self.assert_edit_rejected(0, 128)
        self.assert_edit_rejected(47, 2000)

    def test_command_line(self):
        with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
            self.assertEqual(audit.main([]), 0)
            self.assertEqual(audit.main([str(audit.ARCHIVE/"1000000.bin")]), 0)
            self.assertEqual(audit.main([str(audit.ARCHIVE/"absent.bin")]), 1)
        self.assertIn("Validated 144 trials, 162 incidents", output.getvalue())


if __name__ == "__main__":
    unittest.main()
