"""Regression cases for trace ingestion, replay provenance and delivery timing."""
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bench.dump import decode
from device_csv import from_csv
from diagnose import diagnose_trace
import dma
from engine import DEFAULT, ROOT, read_trace, replay, save_trace, validate


class TraceIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.traces = [decode((ROOT / path).read_bytes())["traces"]["11-idle-first-ndtr"]
                      for path in ("bench/fixtures/model.bin", "bench/kw407a/19200-r1.bin")]

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def cli(self, status, *args):
        result = subprocess.run([sys.executable, "-B", *args], cwd=ROOT, capture_output=True,
                                env=dict(os.environ, PYTHONIOENCODING="ascii:strict"), timeout=30)
        self.assertEqual(result.returncode, status, (result.stdout, result.stderr))
        return (result.stdout + result.stderr).decode("utf-8")

    def invalid_inputs(self):
        for trace in self.traces:
            for key, value in (("ndtr", 8), ("ndtr", None), ("ndtr", True), ("ndtr", 9.0),
                               ("reported_size", None), ("reported_size", False), ("reported_size", 21),
                               ("reported_size", 11), ("pos", 10)):
                obj = deepcopy(trace)
                if value is None:
                    del obj["events"][1][key]
                else:
                    obj["events"][1][key] = value
                yield obj
            for key, value in (("capture", "unknown"), ("capture", None), ("timing", "fake"),
                               ("output_origin", "host-replay"), ("source", "CSV")):
                yield dict(trace, **{key: value})
        generic = read_trace(ROOT / "samples/04-rescue.json")
        generic["events"][0]["ndtr"] = 0
        yield generic

    def test_reject_contradictions_before_compilation(self):
        with patch("engine.load_receiver") as load:
            for obj in self.invalid_inputs():
                for check in (validate, replay, diagnose_trace):
                    with self.subTest(check=check.__name__, obj=obj), self.assertRaises(ValueError):
                        check(obj)
            load.assert_not_called()

    def test_invalid_file_same_cli_result(self):
        path = self.folder / "bad.json"
        raw = json.dumps(self.traces[1])
        for changed, why in ((raw.replace('"ndtr": 9', '"ndtr": 8'), "NDTR disagrees"),
                             (raw.replace('"ndtr": 9', '"ndtr": 8, "n\\u0064tr": 9'), "duplicate JSON key")):
            self.assertNotEqual(raw, changed)
            path.write_text(changed, encoding="utf-8")
            for args in (("diagnose.py", path), ("dma.py", "replay", path, "--expect-same")):
                self.assertIn(why, self.cli(2, *args))

    def test_round_trip_keeps_inputs_and_original_outputs(self):
        src, dst = self.folder / "in.json", self.folder / "out.json"
        for trace in self.traces:
            save_trace(src, trace)
            with redirect_stdout(io.StringIO()) as messages:
                self.assertEqual(dma.main(["replay", str(src), "--expect-same", "--save", str(dst)]), 0)
            self.assertIn("Host replay", messages.getvalue())
            fresh = read_trace(dst)
            self.assertEqual(read_trace(src), trace)
            self.assertEqual(fresh["output_origin"], "host-replay")
            for key in ("capture", "timing", "source", "events"):
                if key == "events":
                    self.assertEqual(fresh[key], [dict(row, captured_out=row["out"]) for row in trace[key]])
                else:
                    self.assertEqual(fresh[key], trace[key])
            before, after = map(diagnose_trace, (trace, fresh))
            self.assertEqual((before["output_origin"], after["output_origin"]), ("capture", "host-replay"))
            self.assertEqual(before["signals"], after["signals"])
            self.assertEqual(after["signals"]["position_skew"], 2)
            self.assertIsNone(after["captured_drift"])
            self.assertEqual(replay(fresh), (fresh, None))

    def test_host_drift_survives_a_second_replay(self):
        original = self.traces[1]
        wrong, drift = replay(original, ROOT / "examples/bad_idle.c")
        self.assertEqual(drift, 1)
        self.assertEqual(diagnose_trace(wrong)["captured_drift"], 2)
        self.assertEqual(wrong["captured_result"], original["result"])
        self.assertEqual(wrong["capture_adapter"], "ndtr")
        self.assertNotEqual(wrong["result"], original["result"])
        self.assertEqual(wrong["events"][1]["captured_out"], "")
        again, drift = replay(wrong)
        self.assertEqual(drift, 1)
        self.assertEqual(again, replay(original)[0])
        for key in ("capture_adapter", "captured_result", "capture", "output_origin"):
            with self.assertRaises(ValueError):
                validate({k: v for k, v in wrong.items() if k != key})
        wrong["events"][1]["captured_out"] = "00"
        with self.assertRaises(ValueError):
            validate(wrong)

    def early(self):
        tx, csv = self.folder / "tx.bin", self.folder / "early.csv"
        tx.write_bytes(b"A\x00")
        csv.write_text("tick,irq,pos,ndtr,at,dropped\n1,3,2,7,1,0\n2,3,2,6,2,0\n", encoding="ascii")
        return from_csv(csv, 8, tx, DEFAULT)[1]

    def test_early_even_when_final_bytes_match(self):
        obj = self.early()
        self.assertEqual(obj["events"][0], dict(irq="IDLE", at=1, pos=2, out="4100", tick=1, ndtr=7, dropped=0))
        self.assertEqual(replay(obj), (obj, None))
        result = diagnose_trace(obj)
        self.assertEqual(result["signals"], {"position_skew": 1, "early_delivery": 1})
        self.assertEqual((result["kind"], result["byte_kind"], result["first_diff"]),
                         ("early_delivery", "pass", -1))
        self.assertNotIn("回归对照", result["next"])
        path = self.folder / "early.json"
        save_trace(path, obj)
        self.assertIn("提前交付", self.cli(1, "diagnose.py", path))
        self.assertEqual(json.loads(self.cli(1, "diagnose.py", path, "--json")), result)
        self.assertIn("逐字节一致", self.cli(0, "diagnose.py", "samples/04-rescue.json"))

    def test_csv_preserves_sampled_ndtr_at_wrap_and_legacy_input(self):
        tx, csv = self.folder / "tx.bin", self.folder / "wrap.csv"
        tx.write_bytes(b"12345678")
        csv.write_text("tick,irq,pos,ndtr,at,dropped\n4294967295,1,4,4,4,0\n0,2,8,0,8,0\n"
                       "0,3,8,8,8,0\n", encoding="ascii")
        trace = from_csv(csv, 8, tx, DEFAULT)[1]
        self.assertEqual([r["ndtr"] for r in replay(trace)[0]["events"]], [4, 0, 8])
        for key, value in (("tick", 2**31 - 1), ("dropped", True), ("ndtr", 1)):
            bad = deepcopy(trace)
            bad["events"][1][key] = value
            with self.assertRaises(ValueError):
                validate(bad)
        del trace["output_origin"]
        for row in trace["events"]:
            for key in ("tick", "ndtr", "dropped"):
                del row[key]
        self.assertEqual(diagnose_trace(trace)["output_origin"], "host-replay")
        self.assertNotIn("ndtr", replay(trace)[0]["events"][0])

    @unittest.skipUnless(shutil.which("node"), "Node.js required to execute viewer validator")
    def test_viewer_validator(self):
        # Run the viewer's actual import and validation code against the same JSON.
        html = (ROOT / "viewer.html").read_text(encoding="utf-8")
        script = html.split("<script>")[1].split("// A ring slot")[0]
        script += """
const texts=JSON.parse(require("fs").readFileSync(0,"utf8"));
console.log(JSON.stringify(texts.map(text=>{
  try {
    const t=parseTrace(text);
    return [t.host,t.drift,t.early,t.capturedDrift,t.kind];
  } catch(error) {return null;}
})));
"""
        changed = replay(self.traces[1], ROOT / "examples/bad_idle.c")[0]
        good = [*self.traces, replay(self.traces[1])[0], changed, self.early()]
        texts = [json.dumps(t) for t in [*good, *self.invalid_inputs()]]
        texts.append(texts[0].replace('"ndtr": 9', '"ndtr": 8, "n\\u0064tr": 9'))
        proc = subprocess.run(["node", "-e", script], input=json.dumps(texts), capture_output=True,
                              encoding="utf-8", timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        reports = json.loads(proc.stdout)
        self.assertEqual(reports[:len(good)], [[False, 1, -1, -1, "pass"]]*2 +
                         [[True, 1, -1, -1, "pass"], [True, 1, 1, 1, "extra"], [True, 0, 0, -1, "pass"]])
        self.assertEqual(reports[len(good):], [None] * (len(texts) - len(good)))
