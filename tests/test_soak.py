"""Continuous-run evidence, with mutations independent of the manifest."""
from pathlib import Path
from struct import pack_into, unpack_from
import unittest

from bench.dump import checksum
from bench.soak_decode import decode


SOURCE = Path(__file__).resolve().parents[1] / "bench" / "rtos" / "soak" / "1000000.bin"
FIRST = 128 + 41984
END = FIRST + 256*64


class ContinuousTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = SOURCE.read_bytes()

    def edit(self, *words):
        """Repair the payload FNV so tests exercise the semantic checks."""
        buf = bytearray(self.data)
        for base, index, value in words:
            pack_into("<I", buf, base+4*index, value)
        pack_into("<I", buf, 48, checksum(buf[128:]))
        return bytes(buf)

    def test_repeated_vector(self):
        rows = decode(self.data)
        self.assertEqual([r["period"] for r in rows], list(range(256)))
        self.assertEqual([sum(r[key] for r in rows) for key in
                          ("bytes", "frames", "rejected_blocks", "recovered", "byte_mismatches")],
                         [10747904, 260864, 1024, 768, 0])
        self.assertEqual({(r["raw_hash"], r["frame_hash"]) for r in rows},
                         {(0x5a20df75, 0x6da2b626)})
        self.assertTrue(all(r["path"] == "soak" for r in rows))
        self.assertEqual(sum(r["guard_bytes"] for r in rows[:-1]), 0)
        self.assertEqual(rows[-1]["guard_bytes"], 74)
        self.assertAlmostEqual(sum(r["elapsed_us"] for r in rows), rows[-1]["elapsed_total_us"])

    def test_port_and_partial_reports_rejected(self):
        with self.assertRaises(ValueError):
            decode(self.data, kind="port")
        with self.assertRaises(ValueError):
            decode(self.data, expected_baud=500000)
        with self.assertRaises(ValueError):
            decode(self.data[:-1])
        with self.assertRaises(ValueError):
            decode(self.edit((0, 3, 255)))

    def test_read_and_irq_bounds(self):
        # Prior checks on monotone totals alone admitted impossible pop sizes.
        for word in ((FIRST, 10, 1), (END-64, 10, 167281), (FIRST+31*64, 10, 20995),
                     (FIRST, 11, 63), (FIRST, 9, 654)):
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, "IRQ or queue progress"):
                decode(self.edit(word))

    def test_noise_overrun_or_reserved_bits(self):
        for base, index in ((FIRST, 15), (END-64, 15), (END, 13)):
            for bit in (2, 3, 10, 31):
                with self.subTest(base=base, bit=bit), self.assertRaises(ValueError):
                    decode(self.edit((base, index, 1 << bit)))

    def test_retirement_and_boundary_phase(self):
        # Keep a single not-yet-serviced HT at guard byte 74. The same
        # progress cannot instead produce a pending TC or two pending flags.
        full = 256*656
        pending = ((END-64, 9, full), (END, 10, full))
        self.assertEqual(len(decode(self.edit(*pending, (END, 6, 1 << 20)))), 256)
        for flags in (0, 1 << 21, 3 << 20):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                decode(self.edit(*pending, (END, 6, flags)))
        for word in ((END, 6, 1 << 21), (END, 8, 127), (END, 14, 0)):
            with self.subTest(word=word), self.assertRaises(ValueError):
                decode(self.edit(word))

    def test_rehashed_stream_changes(self):
        for base, index in ((128, 0), (FIRST, 4), (FIRST, 5), (FIRST, 7),
                            (FIRST, 8), (FIRST, 12), (END, 11), (END+64, 0)):
            original, = unpack_from("<I", self.data, base+4*index)
            with self.subTest(base=base, index=index), self.assertRaises(ValueError):
                decode(self.edit((base, index, original ^ 1)))


if __name__ == "__main__":
    unittest.main()
