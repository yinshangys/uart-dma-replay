"""Lock down the two open reports, including their negative controls."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engine import read_json
from incidents import c5, rearm, zephyrpipe
from incidents.__main__ import main


class C5Tests(unittest.TestCase):
    def setUp(self):
        self.data = read_json(c5.RESULT)

    def test_sweep_and_full_completion_control(self):
        with patch("ports.loader.read_url", side_effect=AssertionError), \
                patch.object(c5, "_compile", side_effect=AssertionError):
            c5.check(self.data)
        rows = self.data["cases"]
        self.assertEqual(len(rows), 72)
        self.assertEqual(sum(x["trials"] for x in rows), 93312)
        for row in rows:
            defect = row["version"] != "proposed" and not row["deferred"]
            self.assertEqual(row["missing_second"], 1244 if defect else 0)
            f = row["full_control"]
            self.assertEqual((f["first"], f["second"], f["callbacks"]), (16, 3, 2))
            s = row["sample"]
            self.assertEqual((s["first"], s["second"]), (3, 0 if defect else 3))
            self.assertEqual(s["flushed"], 3 if defect and not row["checked"] else 0)
            self.assertEqual(s["unserved"], 3 if defect and row["checked"] else 0)
            if row["deferred"]:
                with self.assertRaises(ValueError):
                    c5.trace(row)
                continue
            failure = "restart-busy" if row["checked"] else "reset-on-return"
            self.assertEqual(rearm.inspect(c5.trace(row))["verdict"], failure if defect else "ok")

    def test_arm_evidence_matches_input_and_order(self):
        folder = c5.RESULT.parent / "arm"
        info = read_json(folder / "summary.json")
        self.assertEqual(info["inputs"], dict(current=c5.PINS["current"]["uart"], rearm=c5.PROPOSED))
        rows = read_json(folder / "instruction-order.json")
        self.assertEqual(len(rows), 16)
        self.assertEqual({(r["version"], r["check"], r["registered"], r["dma_compiled"])
                          for r in rows}, set(product(("current", "rearm"), range(2), range(2), range(2))))
        for r in rows:
            self.assertEqual(r["receive_it_ldrex"], bool(r["check"]))
            call, store = r["ordered"] if r["version"] == "current" else reversed(r["ordered"])
            self.assertTrue(call["asm"].startswith("b"))
            self.assertTrue(store["asm"].startswith("str "))
            self.assertEqual(store["source_line"], 5874 if r["version"] == "current" else 5868)

    def test_check_rejects_different_experiment(self):
        for key, value in [("sweep_sha256", "0" * 64), ("registered", True), ("missing_second", 0)]:
            report = deepcopy(self.data)
            report["cases"][0][key] = value
            with self.assertRaises(ValueError):
                c5.check(report)
        self.data["cases"][0]["sample"]["active_exit"] = 1
        with self.assertRaises(ValueError):
            c5.check(self.data)

    def test_checker_handles_independent_checkpoints_and_bad_fields(self):
        sample = dict(c5.examples(self.data))["proposal"]
        for changed, verdict in [({"after_restart": "idle"}, "restart-not-active"),
                                 ({"reported_next": 4}, "next-length"),
                                 ({"expected_next": 65535, "reported_next": 65535}, "ok")]:
            self.assertEqual(rearm.inspect({**sample, **changed})["verdict"], verdict)
        for change in ({"at_callback": 0}, {"extra": 1}, {"restart": "invalid"},
                       {"expected_next": 0}, {"reported_next": -1}, {"reported_next": True},
                       {"expected_next": 65536}, {"after_irq": None}, {"schema": "x"}):
            with self.assertRaises(ValueError):
                rearm.inspect({**sample, **change})

    def test_cli_examples(self):
        with TemporaryDirectory() as tmp, redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            out = Path(tmp) / "out"
            self.assertEqual(main(["check", "--case", "c5", "--out", str(out)]), 0)
            for name, status, verdict in (("busy", 1, "restart-busy"), ("reset", 1, "reset-on-return"),
                                          ("proposal", 0, "ok")):
                with redirect_stdout(StringIO()) as capture:
                    self.assertEqual(main(["rearm", str(out / f"rearm-{name}.json")]), status)
                    self.assertEqual(json.loads(capture.getvalue())["verdict"], verdict)
            self.assertEqual(main(["rearm", str(out / "c5.json")]), 2)


class PipeTests(unittest.TestCase):
    def setUp(self):
        self.data = read_json(zephyrpipe.RESULT)

    def test_stale_reads_and_outstanding_references_are_independent(self):
        with patch("ports.loader.read_url", side_effect=AssertionError), \
                patch.object(zephyrpipe, "_compile", side_effect=AssertionError):
            zephyrpipe.check(self.data)
        for key, counts in (("upstream", (396, 3522, 0)), ("purge", (396, 3075, 2712)),
                            ("drain", (0, 3438, 0)), ("candidate", (0, 0, 0))):
            case = self.data["cases"][key]
            self.assertEqual(case["trials"], 4110)
            self.assertEqual((case["open_failed"], case["stale_reads"],
                              case["outstanding_after_success"]), counts)
            samples = case["samples"]
            self.assertEqual(samples["consumed"]["output"], "NEW")
            self.assertEqual(samples["unread"]["output"], "OLDNEW" if key == "upstream" else "NEW")
            self.assertEqual(samples["unread"]["final_refs"], int(key == "purge"))
            self.assertEqual(samples["partial"]["output"], "NEW" if key == "candidate" else "LDNEW")
            self.assertEqual(samples["full"]["reopened"], int(key in ("candidate", "drain")))
            shared = samples["shared"]
            self.assertEqual((shared["held"], shared["refs"], shared["queued"], shared["partial"]),
                             (1, 2, 1, 1))

    def test_check_rejects_altered_source_identity_output_or_digest(self):
        for path, value in [(("commit",), "0" * 40), (("cases", "candidate", "sweep_sha256"), ""),
                            (("cases", "purge", "samples", "partial", "output"), "NEW")]:
            data = deepcopy(self.data)
            obj = data
            for key in path[:-1]:
                obj = obj[key]
            obj[path[-1]] = value
            with self.assertRaises(ValueError):
                zephyrpipe.check(data)

    def test_missing_cache_in_offline_mode(self):
        with TemporaryDirectory() as tmp, patch("ports.loader.read_url", side_effect=AssertionError), \
                redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            for module in (zephyrpipe, c5):
                with patch.object(module, "CACHE", Path(tmp)), \
                        patch.object(module, "_compile", side_effect=AssertionError):
                    self.assertEqual(main(["run", "--case", module.__name__.split(".")[-1], "--offline"]), 2)
