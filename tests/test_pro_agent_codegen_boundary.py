import json
import logging
import pytest
import sys
import uuid
from types import SimpleNamespace
from pathlib import Path

from optional_features.codegen import (
    clear_codegen_optional_feature_cache,
    create_codegen_backend,
    get_codegen_mode_status,
    is_codegen_mode_available,
    list_codegen_instances,
    request_codegen_shutdown,
    terminate_codegen_instances,
)
from optional_features.pro_agent import get_pro_agent_status
from optional_features import pro_agent as pro_agent_module


class DummySettingsManager:
    def __init__(self, initial: dict[str, object] | None = None):
        self.values = dict(initial or {})

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def _canonical_project_text() -> str:
    return json.dumps(
        {
            "$schema": (
                "https://screph.local/schemas/"
                "screph-project-0.3.0.schema.json"
            ),
            "json_role": "canonical_project",
            "schema_version": "0.3.0",
            "project_info": {
                "project_id": str(uuid.uuid4()),
                "name": "pro-agent-v2",
                "version": "2.0.0",
                "annotation_timestamp": "2026-07-25T00:00:00Z",
            },
            "artifact_root": "pro-agent-v2_artifacts",
            "coordinate_contract": {
                "space": "screenshot_raw_px",
                "units": "px",
                "origin": "top_left",
            },
            "canvas_object_state": {
                "hidden_ids": {
                    "element": [],
                    "feature": [],
                    "edge": [],
                },
                "locked_objects": [],
            },
            "canvas_layer_state": {
                "layers": [
                    {"id": name, "visible": True, "opacity": 1.0}
                    for name in (
                        "base",
                        "cv",
                        "annotations",
                        "features",
                        "agent",
                        "measurements",
                    )
                ]
            },
        },
        ensure_ascii=False,
    )


def _write_test_agent(tmp_path: Path) -> Path:
    script_path = tmp_path / "test_pro_agent.py"
    script_path.write_text(
        """
import json
import os
import sys
from pathlib import Path

raw = sys.stdin.read()
request = json.loads(raw or "{}")
log_path = Path(os.environ["SCREPH_TEST_AGENT_LOG"])
entries = []
if log_path.exists():
    entries = json.loads(log_path.read_text(encoding="utf-8"))
entries.append(request)
log_path.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")

method = request.get("method")
params = request.get("params") or {}

if method == "initialize":
    result = {
        "server": {"name": "test-pro-agent", "version": "0.1.0"},
        "capabilities": {
            "codegen": {
                "enabled": True,
                "transport": "stdio",
                "version": "3.0.0"
            }
        }
    }
elif method == "codegen.open":
    result = {"accepted": True, "session_id": "agent-session-1"}
elif method == "codegen.send_task_v2":
    transport = json.loads(
        Path(params["transport_path"]).read_text(encoding="utf-8")
    )
    result = {
        "accepted": True,
        "request_path": params.get("transport_path", ""),
        "session_id": params.get("session_id", ""),
        "task_id": (params.get("task") or {}).get("task_id", ""),
        "delivery_id": transport.get("delivery_id", ""),
    }
elif method == "codegen.instances.list":
    result = {
        "instances": [
            {
                "pid": 321,
                "process_create_time": 1000.0,
                "instance_id": "a" * 32,
                "session_id": "agent-session-1",
                "started_at": "2026-04-13T10:00:00Z",
                "executable": "python",
                "cwd": "C:/tmp"
            }
        ]
    }
elif method == "codegen.request_shutdown":
    result = {
        "request_id": "agent-shutdown",
        "reason": params.get("reason", ""),
        "created_at": "2026-04-13T10:05:00Z"
    }
elif method == "codegen.instances.terminate":
    result = {"terminated": [item["pid"] for item in params["instances"]]}
else:
    response = {
        "jsonrpc": "2.0",
        "id": request.get("id"),
        "error": {"code": 404, "message": f"unknown method: {method}"}
    }
    sys.stdout.write(json.dumps(response, ensure_ascii=False))
    raise SystemExit(0)

response = {
    "jsonrpc": "2.0",
    "id": request.get("id"),
    "result": result
}
sys.stdout.write(json.dumps(response, ensure_ascii=False))
""".strip(),
        encoding="utf-8",
    )
    return script_path


def _read_agent_log(log_path: Path) -> list[dict]:
    if not log_path.exists():
        return []
    return json.loads(log_path.read_text(encoding="utf-8"))


def _configure_agent_env(monkeypatch, script_path: Path, log_path: Path) -> None:
    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "true")
    monkeypatch.setenv("SCREPH_CODEGEN_BACKEND_MODE", "agent")
    monkeypatch.setenv("SCREPH_PRO_AGENT_ENABLED", "true")
    monkeypatch.setenv(
        "SCREPH_PRO_AGENT_COMMAND",
        json.dumps([sys.executable, str(script_path)]),
    )
    monkeypatch.setenv("SCREPH_TEST_AGENT_LOG", str(log_path))
    clear_codegen_optional_feature_cache()


def test_codegen_mode_can_be_served_by_pro_agent(monkeypatch, tmp_path):
    log_path = tmp_path / "pro_agent_log.json"
    script_path = _write_test_agent(tmp_path)
    _configure_agent_env(monkeypatch, script_path, log_path)

    try:
        status = get_pro_agent_status()

        assert status.available is True
        assert status.server_name == "test-pro-agent"
        assert status.server_version == "0.1.0"
        assert status.codegen_enabled is True
        assert "codegen" in status.capabilities
        assert is_codegen_mode_available() is True
    finally:
        clear_codegen_optional_feature_cache()


def test_codegen_defaults_to_strict_pro_agent_without_hidden_inprocess_fallback(monkeypatch):
    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "true")
    monkeypatch.delenv("SCREPH_CODEGEN_BACKEND_MODE", raising=False)
    monkeypatch.setenv("SCREPH_PRO_AGENT_ENABLED", "false")
    clear_codegen_optional_feature_cache()

    try:
        status = get_codegen_mode_status()

        assert status.available is False
        assert "SCREPH_PRO_AGENT_ENABLED" in status.reason
        assert is_codegen_mode_available() is False
        assert create_codegen_backend() is None
    finally:
        clear_codegen_optional_feature_cache()


def test_codegen_legacy_inprocess_override_is_ignored(monkeypatch, caplog):
    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "true")
    monkeypatch.setenv("SCREPH_CODEGEN_BACKEND_MODE", "inprocess")
    monkeypatch.setenv("SCREPH_PRO_AGENT_ENABLED", "false")
    clear_codegen_optional_feature_cache()

    try:
        with caplog.at_level(logging.WARNING):
            status = get_codegen_mode_status()
            instances = list_codegen_instances()
            with pytest.raises(pro_agent_module.ProAgentError):
                request_codegen_shutdown(reason="update")
            with pytest.raises(pro_agent_module.ProAgentError):
                terminate_codegen_instances([77])

        assert status.available is False
        assert "SCREPH_PRO_AGENT_ENABLED" in status.reason
        assert instances == []
        assert "Unsupported Screph Code backend override 'inprocess' ignored" in caplog.text
    finally:
        clear_codegen_optional_feature_cache()


def test_pro_agent_command_defaults_to_python_module_in_source_mode(monkeypatch):
    monkeypatch.delenv("SCREPH_PRO_AGENT_COMMAND", raising=False)
    monkeypatch.delattr(pro_agent_module.sys, "frozen", raising=False)
    monkeypatch.setattr(pro_agent_module.sys, "executable", sys.executable)

    class DummySpec:
        origin = "dummy"

    monkeypatch.setattr(
        pro_agent_module.util,
        "find_spec",
        lambda name: DummySpec() if name == "ide_interaction.codegen.pro_agent_server" else None,
    )

    command = pro_agent_module.resolve_pro_agent_command()

    assert command == (sys.executable, "-m", "ide_interaction.codegen.pro_agent_server")


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".exe"), ("linux", "")])
def test_pro_agent_command_defaults_to_packaged_pro_agent_exe_in_frozen_mode(monkeypatch, tmp_path, platform, suffix):
    main_executable = tmp_path / f"screph{suffix}"
    monkeypatch.setattr(pro_agent_module.sys, "platform", platform)
    monkeypatch.delenv("SCREPH_PRO_AGENT_COMMAND", raising=False)
    monkeypatch.setattr(pro_agent_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(pro_agent_module.sys, "executable", str(main_executable))
    monkeypatch.setattr(pro_agent_module.sys, "argv", [str(main_executable)])

    command = pro_agent_module.resolve_pro_agent_command()

    assert command == (str(tmp_path / "pro_agent" / f"pro_agent{suffix}"),)


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".exe"), ("linux", "")])
def test_pro_agent_command_defaults_to_packaged_pro_agent_exe_in_compiled_runtime(
    monkeypatch, tmp_path, platform, suffix,
):
    main_executable = tmp_path / f"screph{suffix}"
    monkeypatch.setattr(pro_agent_module.sys, "platform", platform)
    monkeypatch.delenv("SCREPH_PRO_AGENT_COMMAND", raising=False)
    monkeypatch.delattr(pro_agent_module.sys, "frozen", raising=False)
    monkeypatch.setattr(pro_agent_module, "__compiled__", True, raising=False)
    monkeypatch.setattr(pro_agent_module.sys, "executable", str(main_executable))
    monkeypatch.setattr(pro_agent_module.sys, "argv", [str(main_executable)])

    command = pro_agent_module.resolve_pro_agent_command()

    assert command == (str(tmp_path / "pro_agent" / f"pro_agent{suffix}"),)


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".exe"), ("linux", "")])
def test_pro_agent_command_uses_bundle_root_when_sys_executable_is_relative(
    monkeypatch, tmp_path, platform, suffix,
):
    monkeypatch.setattr(pro_agent_module.sys, "platform", platform)
    bundle_root = tmp_path / "main.dist"
    pro_agent_executable = bundle_root / "pro_agent" / f"pro_agent{suffix}"
    pro_agent_executable.parent.mkdir(parents=True, exist_ok=True)
    pro_agent_executable.write_text("binary", encoding="utf-8")

    fake_module = bundle_root / "optional_features" / "pro_agent.py"
    fake_module.parent.mkdir(parents=True, exist_ok=True)
    fake_module.write_text("# packaged module", encoding="utf-8")

    monkeypatch.delenv("SCREPH_PRO_AGENT_COMMAND", raising=False)
    monkeypatch.setattr(pro_agent_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(pro_agent_module.sys, "executable", f"screph{suffix}")
    monkeypatch.setattr(pro_agent_module.sys, "argv", [f"screph{suffix}"])
    monkeypatch.setattr(pro_agent_module, "__file__", str(fake_module), raising=False)

    command = pro_agent_module.resolve_pro_agent_command()

    assert command == (str(pro_agent_executable.resolve()),)


def test_pro_agent_status_retries_after_transient_initialize_failure(monkeypatch):
    calls = {"count": 0}

    monkeypatch.setenv("SCREPH_PRO_AGENT_ENABLED", "true")
    monkeypatch.setattr(
        pro_agent_module,
        "resolve_pro_agent_command",
        lambda: (r"C:\Screph\pro_agent\pro_agent.exe",),
    )

    def fake_invoke(method: str, params: dict | None = None):
        assert method == "initialize"
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("transient startup failure")
        return {
            "server": {"name": "screph-pro-agent", "version": "0.1.0"},
            "capabilities": {"codegen": {"enabled": True, "transport": "stdio", "version": "3.0.0"}},
        }

    monkeypatch.setattr(pro_agent_module, "invoke_pro_agent", fake_invoke)
    clear_codegen_optional_feature_cache()

    try:
        first = get_pro_agent_status()
        second = get_pro_agent_status()

        assert first.available is False
        assert "transient startup failure" in first.reason
        assert second.available is True
        assert second.codegen_enabled is True
        assert calls["count"] == 2
    finally:
        clear_codegen_optional_feature_cache()


def test_codegen_mode_status_retries_after_transient_pro_agent_failure(monkeypatch):
    calls = {"count": 0}

    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "true")

    def fake_get_pro_agent_status():
        calls["count"] += 1
        if calls["count"] == 1:
            return pro_agent_module.ProAgentStatus(
                available=False,
                reason="transient startup failure",
            )
        return pro_agent_module.ProAgentStatus(
            available=True,
            codegen_enabled=True,
        )

    monkeypatch.setattr("optional_features.codegen.get_pro_agent_status", fake_get_pro_agent_status)
    clear_codegen_optional_feature_cache()

    try:
        first = get_codegen_mode_status()
        second = get_codegen_mode_status()

        assert first.available is False
        assert "transient startup failure" in first.reason
        assert second.available is True
        assert calls["count"] == 2
    finally:
        clear_codegen_optional_feature_cache()


def test_codegen_backend_can_proxy_open_and_context_to_pro_agent(monkeypatch, tmp_path):
    log_path = tmp_path / "pro_agent_log.json"
    script_path = _write_test_agent(tmp_path)
    _configure_agent_env(monkeypatch, script_path, log_path)

    project_json = tmp_path / "project.json"
    guide_path = tmp_path / "guide.md"
    canonical_text = json.dumps(
        {
            "$schema": (
                "https://screph.local/schemas/"
                "screph-project-0.3.0.schema.json"
            ),
            "json_role": "canonical_project",
            "schema_version": "0.3.0",
            "project_info": {
                "project_id": str(uuid.uuid4()),
                "name": "pro-agent-v2",
                "version": "2.0.0",
                "annotation_timestamp": "2026-07-25T00:00:00Z",
            },
            "artifact_root": "pro-agent-v2_artifacts",
            "coordinate_contract": {
                "space": "screenshot_raw_px",
                "units": "px",
                "origin": "top_left",
            },
            "canvas_object_state": {
                "hidden_ids": {
                    "element": [],
                    "feature": [],
                    "edge": [],
                },
                "locked_objects": [],
            },
            "canvas_layer_state": {
                "layers": [
                    {"id": name, "visible": True, "opacity": 1.0}
                    for name in (
                        "base",
                        "cv",
                        "annotations",
                        "features",
                        "agent",
                        "measurements",
                    )
                ]
            },
        },
        ensure_ascii=False,
    )
    project_json.write_text(canonical_text, encoding="utf-8")
    guide_path.write_text("# guide", encoding="utf-8")

    try:
        backend = create_codegen_backend(
            settings_manager=DummySettingsManager()
        )

        assert backend is not None
        assert getattr(backend, "transport", "") == "pro-agent"
        assert backend.open(tmp_path) is True

        context_path = backend.send_context(tmp_path, project_json, guide_path)

        assert context_path is not None
        payload = json.loads(Path(context_path).read_text(encoding="utf-8"))
        assert payload["json_role"] == "agent_transport_bundle"
        assert payload["schema_version"] == "2.1.0"
        assert payload["adapter_profile"]["id"] == "screph_code"

        log_entries = _read_agent_log(log_path)
        methods = [entry.get("method") for entry in log_entries]
        assert "initialize" in methods
        assert "codegen.open" in methods
        assert "codegen.send_task_v2" in methods

        send_context_request = next(
            entry for entry in log_entries if entry.get("method") == "codegen.send_task_v2"
        )
        open_request = next(entry for entry in log_entries if entry.get("method") == "codegen.open")
        assert send_context_request["params"]["contract_version"] == "2.0.0"
        assert send_context_request["params"]["task"]["schema_version"] == "3.0.0"
        assert send_context_request["params"]["session_id"] == "agent-session-1"
        assert open_request["params"]["workspace"] == str(tmp_path)
    finally:
        clear_codegen_optional_feature_cache()


def test_codegen_generation_uses_pending_session_without_duplicate_open(
    monkeypatch,
    tmp_path,
):
    backend = pro_agent_module.ProAgentCodegenBackend(
        settings_manager=DummySettingsManager()
    )
    calls = []

    def fake_invoke(method, params=None):
        calls.append((method, dict(params or {})))
        if method == "codegen.open":
            return {"accepted": True, "session_id": "session-starting"}
        if method == "codegen.send_task_v2":
            transport = json.loads(
                Path(params["transport_path"]).read_text(encoding="utf-8")
            )
            return {
                "accepted": True,
                "request_path": str(params["transport_path"]),
                "task_id": params["task"]["task_id"],
                "delivery_id": transport["delivery_id"],
            }
        raise AssertionError(f"Unexpected method: {method}")

    monkeypatch.setattr(pro_agent_module, "invoke_pro_agent", fake_invoke)
    monkeypatch.setattr(
        pro_agent_module,
        "list_pro_agent_codegen_instances",
        lambda clean_stale=True: [],
    )

    assert backend.open(tmp_path) is True
    project_json = tmp_path / "project.json"
    project_json.write_text(_canonical_project_text(), encoding="utf-8")
    guide_path = tmp_path / "guide.md"
    guide_path.write_text("# Guide", encoding="utf-8")
    request_path = backend.send_generation_request(
        tmp_path,
        project_json,
        guide_path,
    )

    assert request_path is not None
    assert [method for method, _params in calls] == [
        "codegen.open",
        "codegen.send_task_v2",
    ]
    assert calls[1][1]["session_id"] == "session-starting"


def test_codegen_selection_reuses_v2_context_and_resource_boundary(
    monkeypatch,
    tmp_path,
):
    backend = pro_agent_module.ProAgentCodegenBackend(
        settings_manager=DummySettingsManager()
    )
    captured = {}
    expected_path = tmp_path / "request.json"
    resource = object()

    def fake_send_context(**kwargs):
        captured.update(kwargs)
        return expected_path

    monkeypatch.setattr(backend, "send_context", fake_send_context)
    result = backend.send_selection_request_v2(
        workspace=tmp_path,
        project_json_path=tmp_path / "project.json",
        task_context={"json_role": "agent_selection_context"},
        delivery_resources=(resource,),
    )

    assert result == expected_path
    assert captured["workspace"] == tmp_path
    assert captured["project_json_path"] == tmp_path / "project.json"
    assert captured["guide_path"] is None
    assert captured["_publish"] is False
    assert captured["_task_context"] == {
        "json_role": "agent_selection_context"
    }
    assert captured["_delivery_resources"] == (resource,)
    assert "staged selection" in captured["_objective"]


def test_codegen_selection_materializes_and_delivers_exact_v2_context(
    monkeypatch,
    tmp_path,
):
    from ide_interaction.agent_handoff_v2.contracts import SelectionContext
    from ide_interaction.agent_handoff_v2.ids import new_opaque_id
    from ide_interaction.agent_handoff_v2.snapshot import (
        ensure_current_generation,
    )
    from screen_selector.selector.domain.geometry import GeometryV1
    from visual_authoring.geometry import GeometryBounds

    log_path = tmp_path / "selection_agent_log.json"
    script_path = _write_test_agent(tmp_path)
    _configure_agent_env(monkeypatch, script_path, log_path)
    project_path = tmp_path / "project.json"
    project_path.write_text(_canonical_project_text(), encoding="utf-8")
    guide_path = tmp_path / "authoring-guide.md"
    guide_path.write_text("# Keep this guide in the base generation")
    # Selector publishes the selection snapshot and sends it with one chosen policy.
    project_file_policy = {"copy_categories": []}
    published = ensure_current_generation(
        project_path,
        guide_paths=(guide_path,),
        project_file_policy=project_file_policy,
    )
    context = SelectionContext(
        selection_id=new_opaque_id(),
        project_id=published.manifest.project_id,
        project_epoch=1,
        base_generation={
            "generation_id": published.manifest.generation_id,
            "manifest_sha256_bytes": published.manifest_sha256_bytes,
        },
        coordinate_contract={
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        element={
            "id": "selection-element",
            "uuid": "",
            "name": "Button",
            "element_type": "generic",
            "description_human": "Submit the form",
            "geometry": GeometryV1.rect(
                GeometryBounds(10, 20, 70, 90),
            ).to_payload(),
            "parent_id": "",
            "children_ids": [],
        },
        visual_evidence={
            "policy": "inspect_when_needed",
            "availability": "not_available",
            "resource_id": None,
            "sha256_bytes": None,
            "size_bytes": None,
            "reason": "base image unavailable",
            "source": {
                "source_ref": "",
                "frame_ref": "",
                "source_sha256": "",
                "pixel_input": {},
            },
            "roi_window_px": None,
            "mask_encoding": "alpha_geometry_v1",
        },
        created_at="2026-07-26T00:00:00Z",
    ).to_dict()
    assert SelectionContext.from_dict(context).to_dict() == context

    try:
        backend = create_codegen_backend(
            settings_manager=DummySettingsManager()
        )
        assert backend is not None
        assert backend.open(tmp_path) is True

        request_path = backend.send_selection_request_v2(
            workspace=tmp_path,
            project_json_path=project_path,
            task_context=context,
            project_file_policy=project_file_policy,
        )

        assert request_path is not None
        task_payload = json.loads(
            (Path(request_path).parent / "task.json").read_text(
                encoding="utf-8"
            )
        )
        assert task_payload["task_context"] == context
        assert task_payload["generation_id"] == published.manifest.generation_id
        delivered_manifest = json.loads(
            (Path(request_path).parent / "generation_manifest.json").read_text(
                encoding="utf-8"
            )
        )
        assert any(
            resource["semantic_role"] == "authoring_guide"
            for resource in delivered_manifest["resources"]
        )
        send_request = next(
            entry
            for entry in _read_agent_log(log_path)
            if entry.get("method") == "codegen.send_task_v2"
        )
        assert send_request["params"]["task"]["task_context"] == context
    finally:
        clear_codegen_optional_feature_cache()


def test_codegen_backend_reuses_live_session_instead_of_opening_duplicate_window(
    monkeypatch, tmp_path
):
    calls: list[tuple[str, dict | None]] = []

    def fake_invoke(method: str, params: dict | None = None):
        calls.append((method, dict(params or {})))
        if method == "codegen.open":
            return {"accepted": True, "session_id": "session-1"}
        raise AssertionError(f"Unexpected method: {method}")

    monkeypatch.setattr(pro_agent_module, "invoke_pro_agent", fake_invoke)
    monkeypatch.setattr(
        pro_agent_module,
        "list_pro_agent_codegen_instances",
        lambda clean_stale=True: [
            pro_agent_module.ProAgentCodegenInstance(
                pid=321,
                process_create_time=1000.0,
                instance_id="a" * 32,
                started_at="2026-04-14T04:05:01Z",
                executable="python",
                cwd=str(tmp_path),
                session_id="session-1",
            )
        ],
    )

    backend = pro_agent_module.ProAgentCodegenBackend()

    backend._session_id = "session-1"
    assert backend.open(tmp_path) is True
    assert calls == []

    backend._session_id = ""
    assert backend.open(tmp_path) is True
    assert [method for method, _ in calls] == ["codegen.open"]


def test_codegen_backend_does_not_reuse_live_session_for_different_workspace(
    monkeypatch, tmp_path
):
    old_workspace = tmp_path / "old"
    new_workspace = tmp_path / "new"
    old_workspace.mkdir()
    new_workspace.mkdir()
    calls: list[tuple[str, dict | None]] = []

    def fake_invoke(method: str, params: dict | None = None):
        calls.append((method, dict(params or {})))
        if method == "codegen.open":
            return {"accepted": True, "session_id": "session-2"}
        raise AssertionError(f"Unexpected method: {method}")

    monkeypatch.setattr(pro_agent_module, "invoke_pro_agent", fake_invoke)
    monkeypatch.setattr(
        pro_agent_module,
        "list_pro_agent_codegen_instances",
        lambda clean_stale=True: [
            pro_agent_module.ProAgentCodegenInstance(
                pid=321,
                started_at="2026-04-14T04:05:01Z",
                executable="python",
                cwd=str(old_workspace),
                session_id="session-1",
                process_create_time=1000.0,
                instance_id="a" * 32,
            )
        ],
    )

    backend = pro_agent_module.ProAgentCodegenBackend()
    backend._session_id = "session-1"

    assert backend.open(new_workspace) is True
    assert calls == [
        (
            "codegen.open",
            {"workspace": str(new_workspace)},
        )
    ]
    assert backend._session_id == "session-2"


def test_codegen_runtime_helpers_can_proxy_to_pro_agent(monkeypatch, tmp_path):
    log_path = tmp_path / "pro_agent_log.json"
    script_path = _write_test_agent(tmp_path)
    _configure_agent_env(monkeypatch, script_path, log_path)

    try:
        instances = list_codegen_instances()
        request = request_codegen_shutdown(reason="update")
        terminated = terminate_codegen_instances(instances)

        assert len(instances) == 1
        assert instances[0].pid == 321
        assert request.request_id == "agent-shutdown"
        assert request.reason == "update"
        assert terminated == [321]

        log_entries = _read_agent_log(log_path)
        methods = [entry.get("method") for entry in log_entries]
        assert "codegen.instances.list" in methods
        assert "codegen.request_shutdown" in methods
        assert "codegen.instances.terminate" in methods
    finally:
        clear_codegen_optional_feature_cache()


def test_codegen_discovery_errors_do_not_allow_updates_to_assume_no_windows(monkeypatch):
    from optional_features import codegen
    monkeypatch.setattr(codegen, "get_codegen_runtime_status", lambda: codegen.OptionalCapabilityStatus(True))
    def fail(**kwargs):
        raise pro_agent_module.ProAgentError("registry inaccessible")
    monkeypatch.setattr(codegen, "list_pro_agent_codegen_instances", fail)
    with pytest.raises(pro_agent_module.ProAgentError, match="inaccessible"):
        codegen.list_codegen_instances()


def test_codegen_protocol_mismatch_is_visible_and_not_cached(monkeypatch):
    monkeypatch.setenv("SCREPH_PRO_AGENT_ENABLED", "true")
    monkeypatch.setattr(pro_agent_module, "resolve_pro_agent_command", lambda: ("agent",))
    monkeypatch.setattr(pro_agent_module, "invoke_pro_agent", lambda *args: {
        "capabilities": {"codegen": {"enabled": True, "version": "2.0.0"}},
    })
    clear_codegen_optional_feature_cache()
    try:
        status = pro_agent_module.get_pro_agent_status()
        assert not status.available
        assert "3.0.0" in status.reason
        assert pro_agent_module._CACHED_PRO_AGENT_STATUS is None
    finally:
        clear_codegen_optional_feature_cache()


def test_codegen_client_rejects_incomplete_discovery(monkeypatch):
    for result in ({}, {"instances": [{"pid": 321}]}):
        monkeypatch.setattr(pro_agent_module, "invoke_pro_agent", lambda *args: result)
        with pytest.raises(pro_agent_module.ProAgentError):
            pro_agent_module.list_pro_agent_codegen_instances()


def test_session_probe_failure_does_not_launch_a_duplicate_window(monkeypatch, tmp_path):
    def fail(**kwargs):
        raise pro_agent_module.ProAgentError("registry inaccessible")
    monkeypatch.setattr(pro_agent_module, "list_pro_agent_codegen_instances", fail)
    monkeypatch.setattr(pro_agent_module, "invoke_pro_agent", lambda *args: pytest.fail("No duplicate launch"))
    backend = pro_agent_module.ProAgentCodegenBackend()
    backend._session_id = "existing-session"
    assert backend.open(tmp_path) is False
    assert backend.send_context(tmp_path, tmp_path / "project.json", None) is None
    assert backend._session_id == "existing-session"
