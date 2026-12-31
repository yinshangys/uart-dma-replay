"""Check the separate timing experiment without ever opening a serial port."""
import io
from contextlib import redirect_stdout
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from bench.f103.external import audit, page, stream, timing
from bench.f103.stream import capture


def synthesize(extra_bits, period):
    """Emit every individual sample using the transmitter's actual bytes."""
    prev, ticks, stamps = 1, 65400, []
    for octet in stream.make_stream(4096):
        bits = [0] + [(octet >> bit) & 1 for bit in range(8)] + [1] * (1+extra_bits)
        for level in bits:
            if prev and not level:
                stamps.append(ticks)
                if len(stamps) == 144:
                    return [s % 65536 for s in stamps], stamps[-1]-stamps[0]
            prev = level
            ticks += period


class EdgeTests(unittest.TestCase):
    def test_known_pacing_and_timer_wrap(self):
        for gap, rate, ticks in [(0, 115200, 556), (1, 1000000, 64), (2, 500000, 128)]:
            stamps, span = synthesize(gap, ticks)
            row = timing.analyze(stamps, rate, span)
            self.assertEqual(row["gap_bits"], gap)
            self.assertEqual(row["ticks_per_byte"], (10+gap)*ticks)
            self.assertEqual(row["byte_count"], 60)
            self.assertEqual(row["near_eleven"], 60 if gap == 1 else 0)
            with self.assertRaisesRegex(ValueError, "timer wrap"):
                timing.analyze(stamps, rate, span+65536)

    def test_inconsistent_edge(self):
        stamps, span = synthesize(1, 64)
        stamps[1] += 30
        with self.assertRaisesRegex(ValueError, "falling edges"):
            timing.analyze(stamps, 1000000, span)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            timing.analyze(stamps[1:], 1000000, span)

    def test_timing_is_not_a_uart_delivery(self):
        rows = timing.check_archive()
        self.assertEqual(len(rows), 12)
        fast = [r for r in rows if r["baud"] == 1000000]
        self.assertEqual(sum(r["near_eleven"] for r in fast), 174)
        self.assertEqual(sum(r["byte_count"] for r in fast), 180)
        for row in rows:
            self.assertNotIn("frames", row)
            folder = timing.EDGES/row["case"]
            case, cfg = capture.config("edges", row["baud"], 4096, row["run"])
            self.assertEqual(folder.name, case)
            self.assertEqual((folder/"config.bin").read_bytes(), cfg)
            with self.assertRaises(ValueError):
                audit.check_case(folder)
        with self.assertRaisesRegex(ValueError, "TIM1 image"):
            timing.check_timing(audit.DATA/audit.CASES[0])

    def test_no_unrequested_serial_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/"build"/"f103-edges"
            target.mkdir(parents=True)
            image = timing.EDGES/timing.CASES[0]/"firmware.bin"
            shutil.copy(image, target)
            with patch.object(capture, "ROOT", Path(tmp)), patch.object(
                    capture, "execute", side_effect=AssertionError("probe access")), \
                    redirect_stdout(io.StringIO()) as out:
                capture.main(["edges", "--nbytes", "4096"])
                self.assertIn("Preview only", out.getvalue())
                self.assertIn("STREAM_READY", out.getvalue())
                with self.assertRaises(ValueError):
                    capture.main(["edges", "--nbytes", "8192"])
                with self.assertRaises(ValueError):
                    capture.main(["edges", "--nbytes", "4096", "--ticks", "64"])
            with self.assertRaisesRegex(ValueError, "reviewed build"):
                capture.plan(audit.CASES[0], image.read_bytes(), True, 45)

    def test_evidence_damage(self):
        with tempfile.TemporaryDirectory() as tmp:
            name = timing.CASES[0]
            case = shutil.copytree(timing.EDGES/name, Path(tmp)/name)
            report = case/"report.bin"
            data = bytearray(report.read_bytes())
            for i, error in [(80, "overcapture"), (120, "differs from binary")]:
                data[i] ^= 1
                report.write_bytes(data)
                with self.assertRaisesRegex(ValueError, error):
                    timing.check_timing(case)
                data[i] ^= 1
            with self.assertRaisesRegex(ValueError, "timing cases"):
                timing.check_archive(tmp)

    def test_report_rebuild(self):
        rx, edges = audit.check_archive(), timing.check_archive()
        html = page.render(rx[::-1], edges[::-1])
        self.assertEqual(html.encode(), (audit.DATA.parents[3]/"external.html").read_bytes())
        self.assertNotIn("@@", html)
        with self.assertRaises(ValueError):
            page.render(rx, edges[:-3])


if __name__ == "__main__":
    unittest.main()
