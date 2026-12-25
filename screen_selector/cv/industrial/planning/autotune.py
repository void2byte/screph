from __future__ import annotations

from dataclasses import dataclass, field
import itertools
import json
import math
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np

from ..domain.diagnostics import IndustrialDiagnostic
from ..steps.methods import FindContoursStep, ThresholdMaskStep


INDUSTRIAL_AUTOTUNE_REQUEST_SCHEMA = "industrial-autotune-request.v1"
INDUSTRIAL_AUTOTUNE_MAX_TRIALS = 256


@dataclass(frozen=True)
class IndustrialAutotuneRequest:
    target_step_type: str
    search_space: dict[str, tuple[Any, ...] | list[Any]]
    objective: dict[str, Any]
    schema_version: str = INDUSTRIAL_AUTOTUNE_REQUEST_SCHEMA
    base_params: dict[str, Any] = field(default_factory=dict)
    max_trials: int = 128
    accept_policy: str = "review_required"
    trials_ref: str = "autotune/trials.jsonl"


@dataclass(frozen=True)
class IndustrialAutotuneTrial:
    trial: int
    params: dict[str, Any]
    metrics: dict[str, Any]
    score: float
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "trial": int(self.trial),
            "params": dict(self.params),
            "metrics": dict(self.metrics),
            "score": float(self.score),
            "passed": bool(self.passed),
        }


@dataclass(frozen=True)
class IndustrialAutotuneResult:
    status: str
    params: dict[str, Any]
    score: float
    trials_ref: str
    trials: tuple[IndustrialAutotuneTrial, ...] = ()
    diagnostics: tuple[IndustrialDiagnostic, ...] = ()
    alternatives: tuple[dict[str, Any], ...] = ()
    requires_review: bool = True

    @property
    def trials_jsonl(self) -> str:
        return "".join(
            json.dumps(
                trial.to_dict(),
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
            for trial in self.trials
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "params": dict(self.params),
            "score": float(self.score),
            "trials_ref": self.trials_ref,
            "requires_review": bool(self.requires_review),
            "alternatives": [dict(item) for item in self.alternatives],
            "diagnostics": [item.to_dict() for item in self.diagnostics],
        }


def run_industrial_autotune(
    request: IndustrialAutotuneRequest,
    image: np.ndarray,
    *,
    output_dir: str | Path | None = None,
) -> IndustrialAutotuneResult:
    diagnostics = _validate_request(request)
    if diagnostics:
        return IndustrialAutotuneResult(
            status="invalid_request",
            params={},
            score=0.0,
            trials_ref=str(request.trials_ref),
            diagnostics=tuple(diagnostics),
            requires_review=True,
        )
    combinations = list(_bounded_param_grid(request.search_space, request.max_trials))
    trials: list[IndustrialAutotuneTrial] = []
    threshold_step = ThresholdMaskStep()
    contours_step = FindContoursStep()
    for trial_index, candidate_params in enumerate(combinations, start=1):
        params = {**dict(request.base_params), **candidate_params}
        threshold_result = threshold_step.run_as_step(image, params, {})
        if threshold_result.normalized_issues():
            metrics = {
                "error": threshold_result.normalized_issues()[0].message,
                "code": threshold_result.normalized_issues()[0].code,
            }
            trials.append(
                IndustrialAutotuneTrial(
                    trial=trial_index,
                    params=params,
                    metrics=metrics,
                    score=0.0,
                    passed=False,
                )
            )
            continue
        contours_result = contours_step.run_as_step(
            image,
            {"area_min": 1.0, "area_max": 1000000000.0},
            {"mask": threshold_result.mask},
        )
        contours = list(contours_result.contours or [])
        metrics = _contour_metrics(threshold_result.mask, contours)
        score, passed = _score_objective(request.objective, metrics)
        trials.append(
            IndustrialAutotuneTrial(
                trial=trial_index,
                params=params,
                metrics=metrics,
                score=score,
                passed=passed,
            )
        )
    result = _result_from_trials(request, tuple(trials))
    if output_dir is not None:
        _write_trials(Path(output_dir), result)
    return result


def _validate_request(
    request: IndustrialAutotuneRequest,
) -> list[IndustrialDiagnostic]:
    diagnostics: list[IndustrialDiagnostic] = []
    if request.schema_version != INDUSTRIAL_AUTOTUNE_REQUEST_SCHEMA:
        diagnostics.append(
            _diagnostic(
                "invalid_autotune_request",
                "Industrial auto-tune schema_version is invalid.",
                {"schema_version": request.schema_version},
            )
        )
    if request.target_step_type != "threshold_mask":
        diagnostics.append(
            _diagnostic(
                "unsupported_autotune_target",
                "Industrial auto-tune MVP supports only target_step_type='threshold_mask'.",
                {"target_step_type": request.target_step_type},
            )
        )
    if not request.search_space:
        diagnostics.append(
            _diagnostic(
                "invalid_search_space",
                "Industrial auto-tune search_space must not be empty.",
            )
        )
    for name, values in request.search_space.items():
        if name not in {"method", "threshold", "block_size", "c_value", "invert"}:
            diagnostics.append(
                _diagnostic(
                    "invalid_search_space",
                    f"Unsupported threshold_mask search parameter: {name!r}.",
                    {"param": name},
                )
            )
        if not isinstance(values, (list, tuple)) or not values:
            diagnostics.append(
                _diagnostic(
                    "invalid_search_space",
                    "Each auto-tune search_space entry must be a non-empty list.",
                    {"param": name},
                )
            )
    objective_kind = str(request.objective.get("kind") or "")
    if objective_kind != "contour_count_range":
        diagnostics.append(
            _diagnostic(
                "unsupported_autotune_objective",
                "Industrial auto-tune MVP supports only contour_count_range objective.",
                {"kind": objective_kind},
            )
        )
    else:
        try:
            minimum = int(request.objective.get("min"))
            maximum = int(request.objective.get("max"))
        except (TypeError, ValueError):
            diagnostics.append(
                _diagnostic(
                    "invalid_autotune_objective",
                    "contour_count_range objective requires integer min and max.",
                )
            )
        else:
            if minimum < 0 or maximum < minimum:
                diagnostics.append(
                    _diagnostic(
                        "invalid_autotune_objective",
                        "contour_count_range objective requires 0 <= min <= max.",
                        {"min": minimum, "max": maximum},
                    )
                )
    try:
        max_trials = int(request.max_trials)
    except (TypeError, ValueError):
        max_trials = 0
    if max_trials <= 0 or max_trials > INDUSTRIAL_AUTOTUNE_MAX_TRIALS:
        diagnostics.append(
            _diagnostic(
                "invalid_autotune_bounds",
                f"Auto-tune max_trials must be between 1 and {INDUSTRIAL_AUTOTUNE_MAX_TRIALS}.",
                {"max_trials": request.max_trials},
            )
        )
    return diagnostics


def _bounded_param_grid(
    search_space: dict[str, tuple[Any, ...] | list[Any]],
    max_trials: int,
) -> Iterable[dict[str, Any]]:
    keys = tuple(search_space)
    values = [tuple(search_space[key]) for key in keys]
    for index, combination in enumerate(itertools.product(*values), start=1):
        if index > int(max_trials):
            break
        yield dict(zip(keys, combination))


def _contour_metrics(mask: Any, contours: list[Any]) -> dict[str, Any]:
    areas = [float(cv2.contourArea(contour)) for contour in contours]
    return {
        "contour_count": len(contours),
        "foreground_pixels": int(np.count_nonzero(mask)) if mask is not None else 0,
        "contour_area_total": float(sum(areas)),
        "contour_area_max": float(max(areas)) if areas else 0.0,
    }


def _score_objective(
    objective: dict[str, Any],
    metrics: dict[str, Any],
) -> tuple[float, bool]:
    minimum = int(objective["min"])
    maximum = int(objective["max"])
    count = int(metrics.get("contour_count", 0))
    if minimum <= count <= maximum:
        span = max(float(maximum - minimum + 1), 1.0)
        center = (minimum + maximum) / 2.0
        distance = abs(float(count) - center)
        return max(0.75, 1.0 - distance / span), True
    if count < minimum:
        denominator = max(float(minimum), 1.0)
        return max(0.0, 0.5 * (float(count) / denominator)), False
    denominator = max(float(count), 1.0)
    return max(0.0, 0.5 * (float(maximum) / denominator)), False


def _result_from_trials(
    request: IndustrialAutotuneRequest,
    trials: tuple[IndustrialAutotuneTrial, ...],
) -> IndustrialAutotuneResult:
    if not trials:
        return IndustrialAutotuneResult(
            status="no_candidate",
            params={},
            score=0.0,
            trials_ref=str(request.trials_ref),
            trials=trials,
            diagnostics=(
                _diagnostic(
                    "no_autotune_trials",
                    "Auto-tune did not execute any trials.",
                ),
            ),
            requires_review=True,
        )
    ranked = sorted(trials, key=lambda item: item.score, reverse=True)
    best = ranked[0]
    passed = [trial for trial in ranked if trial.passed]
    if not passed:
        return IndustrialAutotuneResult(
            status="no_candidate",
            params={},
            score=float(best.score),
            trials_ref=str(request.trials_ref),
            trials=trials,
            diagnostics=(
                _diagnostic(
                    "autotune_objective_not_met",
                    "No auto-tune candidate satisfied the objective.",
                    {"best_score": best.score, "best_params": best.params},
                ),
            ),
            requires_review=True,
        )
    best = passed[0]
    alternatives = tuple(
        {
            "params": dict(trial.params),
            "score": float(trial.score),
            "metrics": dict(trial.metrics),
        }
        for trial in passed[1:4]
        if math.isclose(trial.score, best.score, abs_tol=0.05)
    )
    return IndustrialAutotuneResult(
        status="candidate_found",
        params=dict(best.params),
        score=float(best.score),
        trials_ref=str(request.trials_ref),
        trials=trials,
        alternatives=alternatives,
        requires_review=str(request.accept_policy or "").strip().lower() != "auto_accept",
    )


def _write_trials(output_dir: Path, result: IndustrialAutotuneResult) -> None:
    target = output_dir / result.trials_ref
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(result.trials_jsonl, encoding="utf-8")


def _diagnostic(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> IndustrialDiagnostic:
    return IndustrialDiagnostic(
        code=code,
        message=message,
        details=dict(details or {}),
    )
