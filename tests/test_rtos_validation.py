"""Exercise UDR1 semantics after recomputing the payload checksum in memory."""
from collections import Counter
from pathlib import Path
import struct
import unittest

from bench.dump import checksum
from bench.rtos.audit import audit
from bench.rtos_decode import decode


ROOT = Path(__file__).resolve().parents[1]/"bench"/"rtos"
HISTORY = 65160
FIFO = 128+1792                 # short trial 2, no load, 128 B FIFO
SIZING = 128+17*1792            # final trial, 736 frames of load
IRQ, READ = 1156, 1496


def word(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def edited(data, changes):
    result = bytearray(data)
    for offset, value in changes.items():
        struct.pack_into("<I", result, offset, value)
    struct.pack_into("<I", result, 48, checksum(result[128:]))
    return bytes(result)


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fast = (ROOT/"captures"/"1000000-r1.bin").read_bytes()
        cls.slow = (ROOT/"captures"/"115200-r1.bin").read_bytes()
        cls.large = (ROOT/"capacity"/"1000000-r1.bin").read_bytes()
        cls.soak = (ROOT/"captures"/"1000000-soak.bin").read_bytes()

    def reject(self, data, reason):
        for verify in (decode, audit):
            with self.subTest(verifier=verify.__module__), self.assertRaisesRegex(ValueError, reason):
                verify(data)

    def test_all_raw_records_including_controls_and_warmups(self):
        calls = Counter()
        trials = 0
        for folder in ("captures", "capacity"):
            for path in (ROOT/folder).glob("*.bin"):
                data = path.read_bytes()
                rows, segments = decode(data)
                baud, stats = audit(data)
                self.assertEqual((baud, stats["trials"], stats["long_runs"]),
                                 (rows[0]["baud"], len(rows), len(segments)))
                self.assertTrue(all(r["explained"] for r in rows))
                trials += len(rows)
                calls.update(s["calls"] for s in segments)
        self.assertEqual(trials, 342)
        self.assertEqual(calls, {253: 524, 254: 6})

    def test_long_bounds_apply_before_the_retained_last_block(self):
        self.assertEqual(struct.unpack_from("<4I", self.soak, HISTORY), (16387, 257, 253, 320))
        for field, value, reason in ((2, 1, "pop count"), (2, 51, "pop count"),
                                     (3, 513, "counts|peak"), (4, 1, "conservation"),
                                     (0, 16386, "conservation")):
            with self.subTest(field=field, value=value):
                self.reject(edited(self.soak, {HISTORY+field*4: value}), reason)

    def test_consistent_long_loss_is_an_exportable_failure(self):
        changes = {HISTORY: 16323, HISTORY+16: 64}
        self.reject(edited(self.soak, changes), "mismatch count")
        changes[HISTORY+20] = 64
        data = edited(self.soak, changes)
        segment = decode(data)[1][0]
        self.assertEqual((segment["rx"], segment["dropped"], segment["errors"]), (16323, 64, 64))
        with self.assertRaisesRegex(ValueError, "lost or changed bytes"):
            audit(data)

    def test_two_pops_preserve_totals_but_violate_release_order(self):
        pos = FIFO+READ+8
        self.assertEqual((word(self.fast, pos), word(self.fast, pos+12)), (64, 64))
        for first in (128, 63):
            with self.subTest(first=first):
                self.reject(edited(self.fast, {pos: first, pos+12: 128-first}), "release order")

    def test_cannot_pop_zero_with_an_already_published_block(self):
        # Depth and releases now permit 0 + 128. The first task still had
        # a complete 64 B push available when it sampled the queue.
        data = edited(self.fast, {FIFO+READ+8: 0, FIFO+READ+20: 128,
                                  FIFO+IRQ+20+16: 128 << 16 | 64, FIFO+11*4: 128})
        self.reject(data, "read snapshot")

    def test_interrupt_before_snapshot_then_another_during_copy(self):
        # Move the task timestamp just ahead of IRQ 13. Its push is visible
        # at the snapshot, and IRQ 14 still sees the old consumer position.
        stamp = word(self.large, SIZING+IRQ+12*20)-20
        r = SIZING+READ
        data = edited(self.large, {SIZING+28*4: stamp, r: stamp, r+4: 12 << 16 | 64,
                                   r+8: 832, r+20: 64})
        row = decode(data)[0][-1]
        self.assertEqual((row["peak"], row["explained"]), (896, True))
        audit(data)
        # No push ever made exactly 833 bytes available.
        self.reject(edited(data, {r+8: 833, r+20: 63}), "read snapshot")

    def test_signal_totals_do_not_prove_notification_order(self):
        for trial in (128, FIFO):
            first = trial+READ+4
            last = first+15*12
            data = edited(self.fast, {first: word(self.fast, first)+65536,
                                      last: word(self.fast, last)-65536})
            self.reject(data, "notification order")
        # The first blocking take must include all IRQs during the load.
        r = SIZING+READ+4
        self.reject(edited(self.large, {r: word(self.large, r)-65536,
                                        r+12: word(self.large, r+12)+65536}), "notification order")

    def test_notification_lap_lost_after_first_read(self):
        # Combine the next three takes. Task NDTR is unchanged after losing
        # one lap, but the lost bytes follow the 69 already delivered.
        a, r = 128, 128+READ
        data = bytearray(self.fast)
        self.assertEqual(word(data, r+8), 69)
        data[r+12:r+16*12] = data[r+36:r+16*12] + bytes(24)
        tx = data[a+128:a+128+1027]
        changes = {a+3*4: 899, a+5*4: 14, r+16: word(data, r+16)+2*65536}
        for offset in (69, 0):
            data[a+128:a+128+1027] = tx[:offset]+tx[offset+128:]+bytes(128)
            changes.update({a+19*4: 1027-offset, a+20*4: offset})
            sample = edited(data, changes)
            self.assertEqual(decode(sample)[0][0]["explained"], offset == 69)
            if offset == 69:
                audit(sample)
            else:
                with self.assertRaisesRegex(ValueError, "RX byte sequence"):
                    audit(sample)

    def test_tail_rejects_early_ndtr_and_allows_delayed_cleanup(self):
        r = FIFO+READ+15*12
        self.assertEqual(word(self.slow, r+4), 65536+127)
        self.reject(edited(self.slow, {r+4: 65536+125}), "early tail sample")
        # NDTR may reach 125 shortly before IDLE. A later task can also
        # wake well after IDLE without changing this final DMA position.
        start = word(self.slow, FIFO+6*4)
        late = word(self.slow, FIFO+27*4)+9000
        data = edited(self.slow, {r: start+1028*1390, r+4: 65536+125,
                                  r+12: late, FIFO+27*4: late})
        decode(data)
        audit(data)
        # The nonblocking cleanup take can collect the IDLE notification.
        data = edited(self.fast, {r+4: 65536+125})
        decode(data)
        audit(data)

    def test_unexplained_bytes_with_consistent_firmware_comparison(self):
        out = FIFO+128
        data = edited(self.fast, {out: word(self.fast, out)^1, FIFO+19*4: 1, FIFO+20*4: 0})
        row = decode(data)[0][1]
        self.assertFalse(row["explained"])
        self.assertEqual(row["first_diff"], 0)
        with self.assertRaisesRegex(ValueError, "RX byte sequence"):
            audit(data)
