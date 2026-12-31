"""Controls for three upstream projects, without network, compiler or a board."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engine import read_json
from incidents import betaflight, rtthread, tx, zephyr
from incidents.__main__ import main
from incidents.reports import collect
from incidents.view import render
from incidents.cards import cards


class TxSpaceTests(unittest.TestCase):
    def setUp(self):
        self.rows = read_json(betaflight.RESULT)["cases"]
        self.lookup = {(r["revision"], r["point"]): r for r in self.rows}
        self.trace = self.lookup["before", "split"]["sample"]

    def test_single_segment_cannot_change_free_space(self):
        for n in (2, 3, 7, 16):
            for head in range(n):
                for tail in range(n):
                    waiting = (head - tail) % n
                    for chunk in range(min(waiting, n - tail) + 1):
                        r = tx.inspect(dict(schema=tx.SCHEMA, capacity=n,
                                            before=dict(head=head, tail=tail, remaining=0),
                                            after=dict(head=head, tail=(tail + chunk) % n,
                                                       remaining=chunk),
                                            reported=n - 1 - waiting))
                        self.assertTrue(r["match"])
                        self.assertEqual(r["handed_off"], chunk)

    def test_different_failure_modes_and_retry(self):
        self.assertEqual(sum(r["trials"] for r in self.rows), 54620)
        self.assertEqual(sum(r["wrong"] for r in self.rows if r["revision"] == "after"), 0)
        split = tx.inspect(self.trace)
        self.assertEqual((split["reported"], split["expected"], split["false_full"]), (0, 1013, True))
        second = tx.inspect(self.lookup["before", "counter"]["sample"])
        self.assertEqual((second["delta"], second["false_full"]), (-2, False))
        for point in ("quiet", "before", "late"):
            self.assertEqual(self.lookup["before", point]["wrong"], 0)
        for point in ("split", "counter", "late"):
            self.assertEqual(self.lookup["after", point]["reads"], 2)
        self.assertEqual(self.lookup["after", "quiet"]["reads"], 1)

    def test_reject_changed_occupancy_or_two_segments(self):
        for state in (dict(head=8, tail=0, remaining=1), dict(head=9, tail=0, remaining=2),
                      dict(head=8, tail=1, remaining=3), dict(head=8, tail=0, remaining=True)):
            with self.subTest(state=state), self.assertRaises(ValueError):
                tx.inspect(dict(self.trace, after=state))
        # An active contiguous transfer ending at 1 cannot have 3 bytes left.
        bad = dict(head=2, tail=1, remaining=3)
        with self.assertRaisesRegex(ValueError, "boundary"):
            tx.inspect(dict(self.trace, before=bad, after=bad, capacity=8, reported=3))

    def test_boundary_zero_and_remaining_transfer(self):
        for tail, active, expected in [(0, 2, 3), (2, 2, 5), (0, 5, 0)]:
            state = dict(head=2, tail=tail, remaining=active)
            r = tx.inspect(dict(self.trace, before=state, after=state, capacity=8, reported=expected))
            self.assertTrue(r["match"])
            self.assertFalse(r["false_full"])

    def test_reject_malformed_input(self):
        for bad in (None, [], {}, dict(self.trace, reported=True), dict(self.trace, reported=-1),
                    dict(self.trace, capacity=65536), dict(self.trace, reported=2**32),
                    dict(self.trace, schema="uart-dma/v1"), dict(self.trace, extra=0),
                    dict(self.trace, before=dict(head=5, tail=2, remaining=2), capacity=5)):
            with self.subTest(data=bad), self.assertRaises(ValueError):
                tx.inspect(bad)

    def test_single_case_export_and_cli(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            out = Path(tmp) / "tx"
            with patch.object(zephyr, "check", side_effect=AssertionError):
                self.assertEqual(main(["check", "--case", "betaflight", "--out", str(out)]), 0)
            self.assertEqual({p.name for p in out.iterdir()},
                             {"incidents.html", "betaflight.json", "tx-before.json", "tx-after.json"})
            self.assertEqual(main(["tx", str(out / "tx-before.json")]), 1)
            self.assertEqual(main(["tx", str(out / "tx-after.json")]), 0)
            malformed = out / "bad.json"
            malformed.write_text('{"head":0,"head":0}', encoding="utf8")
            self.assertEqual(main(["tx", str(malformed)]), 2)
            self.assertEqual(main(["tx", str(out / "betaflight.json")]), 2)


class ProjectTests(unittest.TestCase):
    def test_cold_first_transfer_and_early_idle(self):
        rows = read_json(rtthread.RESULT)["cases"]
        self.assertEqual(sum(x["trials"] for x in rows), 5190)
        self.assertEqual(sum(x["short"] for x in rows if x["version"] == "after"), 0)
        samples = {(x["version"], x["route"]): x["sample"] for x in rows if x["ring"] == 128}
        for rev, lengths in [("before", [0, 0, 32]), ("after", [64, 64, 32])]:
            self.assertEqual([e["reported"] for e in samples[rev, "single"]["events"]], lengths)
            self.assertEqual(samples[rev, "split"]["total"], 160)
        self.assertEqual([e["reported"] for e in samples["before", "late_tc"]["events"]], [0, 1, 31])

    def test_shutdown_error_causes_recovery(self):
        data = read_json(zephyr.RESULT)
        self.assertEqual(sum(x["trials"] for x in data["cases"]), 253008)
        for row in data["cases"]:
            late = row["schedule"] == "late"
            new = row["revision"] == "after"
            s = row["sample"]
            self.assertEqual(s["first"], row["buffers"] * row["capacity"])
            self.assertEqual(s["restarts"], int(late and new))
            self.assertEqual(s["denied"], s["restarts"])
            self.assertEqual(s["following"], 0 if late and not new else 7)
            self.assertEqual(row["missing_tail"], row["trials"] if late and not new else 0)
        self.assertEqual(data["duplicate"]["after"], {"trials": 251, "rejected": 251, "retained": 251})
        self.assertEqual(data["duplicate"]["before"]["retained"], 0)

    def test_changed_evidence_and_no_source_fallback(self):
        for module in (zephyr, rtthread, betaflight):
            saved = read_json(module.RESULT)
            for edit in ("sample", "sweep_sha256"):
                bad = deepcopy(saved)
                bad["cases"][0][edit] = {} if edit == "sample" else "0" * 64
                with self.subTest(module=module, field=edit), self.assertRaises(ValueError):
                    module.check(bad)
            with TemporaryDirectory() as tmp, patch.object(module, "CACHE", Path(tmp)), \
                    patch.object(module, "_compile", side_effect=AssertionError), \
                    patch("ports.loader.read_url", side_effect=AssertionError):
                with self.assertRaisesRegex(ValueError, "offline source missing"):
                    module.run(offline=True)

    def test_reject_mismatched_tx_source_before_compiling(self):
        with TemporaryDirectory() as tmp, patch.object(betaflight, "CACHE", Path(tmp)), \
                patch.object(betaflight, "_compile", side_effect=AssertionError):
            (Path(tmp) / "serial_uart_ll.c").write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "unexpected source bytes"):
                betaflight.run(offline=True)

    def test_case_selection_and_links(self):
        self.assertRaises(ValueError, collect, case="invalid")
        one = cards(collect(case="rtthread"))
        self.assertEqual(len(one), 1)
        self.assertIn("/pull/6547", render(one))
        for bad in ("https://github.com/owner/repo/pull/0",
                    "https://github.com/owner/repo/pull/123?next=1",
                    "https://github.com/owner/../issues/1", "https://github.com.example/owner/repo/issues/1"):
            with self.assertRaises(ValueError):
                render([dict(one[0], url=bad)])
