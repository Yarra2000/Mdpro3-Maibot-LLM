"""Validate proposed Combo data; this is not a duel engine or MaiBot plugin."""
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]


def reject_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=reject_duplicates)


def validate_document(document, validator):
    errors = [
        f"{'/'.join(map(str, error.absolute_path)) or '<root>'}: {error.message}"
        for error in validator.iter_errors(document)
    ]
    if errors:
        return errors
    cards = document["cards"]
    step_ids = [step["id"] for step in document["steps"]]
    if len(step_ids) != len(set(step_ids)):
        errors.append("Step IDs must be unique")
    if len(step_ids) > document["limits"]["max_actions"]:
        errors.append("max_actions is smaller than the number of steps")
    conditions = list(document["entry"]["all"])
    for step in document["steps"]:
        if step["action"]["card"] not in cards:
            errors.append(f"Unknown action card: {step['action']['card']}")
        conditions.extend(step["preconditions"])
        conditions.extend(step["postconditions"])
    for condition in conditions:
        if condition["type"] == "card_count":
            if condition["card"] not in cards:
                errors.append(f"Unknown condition card: {condition['card']}")
            if condition.get("max", condition["min"]) < condition["min"]:
                errors.append("card_count max must be >= min")
    return errors


def main():
    schema = load_json(ROOT / "schemas/combo.schema.json")
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    files = [Path(arg) for arg in sys.argv[1:]] if len(sys.argv) > 1 else sorted((ROOT / "combos").rglob("*.json"))
    if not files:
        print("FAIL: no Combo JSON files found", file=sys.stderr)
        return 1
    failed = False
    ids = set()
    for path in files:
        try:
            document = load_json(path)
            errors = validate_document(document, validator)
            if not errors:
                if document["id"] in ids:
                    errors.append(f"Duplicate Combo ID: {document['id']}")
                ids.add(document["id"])
        except (OSError, ValueError) as exc:
            errors = [str(exc)]
        if errors:
            failed = True
            print(f"FAIL {path}")
            for error in errors:
                print(f"  {error}")
        else:
            state = "enabled; gameplay not checked" if document["enabled"] else "disabled draft/template"
            print(f"PASS {path.name} ({state})")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
