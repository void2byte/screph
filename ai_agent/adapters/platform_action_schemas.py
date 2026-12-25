"""Finite model arguments for existing platform action owners.

These schemas expose owner operations, never settings credentials, arbitrary
Python, shell commands, or an unbounded service invocation interface.
"""
from copy import deepcopy


def _text(limit=4096):
    return {"type": "string", "minLength": 1, "maxLength": limit}


def _object(properties=None, required=()):
    result = {"type": "object", "properties": properties or {}, "additionalProperties": False}
    if required:
        result["required"] = list(required)
    return result


def _json_data(depth=3):
    """Bounded extension data, without inventing plugin profile field names."""
    values = [{"type": "null"}, {"type": "boolean"}, {"type": "number"},
              {"type": "string", "maxLength": 16384}]
    if depth:
        child = _json_data(depth - 1)
        values += [{"type": "array", "maxItems": 64, "items": child},
                   {"type": "object", "maxProperties": 64,
                    "propertyNames": {"maxLength": 128}, "additionalProperties": child}]
    return {"anyOf": values}


def platform_action_input_schemas():
    """Return independent schemas matching actual adapter arguments."""
    schemas = {}

    def add(names, properties=None, required=()):
        for name in names.split():
            schemas[name] = _object(deepcopy(properties), required)

    path = _text(32768)
    boolean = {"type": "boolean"}
    project = {"project_path": path}
    automation = {**project, "script_path": path}
    recording = {**automation, "recording_path": path, "recording_loop": boolean}
    context = _object({"project_json_path": path, "project_json": path,
                       "workspace": path, "workspace_root": path, "output_dir": path,
                       "guide_path": path, "preferred_guide_path": path,
                       "message": _text(131072), "surface": {"type": "string", "maxLength": 256},
                       "subject_id": {"type": "string", "maxLength": 512},
                       "artifact_refs": {"type": "array", "maxItems": 128, "items": _json_data(2)},
                       "attachment_contexts": {"type": "array", "maxItems": 128, "items": _json_data(2)}})
    add("codegen.explain_handoff codegen.prepare_context codegen.send_context",
        {"context": context, "message": _text(131072)}, ("context",))
    add("codegen.list_sessions")
    add("codegen.open_workspace", {"workspace": path, "workspace_root": path,
                                   "project_path": path, "context": context})
    result = _object({"status": _text(256), "text": _text(131072), "answer": _text(131072),
                      "details": _text(131072), "details_full": _text(131072),
                      "runtime_backend": _text(256), "request_path": path, "result_id": _text(512),
                      "context_summary": _object({"artifact_ref_count": {"type": "integer", "minimum": 0}}),
                      "timeline": {"type": "array", "maxItems": 256, "items": _json_data(2)},
                      "steps": {"type": "array", "maxItems": 256, "items": _json_data(2)},
                      "llm_metrics": _object({"usage": _object({"total_tokens": {"type": "integer", "minimum": 0}})})})
    add("codegen.review_result", {"result": result}, ("result",))
    add("tree_module.create", {"root_element_id": _text(512), "name": _text(512),
                               "class_name": _text(512), "description": {"type": "string", "maxLength": 16384},
                               "asset_mode": {"enum": ["refs_only", "self_contained"]}},
        ("root_element_id", "name", "class_name"))
    add("tree_module.bulk_refresh_stale")
    add("tree_module.explain_freshness tree_module.remove_registry_binding tree_module.refresh "
        "tree_module.create_agent_task tree_module.summarize_context tree_module.copy_agent_context "
        "tree_module.send_to_screph_code", {"module_id": _text(512)}, ("module_id",))
    add("project.explain_schema_status project.explain_artifact_validation "
        "project.validate_artifacts project.audit_history_mirror", project)
    add("project.export_for_ai_agent", {**project, "output_path": path}, ("output_path",))
    add("project.export_for_automation", {**project, "output_path": path,
        "automation_profile": {"type": "object", "maxProperties": 64,
                               "propertyNames": {"maxLength": 128},
                               "additionalProperties": _json_data(3)}}, ("output_path",))
    add("automation.explain_project_readiness automation.validate_project "
        "automation.explain_coordinate_contract automation.explain_execution_readiness "
        "automation.open_manager_with_project", automation)
    add("automation.explain_input_backend automation.summarize_evt_trace")
    draft = {**recording, "draft_path": {**path, "pattern": "(?i)\\.py$"}}
    # Python jsonschema accepts inline flags; ECMAScript consumers do not. Use
    # an explicit suffix expression, leaving canonical path checks to the owner.
    draft["draft_path"]["pattern"] = "\\.[pP][yY]$"
    add("automation.create_script_draft", draft)
    add("automation.test_input_device", {"probe_mode": {"enum": ["readiness", "open_serial"]}})
    add("automation.prepare_recorded_replay", recording)
    add("automation.run_replay", {**automation, "recording_path": path})
    add("automation.export_repro_context", {**recording, "export_dir": path})
    component = {"component_id": _text(256)}
    add("dependencies.explain_runtime_plan runtime_dependency.explain_runtime_plan "
        "runtime_dependency.open_settings "
        "dependencies.open_log_path runtime_dependency.open_log_path", component)
    add("runtime_dependency.repair", {**component, "include_valid": boolean}, ("component_id",))
    add("runtime_dependency.remove_local runtime_dependency.use_downloaded_pack "
        "runtime_dependency.clear_download_cache runtime_dependency.open_download_cache "
        "dependencies.verify_external_pack", component, ("component_id",))
    add("runtime_dependency.download_external_pack", {**component, "preflight": boolean}, ("component_id",))
    role = {"type": "string", "enum": ["agent", "cv", "codegen", "test", "semantic_selection", "model_training"]}
    add("llm.explain_selected_profile llm.check_agent_readiness llm.open_settings "
        "llm.open_role_selector llm.open_usage_panel llm.start_access_check", {"role": role})
    add("llm.summarize_usage", {"role": role, "feature": _text(256), "profile_id": _text(512)})
    add("llm.get_access_check", {"job_id": _text(512)}, ("job_id",))
    assignment = {"role": role, "profile_id": _text(512), "model_id": _text(512)}
    add("llm.assign_role_profile", assignment, ("role", "profile_id"))
    add("llm.assign_role_model", assignment, ("role", "model_id"))
    add("account.explain_state account.explain_auth_error account.open_page "
        "crash.explain_latest_report support.explain_local_bundle_requirements support.open_chat "
        "updates.open_settings voice.open_llm_settings settings.open_language_page")
    add("crash.open_report_folder", {"session_id": _text(512)})
    add("support.prepare_diagnostics_bundle", {"destination": path})
    add("support.open_with_bundle_context",
        {"summary": _text(3000), "session_id": _text(512), "include_report": boolean}, ("summary",))
    add("updates.explain_check_result", {"run_check": boolean,
        "timeout_sec": {"type": "number", "minimum": 0.1, "maximum": 60}})
    add("voice.open_agent_workspace", {"text": _text(131072)})
    add("i18n.explain_untranslated_text", {"text": _text(16384), "query": _text(16384)})
    add("docs.open_page i18n_docs.open_doc", {"doc_id": _text(1024), "anchor": _text(1024)}, ("doc_id",))
    return schemas
