"""Build CV worker requests from admitted inputs, without reading the editor."""

from dataclasses import replace
import json

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.async_ops.processing import CVApplyRequest
from screen_selector.cv.methods.core.param_normalization import (
    normalize_external_cv_params, normalize_params_against_schema,
)
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.apply_handler import _bind_recipe_dispatch_identity
from screen_selector.cv.pipeline.spec_identity import CVCatalogBinding
from .background_contracts import canonical_json


def build_background_request(frozen, recommendation, *, preserve_output_mode=True):
    mode = recommendation.suggested_mode
    if mode not in frozen.schemas:
        raise ValueError("Recommended operation is outside the admitted CV catalog")
    schema = frozen.schemas[mode]
    defaults = json.loads(frozen.defaults_json)[mode]
    before = json.loads(frozen.params_json)
    patch = normalize_external_cv_params(
        mode, recommendation.params, cv_mode=AppMode(frozen.cv_mode), schema=schema,
    )
    if not patch:
        raise ValueError("Recommendation has no supported parameters")
    if preserve_output_mode and before.get("output_mode") and any(p.name == "output_mode" for p in schema):
        patch["output_mode"] = before["output_mode"]
    if mode == "Text / OCR" and "language" not in patch:
        patch["language"] = "auto"
    params = normalize_params_against_schema(
        schema, {**(before if mode == frozen.mode else defaults), **patch},
        defaults=defaults, include_defaults=True,
    )
    snapshot = frozen.input_snapshot
    if snapshot.presentation_id:
        raise ValueError("Background tuning requires a canonical ROI input")
    builder = DefaultCVPanelRecipePort._builder_for_mode(AppMode(frozen.cv_mode))
    recipe = builder.build_single(
        recipe_id=frozen.target.owner_id, cv_mode=frozen.cv_mode,
        lineage=snapshot.lineage, settings_snapshot=json.loads(frozen.settings_json),
        resources={}, presentation=False, input_contract=snapshot.recipe_input(),
        method_key=mode, params=params,
        reproducibility=CVCatalogBinding().to_reproducibility(),
    )
    recipe = _bind_recipe_dispatch_identity(
        recipe, mode=mode, ui_mode="single_method", pipeline_runtime="",
        pipeline_json="", method_flow_json="",
    )
    if frozen.calibration_source_json:
        recipe = replace(recipe, execution_settings={
            **dict(recipe.execution_settings or {}),
            "calibration_source": json.loads(frozen.calibration_source_json),
        })
    return CVApplyRequest(
        image=snapshot.image, mode=mode, ui_mode="single_method",
        pipeline_runtime="", params_json=canonical_json(params),
        settings_json=frozen.settings_json, owner_id=frozen.target.owner_id,
        execution_recipe_json=canonical_json(recipe.to_dict()),
        execution_recipe_hash=recipe.recipe_hash, roi_rect=snapshot.rect,
        force_save=True, context_revision=frozen.target.context.stable_key,
        input_token_json=canonical_json(snapshot.roi_input_token_payload()),
        roi_shape_mask=snapshot.roi_shape_mask, cv_app_mode=frozen.cv_mode,
        sam_settings_owner_key=frozen.sam_settings_owner_key,
        calibration_source_json=frozen.calibration_source_json,
        run_id=frozen.target.request_id,
    )
