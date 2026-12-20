import tempfile
import unittest
from pathlib import Path

from gem_keyword_gate import GATE_NAME, evaluate_keyword_gate


class KeywordGateTests(unittest.TestCase):
    def run_gate(self, text, extra_files=()):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "Tender.txt").write_text(text, encoding="utf-8")
            for name, contents in extra_files:
                (folder / name).write_text(contents, encoding="utf-8")
            result = evaluate_keyword_gate(folder)
            self.assertTrue((folder / GATE_NAME).exists())
            return result

    def test_each_restricted_keyword_blocks(self):
        result = self.run_gate("Tubular battery; IS:1651:2013; VRLA; SMF; sealed maintenance-free.")
        self.assertEqual(result["verdict"], "BLOCKED")
        self.assertEqual({item["keyword"] for item in result["evidence"]},
                         {"Tubular", "IS 1651", "VRLA", "SMF", "Sealed Maintenance Free"})

    def test_is_1652_and_plante_do_not_match(self):
        result = self.run_gate("IS 1652 Plante battery is required.")
        self.assertEqual(result["verdict"], "CLEAR")

    def test_explicitly_rejected_keyword_does_not_block(self):
        result = self.run_gate("VRLA batteries are not acceptable. SMF shall not be used.")
        self.assertEqual(result["verdict"], "CLEAR")
        self.assertEqual(len(result["excluded_evidence"]), 2)

    def test_csv_is_scanned(self):
        result = self.run_gate("No restricted terms.", [("BOQ.csv", "description\nSealed Maintenance Free battery")])
        self.assertEqual(result["verdict"], "BLOCKED")
        self.assertEqual(result["evidence"][0]["file"], "BOQ.csv")

    def test_unread_file_requires_review(self):
        result = self.run_gate("No restricted terms.", [("ATC.doc", "binary")])
        self.assertEqual(result["verdict"], "UNSURE")


if __name__ == "__main__":
    unittest.main()
