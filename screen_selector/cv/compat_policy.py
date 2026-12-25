from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


CV_COMPAT_POLICY_VERSION = "2026-05-06"
REMOVE_AFTER_SCHEMA_VERSION = "0.2.0"
REMOVE_AFTER_DATE = "2026-06-01"


@dataclass(frozen=True)
class CompatAliasPolicy:
    alias: str
    canonical: str
    owner: str
    status: str
    remove_after_schema_version: str = REMOVE_AFTER_SCHEMA_VERSION
    remove_after_date: str = REMOVE_AFTER_DATE
    removal_gate: str = ""
    notes: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "alias": self.alias,
            "canonical": self.canonical,
            "owner": self.owner,
            "status": self.status,
            "compat_policy_version": CV_COMPAT_POLICY_VERSION,
            "remove_after_schema_version": self.remove_after_schema_version,
            "remove_after_date": self.remove_after_date,
            "removal_gate": self.removal_gate,
            "notes": self.notes,
            "metadata": dict(self.metadata or {}),
        }
        return {key: value for key, value in payload.items() if value not in ("", {}, None)}


_MIGRATION_ONLY_GATE = (
    "Remove after saved projects/presets are rewritten through canonical serializers "
    "and tests assert no active schema emits the alias."
)


CLI_ALIAS_POLICIES: Dict[str, CompatAliasPolicy] = {
    "--legacy-input": CompatAliasPolicy(
        alias="--legacy-input",
        canonical="--import-legacy-automation-context",
        owner="action_cv_cli",
        status="deprecated_cli_alias",
        removal_gate=(
            "CLI help and tests use --import-legacy-automation-context; old alias "
            "is kept only for command history compatibility."
        ),
    ),
}

GENERIC_PARAM_ALIASES: Dict[str, str] = {
    "t1": "threshold1",
    "t2": "threshold2",
    "iters": "iterations",
    "kmeans_k": "k",
}

STEP_PARAM_ALIASES: Dict[str, Dict[str, str]] = {
    "grabcut": {
        "gc_iters": "iterations",
    },
    "contours_detect": {
        "area_min": "contour_area_min",
        "area_max": "contour_area_max",
        "circularity_min": "contour_circ_min",
    },
    "hough_lines": {
        "hough_min_len": "min_line_length",
        "hough_max_gap": "max_line_gap",
    },
    "hough_circles": {
        "hough_dp": "dp",
        "hough_min_dist": "min_dist",
    },
    "connected_components": {
        "cc_area_min": "area_min",
        "cc_area_max": "area_max",
    },
    "mser": {
        "mser_delta": "delta",
        "mser_min_area": "min_area",
        "mser_max_area": "max_area",
    },
    "text_ocr": {
        "ocr_psm": "psm",
        "tesseract_psm": "psm",
        "ocr_oem": "oem",
        "tesseract_oem": "oem",
        "ocr_preprocess": "preprocess",
        "ocr_invert": "invert",
        "ocr_scale": "scale",
        "ocr_conf_min": "conf_min",
        "ocr_dpi": "dpi",
        "language": "language",
        "lang": "language",
        "langs": "language",
        "ocr_language": "language",
        "ocr_lang": "language",
        "tesseract_lang": "language",
    },
}

RANGE_PARAM_ALIASES: Dict[str, Tuple[str, str]] = {
    "h": ("h_min", "h_max"),
    "s": ("s_min", "s_max"),
    "v": ("v_min", "v_max"),
}


def deprecated_cli_alias_policy(alias: str) -> Dict[str, Any]:
    policy = CLI_ALIAS_POLICIES.get(str(alias or "").strip())
    return policy.to_dict() if policy is not None else {}


def param_alias_policy(step_type: str, param_name: str) -> Dict[str, Any]:
    step = str(step_type or "").strip()
    name = str(param_name or "").strip()
    if not name:
        return {}
    if name == "simple_cut":
        return CompatAliasPolicy(
            alias="simple_cut",
            canonical="output_mode=cutout",
            owner="cv_pipeline_params",
            status="migration_only_param_alias",
            removal_gate=_MIGRATION_ONLY_GATE,
            notes="Only accepted by normalization boundaries; not emitted by active schemas.",
        ).to_dict()
    if name in RANGE_PARAM_ALIASES:
        min_name, max_name = RANGE_PARAM_ALIASES[name]
        return CompatAliasPolicy(
            alias=name,
            canonical=f"{min_name},{max_name}",
            owner="cv_pipeline_params",
            status="migration_only_range_alias",
            removal_gate=_MIGRATION_ONLY_GATE,
        ).to_dict()
    canonical = STEP_PARAM_ALIASES.get(step, {}).get(name)
    owner = f"cv_pipeline_params.{step}" if canonical else "cv_pipeline_params"
    if canonical is None:
        canonical = GENERIC_PARAM_ALIASES.get(name)
    if canonical is None:
        return {}
    return CompatAliasPolicy(
        alias=name,
        canonical=canonical,
        owner=owner,
        status="migration_only_param_alias",
        removal_gate=_MIGRATION_ONLY_GATE,
    ).to_dict()
