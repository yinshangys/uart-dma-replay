"""Check the portable view against the decoded board captures."""
import json
import re
import unittest

import showcase


def payload(page, name):
    match = re.search(r'<script type="application/json" id="' + name + r'">(.*?)</script>',
                      page, re.S)
    if not match:
        raise AssertionError(f"missing {name}")
    return json.loads(match[1])


class PortableView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = showcase.build()
        cls.view = payload(cls.html, "evidence")
        cls.records = payload(cls.view["diagnosis"], "data")["records"]

    def test_page_is_reproducible_and_offline(self):
        self.assertEqual(self.html.encode(), (showcase.ROOT/"workbench.html").read_bytes())
        for page in (self.html, self.view["diagnosis"]):
            self.assertNotRegex(page, r'(?i)<(?:link|img|script|iframe)\b[^>]*(?:href|src)\s*=')
            self.assertNotIn("模型预览", page)
            self.assertNotIn("@@DATA@@", page)

    def test_public_cases_are_embedded_without_external_files(self):
        self.assertEqual(self.view["incidents"].encode(), (showcase.ROOT/"incidents.html").read_bytes())
        self.assertIn('data-tab="public"', self.html)

    def test_all_controls_link_to_distinct_reports(self):
        self.assertEqual(len(self.records), 39)
        self.assertEqual(set(self.view["cases"]), {"1000000", "115200"})
        for group in self.view["cases"].values():
            self.assertEqual(len(group), 16)
            self.assertEqual(group["blind30"]["accepted"], 0)
            self.assertEqual(group["tail30"]["accepted"], 30)
            self.assertEqual(group["delayed"]["seq"], [5, 6, 7])
            self.assertEqual(group["damaged"]["seq"], [0, 1, 3, 4, 6, 7])
            for name, row in group.items():
                with self.subTest(key=row["case"]):
                    linked = [item for item in self.records if row["case"] in item["source"]]
                    self.assertEqual(len(linked), 1)
                    self.assertEqual(linked[0]["status"], "fault" if name in {
                        "blind30", "delayed", "damaged"} else "incomplete")
                    self.assertEqual(len(bytes.fromhex(linked[0]["tx"])), row["wire_size"])

    def test_hal_records_remain_separate_from_event_diagnoses(self):
        board = self.view["cube"]
        self.assertEqual(len(board["rows"]), 68)
        self.assertEqual(len(board["summary"]), 4)
        self.assertNotEqual(board["image"]["sha256"], board["hold_image"]["sha256"])
        for baud in (115200, 1000000):
            block = [x for x in board["rows"] if x["baud"] == baud]
            self.assertEqual(len(block), 34)
            self.assertEqual(sum(x["measured_pct"] is not None for x in block), 6)
            for kind, seq in [("checked", [6, 7]), ("cursor", [4, 1, 2, 3]*2+[4, 5, 6, 7])]:
                self.assertEqual([x["seq"] for x in block if x["case"] == "hold"
                                  and x["receiver"] == kind], [seq]*3)

    def test_separate_fixed_frame_run(self):
        long = self.view["long"]
        self.assertGreaterEqual(long["elapsed_s"], 1800)
        self.assertEqual((long["blocks"], long["frames"], long["wraps"]), (80, 5242880, 79))
        self.assertEqual(long["milestones"][-1][0], long["bytes"])
        self.assertEqual(self.records[0]["first_fault"]["index"], 10)
        self.assertEqual(self.records[1]["status"], "match")

    def test_serialized_input_cannot_close_the_script_tag(self):
        danger = "</script><i>untrusted</i>"
        page = showcase.render({"test": danger}, "test")
        self.assertNotIn(danger, page)
        self.assertEqual(payload(page, "evidence")["test"], danger)
