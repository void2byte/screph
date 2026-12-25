"""Freeze an explicit draft raster and authoring subject on the GUI thread."""
from __future__ import annotations

from dataclasses import dataclass
import json
import numpy as np

from .contracts import CVCodeError, CVCodeSubject, canonical_bytes, capture_subject, digest


@dataclass(frozen=True)
class CVCodePreview:
    subject: CVCodeSubject
    image: np.ndarray
    label: str


def capture_panel_preview(panel) -> CVCodePreview:
    """The preview input is explicitly prepared; applied project refs have another API.

    This never changes the ordinary authoring scope, the project delivery mode,
    the selected case, or an applied result.
    """
    from ..panel.constants import (get_current_algo_ui_mode, get_current_single_method_key,
                                  UI_MODE_SINGLE_METHOD, UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR)
    from ..pipeline.models import serialize_pipeline_spec
    from ..pipeline.method_graph_ui.models import serialize_graph_spec
    from ..settings_access import cv_method_catalog_mode_for_panel

    editor = getattr(panel, "pipeline_editor", None)
    lab = getattr(editor, "variant_lab", None)
    if lab is not None and lab.scope.active:
        selected = lab.selected_code_context()
        case, frozen = selected["case"], selected["input"]
        if case is None or frozen is None:
            raise CVCodeError("preview_input_missing", "Select a laboratory case and an input image first.")
        config = {"run_kind": "advanced_method_flow", "advanced_method_flow_spec": json.loads(case.graph_json)} if case.runtime_kind == "graph" else {
            "run_kind": "linear_pipeline", "linear_pipeline_spec": json.loads(case.linear_json)}
        image, label = frozen.image(), case.label + " / " + frozen.label
        provenance = {"input_scope": "variant_prepared_raster", "input_id": frozen.input_id,
                      "case_id": case.case_id, "case_digest": case.spec_digest,
                      "origin": dict(frozen.provenance)}
    else:
        mode = get_current_algo_ui_mode(panel)
        if mode == UI_MODE_SINGLE_METHOD:
            config = {"run_kind": "single_method", "method_key": get_current_single_method_key(panel),
                      "single_method_params": panel.method_params_editor.get_params()}
        elif mode == UI_MODE_PIPELINE_LINEAR:
            config = {"run_kind": "linear_pipeline", "linear_pipeline_spec": serialize_pipeline_spec(editor.get_spec())}
        elif mode == UI_MODE_PIPELINE_GRAPH:
            config = {"run_kind": "advanced_method_flow", "advanced_method_flow_spec": serialize_graph_spec(editor.get_graph_spec())}
        else:
            raise CVCodeError("preview_method_missing", "Select an operation, a processing chain, or a processing graph first.")
        catalog_mode = cv_method_catalog_mode_for_panel(panel, context="CVCodePreview")
        if catalog_mode is None:
            raise CVCodeError("preview_catalog_missing", "The processing panel has no declared operation catalog.")
        config["cv_mode"] = str(getattr(catalog_mode, "value", catalog_mode))
        full = getattr(panel, "apply_to_full_image_chk", None)
        snapshot = (panel.context_ports.input.capture_full_image(panel) if full is not None and full.isChecked()
                    else panel.context_ports.input.capture_selected_roi(panel))
        if snapshot is None:
            raise CVCodeError("preview_input_missing", "Select an available image or ROI first.")
        if snapshot.roi_shape_mask is not None:
            raise CVCodeError("unsupported_roi_shape", "Code preview requires a rectangular ROI; shaped ROI execution is not registered.")
        image = snapshot.image
        label = str(config.get("method_key") or mode)
        provenance = {"input_scope": "panel_prepared_raster", "origin_source_ref": snapshot.canonical_source_ref,
                      "origin_source_revision": snapshot.source_revision, "origin_context_revision": snapshot.context_revision,
                      "origin_roi": list(snapshot.rect), "origin_presentation_id": snapshot.presentation_id,
                      "origin_material_revision": snapshot.material_revision}
    if not isinstance(image, np.ndarray) or image.nbytes > 64 * 1024 * 1024:
        raise CVCodeError("preview_input_limit", "A CV preview requires an image no larger than 64 MiB.")
    image = np.array(image, copy=True, order="C")
    image.setflags(write=False)
    image_digest = digest(image.tobytes())
    binding = {"shape": list(image.shape), "dtype": str(image.dtype), "color_order": "GRAY" if image.ndim == 2 else "BGR",
               "source_ref": "prepared-raster:" + image_digest, "source_revision": 0, "context_revision": 0,
               "source_sha256": image_digest, "coordinate_space": "prepared_raster_px", **provenance}
    subject_id = "preview:" + digest(canonical_bytes({"config": config, "input": binding}))[:24]
    subject = capture_subject(subject_id, config, source_binding=binding, draft=True)
    from ..extension_policy import admit_export
    admit_export(panel, subject)
    return CVCodePreview(subject, image, label)
