"""Regression checks for malformed references and accidental template activation."""
from copy import deepcopy
import sys
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_combos import load_json, reject_duplicates, validate_document


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = load_json(ROOT / "combos/laundry-summon.template.json")
        schema = load_json(ROOT / "schemas/combo.schema.json")
        Draft202012Validator.check_schema(schema)
        cls.validator = Draft202012Validator(schema)

    def check_document(self, document):
        return validate_document(document, self.validator)

    def test_disabled_template_is_valid(self):
        self.assertEqual(self.check_document(self.template), [])

    def test_enabling_unresolved_template_fails(self):
        document = deepcopy(self.template)
        document["enabled"] = True
        self.assertTrue(self.check_document(document))

    def test_enabled_data_requires_compatibility(self):
        document = deepcopy(self.template)
        document.update(enabled=True, status="ready", replay_cases=["case-pending"])
        document["cards"]["laundry"]["code"] = 1
        self.assertTrue(self.check_document(document))

    def test_unknown_action_reference_fails(self):
        document = deepcopy(self.template)
        document["steps"][0]["action"]["card"] = "missing"
        self.assertIn("Unknown action card: missing", self.check_document(document))

    def test_unknown_condition_reference_fails(self):
        document = deepcopy(self.template)
        document["entry"]["all"][0]["card"] = "missing"
        self.assertIn("Unknown condition card: missing", self.check_document(document))

    def test_invalid_count_range_fails(self):
        document = deepcopy(self.template)
        document["entry"]["all"][0]["max"] = 0
        self.assertIn("card_count max must be >= min", self.check_document(document))

    def test_duplicate_steps_fail(self):
        document = deepcopy(self.template)
        document["steps"].append(deepcopy(document["steps"][0]))
        self.assertIn("Step IDs must be unique", self.check_document(document))

    def test_effect_requires_binding(self):
        document = deepcopy(self.template)
        document["steps"][0]["action"]["type"] = "activate_effect"
        self.assertTrue(self.check_document(document))

    def test_unknown_field_fails(self):
        document = deepcopy(self.template)
        document["enabeld"] = True
        self.assertTrue(self.check_document(document))

    def test_duplicate_json_keys_fail(self):
        with self.assertRaises(ValueError):
            reject_duplicates([("enabled", False), ("enabled", True)])


if __name__ == "__main__":
    unittest.main()
