"""Offline regression, report round trips and counterexamples to overdiagnosis."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import triage
import triage_sources
from bench.f103.idle.check import decisions
from bench.f103.idle.vectors import MATRIX, vector

SAMPLES = Path(triage.__file__).parent / "samples"


def trace(*events, **kwargs):
    return dict(schema=triage.SCHEMA, name="fixture", ring=128, events=list(events), **kwargs)


def codes(result):
    return [f["code"] for f in result["findings"]]


class RecordedExamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = [triage.analyze(r) for r in triage_sources.f407_traces()]

    def test_queue_refusal_precedes_observed_difference(self):
        small, large = self.cases[:2]
        self.assertEqual((small["first_fault"]["index"], small["first_fault"]["code"]),
                         (10, "FIFO_DROP"))
        self.assertEqual(sum(e.get("rejected", 0) for e in small["events"]), 320)
        self.assertEqual(small["comparison"]["first_diff"], 512)
        self.assertEqual(small["findings"][-1]["index"], 18)
        self.assertEqual(small["sizing"]["single_push_slots"], 576)
        self.assertEqual(small["sizing"]["fifo_trial_slots"], 1024)
        self.assertEqual(large["sizing"]["peak_queue"], 896)
        self.assertEqual(large["status"], "match")
        self.assertEqual(large["rx"], small["tx"])

    def test_full_is_not_overwrite_even_when_boundary_flags_merge(self):
        over, full, normal = self.cases[2:5]
        self.assertEqual(over["first_fault"]["code"], "OVERWRITE")
        self.assertEqual(over["events"][1]["pending"], 144)
        self.assertEqual(over["sizing"]["latency_us"], 830.875)
        self.assertEqual(over["sizing"]["min_ring"], 168)
        self.assertEqual(over["sizing"]["protected"], 184)
        self.assertEqual(over["sizing"]["suggested"], 256)
        self.assertEqual(full["events"][1]["pending"], 128)
        self.assertEqual(codes(full), ["FULL", "MERGED", "DIFF"])
        self.assertEqual(full["first_fault"]["index"], 5)
        self.assertEqual(normal["status"], "match")

    def test_ore_and_control(self):
        damaged, normal = self.cases[5:]
        self.assertEqual(codes(damaged), ["ORE", "DIFF", "ORE"])
        self.assertEqual(damaged["first_fault"]["index"], 6)
        self.assertEqual(damaged["comparison"]["first_diff"], 192)
        self.assertEqual(normal["status"], "match")
        self.assertEqual(normal["tx"], damaged["tx"])


class Evidence(unittest.TestCase):
    def test_simultaneous_signals_no_invented_order_or_duplicate_ore(self):
        r = triage.analyze(trace(dict(event="UART", uart_sr=8, rejected=2,
                                      flags=["HT", "TC", "IDLE", "ORE", "CRC"])))
        self.assertEqual(set(codes(r)), {"FIFO_DROP", "MERGED", "ORE", "CRC"})
        self.assertEqual(r["events"][0]["signals"], [0, 1, 2, 3])
        self.assertEqual({f["index"] for f in r["findings"]}, {1})
        self.assertNotIn("fifo_trial_slots", r["sizing"])

    def test_error_and_uart_fault_retain_both_signals(self):
        r = triage.analyze(trace(dict(event="ERROR", uart_sr=8)))
        self.assertEqual(codes(r), ["ORE", "DECODE"])
        r = triage.analyze(trace(dict(event="ERROR", uart_sr=8, flags=["FORMAT"])))
        self.assertEqual(codes(r), ["ORE", "FORMAT"])

    def test_equal_strings_can_still_be_delivered_early(self):
        r = triage.analyze(trace(dict(event="END", at=0, read=0, ndtr=128, out="aa"), tx="aa"))
        self.assertEqual(r["comparison"]["first_diff"], -1)
        self.assertEqual(codes(r), ["EARLY"])
        r = triage.analyze(trace(dict(event="TASK", out="aa"),
                                 dict(event="END", at=0, ndtr=127), tx="aa"))
        self.assertEqual(codes(r), ["INCONSISTENT"])
        self.assertIsNone(r["first_fault"])

    def test_no_overwrite_from_ndtr_alias_merged_irq_or_inconsistent_snapshot(self):
        r = triage.analyze(trace(dict(event="DMA", flags=["HT", "TC"], ndtr=128, at=0),
                                 dict(event="IDLE", at=128, ndtr=0),
                                 dict(event="HT", at=156, read=0, ndtr=64)))
        self.assertEqual(codes(r), ["MERGED", "LAP", "INCONSISTENT"])
        self.assertIsNone(r["first_fault"])
        self.assertEqual(r["status"], "incomplete")

    def test_lost_recorder_rows_suppress_byte_claims_only(self):
        r = triage.analyze(trace(dict(event="DMA", out="01"), dict(event="UART", uart_sr=8),
                                 tx="01aa", dropped=1))
        self.assertIsNone(r["comparison"])
        self.assertEqual(codes(r), ["ORE"])
        self.assertEqual(r["dropped_events"], 1)

    def test_missing_empty_and_short_have_distinct_meanings(self):
        self.assertIsNone(triage.analyze(trace(dict(event="END"), tx="aa"))["comparison"])
        r = triage.analyze(trace(dict(event="TASK", out=""), dict(event="END"), tx="aa"))
        self.assertEqual(r["first_fault"]["code"], "SHORT")
        self.assertEqual(r["first_fault"]["index"], 2)
        self.assertEqual(r["events"][1]["length"], 0)
        r = triage.analyze(trace(dict(event="TASK", out="aa"),
                                 dict(event="TASK", out="cc"), tx="aabb"))
        self.assertEqual(codes(r), ["DIFF"])
        self.assertEqual(r["events"][1]["offset"], 1)
        self.assertEqual(r["first_fault"]["index"], 2)

    def test_strict_budget_boundary_and_tick_wrap(self):
        obj = trace(dict(event="HT", tick=0xfffffffa), dict(event="TC", tick=5),
                    baud=1000000, tick_hz=1000000)
        r = triage.analyze(obj)
        self.assertEqual(r["events"][1]["elapsed_us"], 11)
        self.assertNotIn("suggested", r["sizing"])
        obj["events"][0]["latency_ticks"] = 640
        self.assertEqual(triage.analyze(obj)["sizing"]["min_ring"], 130)
        obj["events"][0]["latency_ticks"] = 0xffffffff
        self.assertIsNone(triage.analyze(obj)["sizing"]["suggested"])

    def test_csv_and_legacy(self):
        for name, n in (("delayed", 8), ("unknown", 128)):
            r = triage.analyze(triage.from_csv(SAMPLES / (name+".csv"), n))
            self.assertEqual(r["status"], "incomplete")
            self.assertIsNone(r["rx"])
        r = triage.analyze(triage.read_json(SAMPLES / "04-rescue.json"))
        self.assertEqual(codes(r), ["CURSOR"])
        self.assertEqual(r["status"], "check")
        r = triage.analyze(triage.read_json(SAMPLES / "03-overwrite.json"))
        self.assertEqual(codes(r), ["CURSOR", "RISK", "DIFF"])

    def test_host_match_keeps_per_event_drift_visible(self):
        obj = triage.read_json(SAMPLES / "02-after.json")
        obj.update(timing="observed", capture="UDR8", output_origin="host-replay",
                   captured_result=obj["result"], capture_adapter="size")
        for e in obj["events"]:
            e.update(captured_out=e["out"], ndtr=128-e["at"]%128, reported_size=e["pos"])
        # The same total bytes delivered in different callbacks.
        obj["events"][3]["captured_out"] = obj["events"][2]["out"]
        obj["events"][2]["captured_out"] = ""
        r = triage.analyze(obj)
        self.assertEqual(r["comparison"]["first_diff"], -1)
        self.assertEqual(r["status"], "check")
        self.assertEqual(codes(r), ["DRIFT"])
        self.assertEqual(r["findings"][0]["index"], 3)
        self.assertIn("主机重放", r["source"])

    def test_reject_invalid_or_ambiguous_input(self):
        for obj in [
            trace(), trace(dict(event="DMA", flags=["IDLE", "IDLE"])),
            trace(dict(event="UART", tick=8), dict(event="TASK")),
            trace(dict(event="UART", tick=8), dict(event="TASK", tick=7)),
            trace(dict(event="UART", tick=0), dict(event="TASK", tick=2**31)),
            trace(dict(event="HT", at=64, read=65)), trace(dict(event="HT", at=True)),
            trace(dict(event="HT", at=64), dict(event="TC", at=0)),
            trace(dict(event="DMA", ndtr=129)), trace(dict(event="TASK", out="1")),
            trace(dict(event="TASK", tx_offset=1), tx="aa"),
            trace(dict(event="TC", queue=65), fifo=64), trace(dict(event="TC"), adapter="x"),
        ]:
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                triage.analyze(obj)


class IdleAdapter(unittest.TestCase):
    """Synthetic tag fixtures isolate conversion. Raw logs use the separate checker."""
    def decode(self, case, *rows):
        v = vector(case, 1000000)
        events = [dict(tick=100*i, tag=tag, a=a, b=b, c=c)
                  for i, (tag, a, b, c) in enumerate(rows)]
        record = triage_sources._idle(dict(mode=v.mode, case=v.case, baud=v.baud, frames=0,
                                           wire_hex=v.wire.hex(), events=events))
        return triage.analyze(record)

    def test_delayed_gap_is_reported_once(self):
        r = self.decode("delayed", (6,127,0,0), (7,128,0x60000,0),
                        (1,3 | 128<<8,0,31<<24 | 2<<16), (5,1,1,1), (3,5 | 24<<16,64,1))
        self.assertEqual(codes(r), ["DMA_GAP", "MERGED"])
        self.assertEqual(r["events"][3]["event"], "MARK")
        self.assertIn("第 1 个入队字节", r["events"][3]["note"])
        self.assertEqual(r["events"][3]["tx_offset"], 128)
        self.assertIn("重新同步", r["events"][4]["note"])
        self.assertEqual(r["events"][4]["tx_offset"], 191)
        self.assertNotIn("suggested", r["sizing"])

    def test_idle_and_half_transfer_together_are_one_admission(self):
        r = self.decode("edge64", (1,5 | 64<<8 | 16<<16,64,53<<24 | 1<<16 | 64),
                        (2,64,64,0), (3,0 | 24<<16,32,1), (3,1 | 24<<16,64,2))
        self.assertEqual(codes(r), [])
        self.assertEqual(r["events"][0]["flags"], ["HT", "IDLE"])
        self.assertEqual(r["events"][0]["accepted"], 64)
        self.assertEqual(r["events"][1]["tx_offset"], 63)
        self.assertEqual(r["events"][2]["tx_offset"], 31)
        self.assertEqual(r["status"], "incomplete")

    def test_tail_and_protocol(self):
        r = self.decode("blind30", (10,98,0,0), (8,98,0,2), (9,0,0,0))
        self.assertEqual(codes(r), ["TAIL"])
        self.assertEqual(r["first_fault"]["index"], 2)
        self.assertEqual(r["events"][1]["pending"], 30)
        r = self.decode("damaged", (4,2,96,1), (4,4,191,2))
        self.assertEqual(codes(r), ["CRC", "FORMAT"])
        self.assertEqual(r["events"][1]["tx_offset"], 190)
        self.assertIn("#5", r["events"][1]["note"])
        self.assertIsNone(r["comparison"])
        self.assertIsNone(r["rx"])


class Reports(unittest.TestCase):
    def run_cli(self, folder, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return triage.main([*map(str, args), "--out", str(folder), "--strict"])

    def test_reimport_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp)/"a", Path(tmp)/"b"
            self.assertEqual(self.run_cli(a, SAMPLES/"01-before.json", "--baud", 1000000), 1)
            self.assertEqual(self.run_cli(b, a/"traces.json"), 1)
            self.assertEqual((a/"report.json").read_bytes(), (b/"report.json").read_bytes())
            self.assertEqual(self.run_cli(a, a/"traces.json"), 2)
            self.assertEqual(self.run_cli(b, SAMPLES/"02-after.json"), 0)
            self.assertEqual(self.run_cli(b, SAMPLES/"delayed.csv"), 2)
            self.assertEqual(self.run_cli(b, SAMPLES/"delayed.csv", "--ring", 8), 3)
            self.assertEqual(self.run_cli(b, SAMPLES/"04-rescue.json"), 3)

    def test_full_matrix_round_trip_with_reference_decisions(self):
        # Fixture for the interface downstream of the archive verifier.
        # The synthetic u32 ticks and decisions are not device observations.
        rows = []
        for v in MATRIX.values():
            fields = decisions(v)
            if v.mode == 4:
                fields = [(10, 98, 0, 0), (8, 98, 0, 2)]
            elif v.mode == 2:
                fields.insert(0, (1, 3 | 128<<8, 0, 31<<24 | 2<<16))
            fields.append((9, len(v.valid), len(v.admitted), 0))
            events = [dict(tick=(0xffffff00+i*320) & 0xffffffff, tag=tag, a=a, b=b, c=c)
                      for i, (tag, a, b, c) in enumerate(fields)]
            rows.append(dict(mode=v.mode, case=v.case, baud=v.baud, frames=len(v.valid),
                             wire_hex=v.wire.hex(), events=events))
        with tempfile.TemporaryDirectory() as tmp, patch(
                "bench.f103.idle.check.check_archive", return_value=rows) as checked:
            root, a, b = Path(tmp)/"matrix", Path(tmp)/"all", Path(tmp)/"copy"
            self.assertEqual(self.run_cli(a, "--all", "--idle-root", root), 1)
            checked.assert_called_once_with(root)
            data = json.loads((a/"report.json").read_text(encoding="utf8"))
            self.assertEqual(len(data["records"]), 39)
            idle = data["records"][7:]
            self.assertEqual(sum(x["status"] == "fault" for x in idle), 6)
            self.assertEqual([codes(x) for x in idle[:6]],
                             [["TAIL"], [], ["DMA_GAP", "MERGED"], [], ["CRC", "FORMAT"], []])
            self.assertTrue(all(x["rx"] is None for x in idle))
            self.assertEqual(self.run_cli(b, a/"traces.json"), 1)
            self.assertEqual((a/"report.json").read_bytes(), (b/"report.json").read_bytes())
            self.assertEqual(self.run_cli(b, "--idle-all", "--idle-root", root), 1)
            self.assertEqual(json.loads((b/"report.json").read_text(encoding="utf8"))["records"], idle)
            self.assertEqual(self.run_cli(root, "--idle-all", "--idle-root", root), 2)
            self.assertEqual(self.run_cli(b, "--idle-root", root), 2)
            self.assertFalse(root.exists())

    def test_inert_names_and_no_external_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"input.json"
            obj = trace(dict(event="END", out="ab"), tx="ab")
            obj["name"] = "</script><script>alert(1)</script>"
            p.write_text(json.dumps(obj), encoding="utf8")
            self.assertEqual(self.run_cli(Path(tmp), p), 0)
            html = (Path(tmp)/"index.html").read_text(encoding="utf8")
            self.assertNotIn(obj["name"], html)
            self.assertNotIn("<script src", html)
            self.assertNotIn("innerHTML", html)
            payload = html.split('id="data">', 1)[1].split("</script>", 1)[0]
            self.assertEqual(json.loads(payload)["records"][0]["name"], obj["name"])


if __name__ == "__main__":
    unittest.main()
