"""Operation discovery uses catalog contracts without changing a live editor."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError
from PySide6.QtWidgets import QComboBox, QWidget

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.adapters.cv_operation_description import MAX_CONTRACT_BYTES, MAX_PARAMETERS
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.methods.core.schema import ParamDef
from tests.test_ai_agent_cv_param_patch_routes import _SettingsManager


@pytest.fixture
def cv(qtbot, tmp_path):
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.settings_manager = _SettingsManager({"ai_agent.enabled": True})
    panel.execution_context = SimpleNamespace(method_catalog_mode="general", method_catalog_submode="default")
    panel._method_params_by_mode = {}
    panel.method_params_editor = MethodParamsEditor(panel, include_auto_tune=False)
    panel.method_params_editor.set_mode("Edges")
    panel.method_params_editor.apply_external_params({"threshold1": 71})
    panel.mode_box = QComboBox(panel)
    for mode in ("no_processing", "pipeline_linear", "pipeline_graph"):
        panel.mode_box.addItem(mode, mode)
    runtime = AIAgentRuntime(settings_manager=panel.settings_manager,
        history_store=AgentHistoryStore(history_path=tmp_path / "history.jsonl", mirror_project_history=False))
    runtime.attach("cv", panel)
    return SimpleNamespace(panel=panel, runtime=runtime,
                           context=AgentContextSnapshot(source="cv", competence="cv", session_id="description"))


def describe(cv, category, key):
    return cv.runtime.apply_action(ActionRequest("cv.describe_operation", {"category": category, "key": key},
                                               context=cv.context))


@pytest.mark.parametrize("mode", ["no_processing", "pipeline_linear", "pipeline_graph"])
@pytest.mark.parametrize("category,key", [("method", "Edges"), ("step", "canny"), ("node", "canny")])
def test_description_is_complete_in_any_current_mode_without_mutation(cv, mode, category, key):
    panel = cv.panel
    panel.mode_box.setCurrentIndex(panel.mode_box.findData(mode))
    panel.method_params_editor.set_mode("no_processing")
    before = (panel.mode_box.currentData(), panel.method_params_editor.get_mode(),
              deepcopy(panel.method_params_editor.get_params()), deepcopy(panel.settings_manager.values),
              deepcopy(panel._method_params_by_mode))
    result = describe(cv, category, key)
    assert result.status is ActionStatus.APPLIED, result
    output = result.output_payload
    assert output["selector"] == {"category": category, "key": key}
    assert output["operation"]["step_type"] == "canny"
    rows = {row["name"]: row for row in output["parameters"]}
    assert rows["threshold1"]["min_value"] == 0 and rows["threshold1"]["max_value"] == 255
    assert output["defaults"]["threshold1"] == 50  # Catalog defaults, never current editor values.
    assert rows["threshold1"]["help"]
    assert output["editable_patch_schema"]["properties"]["threshold1"]["type"] == "integer"
    assert {row["kind"] for row in output["inputs"]} == {"image"}
    assert "mask" in {row["kind"] for row in output["outputs"]}
    assert output["dependencies"]["operation_readiness"] == "unknown"
    assert output["dependencies"]["checks"] == []
    assert not output["limits"]["truncated"]
    assert before == (panel.mode_box.currentData(), panel.method_params_editor.get_mode(),
                      panel.method_params_editor.get_params(), panel.settings_manager.values,
                      panel._method_params_by_mode)


def test_text_ocr_contract_is_available_in_gui_automation(cv):
    cv.panel.execution_context.method_catalog_mode = "gui_automation"
    result = describe(cv, "method", "Text / OCR")
    assert result.status is ActionStatus.APPLIED, result
    output = result.output_payload
    assert output["operation"]["step_type"] == "text_ocr"
    assert {"backend", "scale", "preprocess", "invert", "conf_min", "psm", "oem", "dpi", "language"} <= {
        row["name"] for row in output["parameters"]}


@pytest.mark.parametrize("category", ["method", "step", "node"])
def test_unknown_key_is_explicit_and_never_falls_back_to_current_method(cv, category):
    result = describe(cv, category, "not_a_registered_operation")
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.operation_unknown"
    assert "defaults" not in result.output_payload


def test_constant_exposes_its_boolean_setting(cv):
    result = describe(cv, "node", "const_bool")
    assert result.status is ActionStatus.APPLIED, result
    assert result.output_payload["defaults"] == {"value": False}
    assert result.output_payload["parameter_schema_available"]
    assert result.output_payload["editable_patch_schema"]["properties"] == {"value": {"type": "boolean"}}
    assert result.output_payload["outputs"][0]["kind"] == "bool"
    assert result.output_payload["definition_source"] == "pipeline.method_graph_ui.catalog"


def test_graph_control_schemas_describe_the_owner_defaults(cv):
    from jsonschema import Draft202012Validator
    from screen_selector.cv.pipeline.method_graph_ui.control_contracts import (
        DATA_OPERATIONS, PREDICATE_KINDS, control_defaults,
    )

    for key in (*DATA_OPERATIONS, *PREDICATE_KINDS, "logic_boolean", "const_bool"):
        output = describe(cv, "node", key).output_payload
        schema = output["editable_patch_schema"]
        defaults = control_defaults(key)
        assert output["parameter_schema_available"]
        assert set(schema["properties"]) == set(defaults) == {row["name"] for row in output["parameters"]}
        assert all(row["agent_editable"] for row in output["parameters"])
        Draft202012Validator(schema).validate(defaults)


def test_structured_rules_have_resolvable_owner_constraints(cv):
    result = describe(cv, "node", "layout_regions")
    assert result.status is ActionStatus.APPLIED, result
    output = result.output_payload
    rules = next(row for row in output["parameters"] if row["name"] == "rules")
    assert rules["kind"] == "json" and rules["agent_editable"]
    assert isinstance(output["defaults"]["rules"], dict)
    schema = output["editable_patch_schema"]
    Draft202012Validator.check_schema(schema)
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate({"rules": "invalid"})
    assert "elements" in {port["key"] for port in output["inputs"]}
    assert "detections" in {port["kind"] for port in output["outputs"]}


def test_model_catalog_exposes_finite_read_only_description_and_rejects_extra_fields(cv):
    session = cv.runtime.create_tool_session(AgentChatRequest("description-request", "description", "Describe operation"), cv.context)
    try:
        tool = next(row for row in session.catalog if row["name"] == "cv.describe_operation")
        assert tool["execution"] == "read" and tool["risk"] == "read_only"
        assert set(tool["input_schema"]["properties"]) == {"category", "key"}
        result = session.invoke("cv.describe_operation", {"category": "step", "key": "canny"})
        assert result.payload["status"] == "applied"
        assert len(result.payload["output"]["parameters"]) > 1 and not result.proposed_actions
        invalid = session.invoke("cv.describe_operation", {"category": "step", "key": "canny", "path": "any"})
        assert invalid.payload["status"] == "failed"
        assert invalid.payload["error_code"] == "agent.invalid_tool_arguments"
    finally:
        session.cancel()


@pytest.mark.parametrize("category,key", [("method", "PythonCode"), ("step", "python_code"), ("node", "python_code")])
def test_python_authoring_contract_is_available_before_publication_without_mutation(cv, category, key):
    from screen_selector.cv.programmable.contracts import python_code_authoring_contract, validate_source
    before = (cv.panel.mode_box.currentData(), deepcopy(cv.panel.method_params_editor.get_params()))
    result = describe(cv, category, key)
    assert result.status is ActionStatus.APPLIED, result
    output = result.output_payload
    assert output["defaults"]["source"] == "" and output["defaults"]["revision"] == 0
    guide = output["authoring_contract"]
    assert guide == python_code_authoring_contract(output["defaults"])
    assert guide["entrypoint"]["signature"] == "def process(inputs):"
    assert guide["entrypoint"]["context_argument"] is False
    assert guide["inputs"] == output["defaults"]["contract"]["inputs"]
    assert guide["outputs"] == output["defaults"]["contract"]["outputs"]
    assert guide["worker_api"]["injected_helpers"] == guide["worker_api"]["injected_modules"] == []
    validate_source(guide["entrypoint"]["signature"] + '\n    return {"image": inputs["image"]}\n')
    assert before == (cv.panel.mode_box.currentData(), cv.panel.method_params_editor.get_params())


def test_native_tools_expose_owner_contract_before_a_publish_proposal(cv):
    session = cv.runtime.create_tool_session(AgentChatRequest("author-contract", "description", "Author CV source"), cv.context)
    try:
        patch = next(tool for tool in session.catalog if tool["name"] == "cv.patch_pipeline_spec")
        assert "cv.describe_operation" in patch["description"] and "python_code" in patch["description"]
        result = session.invoke("cv.describe_operation", {"category": "step", "key": "python_code"})
        assert result.payload["status"] == "applied" and not result.proposed_actions
        assert result.payload["output"]["authoring_contract"]["entrypoint"]["signature"] == "def process(inputs):"
        assert not session._tokens
        ordinary = session.invoke("cv.describe_operation", {"category": "step", "key": "canny"})
        assert "authoring_contract" not in ordinary.payload["output"]
    finally:
        session.cancel()


@pytest.mark.parametrize("source", [
    "def process(inputs, context=None):\n    return {}",
    "def process(inputs, *args):\n    return {}",
    "def process(*, inputs):\n    return {}",
    "async def process(inputs):\n    return {}",
    "@staticmethod\ndef process(inputs):\n    return {}",
])
def test_advertised_entrypoint_exclusions_match_source_validator(cv, source):
    from screen_selector.cv.programmable.contracts import ContractError, validate_source
    guide = describe(cv, "step", "python_code").output_payload["authoring_contract"]
    assert guide["entrypoint"]["synchronous"] and not guide["entrypoint"]["decorators_allowed"]
    assert not guide["entrypoint"]["additional_parameters_allowed"]
    with pytest.raises(ContractError):
        validate_source(source)


def test_named_port_and_values_guidance_matches_actual_payload_validation():
    import numpy as np
    from screen_selector.cv.programmable.contracts import python_code_authoring_contract, resolve_contract, ContractError
    from screen_selector.cv.programmable.payloads import validate_inputs, validate_outputs
    params = {"contract": {"version": 1,
        "inputs": [{"key": "frame", "kind": "image"}, {"key": "extra", "kind": "values", "optional": True}],
        "outputs": [{"key": "state", "kind": "values"}]}}
    guide = python_code_authoring_contract(params)
    assert [port["key"] for port in guide["inputs"]] == ["frame", "extra"]
    assert guide["outputs"][0]["key"] == "state" and guide["outputs"][0]["kind"] == "values"
    contract = resolve_contract(params, "python_code")
    values = validate_inputs(contract, {"frame": np.zeros((3, 4, 3), dtype=np.uint8)})
    for value in (None, False, 0, [], {"array": np.ones((2,), dtype=np.float32)}):
        assert "state" in validate_outputs(contract, {"state": value}, values)
    with pytest.raises(ContractError, match="exactly"):
        validate_outputs(contract, {"values": None}, values)
    with pytest.raises(ContractError, match="Undeclared"):
        validate_inputs(contract, {"image": values["frame"]})


def test_more_than_32_parameters_are_preserved_and_not_silently_truncated(cv, monkeypatch):
    method = get_method("Edges", cv_mode="general")
    definitions = tuple(ParamDef(f"p{i}", f"Parameter {i}", "int", i, 0, 1000) for i in range(40))
    defaults = {param.name: param.default for param in definitions}
    monkeypatch.setattr(method, "get_params_schema", lambda _: definitions)
    monkeypatch.setattr(method, "get_default_params", lambda _: dict(defaults))
    result = describe(cv, "method", "Edges")
    assert result.status is ActionStatus.APPLIED, result
    assert len(result.output_payload["parameters"]) == 40
    assert result.output_payload["defaults"] == defaults
    assert set(result.output_payload["editable_patch_schema"]["properties"]) == set(defaults)


@pytest.mark.parametrize("size_limit", ["bytes", "parameters"])
def test_oversized_contract_is_blocked_instead_of_losing_parameters(cv, monkeypatch, size_limit):
    method = get_method("Edges", cv_mode="general")
    original = method.get_params_schema(cv.panel)
    definitions = ((replace(original[0], help="x"*MAX_CONTRACT_BYTES),) if size_limit == "bytes" else
                   tuple(ParamDef(f"p{i}", "Parameter", "int", 0) for i in range(MAX_PARAMETERS+1)))
    monkeypatch.setattr(method, "get_params_schema", lambda _: definitions)
    result = describe(cv, "method", "Edges")
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.operation_contract_too_large"
    assert "parameters" not in result.output_payload


def model_store(cv, monkeypatch, tmp_path):
    from capability_registry.providers import cv_assets
    from utils import app_paths
    root = tmp_path / "omniparser"
    root.mkdir()
    cv.panel.settings_manager.values["omniparser.models_dir"] = str(root)
    monkeypatch.setattr(app_paths, "get_runtime_file", lambda *args: root)
    monkeypatch.setattr(cv_assets, "get_runtime_file", lambda *args: root)
    return root, cv_assets


def test_missing_omniparser_assets_are_visible_through_the_existing_passive_provider(cv, monkeypatch, tmp_path):
    root, assets = model_store(cv, monkeypatch, tmp_path)
    from capability_registry.contracts import ProbeClass
    probes = []
    original = assets.CVAssetsPassiveIOProvider.probe
    def probe(owner, request):
        probes.append(request.probe_class)
        return original(owner, request)
    monkeypatch.setattr(assets.CVAssetsPassiveIOProvider, "probe", probe)
    method = get_method("OmniParser", cv_mode="general")
    monkeypatch.setattr(method, "run", lambda *_args, **_kwargs: pytest.fail("Discovery cannot infer"))
    result = describe(cv, "step", "omniparser")
    assert result.status is ActionStatus.APPLIED, result
    dependencies = result.output_payload["dependencies"]
    assert probes == [ProbeClass.PASSIVE_IO]
    assert dependencies["operation_readiness"] == "unknown"
    assert dependencies["checks"][0]["state"] == "needs_setup"
    assert dependencies["checks"][0]["blockers"][0]["code"] == "omniparser_detection_model_missing"
    assert dependencies["unassessed_required_capabilities"] == ["runtime.dependency.ml.runtime"]
    assert str(root) not in str(dependencies)


def test_asset_presence_is_not_claimed_as_complete_operation_readiness(cv, monkeypatch, tmp_path):
    root, assets = model_store(cv, monkeypatch, tmp_path)
    provider = assets.CVAssetsPassiveIOProvider()
    for model in (provider._detect, provider._caption):
        for relative in model.required_local_files:
            path = root / model.folder_name / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"presence fixture; not an inference-qualified model")
    result = describe(cv, "step", "omniparser")
    assert result.status is ActionStatus.APPLIED, result
    dependencies = result.output_payload["dependencies"]
    assert dependencies["checks"][0]["state"] == "ready"
    assert dependencies["operation_readiness"] == "unknown"


def test_custom_model_store_is_not_laundered_from_default_provider_readiness(cv, monkeypatch, tmp_path):
    _root, assets = model_store(cv, monkeypatch, tmp_path)
    cv.panel.settings_manager.values["omniparser.models_dir"] = str(tmp_path / "other_store")
    monkeypatch.setattr(assets.CVAssetsPassiveIOProvider, "probe", lambda *_: pytest.fail("Wrong store must not be probed"))
    result = describe(cv, "step", "omniparser")
    assert result.status is ActionStatus.APPLIED, result
    assert result.output_payload["dependencies"]["checks"] == []
    assert result.output_payload["dependencies"]["reason"] == "selected_model_store_not_covered"


def test_passive_probe_failure_remains_unknown_and_does_not_hide_parameter_contract(cv, monkeypatch, tmp_path):
    _root, assets = model_store(cv, monkeypatch, tmp_path)
    def failing(*_):
        raise OSError("private/path must not reach tool result")
    monkeypatch.setattr(assets.CVAssetsPassiveIOProvider, "probe", failing)
    result = describe(cv, "step", "omniparser")
    assert result.status is ActionStatus.APPLIED, result
    dependencies = result.output_payload["dependencies"]
    assert dependencies["operation_readiness"] == "unknown" and not dependencies["checks"]
    assert dependencies["probe_error"] == "OSError" and "private/path" not in str(dependencies)
    assert any(row["name"] == "confidence" for row in result.output_payload["parameters"])
