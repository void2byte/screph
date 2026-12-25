"""GUI1 dev comparison only; fresh process per case/method, no holdout access."""

import argparse
from collections import Counter
from dataclasses import asdict
import json
import math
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

from generate import case_specs, draw_component, generate, pixel_hash, render_case
from vision.cv_algorithms.gui_features import _bbox_iou, template_match
from vision.cv_algorithms.template_target import produce_template_candidates, decide_unique_template_target
from vision.cv_algorithms.template_target_contracts import TemplateSearchPolicy


ALGORITHMS = ("gui1", "best_score_baseline", "ordinary_top20")
PERFORMANCE_CASES = ("perf_fullhd_positive", "perf_fullhd_dense")


def load_case(case_id):
    for spec in case_specs():
        if spec["case_id"] == case_id:
            source, template, truth = render_case(spec)
            return spec, source, template, truth
    source = np.full((1080, 1920, 3), 247, np.uint8)
    if case_id == "perf_fullhd_positive":
        template = np.zeros((40, 64, 3), np.uint8)
        draw_component(template, 0, 0, 1., "ticket_mark", "light")
        bbox = draw_component(source, 815, 520, 1.5, "ticket_mark", "light")
        truth = {"expected": "unique", "targets": [bbox], "label_origin": "declared_layout"}
    elif case_id == "perf_fullhd_dense":
        template = np.random.default_rng(7715).integers(0, 256, (16, 16, 3), dtype=np.uint8)
        targets = []
        for y in range(0, 1080 - 15, 20):
            for x in range(0, 1920 - 15, 20):
                source[y:y + 16, x:x + 16] = template
                targets.append((x, y, x + 16, y + 16))
        truth = {"expected": "candidate_set_incomplete", "target_count": len(targets),
                 "targets": [], "label_origin": "declared_stress_grid_not_quality_corpus"}
    else:
        raise ValueError(case_id)
    return {"case_id": case_id, "split": "performance", "expected": truth["expected"]}, source, template, truth


def run_algorithm(source, template, algorithm):
    if algorithm == "gui1":
        candidates = produce_template_candidates(source, template)
        decision = decide_unique_template_target(candidates)
        return {"decision": decision.decision, "boxes": [list(row.bbox) for row in decision.groups],
                "candidate_set": asdict(candidates), "complete": candidates.complete,
                "counts_exact": candidates.counts_exact, "result": asdict(decision)}
    detections, mask, metrics = template_match(source, template, threshold=.9,
        scale_min=.5, scale_max=2., scale_steps=7, top_k=1 if algorithm == "best_score_baseline" else 20)
    if algorithm == "best_score_baseline":
        decision = "unique" if metrics["best_score"] >= .9 else "no_match"
    else:
        decision = "unique" if len(detections) == 1 else "ambiguous" if detections else "no_match"
    return {"decision": decision, "boxes": [row["bbox"] for row in detections],
            "detections": detections, "metrics": metrics,
            "mask_pixel_sha256": pixel_hash(mask)}


def assess(result, truth):
    expected = truth["expected"]
    localization = []
    for box in result["boxes"]:
        matches = [{"truth_index": i, "iou": _bbox_iou(box, target),
            "center_error_px": math.hypot((box[0] + box[2] - target[0] - target[2]) / 2,
                                         (box[1] + box[3] - target[1] - target[3]) / 2)}
            for i, target in enumerate(truth["targets"])]
        localization.append(max(matches, key=lambda row: row["iou"]) if matches else None)
    localized = (len(localization) == 1 and localization[0] is not None
                 and localization[0]["iou"] >= .8 and localization[0]["center_error_px"] <= 2.)
    correct = result["decision"] == expected and (expected != "unique" or localized)
    return {"correct": correct, "false_unique": expected != "unique" and result["decision"] == "unique",
            "localization": localization, "positive_localization_pass": bool(localized) if expected == "unique" else None}


def worker(case_id, algorithm):
    # psutil is an existing diagnostic dependency, used only by this dev runner.
    import psutil
    cv2.setNumThreads(1)
    spec, source, template, truth = load_case(case_id)
    process = psutil.Process()
    before = process.memory_info()
    start = time.perf_counter()
    result = run_algorithm(source, template, algorithm)
    elapsed = time.perf_counter() - start
    after = process.memory_info()
    peak = getattr(after, "peak_wset", None)
    return {"case": spec, "algorithm": algorithm, "source_shape": list(source.shape),
        "template_shape": list(template.shape), "source_pixel_sha256": pixel_hash(source),
        "template_pixel_sha256": pixel_hash(template), "truth": truth, "output": result,
        "assessment": assess(result, truth), "elapsed_ms": elapsed * 1000,
        "memory": {"rss_before_bytes": before.rss, "rss_after_bytes": after.rss,
                   "process_lifetime_peak_working_set_bytes": peak,
                   "peak_minus_rss_before_bytes": None if peak is None else max(0, peak - before.rss),
                   "peak_before_bytes": getattr(before, "peak_wset", None)}}


def summarize(rows):
    summaries = {}
    for algorithm in ALGORITHMS:
        dev = [row for row in rows if row["algorithm"] == algorithm and row["case"]["split"] == "dev"]
        elapsed = [row["elapsed_ms"] for row in dev]
        reasons = Counter(code for row in dev for code in row["output"].get("result", {}).get("reason_codes", []))
        summaries[algorithm] = {"dev_count": len(dev),
            "correct": sum(row["assessment"]["correct"] for row in dev),
            "false_unique": sum(row["assessment"]["false_unique"] for row in dev),
            "confusion": dict(Counter(f"{row['truth']['expected']} -> {row['output']['decision']}" for row in dev)),
            "correct_by_kind": {kind: sum(row["assessment"]["correct"] for row in dev if row["case"]["kind"] == kind)
                                for kind in ("positive", "no_match", "duplicate")},
            "reason_counts": dict(reasons), "median_ms": statistics.median(elapsed), "max_ms": max(elapsed),
            "max_process_peak_bytes": max(row["memory"]["process_lifetime_peak_working_set_bytes"] or 0 for row in dev)}
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir")
    parser.add_argument("--worker-case")
    parser.add_argument("--algorithm", choices=ALGORITHMS)
    args = parser.parse_args()
    if args.worker_case:
        print(json.dumps(worker(args.worker_case, args.algorithm), allow_nan=False))
        return
    if not args.output_dir:
        parser.error("--output-dir required")
    destination = Path(args.output_dir)
    manifest = generate(destination / "images")
    rows = []
    all_ids = [spec["case_id"] for spec in case_specs()] + list(PERFORMANCE_CASES)
    for index, case_id in enumerate(all_ids):
        for algorithm in ALGORITHMS:
            completed = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker-case", case_id,
                "--algorithm", algorithm], cwd=ROOT, capture_output=True, text=True, check=True, timeout=60)
            rows.append(json.loads(completed.stdout))
        print(f"{index + 1}/{len(all_ids)} {case_id}", flush=True)
    import hashlib
    source_paths = [Path(__file__), Path(__file__).with_name("generate.py"),
        ROOT / "vision/cv_algorithms/gui_features.py", ROOT / "vision/cv_algorithms/template_target.py",
        ROOT / "vision/cv_algorithms/template_target_contracts.py"]
    report = {"scope": "36dev_only_holdout_not_created_or_evaluated", "policy": asdict(TemplateSearchPolicy()),
        "environment": {"python": sys.version, "platform": platform.platform(), "machine": platform.machine(),
            "processor": platform.processor(), "opencv": cv2.__version__, "numpy": np.__version__, "opencv_threads": 1},
        "measurement": "fresh process per case and algorithm; one timed call excluding imports/render; OS lifetime peak working set includes interpreter/input; peak-minus-baseline is not exact algorithm allocation; no timing acceptance threshold",
        "baseline_semantics": "best_score_baseline treats best >= T as hypothetical unique; ordinary_top20 reports a count proxy, not an operation uniqueness guarantee",
        "source_sha256": {str(path.relative_to(ROOT)).replace('\\', '/'): hashlib.sha256(path.read_bytes()).hexdigest() for path in source_paths},
        "manifest_generator_sha256": manifest["generator_sha256"], "summary": summarize(rows), "rows": rows}
    (destination / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
