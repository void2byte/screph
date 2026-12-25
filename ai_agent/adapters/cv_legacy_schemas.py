"""Finite model arguments for the retained CV owner commands.

Current plans, runs, images, readiness and workspace state come from the host.
Only authored drafts and explicit query/operation arguments cross this boundary.
Dynamic parameter/geometry/metadata maps remain validated by their CV owners.
"""
from __future__ import annotations

from copy import deepcopy


def _object(properties=None, required=()):
    return {"type": "object", "properties": properties or {},
            "required": list(required), "additionalProperties": False}


def _strings():
    return {"type": "array", "items": {"type": "string"}}


def _json(depth=4):
    scalar = {"type": ["string", "number", "boolean", "null"]}
    if not depth:
        return scalar
    return {"anyOf": [scalar, {"type": "array", "items": _json(depth - 1)},
                      {"type": "object", "additionalProperties": _json(depth - 1)}]}


def _map():
    return {"type": "object", "additionalProperties": _json()}


_TEXT = {"type": "string"}
_ID = {"type": "string", "minLength": 1}
_NUMBER = {"type": "number"}
_BOOL = {"type": "boolean"}
_REVISION = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_CONTEXT_REVISION = {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"}


def _spatial():
    return _object({"mm_per_pixel": {"type": ["number", "null"], "exclusiveMinimum": 0},
                    "world_transform": {"type": "array", "items": {
                        "type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3}},
                    "source_space": _TEXT, "metadata": _map()})


def _source_bundle():
    return _object({"schema_version": {"const": "uav-source-bundle.v1"},
                    **{key: _TEXT for key in ("source_id", "source_kind", "frame_index_ref",
                        "telemetry_ref", "calibration_ref", "geo_transform_ref", "notes")},
                    "media_refs": _strings(), "metadata": _map()})


def _plan(mode):
    step = _object({"step_id": _ID, "step_type": _ID, "params": _map(), "enabled": _BOOL},
                   ("step_id", "step_type"))
    action = {"action_id": _ID, "action_type": _ID, "source_ref": _TEXT,
              "params": _map(), "preconditions": _strings(), "side_effects": _strings(),
              "steps": {"type": "array", "items": step}}
    action["source_bundle_ref" if mode == "ground_robotics" else "roi"] = (
        _TEXT if mode == "ground_robotics" else _map())
    versions = {"industrial": "industrial-cv-plan.v1", "uav": "uav-cv-plan.v1",
                "ground_robotics": "ground-robot-cv-plan.v1"}
    fields = {"schema_version": {"const": versions[mode]}, "cv_mode": {"const": mode},
              "plan_id": _ID, "actions": {"type": "array", "items": _object(
                  action, ("action_id", "action_type"))}, "metadata": _map()}
    if mode == "industrial":
        fields["spatial"] = _spatial()
    else:
        fields["mission_id"] = _TEXT
        if mode == "uav":
            fields["source_bundle"] = _source_bundle()
        else:
            fields.update(sensor_bundle_ref=_TEXT, review_policy=_TEXT, control_policy=_TEXT)
    return _object(fields, ("cv_mode", "plan_id", "actions"))


def _task_card(mode):
    fields = {**{key: _ID for key in ("task_id", "source_ref", "goal", "target_type")},
              "cv_mode": {"const": mode}, "type_catalog_id": _TEXT, "roi": _map(),
              "constraints": _strings(), "metadata": _map()}
    if mode == "industrial":
        fields.update(schema_version={"const": "industrial-cv-task-card.v1"},
                      measurement_units=_TEXT, spatial=_spatial())
    else:
        pair = _object({"schema_version": {"const": "uav-temporal-frame-pair.v1"},
                        "reference_frame_ref": _ID, "current_frame_ref": _ID,
                        "reference_timestamp_ms": _NUMBER, "current_timestamp_ms": _NUMBER},
                       ("reference_frame_ref", "current_frame_ref", "reference_timestamp_ms",
                        "current_timestamp_ms"))
        fields.update(schema_version={"const": "uav-vision-task-card.v4"},
                      source_bundle=_source_bundle(),
                      temporal_frame_pair={"anyOf": [pair, {"type": "null"}]})
    return _object(fields, ("task_id", "source_ref", "goal", "target_type"))


def _review(mode):
    generic = mode in {"general", "gui_automation"}
    version = ("cv-mode-markup-review-decision.v2" if generic else
               {"industrial": "industrial-cv-review-decision.v2",
                "uav": "uav-cv-review-decision.v2",
                "ground_robotics": "ground-robotics-review-decision.v1"}[mode])
    fields = {"schema_version": {"const": version}, "decision_id": _ID,
              "artifact_ref": _ID, "decision": {"enum": ["accepted", "rejected", "needs_rework"]},
              **{key: _TEXT for key in ("markup_candidate_id", "element_id", "region_id",
                  "feature_id", "notes", "reviewer", "created_at")},
              "edited_geometry": {"anyOf": [_map(), {"type": "null"}]}, "metadata": _map()}
    required = ["schema_version", "decision_id", "artifact_ref", "decision"]
    if generic or mode == "ground_robotics":
        fields["source_id"] = _ID
        required.append("source_id")
    else:
        fields.update(run_id=_ID, run_ref=_TEXT)
        required.append("run_id")
    if generic or mode == "uav":
        fields.update(type_catalog_id=_TEXT, type_id=_TEXT)
    if generic:
        fields.pop("region_id")
        fields.pop("feature_id")
        fields["artifact_ref"] = _TEXT
        required.remove("artifact_ref")
        required.extend(("markup_candidate_id", "type_catalog_id"))
    if mode == "uav":
        fields.update(target_ref=_TEXT, type_namespace=_TEXT)
    if mode in {"industrial", "uav"}:
        fields["training_performed_by_screph"] = {"const": False}
    if generic or mode == "industrial":
        fields["region_correction"] = {"anyOf": [_map(), {"type": "null"}]}
    return _object(fields, required)


def _export(mode):
    version = {"industrial": "industrial-cv-export-manifest.v1",
               "uav": "uav-cv-export-manifest.v1",
               "ground_robotics": "ground-robotics-cv-export-manifest.v1"}[mode]
    fields = {"schema_version": {"const": version},
              **{key: _TEXT for key in ("session_id", "run_id", "run_ref", "plan_ref",
                 "review_decision_ref", "markup_refs_ref", "type_catalog_id", "created_at")},
              "source_refs": _strings(), "review_decision_refs": _strings(),
              "review_required": {"const": True}, "metadata": _map(),
              "artifacts": {"type": "array", "items": _map()}}
    if mode == "ground_robotics":
        fields.update(sensor_bundle_ref=_TEXT, publishes_control={"const": False})
    if mode != "industrial":
        fields["training_performed_by_screph"] = {"const": False}
    return _object(fields, ("schema_version", "session_id", "run_id", "run_ref", "plan_ref"))


def _preset_options(mode):
    fields = {key: _TEXT for key in ("preset_id", "plan_id", "action_id")}
    fields["params"] = _map()
    if mode == "industrial":
        fields.update(units=_TEXT, reference_ref=_TEXT, tolerance=_map())
    else:
        fields.update(classes=_TEXT, mission_id=_TEXT)
    return _object(fields)


def cv_legacy_input_schemas() -> dict[str, dict]:
    """Return independent schemas; registration never changes owner availability."""
    schemas = {
        "cv.explain_node_payload": _object({"node_id": _ID}, ("node_id",)),
        "cv.explain_edge_payload": _object({"edge_id": _ID}, ("edge_id",)),
        "cv.inspect_graph": _object(),
        "cv.list_snippets": _object({key: _TEXT for key in ("query", "category", "output_kind")}),
        "cv.suggest_method": _object({**{key: _TEXT for key in ("query", "output_kind", "family",
            "previous_step_type", "cv_mode")}, "limit": {"type": "integer", "minimum": 1}}),
        "cv.compare_methods": _object({"methods": {**_strings(), "minItems": 2}, "cv_mode": _TEXT},
                                     ("methods",)),
        "cv.preview_auto_tune": _object({"mode": _TEXT, "current_params": _map(),
            "user_goal": _TEXT, "delegate_algorithm": _BOOL}),
        "cv.repair_graph": _object(),
        "cv.insert_snippet": _object({"snippet_id": _ID, "target_anchor": {"anyOf": [
            {"type": "array", "items": _NUMBER, "minItems": 2, "maxItems": 2},
            _object({"x": _NUMBER, "y": _NUMBER}, ("x", "y"))]}}, ("snippet_id",)),
        "cv.save_snippet": _object({"snippet_id": _ID, "snippets_dir": _ID,
            **{key: _TEXT for key in ("title", "description")},
            **{key: _strings() for key in ("keywords", "node_ids", "frame_ids")},
            "overwrite": _BOOL}, ("snippet_id", "snippets_dir")),
        "cv.export_repro_bundle": _object({"export_root": _ID}, ("export_root",)),
        "cv.apply_cross_mode_param_patch": _object({"mode": _TEXT, "expected_revision": _REVISION,
            "patch": {**_map(), "minProperties": 1}}, ("patch",)),
    }
    read_actions = {
        "industrial": ("explain_context", "validate_plan", "explain_spatial_contract",
            "explain_measurement", "explain_tolerance_result", "summarize_run", "list_presets"),
        "general": ("explain_context", "explain_markup_links"),
        "gui_automation": ("explain_context", "explain_markup_links"),
        "ground_robotics": ("explain_context", "explain_markup_links", "summarize_run",
            "validate_sensor_contracts", "validate_transform_contract", "explain_traversability",
            "explain_localization", "explain_map"),
        "uav": ("explain_context", "validate_source_bundle", "validate_geospatial_contract",
            "explain_detection_or_track", "explain_change_result", "explain_markup_links",
            "summarize_run", "list_presets"),
    }
    for mode, actions in read_actions.items():
        for action in actions:
            schemas[f"cv.{mode}.{action}"] = _object()
        revision = {"expected_context_revision": _CONTEXT_REVISION}
        # The provider checks this revision again against the live owner on apply.
        for action, field, schema in (("create_review_draft", "review_draft", _review(mode)),):
            schemas[f"cv.{mode}.{action}"] = _object({**revision, field: schema},
                (field,))
        promotion = {**revision, "markup_candidate_id": _ID, "name": _TEXT,
                     "markup_refs_ref": _TEXT, "mode_package_ref": _TEXT}
        if mode == "uav":
            # UAV binds these references from its current saved run.
            promotion.pop("markup_refs_ref")
            promotion.pop("mode_package_ref")
        if mode == "ground_robotics":
            promotion["element_id"] = _TEXT
        else:
            promotion["target_ref"] = _TEXT
        if mode in {"industrial", "uav"}:
            promotion.update(operation={"enum": ["create", "update"]}, expected_target_revision=_TEXT)
        schemas[f"cv.{mode}.prepare_markup_promotion_patch"] = _object(
            promotion)
        if mode in {"general", "gui_automation"}:
            candidate = _object({**{key: _TEXT for key in ("markup_candidate_id", "type_id",
                "type", "type_value", "evidence_kind", "evidence_id", "candidate_id", "id",
                "source_artifact_ref", "space")},
                "geometry": {**_map(), "minProperties": 1}, "bbox": _map(),
                "polygon": {"type": "array", "items": _json()},
                "points": {"type": "array", "items": _json()}, "properties": _map()},
                ("evidence_kind",))
            candidate["allOf"] = [
                {"anyOf": [{"required": [key]} for key in
                           ("markup_candidate_id", "evidence_id", "candidate_id", "id")]},
                {"anyOf": [{"required": [key]} for key in ("geometry", "bbox", "polygon", "points")]},
            ]
            schemas[f"cv.{mode}.create_markup_refs"] = _object({"source_id": _ID,
                "artifact_ref": _TEXT, "candidates": {"type": "array", "items": candidate}},
                ("source_id", "candidates"))
            continue
        for action in ("create_plan_draft", "patch_plan_draft"):
            schemas[f"cv.{mode}.{action}"] = _object({**revision, "draft_plan": _plan(mode),
                **({"task_card": _task_card(mode)} if mode != "ground_robotics" else {})},
                ("draft_plan",))
        schemas[f"cv.{mode}.prepare_export_draft"] = _object(
            {**revision, "export_draft": _export(mode), **({"requested_formats": _strings()}
                if mode == "ground_robotics" else {})},
            ("export_draft",))
        if mode != "ground_robotics":
            preset = {"task_card": _task_card(mode), "preset_id": _TEXT, "preset_query": _TEXT,
                      "natural_language_task": _TEXT, "preset_options": _preset_options(mode)}
            schemas[f"cv.{mode}.recommend_preset"] = _object(preset, ("task_card",))
            schemas[f"cv.{mode}.create_preset_plan_draft"] = _object({**revision, **preset},
                ("task_card",))
    schemas["cv.uav.preflight_inputs"] = _object({
        "max_telemetry_time_gap_ms": {"type": "number", "minimum": 0}})
    return {kind: deepcopy(schema) for kind, schema in schemas.items()}
