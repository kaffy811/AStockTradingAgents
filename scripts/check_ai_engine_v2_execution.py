"""Verify a complete pass/fail/blocked report; never issue production release."""
import argparse
import json
from pathlib import Path

from ai_v2_execution_report import validate_candidate, validate_execution

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    cases = json.loads((root/'docs/ai-engine-v2/eval/cases.json').read_text())
    rows = json.loads((args.artifacts/'results.json').read_text())
    errors = validate_execution(cases, rows, args.artifacts) + validate_candidate(cases, rows, args.artifacts)
    print(json.dumps({'execution_report_valid': not errors, 'rows': len(rows), 'errors': errors,
                      'production_release_passed': False}, ensure_ascii=False))
    raise SystemExit(1 if errors else 0)
