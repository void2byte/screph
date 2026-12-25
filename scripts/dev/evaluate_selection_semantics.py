"""Evaluate the deterministic rules-only policy on an explicit regression corpus.

Run from the repository root with ``python -m scripts.dev.evaluate_selection_semantics``.
This is an offline engineering corpus, not a probability calibration or an LLM eval.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from selection_semantics.matcher import match_text


DEFAULT_CORPUS = Path(__file__).resolve().parents[2] / "tests/selection_semantics_rule_cases.json"


def evaluate_cases(cases: list[dict], *, threshold: float = 0.72) -> dict:
    rows = []
    for case in cases:
        result = match_text(case["text"], case.get("context"))
        best = result.best_intent
        disposition = "abstain"
        if best is not None and not result.requires_clarification and best.confidence >= threshold:
            disposition = "review" if best.requires_review else "apply"
        expected = case["expected"]
        correct = disposition == expected["disposition"]
        if disposition != "abstain":
            correct = correct and best.action == expected.get("action") and all(
                getattr(best, key) == value for key, value in expected.get("slots", {}).items()
            )
        rows.append({
            "id": case["id"], "language": case["language"], "group": case["group"],
            "disposition": disposition, "expected": expected["disposition"],
            "correct": correct, "action": best.action if best else "",
            "rule_id": best.rule_id if best else "", "score": best.confidence if best else None,
            "diagnostics": [item["code"] for item in result.diagnostics],
        })

    applied = [row for row in rows if row["disposition"] == "apply"]
    counts = Counter(row["disposition"] for row in rows)
    mutations = [row for row in applied if row["action"] not in {"request_tool_mode", "reject_pending_review"}]
    return {
        "scope": "deterministic rules_only; no GUI owner validation or LLM execution",
        "score_kind": "rule_heuristic", "threshold": threshold, "cases": len(rows),
        "correct": sum(row["correct"] for row in rows),
        "dispositions": dict(counts),
        "automatic_precision": sum(row["correct"] for row in applied) / len(applied) if applied else None,
        "mutation_or_confirm_precision": sum(row["correct"] for row in mutations) / len(mutations) if mutations else None,
        "abstain_rate": counts["abstain"] / len(rows) if rows else None,
        "review_rate": counts["review"] / len(rows) if rows else None,
        "by_language": {
            language: {
                "cases": sum(row["language"] == language for row in rows),
                "correct": sum(row["correct"] for row in rows if row["language"] == language),
            }
            for language in sorted({row["language"] for row in rows})
        },
        "failures": [row for row in rows if not row["correct"]],
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--threshold", type=float, default=0.72)
    args = parser.parse_args()
    if not 0.0 <= args.threshold <= 1.0:
        parser.error("threshold must be finite and between 0 and 1")
    corpus = json.loads(args.corpus.read_text(encoding="utf-8"))
    result = evaluate_cases(corpus["cases"], threshold=args.threshold)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 1 if result["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
