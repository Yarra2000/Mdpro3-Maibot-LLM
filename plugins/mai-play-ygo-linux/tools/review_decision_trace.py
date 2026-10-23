"""Join private model and client journals. This does not contact a model or server."""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.decision_audit import execution_report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', type=Path, required=True)
    parser.add_argument('--question-id')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = execution_report(args.prefix)
    if args.question_id is not None:
        result['decisions'] = [r for r in result['decisions'] if r['question_id'] == args.question_id]
    body = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.write_text(body, encoding='utf-8')
    else:
        print(body)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
