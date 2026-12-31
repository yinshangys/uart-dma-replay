from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch

import lab
import overview


class OverviewTests(unittest.TestCase):
    def test_deterministic_offline_report(self):
        html = overview.render()
        self.assertEqual(html.encode("utf8"), (lab.rtos.ROOT / "overview.html").read_bytes())
        self.assertNotIn("<script src=", html)
        self.assertNotIn("@DATA@", html)
        self.assertNotIn("https://", html)

    def test_preview_and_archived_failure_exclusion(self):
        self.assertNotIn("port_before", lab.MATRIX)
        for name, wait in (("port", 115000), ("live", 2220)):
            with self.subTest(kind=name), redirect_stdout(StringIO()) as out, patch(
                    "rtos.run_logged", side_effect=AssertionError):
                lab.main(["capture", name, "--target", "f407", "--baud", "1000000", "--preview"])
                self.assertIn(f"sleep {wait}", out.getvalue())

    def test_old_frame_never_counts_as_recovery(self):
        rows = lab.archive("live")
        incidents = [e for row in rows for e in row["incidents"]]
        self.assertEqual(sum(g["backlog"] for g in incidents), 233)
        self.assertEqual(sum(g["lost_bytes"] for g in incidents), 864)
        self.assertEqual([(x["first"], x["last"], x["resume"]) for x in rows[-1]["incidents"]],
                         [(4, 4, 5), (15, 16, 17)])
