"""A small, explicit Selector ROI -> Industrial count-parts task boundary."""

from __future__ import annotations

from dataclasses import dataclass, replace
from uuid import uuid4

import numpy as np

from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot

from .domain.inputs import IndustrialInputBundle
from .domain.plans import IndustrialCvPlan
from .dry_run import IndustrialPlanDryRunResult, run_industrial_plan_dry_run
from .planning.presets import IndustrialPresetRequest, build_industrial_preset


@dataclass(frozen=True)
class ManualPartTask:
    plan: IndustrialCvPlan
    inputs: IndustrialInputBundle
    dry_run: IndustrialPlanDryRunResult


def prepare_manual_part_task(
    full: CVPanelInputSnapshot,
    selected: CVPanelInputSnapshot,
) -> ManualPartTask:
    """Freeze one source and a rectangular ROI before publishing panel state."""
    if not isinstance(full, CVPanelInputSnapshot) or not isinstance(
        selected, CVPanelInputSnapshot
    ):
        raise TypeError("Industrial part task requires captured Selector input snapshots.")
    if full.data_kind != "image" or selected.data_kind != "image":
        raise ValueError("Industrial part task requires image source and ROI.")
    for field in (
        "canonical_source_ref", "source_revision", "presentation_id",
        "material_revision", "applied_pipeline_revision", "pane_id",
        "canonical_source_sha256",
    ):
        if getattr(full, field) != getattr(selected, field):
            raise ValueError("Industrial source changed while capturing the selected ROI.")
    if selected.selection_geometry and selected.selection_geometry.get("type") != "rect":
        raise ValueError("Industrial part task currently requires a rectangular ROI.")
    image = np.asarray(full.image)
    if image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("Industrial part task requires an 8-bit color source image.")
    x, y, width, height = selected.rect
    coordinates = (x, y, width, height)
    if any(not float(value).is_integer() for value in coordinates):
        raise ValueError("Industrial part task requires pixel-aligned ROI bounds.")
    x, y, width, height = (int(value) for value in coordinates)
    if (
        x < 0 or y < 0 or width <= 0 or height <= 0
        or x + width > image.shape[1] or y + height > image.shape[0]
        or selected.image.shape[:2] != (height, width)
    ):
        raise ValueError("Industrial ROI is outside the captured source image.")
    if not np.array_equal(selected.image, image[y:y + height, x:x + width]):
        raise ValueError("Industrial source pixels changed while capturing the ROI.")
    # Capture a full image so candidate geometry remains in image coordinates.
    source_ref = full.canonical_source_ref
    inputs = IndustrialInputBundle.from_frames(
        {source_ref: image},
        metadata={
            "source_revision": full.source_revision,
            "roi": {"space": "image_px", "x": x, "y": y, "w": width, "h": height},
        },
    )
    binding = {
        "source_ref": source_ref,
        "source_revision": full.source_revision,
        "content_hash": inputs.frames[0].content_hash,
    }
    plan_id = f"manual_parts_{uuid4().hex}"
    plan = build_industrial_preset(
        IndustrialPresetRequest(
            preset_id="count_parts",
            plan_id=plan_id,
            action_id="count",
            source_ref=source_ref,
            roi={"space": "image_px", "x": x, "y": y, "w": width, "h": height},
        )
    )
    plan = replace(plan, metadata={**plan.metadata, "selector_source_binding": binding})
    dry_run = run_industrial_plan_dry_run(
        plan, inputs, preset={"preset_id": "count_parts"}
    )
    if not dry_run.can_apply_plan:
        raise ValueError("Industrial part preview failed; inspect its diagnostics.")
    return ManualPartTask(plan=plan, inputs=inputs, dry_run=dry_run)


def verify_manual_part_source(
    plan: IndustrialCvPlan,
    full: CVPanelInputSnapshot | None,
) -> None:
    """Reject a stale Canvas source before run or canonical markup apply."""
    binding = plan.metadata.get("selector_source_binding")
    if not binding:
        return
    if not isinstance(binding, dict) or not isinstance(full, CVPanelInputSnapshot):
        raise ValueError("Industrial source binding is unavailable.")
    if (
        full.canonical_source_ref != binding.get("source_ref")
        or full.data_kind != "image"
    ):
        raise ValueError("Industrial source changed; prepare a new part task.")
    current = IndustrialInputBundle.from_frames({full.canonical_source_ref: full.image})
    if current.frames[0].content_hash != binding.get("content_hash"):
        raise ValueError("Industrial source pixels changed; prepare a new part task.")
