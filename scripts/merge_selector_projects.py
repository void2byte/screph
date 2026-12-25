"""Plan or publish an explicit new canonical Selector project consolidation."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true")
    mode.add_argument("--verify", action="store_true", help="Verify real writer/reopen in private staging, then remove staging")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from screen_selector.selector.persistence.project_merge.contracts import read_inputs, MergeImageInput
    from screen_selector.selector.persistence.project_merge.service import plan_project_merge, publish_project_merge, validate_project_merge
    inputs, data = read_inputs(args.manifest)
    images = [MergeImageInput(Path(row["path"]), row["label"], row["sha256"], row.get("metadata", {}))
              for row in data.get("images", [])]
    plan = plan_project_merge(inputs, Path(data["destination"]), project_name=data["project_name"],
                              project_id=data.get("project_id"), images=images,
                              progress=lambda path: print(path, flush=True))
    outcome = {}
    try:
        if args.publish:
            outcome["publication"] = publish_project_merge(plan)
        elif args.verify:
            outcome["verification"] = validate_project_merge(plan)
    except (ValueError, OSError) as exc:
        plan.issues.append({"severity": "error", "code": "merge_materialization_failed", "detail": str(exc)})
    report = dict(plan.report(), **outcome)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(args.report), "inputs": len(plan.origins),
        "counts": report["counts"], "issues": report["issues"],
        "published": bool(report.get("publication"))}, ensure_ascii=False), flush=True)
    return int(any(issue.get("severity") == "error" for issue in report["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())
