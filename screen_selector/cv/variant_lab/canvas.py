"""Typed, explicitly selected Canvas inspection assignments for frozen inputs."""

from __future__ import annotations

import hashlib
import uuid
import numpy as np

from screen_selector.selector.domain.canvas_presentation import CanvasArtifactMaterial, CanvasPresentationSpec


def show_variant_material(panel, value, material, *, pane_id, label, case_id, run_id, channel, study_id=""):
    main_window = getattr(panel, "mw", None)
    service = getattr(main_window, "canvas_comparison_service", None)
    controller = getattr(main_window, "canvas_controller", None)
    if service is None or controller is None or not pane_id:
        raise ValueError("Select an existing Canvas pane to inspect this input.")
    if not isinstance(material, np.ndarray) or material.dtype != np.uint8:
        raise ValueError("This output has no uint8 raster; use the current typed inspector.")
    if material.shape[:2] != value.shape[:2]:
        raise ValueError("Output geometry differs from the frozen input; inspect its explicit transform before displaying.")
    owned = np.frombuffer(material.tobytes(), dtype=np.uint8).reshape(material.shape)
    key = uuid.uuid4().hex
    artifact_ref = f"cv.variant.inspection.{key}"
    source_revision = int(controller.source_revision)
    context_revision = int(controller.context_revision)
    geometry = (owned.shape[1], owned.shape[0])
    space = f"frozen_input:{value.input_id}:pixels"
    provenance = {"input_id": value.input_id, "input_sha256": value.sha256,
                  "material_sha256": hashlib.sha256(owned.tobytes()).hexdigest(),
                  "study_id": study_id, "case_id": case_id, "run_id": run_id, "channel": channel,
                  "frozen_input_provenance": value.provenance,
                  "inspection_binding": "project_view_generation", "adapter_id": "default"}
    material = CanvasArtifactMaterial(owned, channel, "gray8" if owned.ndim == 2 else "bgr8" if owned.shape[2] == 3 else "bgra8",
                                      geometry, space, material_revision=1, artifact_revision=1,
                                      source_revision=source_revision, context_revision=context_revision, provenance=provenance)
    spec = CanvasPresentationSpec(presentation_id=f"variant:{key}", kind="frozen_inspection", label=label,
                                   source_revision=source_revision, context_revision=context_revision,
                                   artifact_ref=artifact_ref, run_ref=run_id, frame_ref=value.input_id,
                                   source_space=space, presentation_space=space,
                                   mapping_ref="frozen_input_identity", provenance=provenance,
                                   frame_transform_summary={"frozen_input_rect": value.provenance.get("rect", [0, 0, geometry[0], geometry[1]]),
                                                            "display_space": space, "policy": "exact_crop_pixels_no_resize"})
    service.assign_comparison_panes({pane_id: spec}, artifact_materials={artifact_ref: material})
    return spec
