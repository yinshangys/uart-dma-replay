"""Replay board stimuli in the host C adapter, including counterfactual inputs."""
import unittest

from bench.f103.cube.cases import HOLDS
from bench.f103.cube.check import DATA, HEAD, check_case
from bench.f103.cube.native_hold import run
from bench.f103.idle.check import _fnv
from bench.f103.idle.vectors import frame

HOLD = [(160, "HT", 64), (160, "IDLE", 32), (160, "TC", 128),
        (192, "HT", 64), (256, "TC", 128), (256, "IDLE", 128)]


class NativeHold(unittest.TestCase):
    def test_checked_board_reports(self):
        names = [name for name in HOLDS if name.startswith("checked-")]
        self.assertEqual(len(names), 6)
        for name in names:
            with self.subTest(case=name):
                folder = DATA/name
                check_case(folder)
                h = HEAD.unpack((folder/"report.bin").read_bytes())
                order = h[57] | (h[62] << 32)
                seq = [(order >> (4*i)) & 15 for i in range(h[41])]
                # Only callback kinds and delivery order were packed on board.
                # Per-callback write counts and chunks belong to the host model.
                codes = [(h[58] >> (4*i)) & 15 for i in range(sum(h[25:28]))]
                self.assertEqual([("", "HT", "TC", "IDLE")[x] for x in codes],
                                 [kind for _, kind, _ in HOLD])
                actual = run((folder/"wire.bin").read_bytes(), HOLD)
                self.assertEqual(actual, dict(admitted=h[32], refused=h[35], gaps=h[40],
                                              seq=seq, fnv=h[59], chunks=[0, 0, 0, 32, 64, 0]))

    def test_new_payload_and_crc(self):
        for damage in (False, True):
            wire = b"".join(frame(700+i, 24, damage and i == 6) for i in range(8))
            r = run(wire, HOLD)
            self.assertEqual(r["seq"], [707] if damage else [706, 707])
            self.assertEqual(r["fnv"], _fnv(wire[160:]))
            self.assertEqual(r["gaps"], 1)

    def test_same_stream_without_interrupt_hold(self):
        clean = [(64, "HT", 64), (128, "TC", 128), (160, "IDLE", 32)] + HOLD[3:]
        wire = b"".join(frame(i, 24) for i in range(8))
        self.assertEqual(run(wire, clean), dict(admitted=256, refused=0, gaps=0,
                                                seq=list(range(8)), fnv=_fnv(wire),
                                                chunks=[64, 64, 32, 32, 64, 0]))

    def test_bad_stimulus_or_impossible_event(self):
        wire = bytes(256)
        for events in ([], HOLD[:3], [(160, "HT", 32)]+HOLD[1:],
                       [(160, "HT", 64)]*2+HOLD[1:], [(160, "DMA", 64)]+HOLD[1:]):
            with self.subTest(events=events), self.assertRaises(ValueError):
                run(wire, events)
        with self.assertRaises(ValueError):
            run(wire[:-1], HOLD)
