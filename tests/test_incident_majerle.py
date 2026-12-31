"""Offline tests for the consumer call contract of MaJerle #2."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from incidents import majerle as m


class MaJerleTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(m.RESULT.read_text(encoding="utf-8"))
        self.wrap, self.late, self.half = self.data["cases"]

    def test_reconstruction_and_controls(self):
        with patch("ports.loader.read_url", side_effect=AssertionError), \
                patch.object(m, "_compile", side_effect=AssertionError):
            m.check(self.data)
        for row in self.data["cases"]:
            self.assertEqual(row["tx"], row["before"]["rx"])
            self.assertEqual(row["tx"], row["after"]["rx"])
        self.assertEqual(self.wrap["before"]["calls"], [[[0, 32]], [[32, 32], [0, 0]], []])
        self.assertEqual(self.wrap["after"]["calls"], [[[0, 32]], [[32, 32]], []])
        self.assertEqual(self.late["before"], self.late["after"])
        self.assertEqual(self.half["before"], self.half["after"])

    def test_a_missing_or_shifted_empty_call_fails_even_with_equal_bytes(self):
        calls = self.wrap["before"]["calls"]
        zero = calls[1].pop()
        with self.assertRaises(ValueError):
            m.check(self.data)
        calls[2].append(zero)
        with self.assertRaises(ValueError):
            m.check(self.data)

    def test_regression_in_fixed_code(self):
        self.wrap["after"]["calls"][1].append([0, 0])
        with self.assertRaises(ValueError):
            m.check(self.data)

    def test_corrupted_controls(self):
        for row in [self.late, self.half]:
            with self.subTest(case=row["name"]):
                row["after"]["calls"][-1].append([0, 0])
                with self.assertRaises(ValueError):
                    m.check(self.data)
                row["after"]["calls"][-1].clear()
        self.late["events"][1]["ndtr"] = 64
        with self.assertRaises(ValueError):
            m.check(self.data)

    def test_rejects_identically_changed_payloads(self):
        self.wrap["tx"] = self.wrap["before"]["rx"] = self.wrap["after"]["rx"] = "00" * 64
        with self.assertRaises(ValueError):
            m.check(self.data)

    def test_false_is_not_a_zero_length(self):
        self.wrap["before"]["calls"][1][1][1] = False
        with self.assertRaises(ValueError):
            m.check(self.data)

    def test_changed_revision_and_missing_controls(self):
        self.data["revisions"]["before"]["commit"] = "0" * 40
        with self.assertRaises(ValueError):
            m.check(self.data)
        with self.assertRaises(ValueError):
            m.check(dict(json.loads(m.RESULT.read_text(encoding="utf-8")), cases=[self.wrap]))

    def test_missing_and_tampered_source_never_reaches_compiler(self):
        with tempfile.TemporaryDirectory() as root, patch.object(m, "CACHE", Path(root)), \
                patch("ports.loader.read_url", side_effect=AssertionError), \
                patch.object(m, "_compile", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "offline source missing"):
                m.run(offline=True)
            (m.CACHE / "before" / "main.c").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "unexpected source bytes"):
                m.run(offline=True)
