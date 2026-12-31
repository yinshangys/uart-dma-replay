"""Reproduce the same callback prefix on identical and varied byte payloads."""
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bench.f103.cube import replay as hold
from cursor_report import explain, first_prefix
import dma
import engine


class HoldReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = hold.reconstruct()
        cls.trace = cls.data["trace"]

    def test_kw407a_keeps_byte_identical_repeats_out_of_counts(self):
        from board import origins
        result = origins()
        self.assertEqual((result["files"], result["distinct_captures"]), (15, 5))
        self.assertEqual(result["paths"]["size"], dict(paths=80, reread_paths=30,
                         unwritten_paths=10, reread_bytes=475, unwritten_bytes=85,
                         undelivered_bytes=0))
        self.assertEqual(result["paths"]["ndtr"], dict(paths=80, reread_paths=0,
                         unwritten_paths=0, reread_bytes=0, unwritten_bytes=0,
                         undelivered_bytes=0))

    def test_decodes_original_board_words(self):
        self.assertEqual(len(self.data["trials"]), 12)
        self.assertEqual(len({t["report_sha256"] for t in self.data["trials"]}), 12)
        self.assertEqual({t["order"] for t in self.data["trials"]}, {"0x321231"})
        for t in self.data["trials"]:
            self.assertEqual(t["seq"], [6, 7] if t["name"].startswith("checked") else
                             [4, 1, 2, 3]*2+[4, 5, 6, 7])
        self.assertEqual(engine.read_trace(engine.ROOT/"samples/09-hold.json"), self.trace)

    def test_c_replay_both_receivers(self):
        data = hold.reconstruct(native=True)
        self.assertEqual(data["trace"], self.trace)
        self.assertEqual(data["trials"], self.data["trials"])

    def test_receipt_mismatch_is_fatal(self):
        with patch("bench.f103.cube.native_hold.run",
                   return_value=dict(admitted=96, refused=2, gaps=1, seq=[6, 7], fnv=0)):
            with self.assertRaisesRegex(ValueError, "board totals"):
                hold.reconstruct(native=True)

    def test_order_and_data_are_checked_independently(self):
        folder = hold.check.DATA/"cursor-hold-115200-r1"
        wire = (folder/"wire.bin").read_bytes()
        header = list(hold.check.HEAD.unpack((folder/"report.bin").read_bytes()))
        events, seq = hold._decode(header, wire, (160, 96))
        self.assertEqual([e[0] for e in events], [160, 160, 160, 192, 256, 256])
        self.assertEqual(seq[0], 4)
        header[57] ^= 1
        _, changed = hold._decode(header, wire, (160, 96))
        self.assertEqual(changed[0], 5)
        with self.assertRaises(ValueError):
            hold._cursor(header, wire, changed, events, hold.HOLDS[folder.name][0], False)
        header[58] ^= 15
        with self.assertRaises(ValueError):
            hold._decode(header, wire, (160, 96))

    def test_first_duplicate_precedes_count_alarm(self):
        result = explain(self.trace)
        self.assertEqual(result["first_repeat"], dict(event=2, tx=128, rx=128, previous_event=1))
        self.assertEqual(result["first_excess"], 3)
        self.assertEqual(result["missing_ranges"], [[0, 32]])
        self.assertEqual([s["repeat"] for s in result["steps"]], [0, 32, 96, 32, 0, 0])
        prefix = first_prefix(self.trace, result)
        self.assertEqual(prefix["bursts"], [160])
        self.assertEqual(len(prefix["events"]), 2)
        self.assertEqual(prefix["result"]["received"], len(prefix["tx"])//2)
        self.assertIsNone(engine.replay(prefix)[1])
        self.assertEqual(explain(prefix)["first_repeat"], result["first_repeat"])
        self.assertIsNone(explain(prefix)["first_excess"])

    def test_same_content_is_not_evidence_of_distinct_offsets(self):
        prefix = first_prefix(self.trace, explain(self.trace))
        prefix["tx"] = "00"*160
        for row in prefix["events"]:
            row["out"] = "00"*(len(row["out"])//2)
        prefix["result"] = engine.verdict(bytes(160), bytes(160))
        self.assertIsNone(engine.replay(prefix)[1])
        result = explain(prefix)
        self.assertEqual(result["result"]["kind"], "pass")
        self.assertEqual((result["repeated"], result["missing"]), (32, 32))
        with TemporaryDirectory() as d, redirect_stdout(io.StringIO()):
            src = Path(d)/"uniform.json"
            engine.save_trace(src, prefix)
            self.assertEqual(dma.main(["explain", str(src), "--strict"]), 1)

    def test_no_capture_claim_in_derived_trace(self):
        obs = deepcopy(self.trace)
        obs.update(timing="observed", capture="UDR9", adapter="size")
        for e in obs["events"]:
            e.update(ndtr=128-e["at"]%128, reported_size=e["pos"])
        prefix = first_prefix(obs, explain(obs))
        self.assertNotIn("capture", prefix)
        self.assertNotIn("timing", prefix)
        self.assertNotIn("ndtr", prefix["events"][0])
        self.assertIn("model", prefix["source"])
        obs["events"][0]["dropped"] = 1
        with self.assertRaises(ValueError):
            explain(obs)

    def test_host_replay_does_not_supersede_original_capture(self):
        from bench.dump import decode
        folder = engine.ROOT/"bench/kw407a"
        trace = decode((folder/"115200-r1.bin").read_bytes())["traces"]["11-idle-first-size"]
        trace.update(output_origin="host-replay", capture_adapter="size",
                     captured_result=engine.verdict(bytes.fromhex(trace["tx"]), b""))
        for event in trace["events"]:
            event["captured_out"] = ""
        result = explain(trace)
        self.assertIsNone(result["divergence_event"])
        self.assertEqual(result["captured_drift"], 1)
        with TemporaryDirectory() as d, redirect_stdout(io.StringIO()) as output:
            src, dst = Path(d)/"in.json", Path(d)/"new.json"
            engine.save_trace(src, trace)
            self.assertEqual(dma.main(["explain", str(src), "--strict", "--json",
                                       "--save", str(dst)]), 3)
            self.assertEqual(json.loads(output.getvalue())["captured_drift"], 1)
            self.assertFalse(dst.exists())

    def test_drop_counter_requires_an_explicit_integer_zero_if_present(self):
        for value in (False, None, 1, [], {}):
            with self.assertRaises(ValueError):
                explain(dict(self.trace, dropped=value))

    def test_hold_reconstruction_requires_verified_source_bytes(self):
        with patch.object(hold.check, "check_archive", return_value=self.data["archive"]):
            with self.assertRaisesRegex(ValueError, "missing hold evidence"):
                hold.reconstruct()

    def test_divergent_adapter_results_are_not_attributed(self):
        path = engine.ROOT/"samples/08-length.json"
        obj = engine.read_trace(path)
        result = explain(obj)
        self.assertEqual(result["divergence_event"], 2)
        with self.assertRaises(ValueError):
            first_prefix(obj, result)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(dma.main(["explain", str(path)]), 3)

    def test_json_cli_round_trip_does_not_execute_trace_metadata(self):
        with TemporaryDirectory() as d, patch.object(engine, "load_receiver") as load:
            inp, out = Path(d)/"in.json", Path(d)/"prefix.json"
            obj = dict(self.trace, adapter="not-a-program.c")
            engine.save_trace(inp, obj)
            with redirect_stdout(io.StringIO()) as text:
                code = dma.main(["explain", str(inp), "--json", "--save", str(out)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(text.getvalue()), explain(obj))
            self.assertEqual(engine.read_trace(out), first_prefix(obj, explain(obj)))
            with self.assertRaises(FileExistsError):
                dma.main(["explain", str(inp), "--save", str(out)])
            with self.assertRaises(ValueError):
                dma.main(["explain", str(inp), "--save", str(inp)])
            load.assert_not_called()
