import json
import tempfile
import unittest
from pathlib import Path

from gem_brand_gate import GATE_NAME, evaluate_brand_gate


class BrandGateTests(unittest.TestCase):
    def run_gate(self, text, extra_files=()):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "Tender.txt").write_text(text, encoding="utf-8")
            for name, contents in extra_files:
                (folder / name).write_text(contents, encoding="utf-8")
            result = evaluate_brand_gate(folder)
            self.assertTrue((folder / GATE_NAME).exists())
            return result

    def test_other_make_without_alternative_is_locked(self):
        result = self.run_gate("Battery make: Exide is required.")
        self.assertEqual(result["verdict"], "BRAND-LOCKED")
        self.assertEqual(result["evidence"][0]["brand"], "Exide")

    def test_other_make_with_equivalent_is_allowed(self):
        result = self.run_gate("Brand: Amaron or equivalent, suitable for the battery bank.")
        self.assertEqual(result["verdict"], "ALTERNATIVES ALLOWED")

    def test_rico_alongside_other_make_passes(self):
        result = self.run_gate("Approved makes: RICO / Exide make batteries.")
        self.assertEqual(result["verdict"], "PASS")

    def test_buyer_name_is_not_auto_locked(self):
        result = self.run_gate("Buyer organisation: Bangalore Metro Rail Corporation. OEM: Bangalore Metro Rail.")
        self.assertEqual(result["verdict"], "UNSURE")

    def test_existing_equipment_brand_is_not_a_tendered_item_lock(self):
        result = self.run_gate("Batteries must be compatible with the existing M/s. Numeric make UPS system.")
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["evidence"][0]["relation"], "referenced_equipment")

    def test_unread_downloaded_file_needs_review(self):
        result = self.run_gate("Brand: RICO", [("ATC.doc", "not readable here")])
        self.assertEqual(result["verdict"], "UNSURE")


if __name__ == "__main__":
    unittest.main()
