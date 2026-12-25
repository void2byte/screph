"""One authorized frozen holdout evaluation. Never modifies policy or fixtures."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
import psutil

# Reuse exactly the frozen stage1 algorithms and assessment, not its dev loader.
from benchmark import ALGORITHMS, assess, run_algorithm

HERE = Path(__file__).resolve().parent
EXPECTED_MANIFEST_SHA = "8ebc7664376e666458ae456d873997ffa0daede682d346cd0bb1f57900692a9d"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify_sources():
    freeze = read_json(HERE / "holdout_freeze.json")
    content = dict(freeze)
    digest = content.pop("freeze_content_sha256")
    assert hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest() == digest
    for name, expected in freeze["source_sha256"].items():
        assert sha(ROOT / name) == expected, name
    assert sha(HERE / "holdout_manifest.json") == EXPECTED_MANIFEST_SHA
    manifest = read_json(HERE / "holdout_manifest.json")
    assert sha(HERE / "holdout_qt.py") == manifest["generator_sha256"]
    return freeze, manifest


def pixels(artifact, directory):
    path = directory / artifact["file"]
    assert path.parent.resolve() == directory.resolve()
    assert sha(path) == artifact["file_sha256"], path
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert image is not None and image.dtype == np.uint8
    assert list(image.shape) == artifact["shape"] and artifact["channels"] == "BGR"
    assert hashlib.sha256(image.tobytes(order="C")).hexdigest() == artifact["pixel_sha256"], path
    return image


def preflight(directory):
    freeze, manifest = verify_sources()
    ids = {row["id"] for row in manifest["scenes"]}
    expected = {f"holdout_{family}_{theme}_{dpi}_{kind}"
        for family in ("ribbon_chip", "split_badge") for theme in ("light", "dark")
        for dpi in (100, 150, 200) for kind in ("positive", "no_match", "duplicate")}
    assert len(manifest["scenes"]) == 36 and ids == expected
    for row in manifest["scenes"]:
        for key in ("source", "template"):
            pixels(row[key], directory)
        assert row["target_count"] == {"positive": 1, "no_match": 0, "duplicate": 2}[row["kind"]]
        assert len(row["targets"]) == row["target_count"]
        assert row["source_rendered_separately"] and row["template_scale"] == 1.
    return freeze, manifest


def worker(directory, case_id, algorithm):
    _, manifest = verify_sources()
    row = next(row for row in manifest["scenes"] if row["id"] == case_id)
    source, template = (pixels(row[key], directory) for key in ("source", "template"))
    truth = {"expected": {"positive": "unique", "no_match": "no_match", "duplicate": "ambiguous"}[row["kind"]],
             "targets": [obj["bbox_xyxy"] for obj in row["targets"]],
             "label_origin": "independent_Qt_component_identity_and_placement"}
    cv2.setNumThreads(1)
    process = psutil.Process()
    before = process.memory_info()
    start = time.perf_counter()
    result = run_algorithm(source, template, algorithm)
    elapsed = (time.perf_counter() - start) * 1000
    after = process.memory_info()
    return {"case_id": case_id, "kind": row["kind"], "family": row["family"],
        "theme": row["theme"], "dpi_percent": row["dpi_percent"], "algorithm": algorithm,
        "truth": truth, "source": row["source"], "template": row["template"],
        "output": result, "assessment": assess(result, truth), "elapsed_ms": elapsed,
        "memory": {"rss_before_bytes": before.rss, "rss_after_bytes": after.rss,
            "peak_before_bytes": before.peak_wset, "process_lifetime_peak_working_set_bytes": after.peak_wset,
            "peak_minus_rss_before_bytes": max(0, after.peak_wset - before.rss)}}


def summary(rows, freeze):
    output = {}
    for algorithm in ALGORITHMS:
        selected = [row for row in rows if row["algorithm"] == algorithm]
        output[algorithm] = {"count": len(selected),
            "correct_by_kind": {kind: sum(row["assessment"]["correct"] for row in selected if row["kind"] == kind)
                                for kind in ("positive", "no_match", "duplicate")},
            "false_unique": sum(row["assessment"]["false_unique"] for row in selected),
            "confusion": dict(Counter(f"{row['truth']['expected']} -> {row['output']['decision']}" for row in selected)),
            "median_ms": statistics.median(row["elapsed_ms"] for row in selected),
            "max_ms": max(row["elapsed_ms"] for row in selected),
            "max_process_peak_bytes": max(row["memory"]["process_lifetime_peak_working_set_bytes"] for row in selected)}
    current = output["gui1"]
    gates = freeze["gates"]
    passed = {"all_36_evaluated": current["count"] == 36,
        "false_unique": current["false_unique"] <= gates["false_unique_max_among_24_negatives"],
        "positive": current["correct_by_kind"]["positive"] >= gates["correct_unique_min_of_12"],
        "no_match": current["correct_by_kind"]["no_match"] >= gates["correct_no_match_min_of_12"],
        "duplicate": current["correct_by_kind"]["duplicate"] >= gates["correct_ambiguous_min_of_12"],
        "positive_loss_vs_baseline": output["best_score_baseline"]["correct_by_kind"]["positive"]
            - current["correct_by_kind"]["positive"] <= gates["positive_loss_max_vs_baseline"]}
    return {"algorithms": output, "gates_passed": passed, "quality_gate_passed": all(passed.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--freeze-only", action="store_true")
    parser.add_argument("--worker-case")
    parser.add_argument("--algorithm", choices=ALGORITHMS)
    args = parser.parse_args()
    if args.worker_case:
        print(json.dumps(worker(args.images, args.worker_case, args.algorithm), allow_nan=False))
        return
    if args.output_dir is None:
        parser.error("--output-dir required")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    freeze, manifest = preflight(args.images)
    evaluator = {"evaluator_sha256": sha(__file__), "manifest_sha256": EXPECTED_MANIFEST_SHA,
        "implementation_freeze_sha256": sha(HERE / "holdout_freeze.json"),
        "created_utc": datetime.now(timezone.utc).isoformat(), "scope": "one_evaluation_three_frozen_paths",
        "environment": {"python": sys.version, "platform": platform.platform(), "processor": platform.processor(),
            "opencv": cv2.__version__, "numpy": np.__version__, "psutil": psutil.__version__, "opencv_threads": 1},
        "measurement": "fresh process per scene/algorithm; one call excluding imports/decode, including diagnostic output; OS lifetime peak includes interpreter and images; no timing gate",
        "gates": freeze["gates"]}
    evaluator_path = args.output_dir / "evaluator_freeze.json"
    if args.freeze_only:
        with evaluator_path.open("x", encoding="utf-8") as stream:
            json.dump(evaluator, stream, indent=2)
        print("Preflight passed: 72 hashes; evaluator frozen; zero matcher calls")
        return
    recorded = read_json(evaluator_path)
    for key in ("evaluator_sha256", "manifest_sha256", "implementation_freeze_sha256", "environment", "gates"):
        assert recorded[key] == evaluator[key], key
    with (args.output_dir / "evaluation_started.json").open("x", encoding="utf-8") as stream:
        json.dump({"started_utc": datetime.now(timezone.utc).isoformat(), "evaluator": recorded}, stream, indent=2)
    rows, failures = [], []
    for index, row in enumerate(manifest["scenes"]):
        for algorithm in ALGORITHMS:
            completed = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--images", str(args.images.resolve()),
                "--worker-case", row["id"], "--algorithm", algorithm], cwd=ROOT, capture_output=True,
                text=True, encoding="utf-8", timeout=60)
            if completed.returncode:
                failures.append({"case_id": row["id"], "algorithm": algorithm, "stderr": completed.stderr})
            else:
                rows.append(json.loads(completed.stdout))
            (args.output_dir / "rows.json").write_text(json.dumps(rows, indent=2, allow_nan=False), encoding="utf-8")
        print(f"{index + 1}/36 {row['id']}", flush=True)
    preflight(args.images)
    report = {"evaluator": recorded, "source_sha256": freeze["source_sha256"], "failures": failures,
              "rows": rows, "summary": summary(rows, freeze) if not failures else None,
              "finished_utc": datetime.now(timezone.utc).isoformat()}
    (args.output_dir / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(report["summary"] or failures, indent=2))


if __name__ == "__main__":
    main()
