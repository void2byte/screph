"""Hardware benchmark of template search: every executor of this computer on one test set.

The set is a list of frames with a template and its threshold. Each case is
measured on the whole frame and on smaller areas around the processor's best
position, because the answer depends on the area: a small search is faster on
the processor, a large one on a device. Executors alternate inside every round
so that background load falls on all of them alike.

A device is ``verified`` only when on every measurement it gave the processor's
decisions: the same positions above the threshold (positions whose processor
score lies within ``BORDERLINE`` of the threshold are counted apart) and an
equally good best position. The benchmark names a preferred device for ties.
Every verified GPU with a measured gain can win an individual request.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import itertools
import json
from pathlib import Path
from statistics import median
import time

import numpy as np

from vision import compute_inventory, opencl_runtime, template_compute
from vision.template_compute import PROCESSOR, CostModel, measured_times, ranked_devices

SET_SCHEMA = 1
SEARCH_AREAS = ((640, 360), (320, 180), (128, 96))  # besides the whole frame
BORDERLINE = 0.002
MAX_SCORE_DIFFERENCE = 0.01
DEFAULT_REPEATS = 5
# The run measures template search alone. A discrete card usually carries other work at the
# same time (the text model, a game, a virtual machine), which this run does not see, so a
# device sharing memory with the processor is preferred while it saves at least this share
# of the best saving.
SHARED_MEMORY_SHARE = 0.8


@dataclass(frozen=True)
class TemplateCase:
    name: str
    frame: np.ndarray  # BGR uint8
    template: np.ndarray  # BGR uint8
    threshold: float


def builtin_cases() -> tuple[TemplateCase, ...]:
    """A generated interface-like frame with templates of several sizes; for a computer without own images."""
    import cv2

    rng = np.random.default_rng(1217)
    frame = np.empty((1080, 1920, 3), dtype=np.uint8)
    frame[:] = np.linspace(18, 46, 1920, dtype=np.uint8)[None, :, None]
    frame += rng.integers(0, 6, frame.shape, dtype=np.uint8)
    for _ in range(260):
        x, y = int(rng.integers(0, 1860)), int(rng.integers(0, 1040))
        w, h = int(rng.integers(12, 220)), int(rng.integers(8, 60))
        colour = tuple(int(value) for value in rng.integers(30, 230, 3))
        cv2.rectangle(frame, (x, y), (x + w, y + h), colour, -1 if rng.random() < 0.35 else 1)
    for index in range(140):
        x, y = int(rng.integers(0, 1800)), int(rng.integers(14, 1070))
        colour = tuple(int(value) for value in rng.integers(120, 256, 3))
        cv2.putText(frame, f"Item {index * 37 % 997}", (x, y), cv2.FONT_HERSHEY_SIMPLEX,
                    float(rng.uniform(0.35, 0.7)), colour, 1, cv2.LINE_AA)
    cases = []
    for width, height in ((16, 16), (32, 24), (60, 15), (90, 21), (160, 40), (120, 120)):
        x, y = int(rng.integers(100, 1920 - 100 - width)), int(rng.integers(100, 1080 - 100 - height))
        cv2.putText(frame, "Ab", (x + 1, y + height - 2), cv2.FONT_HERSHEY_SIMPLEX, height / 32, (250, 250, 250), 1)
        cases.append((f"builtin-{width}x{height}", (x, y, width, height)))
    return tuple(TemplateCase(name, frame, frame[y:y + h, x:x + w].copy(), 0.9) for name, (x, y, w, h) in cases)


def _write_png(path: Path, pixels: np.ndarray) -> None:
    import cv2

    done, data = cv2.imencode(".png", pixels)
    if not done:
        raise ValueError(f"Cannot encode {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.tobytes())


def _read_png(path: Path) -> np.ndarray:
    import cv2

    pixels = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    if pixels is None or pixels.dtype != np.uint8:
        raise ValueError(f"Cannot read a test image: {path.name}")
    return pixels


def save_cases(directory, cases, source: dict) -> dict:
    """Store a test set as lossless PNG files with a manifest; equal frames are stored once."""
    directory = Path(directory)
    rows = []
    for case in cases:
        files = {}
        for role, pixels in (("frame", case.frame), ("template", case.template)):
            pixels = np.ascontiguousarray(pixels)
            digest = hashlib.sha256(pixels.tobytes() + repr(pixels.shape).encode()).hexdigest()[:16]
            files[role] = f"{role}s/{digest}.png"
            if not (directory / files[role]).exists():
                _write_png(directory / files[role], pixels)
        rows.append({"name": case.name, "threshold": float(case.threshold), **files})
    manifest = {"schema": SET_SCHEMA, "source": source, "cases": rows,
                "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (directory / "set.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def load_cases(directory) -> tuple[tuple[TemplateCase, ...], dict]:
    directory = Path(directory)
    manifest = json.loads((directory / "set.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != SET_SCHEMA or not manifest.get("cases"):
        raise ValueError("The stored test set is empty or of another version: collect it again")
    frames = {}
    cases = []
    for row in manifest["cases"]:
        if row["frame"] not in frames:
            frames[row["frame"]] = _read_png(directory / row["frame"])
        cases.append(TemplateCase(row["name"], frames[row["frame"]], _read_png(directory / row["template"]),
                                  float(row["threshold"])))
    return tuple(cases), manifest


def _areas(case: TemplateCase, best_x: int, best_y: int):
    height, width = case.frame.shape[:2]
    th, tw = case.template.shape[:2]
    yield case.frame
    for area_w, area_h in SEARCH_AREAS:
        if area_w >= width or area_h >= height or area_w < tw or area_h < th:
            continue
        x = min(max(best_x - (area_w - tw) // 2, 0), width - area_w)
        y = min(max(best_y - (area_h - th) // 2, 0), height - area_h)
        yield case.frame[y:y + area_h, x:x + area_w]


def _decisions(reference: np.ndarray, actual: np.ndarray, threshold: float) -> dict:
    flipped = (actual >= threshold) != (reference >= threshold)
    clear = flipped & (np.abs(reference - threshold) > BORDERLINE)
    best = np.unravel_index(int(np.argmax(actual)), actual.shape)
    return {"max_difference": float(np.max(np.abs(actual - reference))),
            "flips": int(np.count_nonzero(clear)),
            "borderline_flips": int(np.count_nonzero(flipped) - np.count_nonzero(clear)),
            # Another position is an equal answer only when the processor scores it as high as its own best.
            "best_moved": int(float(reference.max()) - float(reference[best]) > BORDERLINE)}


def fit_cost_model(samples) -> CostModel:
    """Least relative error over ``(search_pixels, positions, template_pixels, ms)`` with no negative term."""
    rows = np.array([[1.0, search / 1e6, positions * template / 1e9] for search, positions, template, _ms in samples])
    times = np.array([ms for *_sizes, ms in samples], dtype=np.float64)
    weights = 1.0 / np.maximum(times, 1e-3)
    best = None
    for size in (3, 2, 1):
        for columns in itertools.combinations(range(3), size):
            solution, *_rest = np.linalg.lstsq(rows[:, columns] * weights[:, None], times * weights, rcond=None)
            if np.any(solution < 0) or not np.all(np.isfinite(solution)):
                continue
            terms = np.zeros(3)
            terms[list(columns)] = solution
            error = float(np.sum(((rows @ terms - times) * weights) ** 2))
            if best is None or error < best[0] - 1e-12:
                best = (error, terms)
    if best is None:
        raise ValueError("No cost model fits the measurements")
    return CostModel(*(float(value) for value in best[1]))


def _load_percent():
    try:
        import psutil
    except ImportError:
        return None
    return float(psutil.cpu_percent(interval=0.5))


def run(cases, *, devices=None, repeats: int = DEFAULT_REPEATS, progress=None, set_description=None) -> dict:
    """Measure every case on the processor and on ``devices`` (default: every OpenCL GPU)."""
    import cv2

    if not cases or not 1 <= int(repeats) <= 50:
        raise ValueError("A benchmark needs test cases and 1..50 repeats")
    facts = compute_inventory.inventory()
    wanted = ([row["key"] for row in facts["opencl_devices"] if row["kind"] == "gpu"]
              if devices is None else list(dict.fromkeys(devices)))
    load_before = _load_percent()
    started = time.perf_counter()
    correlators, executors = {}, {PROCESSOR: {"verified": True}}
    for key in wanted:
        try:
            correlators[key] = template_compute.open_correlator(opencl_runtime.device(key))
            executors[key] = {"verified": True}
        except Exception as error:  # a device that cannot start is a result, not a failure of the run
            executors[key] = {"verified": False, "error": f"{type(error).__name__}: {error}"[:300]}
    order = [PROCESSOR, *correlators]
    cells = []
    try:
        for case in cases:
            template = np.ascontiguousarray(case.template)
            if template.ndim != 3 or template.shape[2] != 3 or case.frame.dtype != np.uint8:
                raise ValueError(f"Test case {case.name} is not a BGR uint8 pair")
            whole = cv2.matchTemplate(case.frame, template, cv2.TM_CCOEFF_NORMED)
            best_y, best_x = np.unravel_index(int(np.argmax(whole)), whole.shape)
            for area in _areas(case, int(best_x), int(best_y)):
                reference = whole if area is case.frame else cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
                usable = [key for key in order if key == PROCESSOR or
                          (executors[key]["verified"] and correlators[key].accepts(area.shape, template.shape))]
                times = {key: [] for key in usable}
                checks = {}
                for round_index in range(-1, int(repeats)):  # one warm-up round
                    shift = round_index % len(usable)
                    for key in usable[shift:] + usable[:shift]:
                        start = time.perf_counter()
                        if key == PROCESSOR:
                            scores = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
                        else:
                            if key not in times:
                                continue
                            try:
                                scores = correlators[key].correlate(area, template)
                            except (OSError, RuntimeError) as error:
                                executors[key] = {"verified": False, "error": str(error)[:300]}
                                del times[key]
                                checks.pop(key, None)
                                continue
                        elapsed = (time.perf_counter() - start) * 1000.0
                        if round_index >= 0:
                            times[key].append(elapsed)
                        if key != PROCESSOR:
                            if scores.shape != reference.shape or not np.isfinite(scores).all():
                                executors[key] = {"verified": False, "error": "invalid score map"}
                                del times[key]
                                checks.pop(key, None)
                                continue
                            seen = _decisions(reference, scores, case.threshold)
                            kept = checks.setdefault(key, seen)
                            for name, value in seen.items():
                                kept[name] = max(kept[name], value)
                th, tw = template.shape[:2]
                cell = {"case": case.name, "template": [tw, th], "area": [area.shape[1], area.shape[0]],
                        "threshold": float(case.threshold), "above": int(np.count_nonzero(reference >= case.threshold)),
                        "ms": {key: round(median(value), 3) for key, value in times.items()},
                        "checks": checks}
                cells.append(cell)
                if progress is not None:
                    progress(cell)
    finally:
        for correlator in correlators.values():
            correlator.close()
    return summarize(cells, executors, facts=facts, repeats=int(repeats), set_description=set_description,
                     load_percent=[load_before, _load_percent()], seconds=time.perf_counter() - started)


def _sizes(cell):
    (tw, th), (width, height) = cell["template"], cell["area"]
    return width * height, (width - tw + 1) * (height - th + 1), tw * th


def summarize(cells, executors, *, facts, repeats, set_description=None, load_percent=None, seconds=0.0) -> dict:
    """Verdicts, cost models and the selection from measured cells (also used to re-read stored cells)."""
    executors = {key: dict(value) for key, value in executors.items()}
    for key, entry in executors.items():
        measured = [cell for cell in cells if key in cell["ms"]]
        if not measured:
            entry["verified"] = False
            continue
        entry["model"] = fit_cost_model([(*_sizes(cell), cell["ms"][key]) for cell in measured]).to_dict()
        if key == PROCESSOR:
            continue
        checks = [cell["checks"][key] for cell in measured]
        entry["checks"] = {"cells": len(measured),
                           "max_difference": round(max(each["max_difference"] for each in checks), 6),
                           "flips": sum(each["flips"] for each in checks),
                           "borderline_flips": sum(each["borderline_flips"] for each in checks),
                           "best_moved": sum(each["best_moved"] for each in checks)}
        entry["verified"] = bool(entry.get("verified", True) and not entry["checks"]["flips"]
                                 and not entry["checks"]["best_moved"]
                                 and entry["checks"]["max_difference"] <= MAX_SCORE_DIFFERENCE)
        faster = [cell for cell in measured if cell["ms"][key] < cell["ms"][PROCESSOR]]
        entry["faster_cells"] = len(faster)
        entry["saved_ms"] = round(sum(cell["ms"][PROCESSOR] - cell["ms"][key] for cell in faster), 2)
    candidates = [(entry["saved_ms"], key) for key, entry in executors.items()
                  if key != PROCESSOR and entry.get("verified") and entry.get("saved_ms", 0) > 0]
    selected, reason = None, "no verified device is faster than the processor on this set"
    if candidates:
        most, selected = max(candidates)
        reason = "saves the most time on this set"
        shared = {each["key"] for each in facts["opencl_devices"] if each.get("unified_memory")}
        close = [(saved, key) for saved, key in candidates if key in shared and saved >= SHARED_MEMORY_SHARE * most]
        if selected not in shared and close:
            selected = max(close)[1]
            reason = ("preferred on ties because it shares memory with the processor and saves at least "
                      f"{round(SHARED_MEMORY_SHARE * 100)} % of the best saving")
    result = {"created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "fingerprint": facts["fingerprint"], "machine": facts, "set": set_description or {},
              "repeats": repeats, "seconds": round(seconds, 1), "load_percent": load_percent or [],
              "executors": executors, "selected": selected, "selected_reason": reason, "cells": cells}
    if selected:
        processor = CostModel.from_dict(executors[PROCESSOR]["model"])
        models = {key: CostModel.from_dict(executors[key]["model"])
                  for key in (selected, *(name for _, name in candidates))}
        measured = measured_times(cells)
        agree, regret = 0, 0.0
        counts = {}
        for cell in cells:
            sizes = _sizes(cell)
            predictions = [(key, model.predict(*sizes)) for key, model in models.items() if key in cell["ms"]]
            ranked = ranked_devices(processor.predict(*sizes), predictions,
                                    measured[(*cell["area"], *cell["template"])])
            choice = ranked[0] if ranked else PROCESSOR
            counts[choice] = counts.get(choice, 0) + 1
            best = min([PROCESSOR, *(key for key, _ in predictions)], key=cell["ms"].get)
            agree += choice == best
            regret += cell["ms"][choice] - cell["ms"][best]
        # How well the per-request rule reproduces the measured winner on this set.
        result["rule"] = {"cells": len(cells), "agree": agree, "counts": counts, "regret_ms": round(regret, 2)}
    return result


def text_report(benchmark: dict) -> str:
    """A short table for a person; the same numbers as the data."""
    keys = list(benchmark["executors"])
    lines = [f"processor: {benchmark['machine']['cpu']['name']}; set: {benchmark['set'].get('kind', '?')}, "
             f"{len(benchmark['cells'])} measurements x {benchmark['repeats']} repeats, median ms"]
    lines.append("area        template    " + "  ".join(f"{key[:26]:>26}" for key in keys))
    for cell in benchmark["cells"]:
        area, template = "x".join(map(str, cell["area"])), "x".join(map(str, cell["template"]))
        values = "  ".join(f"{cell['ms'][key]:>26.2f}" if key in cell["ms"] else f"{'-':>26}" for key in keys)
        lines.append(f"{area:<11} {template:<11} {values}")
    for key, entry in benchmark["executors"].items():
        if key == PROCESSOR:
            continue
        if "checks" not in entry:
            lines.append(f"{key}: not measured ({entry.get('error', 'no measurement')})")
            continue
        checks = entry["checks"]
        lines.append(f"{key}: {'verified' if entry['verified'] else 'NOT verified'}; decisions differ in "
                     f"{checks['flips']} positions ({checks['borderline_flips']} more at the threshold), "
                     f"largest score difference {checks['max_difference']}; faster in "
                     f"{entry['faster_cells']} of {checks['cells']} measurements, saves {entry['saved_ms']} ms")
    lines.append(f"selected: {benchmark['selected'] or 'the processor'} ({benchmark['selected_reason']})")
    return "\n".join(lines)
