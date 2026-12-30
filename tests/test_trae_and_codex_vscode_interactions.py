import hashlib
import json
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.codex_vscode.codex_vscode_launcher import (
    CODEX_BRIDGE_MANUAL_COMPOSER_CAPABILITY,
    CODEX_BRIDGE_EXTENSION_VERSION,
    CODEX_BRIDGE_PROTOCOL,
    CodexVSCodeConfig,
    CodexBridgeCapabilityError,
    CodexVSCodeInteraction,
    CodexVSCodeLauncher,
)
from ide_interaction.test_send_project import (
    TEST_DOCUMENT_TEXT,
    TEST_PROMPT_TEXT,
    build_test_prompt_with_document,
    default_ide_test_project_dir,
    send_ide_test_document_and_text,
)
from ide_interaction.pearai.pearai_launcher import PearAIInteraction, PearAILauncher
from ide_interaction.trae.trae_main import TraeInteraction


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def _write_codex_bridge_window_state(
    workspace: Path,
    *,
    started_ms: int,
    heartbeat_ms: int,
    protocol: str = CODEX_BRIDGE_PROTOCOL,
    capabilities: tuple[str, ...] = (
        CODEX_BRIDGE_MANUAL_COMPOSER_CAPABILITY,
    ),
    extension_version: str = CODEX_BRIDGE_EXTENSION_VERSION,
    state_workspace: Path | None = None,
) -> Path:
    state_path = workspace / "codex_artifacts" / "bridge_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "schema": "screph.codex.bridge_window_state.v1",
                "extension_version": extension_version,
                "protocol": protocol,
                "capabilities": list(capabilities),
                "workspace": str(state_workspace or workspace),
                "bridge_window_started_at_epoch_ms": started_ms,
                "last_heartbeat_epoch_ms": heartbeat_ms,
            }
        ),
        encoding="utf-8",
    )
    return state_path


def _write_live_codex_bridge_window_state(workspace: Path) -> Path:
    now_ms = int(time.time() * 1000)
    return _write_codex_bridge_window_state(
        workspace,
        started_ms=now_ms - 1_000,
        heartbeat_ms=now_ms,
    )


def _write_handoff_documents(workspace: Path) -> tuple[Path, Path]:
    canonical = workspace / "paired.json"
    workspace.mkdir(parents=True, exist_ok=True)
    canonical.write_text(
        json.dumps(_canonical_project_payload("paired")),
        encoding="utf-8",
    )
    return canonical, canonical


def _canonical_project_payload(name: str = "demo") -> dict:
    return {
        "$schema": (
            "https://screph.local/schemas/"
            "screph-project-0.3.0.schema.json"
        ),
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": str(uuid.uuid4()),
            "name": name,
            "version": "2.0.0",
            "annotation_timestamp": "2026-07-25T00:00:00Z",
        },
        "artifact_root": f"{name}_artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "canvas_object_state": {
            "hidden_ids": {"element": [], "feature": [], "edge": []},
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": layer, "visible": True, "opacity": 1.0}
                for layer in (
                    "base",
                    "cv",
                    "annotations",
                    "features",
                    "agent",
                    "measurements",
                )
            ]
        },
        "gui_elements": [],
    }


def test_ide_test_project_default_dir_uses_automation_runtime_project():
    assert default_ide_test_project_dir("codex_vscode") == (
        Path.cwd()
        / "ScrephData"
        / "automation_runtime"
        / "project"
        / "send_test_project"
    )
    assert default_ide_test_project_dir("pearai") == default_ide_test_project_dir(
        "codex_vscode"
    )


def test_trae_interaction_send_context_sends_prompt_and_writes_artifact(
    monkeypatch,
    tmp_path,
):
    guide_path = tmp_path / "guide.md"
    project_json_path = tmp_path / "project.json"
    guide_path.write_text("guide body", encoding="utf-8")
    project_json_path.write_text(
        json.dumps(_canonical_project_payload()),
        encoding="utf-8",
    )

    sent_messages = []

    class _FakeWindowInteraction:
        def __init__(self):
            self.window_info = {"title": "Trae"}

        def load_config(self):
            return True

        def send_text(self, text, with_focus=False):
            sent_messages.append((text, with_focus))
            return True

    monkeypatch.setattr(
        "ide_interaction.trae.trae_main.WindowInteraction",
        _FakeWindowInteraction,
    )

    interaction = TraeInteraction()
    artifact_path = interaction.send_context(
        tmp_path,
        project_json_path,
        guide_path,
    )

    assert artifact_path is not None
    assert artifact_path.is_file()
    payload = json.loads(artifact_path.read_text(encoding="utf-8"))
    assert payload["kind"] == "project_context"
    assert payload["workspace"] == str(tmp_path)
    assert f"workspace: {tmp_path}" in payload["message"]
    assert "guide body" in payload["message"]
    assert '"name": "demo"' in payload["message"]
    assert sent_messages == [(payload["message"], True)]


def test_pearai_interaction_reuses_only_same_workspace_window(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    other_workspace = tmp_path / "other_workspace"
    settings_manager = _FakeSettingsManager({"pearai.workspace": str(workspace)})
    launch_calls = []

    class _FakeProcess:
        def poll(self):
            return None

    def fake_launch(self, target_workspace, extra_args=None, locale=None):
        launch_calls.append(Path(target_workspace))
        return _FakeProcess()

    monkeypatch.setattr(
        "ide_interaction.pearai.pearai_launcher._ensure_screph_bridge_installed",
        lambda settings_manager=None: True,
    )
    monkeypatch.setattr(PearAILauncher, "launch", fake_launch)

    interaction = PearAIInteraction(settings_manager=settings_manager)

    assert interaction.open(workspace)
    assert interaction.open(workspace)
    assert interaction.open(other_workspace)
    assert launch_calls == [workspace, other_workspace]


def test_pearai_context_request_uses_explicit_workspace_only(monkeypatch, tmp_path):
    configured_workspace = tmp_path / "configured"
    stale_workspace = tmp_path / "stale"
    project_workspace = tmp_path / "project"
    guide_path = project_workspace / "guide.md"
    project_json_path = project_workspace / "project.json"
    project_workspace.mkdir(parents=True)
    guide_path.write_text("guide body", encoding="utf-8")
    project_json_path.write_text(
        json.dumps(_canonical_project_payload()),
        encoding="utf-8",
    )
    settings_manager = _FakeSettingsManager({"pearai.workspace": str(configured_workspace)})
    interaction = PearAIInteraction(settings_manager=settings_manager)
    interaction._active_workspace = stale_workspace
    opened_workspaces = []

    def fake_open(workspace=None):
        opened_workspaces.append(Path(workspace))
        return True

    interaction.open = fake_open

    request_path = interaction.send_context(
        project_workspace,
        project_json_path,
        guide_path,
    )

    assert opened_workspaces == [project_workspace]
    assert request_path is not None
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert "guide body" in payload["message"]
    assert '"name": "demo"' in payload["message"]
    assert request_path.is_relative_to(project_workspace)
    assert not (configured_workspace / "pearai_artifacts" / "requests").exists()
    assert not (stale_workspace / "pearai_artifacts" / "requests").exists()


def test_codex_vscode_interaction_can_write_ad_hoc_prompt_request(tmp_path):
    settings_manager = _FakeSettingsManager(
        {
            "codex_vscode.workspace": str(tmp_path),
            "codex_vscode.readiness_strategy": "fixed_delay",
            "codex_vscode.readiness_fixed_delay_ms": 11000,
        }
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    opened_workspaces = []

    def fake_open(workspace=None):
        opened_workspaces.append(Path(workspace))
        return True

    interaction.open = fake_open
    _write_live_codex_bridge_window_state(tmp_path)

    request_path = interaction.send_prompt_message(
        "selection payload",
        kind="selection_text",
    )

    assert opened_workspaces == [tmp_path]
    assert request_path is not None
    assert request_path.is_file()
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert payload["kind"] == "selection_text"
    assert payload["message"] == "selection payload"
    assert payload["workspace"] == str(tmp_path)
    assert "auto_send_pending" not in payload["bridge_options"]
    assert payload["bridge_options"]["readiness_strategy"] == "fixed_delay"
    assert 0 <= payload["bridge_options"]["readiness_fixed_delay_ms"] <= 11000
    assert (
        payload["bridge_options"]["readiness_fixed_delay_original_ms"]
        == 11000
    )
    assert "skip_fixed_delay_for_existing_window" not in payload["bridge_options"]
    payload_path = Path(payload["payload_path"])
    assert payload_path.is_file()
    assert payload_path.read_text(encoding="utf-8") == "selection payload\n"
    assert payload["attachments"] == [str(payload_path)]
    assert payload["attachment_manifest"] == [
        {
            "path": str(payload_path),
            "size_bytes": payload_path.stat().st_size,
            "sha256": hashlib.sha256(payload_path.read_bytes()).hexdigest(),
        }
    ]


def test_codex_vscode_interaction_writes_json_payload_attachment(tmp_path):
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(tmp_path)}
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    interaction.open = lambda workspace=None: True
    _write_live_codex_bridge_window_state(tmp_path)

    request_path = interaction.send_prompt_message(
        '{"b": 2, "a": 1}',
        kind="selection_json",
    )

    assert request_path is not None
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    payload_path = Path(payload["payload_path"])
    assert payload_path.is_file()
    assert payload_path.suffix == ".json"
    assert json.loads(payload_path.read_text(encoding="utf-8")) == {
        "b": 2,
        "a": 1,
    }
    assert payload["attachments"] == [str(payload_path)]


def test_codex_vscode_prompt_request_uses_bridge_watcher_and_terminal_log_endpoint(
    monkeypatch,
    tmp_path,
):
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(tmp_path)}
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    popen_calls = []
    monitor_calls = []
    log_endpoint = "http://127.0.0.1:8765/codex-bridge-log"

    class _FakeProcess:
        pid = 123
        returncode = None

        def poll(self):
            return None

    def fake_open(workspace=None):
        interaction._process = _FakeProcess()
        interaction._active_workspace = Path(workspace)
        return True

    def fake_popen(args, cwd=None):
        popen_calls.append((list(args), cwd))
        return _FakeProcess()

    interaction.open = fake_open
    _write_live_codex_bridge_window_state(tmp_path)
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.bridge_log_server.start_codex_bridge_log_server",
        lambda: log_endpoint,
    )
    interaction._start_codex_bridge_monitor = lambda request_path: monitor_calls.append(
        Path(request_path)
    )
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.subprocess.Popen",
        fake_popen,
    )

    request_path = interaction.send_prompt_message(
        "selection payload",
        kind="selection_text",
    )

    assert request_path is not None
    assert popen_calls == []
    assert monitor_calls == [request_path]
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert payload["screph_log_endpoint"] == log_endpoint


def test_codex_vscode_ad_hoc_materialization_survives_monitor_failure(
    tmp_path,
):
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(tmp_path)}
        )
    )
    interaction.open = lambda workspace=None: True
    _write_live_codex_bridge_window_state(tmp_path)
    interaction._start_codex_bridge_monitor = lambda request_path: (_ for _ in ()).throw(
        RuntimeError("monitor unavailable")
    )

    request_path = interaction.send_prompt_message(
        "tree or selection payload",
        kind="selection_text",
    )

    assert request_path is not None
    assert request_path.is_file()
    request_files = list((tmp_path / "codex_artifacts" / "requests").glob("*.json"))
    assert request_files == [request_path]


def test_codex_vscode_test_send_creates_document_and_text_request(tmp_path):
    project_dir = tmp_path / "send_test_project"
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(tmp_path / "configured")}
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    opened_workspaces = []

    def fake_open(workspace=None):
        opened_workspaces.append(Path(workspace))
        return True

    interaction.open = fake_open
    _write_live_codex_bridge_window_state(project_dir)

    result = send_ide_test_document_and_text(
        "codex_vscode",
        settings_manager,
        project_dir=project_dir,
        backend=interaction,
    )

    assert result.project_dir == project_dir
    assert result.document_path == project_dir / "screph_test_document.md"
    assert result.document_path.read_text(encoding="utf-8") == TEST_DOCUMENT_TEXT
    assert opened_workspaces == [project_dir]

    payload = json.loads(result.request_path.read_text(encoding="utf-8"))
    payload_file = Path(payload["payload_path"])
    assert payload["kind"] == "test_document_and_text"
    assert payload["workspace"] == str(project_dir)
    assert "Тест отправки Screph" in payload["message"]
    assert "Текст этого сообщения дошел до инструмента" in payload["message"]
    assert "тест" in payload["message"]
    assert payload["attachments"] == [
        str(payload_file),
        str(result.document_path),
    ]
    assert (
        payload_file.read_text(encoding="utf-8")
        == build_test_prompt_with_document(result) + "\n"
    )


def test_trae_test_send_creates_document_and_sends_text(monkeypatch, tmp_path):
    project_dir = tmp_path / "send_test_project"
    sent_messages = []

    class _FakeWindowInteraction:
        def __init__(self):
            self.window_info = {"title": "Trae"}

        def load_config(self):
            return True

        def send_text(self, text, with_focus=False):
            sent_messages.append((text, with_focus))
            return True

    monkeypatch.setattr(
        "ide_interaction.trae.trae_main.WindowInteraction",
        _FakeWindowInteraction,
    )

    result = send_ide_test_document_and_text(
        "trae",
        project_dir=project_dir,
        backend=TraeInteraction(),
    )

    assert result.method == "send_prompt_message"
    assert result.document_path.read_text(encoding="utf-8") == TEST_DOCUMENT_TEXT
    assert sent_messages == [(build_test_prompt_with_document(result), True)]

    payload = json.loads(result.request_path.read_text(encoding="utf-8"))
    assert payload["kind"] == "test_document_and_text"
    assert payload["workspace"] == str(project_dir)
    assert TEST_PROMPT_TEXT in payload["message"]
    assert result.document_path.name in payload["message"]
    assert "тест" in payload["message"]


def test_pearai_test_send_creates_document_and_context_request(tmp_path):
    project_dir = tmp_path / "send_test_project"
    settings_manager = _FakeSettingsManager(
        {"pearai.workspace": str(tmp_path / "configured")}
    )
    interaction = PearAIInteraction(settings_manager=settings_manager)
    opened_workspaces = []

    def fake_open(workspace=None):
        opened_workspaces.append(Path(workspace))
        return True

    interaction.open = fake_open

    result = send_ide_test_document_and_text(
        "pearai",
        settings_manager,
        project_dir=project_dir,
        backend=interaction,
    )

    assert result.method == "send_context"
    assert opened_workspaces == [project_dir]
    assert result.document_path.read_text(encoding="utf-8") == TEST_DOCUMENT_TEXT

    payload = json.loads(result.request_path.read_text(encoding="utf-8"))
    assert payload["kind"] == "project_context"
    assert Path(payload["project_json"]) == project_dir / "project.json"
    assert Path(payload["guide_path"]).is_relative_to(project_dir)
    assert Path(payload["guide_path"]).read_text(encoding="utf-8") == TEST_DOCUMENT_TEXT
    assert payload["handoff"]["schema"] == "screph.agent_handoff.v2"
    assert "Тест отправки Screph" in payload["message"]
    assert "Текст этого сообщения дошел до инструмента" in payload["message"]
    assert result.document_path.name in payload["message"]
    assert '"prompt_text":' in payload["message"]
    assert "тест" in payload["message"]


def test_codegen_like_test_send_uses_context_contract(tmp_path):
    project_dir = tmp_path / "send_test_project"
    calls = []

    class _FakeCodegenBackend:
        mode = "codegen"
        display_name = "Screph Code"

        def is_enabled(self):
            return True

        def send_context(self, workspace, project_json_path, guide_path):
            request_path = Path(workspace) / "fake_codegen_request.json"
            calls.append((Path(workspace), Path(project_json_path), Path(guide_path)))
            request_path.write_text(
                json.dumps(
                    {
                        "workspace": str(workspace),
                        "project_json": str(project_json_path),
                        "guide_path": str(guide_path),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            return request_path

    result = send_ide_test_document_and_text(
        "codegen",
        project_dir=project_dir,
        backend=_FakeCodegenBackend(),
    )

    assert result.method == "send_context"
    assert calls == [(project_dir, result.project_json_path, result.guide_path)]
    assert result.document_path.read_text(encoding="utf-8") == TEST_DOCUMENT_TEXT
    assert result.guide_path == result.document_path
    project_payload = json.loads(result.project_json_path.read_text(encoding="utf-8"))
    assert project_payload["metadata"]["prompt_text"] == TEST_PROMPT_TEXT
    assert project_payload["metadata"]["document_path"] == str(result.document_path)


def test_codex_vscode_interaction_does_not_write_request_when_window_open_fails(
    tmp_path,
):
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(tmp_path)}
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    interaction.open = lambda workspace=None: False

    request_path = interaction.send_prompt_message(
        "selection payload",
        kind="selection_text",
    )

    assert request_path is None
    assert not (tmp_path / "codex_artifacts" / "requests").exists()


def test_codex_vscode_ad_hoc_requires_live_exact_bridge_before_request(tmp_path):
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(tmp_path)}
        )
    )
    interaction.open = lambda workspace=None: True

    request_path = interaction.send_prompt_message(
        "selection payload",
        kind="selection_text",
    )

    assert request_path is None
    assert not (tmp_path / "codex_artifacts" / "requests").exists()


def test_code_tool_test_send_reports_backend_failure_instead_of_unsupported(tmp_path):
    class _FailingBackend:
        display_name = "Codex VS Code"

        def is_enabled(self):
            return True

        def send_prompt_message(self, *_args, **_kwargs):
            return None

        def send_context(self, *_args, **_kwargs):
            return None

    with pytest.raises(RuntimeError, match="поддерживает тестовую отправку"):
        send_ide_test_document_and_text(
            "codex_vscode",
            project_dir=tmp_path / "send_test_project",
            backend=_FailingBackend(),
        )


def test_codex_vscode_context_request_uses_explicit_workspace(tmp_path):
    configured_workspace = tmp_path / "configured"
    project_workspace = tmp_path / "project"
    guide_path = project_workspace / "guide.md"
    project_json_path = project_workspace / "project.json"
    guide_path.parent.mkdir(parents=True)
    guide_path.write_text("guide body", encoding="utf-8")
    project_json_path.write_text(
        json.dumps(_canonical_project_payload()),
        encoding="utf-8",
    )
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(configured_workspace)}
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    opened_workspaces = []
    _write_codex_bridge_window_state(
        project_workspace,
        started_ms=int(time.time() * 1000) - 1_000,
        heartbeat_ms=int(time.time() * 1000),
    )

    def fake_open(workspace=None):
        opened_workspaces.append(Path(workspace))
        return True

    interaction.open = fake_open

    request_path = interaction.send_context(
        project_workspace,
        project_json_path,
        guide_path,
    )

    assert opened_workspaces == [project_workspace]
    assert request_path is not None
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert payload["workspace"] == str(project_workspace)
    assert Path(payload["payload_path"]).is_relative_to(project_workspace)
    assert not (configured_workspace / "codex_artifacts" / "requests").exists()


def test_codex_vscode_handoff_attaches_agent_and_canonical_documents(tmp_path):
    canonical = tmp_path / "demo.json"
    guide = tmp_path / "AGENT_INSTRUCTIONS.pyautogui.ru_RU.md"
    canonical.write_text(
        json.dumps(_canonical_project_payload()),
        encoding="utf-8",
    )
    guide.write_text("# PyAutoGUI Guide", encoding="utf-8")
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(tmp_path)}
        )
    )
    interaction.open = lambda workspace=None: True
    interaction._start_codex_bridge_monitor = lambda request_path: None
    _write_codex_bridge_window_state(
        tmp_path,
        started_ms=int(time.time() * 1000) - 1_000,
        heartbeat_ms=int(time.time() * 1000),
    )

    request_path = interaction.send_generation_request(
        tmp_path,
        canonical,
        guide,
    )

    assert request_path is not None
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    metadata = payload["agent_handoff_v2"]
    bundle_path = Path(metadata["bundle_path"])
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))

    assert payload["project_json"] is None
    assert payload["project_label"] == "demo"
    assert "handoff" not in payload
    assert metadata["schema"] == "screph.agent_handoff.transport.v2"
    assert metadata["adapter_profile_id"] == "codex_vscode_manual_bridge"
    assert metadata["maximum_state"] == "prepared_for_user"
    assert bundle["json_role"] == "agent_transport_bundle"
    assert bundle["visual_evidence_policy"] == "inspect_when_needed"
    assert bundle["adapter_profile"]["write_enforcement"] == "observed_only"
    assert str(bundle_path) in payload["attachments"]
    assert {
        item["path"] for item in payload["attachment_manifest"]
    } == set(payload["attachments"])
    assert any(
        item["semantic_role"] == "authoring_guide"
        and item["availability"] == "startup"
        for item in bundle["resources"]
    )
    assert "task.json" in payload["composer_message"]
    assert "voice_annotation_text" not in json.dumps(payload)


def test_codex_vscode_generation_is_one_request_and_requires_live_capability(
    tmp_path,
):
    workspace = tmp_path / "generation-workspace"
    _, planning = _write_handoff_documents(workspace)
    now_ms = 2_000_000
    _write_codex_bridge_window_state(
        workspace,
        started_ms=1_990_000,
        heartbeat_ms=1_999_500,
    )
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(workspace)}
        )
    )
    interaction.open = lambda workspace=None: True
    interaction._start_codex_bridge_monitor = lambda request_path: None

    from ide_interaction.codex_vscode import codex_vscode_launcher

    original_time = codex_vscode_launcher.time.time
    codex_vscode_launcher.time.time = lambda: now_ms / 1000
    try:
        generation_path = interaction.send_generation_request(
            workspace,
            planning,
            None,
        )
    finally:
        codex_vscode_launcher.time.time = original_time

    assert generation_path is not None
    generation_payload = json.loads(generation_path.read_text(encoding="utf-8"))
    assert generation_payload["kind"] == "generate_code"
    assert "supersedes" not in generation_payload
    request_files = list(
        (workspace / "codex_artifacts" / "requests").glob("*.json")
    )
    assert len(request_files) == 1


def test_codex_v2_restart_reconciles_post_commit_bookkeeping_without_duplicate(
    tmp_path,
    monkeypatch,
):
    from ide_interaction import agent_handoff_v2
    from ide_interaction.agent_handoff_v2.control_store import ControlStore

    workspace = tmp_path / "restart-safe"
    _, canonical = _write_handoff_documents(workspace)
    _write_live_codex_bridge_window_state(workspace)
    store = ControlStore(tmp_path / "control.sqlite3")
    real_prepare = agent_handoff_v2.prepare_agent_handoff

    def prepare_with_test_store(**kwargs):
        return real_prepare(**kwargs, control_store=store)

    monkeypatch.setattr(
        agent_handoff_v2,
        "prepare_agent_handoff",
        prepare_with_test_store,
    )
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(workspace)}
        )
    )
    interaction.open = lambda workspace=None: True
    interaction._start_codex_bridge_monitor = lambda request_path: None
    interaction._trigger_bridge_request_scan = (
        lambda workspace, request_path: None
    )
    real_reconcile = store.reconcile_materialized_transport
    calls = 0

    def fail_first_bookkeeping(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("injected crash after durable request commit")
        return real_reconcile(**kwargs)

    monkeypatch.setattr(
        store,
        "reconcile_materialized_transport",
        fail_first_bookkeeping,
    )
    first_path = interaction.send_generation_request(
        workspace,
        canonical,
        None,
    )
    first_payload = json.loads(first_path.read_text(encoding="utf-8"))
    delivery_id = first_payload["agent_handoff_v2"]["delivery_id"]
    assert store.delivery_snapshot(delivery_id)["delivery"]["state"] == "leased"

    second_path = interaction.send_generation_request(
        workspace,
        canonical,
        None,
    )

    assert second_path == first_path
    assert len(
        list((workspace / "codex_artifacts" / "requests").glob("*.json"))
    ) == 1
    snapshot = store.delivery_snapshot(delivery_id)
    assert snapshot["delivery"]["state"] == "materialized"
    assert len(snapshot["attempts"]) == 1
    assert snapshot["attempts"][0]["transport_request_id"] == first_path.stem


def test_codex_v2_marker_must_match_request_bundle_and_latest_attempt(
    tmp_path,
    monkeypatch,
):
    from ide_interaction import agent_handoff_v2
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    from screen_selector.selector.application import code_tool_service

    workspace = tmp_path / "marker-correlation"
    _, canonical = _write_handoff_documents(workspace)
    _write_live_codex_bridge_window_state(workspace)
    store = ControlStore(tmp_path / "control.sqlite3")
    real_prepare = agent_handoff_v2.prepare_agent_handoff

    def prepare_with_test_store(**kwargs):
        return real_prepare(**kwargs, control_store=store)

    monkeypatch.setattr(
        agent_handoff_v2,
        "prepare_agent_handoff",
        prepare_with_test_store,
    )
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(workspace)}
        )
    )
    interaction.open = lambda workspace=None: True
    interaction._start_codex_bridge_monitor = lambda request_path: None
    interaction._trigger_bridge_request_scan = (
        lambda workspace, request_path: None
    )
    request_path = interaction.send_generation_request(
        workspace,
        canonical,
        None,
    ).resolve()
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    request_handoff = payload["agent_handoff_v2"]
    bundle_path = Path(request_handoff["bundle_path"]).resolve()
    marker_attachments = []
    for index, item in enumerate(payload["attachment_manifest"]):
        attachment = Path(item["path"]).resolve()
        marker_attachments.append(
            {
                "resource_id": f"startup_{index}",
                "role": (
                    "transport_bundle"
                    if attachment == bundle_path
                    else "startup_resource"
                ),
                "path": str(attachment),
                "uri": (
                    "workspace://"
                    + attachment.relative_to(workspace.resolve()).as_posix()
                ),
                "media_type": "application/octet-stream",
                "load_policy": "eager",
                "required": True,
                "sha256": item["sha256"],
                "size_bytes": item["size_bytes"],
            }
        )
    marker_handoff = {
        **request_handoff,
        "request_path": str(request_path),
        "attachments": marker_attachments,
        "delivery_state": "materialized",
    }
    marker = {
        "id": request_path.stem,
        "status": "pending_user_send",
        "details": "Waiting for explicit user action.",
        "request_path": str(request_path),
        "agent_handoff_v2": marker_handoff,
    }

    assert code_tool_service._record_codex_v2_marker_evidence(
        request_path,
        marker,
        control_store=store,
    )
    delivery_id = request_handoff["delivery_id"]
    assert store.delivery_snapshot(delivery_id)["delivery"]["state"] == (
        "adapter_accepted"
    )

    forged = json.loads(json.dumps(marker))
    forged["status"] = "context_attached_prompt_copied_for_user"
    forged["agent_handoff_v2"]["delivery_id"] = "0" * 26
    assert not code_tool_service._record_codex_v2_marker_evidence(
        request_path,
        forged,
        control_store=store,
    )
    snapshot = store.delivery_snapshot(delivery_id)
    assert snapshot["delivery"]["state"] == "adapter_accepted"
    assert [item["kind"] for item in snapshot["evidence"]].count(
        "prompt_copied_for_user"
    ) == 0


@pytest.mark.parametrize(
    "state_kwargs",
    [
        {"protocol": ""},
        {"state_workspace": Path("foreign-workspace")},
        {"extension_version": "0.0.19"},
    ],
)
def test_codex_vscode_generation_capability_gate_fails_before_request(
    tmp_path,
    state_kwargs,
):
    workspace = tmp_path / "workspace"
    _, planning = _write_handoff_documents(workspace)
    now_ms = 3_000_000
    _write_codex_bridge_window_state(
        workspace,
        started_ms=2_990_000,
        heartbeat_ms=2_999_500,
        **state_kwargs,
    )
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(workspace)}
        )
    )
    interaction.open = lambda workspace=None: True

    from ide_interaction.codex_vscode import codex_vscode_launcher

    original_time = codex_vscode_launcher.time.time
    codex_vscode_launcher.time.time = lambda: now_ms / 1000
    try:
        with pytest.raises(
            CodexBridgeCapabilityError,
            match="adapter_version_unsupported",
        ):
            interaction.send_generation_request(
                workspace,
                planning,
                None,
            )
    finally:
        codex_vscode_launcher.time.time = original_time

    assert not (workspace / "codex_artifacts" / "requests").exists()


@pytest.mark.parametrize("state_mode", ["missing", "stale"])
def test_codex_vscode_generation_requires_fresh_bridge_state(
    tmp_path,
    monkeypatch,
    state_mode,
):
    workspace = tmp_path / "workspace"
    _, planning = _write_handoff_documents(workspace)
    now_ms = 4_000_000
    if state_mode == "stale":
        _write_codex_bridge_window_state(
            workspace,
            started_ms=3_900_000,
            heartbeat_ms=now_ms - 15_001,
        )
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(workspace)}
        )
    )
    interaction.open = lambda workspace=None: True
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.time.time",
        lambda: now_ms / 1000,
    )

    with pytest.raises(
        CodexBridgeCapabilityError,
        match="adapter_version_unsupported",
    ):
        interaction.send_generation_request(
            workspace,
            planning,
            None,
        )

    assert not (workspace / "codex_artifacts" / "requests").exists()


def test_codex_vscode_standalone_generation_has_no_supersession(tmp_path):
    workspace = tmp_path / "standalone"
    _, planning = _write_handoff_documents(workspace)
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(workspace)}
        )
    )
    interaction.open = lambda workspace=None: True
    interaction._start_codex_bridge_monitor = lambda request_path: None
    _write_codex_bridge_window_state(
        workspace,
        started_ms=int(time.time() * 1000) - 1_000,
        heartbeat_ms=int(time.time() * 1000),
    )

    request_path = interaction.send_generation_request(
        workspace,
        planning,
        None,
    )

    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert "supersedes" not in payload


def test_codex_vscode_launcher_opens_dedicated_new_window(monkeypatch, tmp_path):
    executable = tmp_path / "Code.exe"
    executable.write_text("", encoding="utf-8")
    workspace = tmp_path / "workspace"
    calls = []

    class _FakeProcess:
        pid = 123
        returncode = None

        def poll(self):
            return None

    def fake_popen(args, cwd=None):
        calls.append((list(args), cwd))
        return _FakeProcess()

    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.subprocess.Popen",
        fake_popen,
    )

    launcher = CodexVSCodeLauncher(
        CodexVSCodeConfig(
            executable_path=str(executable),
            extra_args=("--reuse-window", "--profile", "Screph"),
        )
    )

    launcher.launch(workspace, extra_args=("--reuse-window", "--verbose"))

    assert len(calls) == 1
    args, cwd = calls[0]
    assert cwd == str(workspace)
    assert args[0] == str(executable)
    assert "--new-window" in args
    assert "--disable-workspace-trust" not in args
    assert "--reuse-window" not in args
    assert str(workspace) in args
    assert args.index("--new-window") < args.index(str(workspace))
    assert "--profile" in args
    assert "Screph" in args
    assert "--verbose" in args


def test_codex_vscode_launcher_preserves_workspace_trust_and_malformed_settings(
    monkeypatch, tmp_path
):
    executable = tmp_path / "Code.exe"
    executable.write_text("", encoding="utf-8")
    workspace = tmp_path / "workspace"
    settings_dir = workspace / ".vscode"
    settings_dir.mkdir(parents=True)
    settings_path = settings_dir / "settings.json"
    settings_path.write_text("{broken", encoding="utf-8")
    launched = []
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.subprocess.Popen",
        lambda *args, **kwargs: launched.append((args, kwargs)),
    )
    launcher = CodexVSCodeLauncher(
        CodexVSCodeConfig(executable_path=str(executable))
    )

    with pytest.raises(RuntimeError, match="were not modified"):
        launcher.launch(workspace)

    assert settings_path.read_text(encoding="utf-8") == "{broken"
    assert launched == []


def test_pearai_launcher_does_not_disable_workspace_trust(monkeypatch, tmp_path):
    workspace = tmp_path / "pearai-workspace"
    calls = []

    class _FakeProcess:
        pid = 456
        returncode = None

        def poll(self):
            return None

    monkeypatch.setattr(
        "ide_interaction.pearai.pearai_launcher._resolve_executable_with_source",
        lambda _configured: ("PearAI.exe", "test"),
    )
    monkeypatch.setattr(
        "ide_interaction.pearai.pearai_launcher.subprocess.Popen",
        lambda args, cwd=None: calls.append((list(args), cwd)) or _FakeProcess(),
    )

    PearAILauncher().launch(workspace)

    args, cwd = calls[0]
    assert cwd == str(workspace)
    assert "--disable-workspace-trust" not in args
    assert not (workspace / ".vscode" / "settings.json").exists()


def test_codex_vscode_interaction_reuses_same_workspace_window(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(workspace)}
    )
    launch_calls = []

    class _FakeProcess:
        def poll(self):
            return None

    def fake_launch(self, target_workspace, extra_args=None):
        launch_calls.append(Path(target_workspace))
        return _FakeProcess()

    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher._ensure_codex_bridge_installed",
        lambda executable_path, settings_manager=None: True,
    )
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.CodexVSCodeLauncher.launch",
        fake_launch,
    )

    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)

    assert interaction.open(workspace)
    assert interaction.open(workspace)
    assert launch_calls == [workspace]


def test_codex_vscode_interaction_reuses_live_bridge_after_cli_exit(
    monkeypatch,
    tmp_path,
):
    workspace = tmp_path / "workspace"
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(workspace)}
    )
    launch_calls = []

    class _ExitedCli:
        def poll(self):
            return 0

    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher._ensure_codex_bridge_installed",
        lambda executable_path, settings_manager=None: True,
    )
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.CodexVSCodeLauncher.launch",
        lambda _self, target_workspace, extra_args=None: (
            launch_calls.append(Path(target_workspace)) or _ExitedCli()
        ),
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)

    assert interaction.open(workspace)
    _write_live_codex_bridge_window_state(workspace)
    interaction._active_workspace_started_at_epoch_ms = (
        int(time.time() * 1000) - 30_000
    )
    assert interaction.open(workspace)
    assert launch_calls == [workspace]


def test_codex_vscode_interaction_does_not_relaunch_during_startup_grace(
    monkeypatch,
    tmp_path,
):
    workspace = tmp_path / "workspace"
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(workspace)}
    )
    launch_calls = []

    class _ExitedCli:
        def poll(self):
            return 0

    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher._ensure_codex_bridge_installed",
        lambda executable_path, settings_manager=None: True,
    )
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.CodexVSCodeLauncher.launch",
        lambda _self, target_workspace, extra_args=None: (
            launch_calls.append(Path(target_workspace)) or _ExitedCli()
        ),
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)

    assert interaction.open(workspace)
    assert interaction.open(workspace)
    assert launch_calls == [workspace]


@pytest.fixture
def bridge_clock(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.time",
        SimpleNamespace(time=lambda: clock.now, monotonic=lambda: clock.now),
    )
    return clock


def test_codex_vscode_existing_window_request_waits_remaining_startup_delay(
    monkeypatch,
    tmp_path,
    bridge_clock,
):
    workspace = tmp_path / "workspace"
    settings_manager = _FakeSettingsManager(
        {
            "codex_vscode.workspace": str(workspace),
            "codex_vscode.readiness_strategy": "fixed_delay",
            "codex_vscode.readiness_fixed_delay_ms": 25000,
        }
    )
    launch_calls = []

    class _FakeProcess:
        def poll(self):
            return None

    def fake_launch(self, target_workspace, extra_args=None):
        launch_calls.append(Path(target_workspace))
        _write_codex_bridge_window_state(
            workspace,
            started_ms=100_000,
            heartbeat_ms=109_500,
        )
        return _FakeProcess()

    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher._ensure_codex_bridge_installed",
        lambda executable_path, settings_manager=None: True,
    )
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.CodexVSCodeLauncher.launch",
        fake_launch,
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    interaction._start_codex_bridge_monitor = lambda request_path: None

    assert interaction.open(workspace)
    bridge_clock.now = 110.0
    request_path = interaction.send_prompt_message(
        "selection payload",
        workspace=workspace,
        kind="selection_text",
    )

    assert request_path is not None
    assert launch_calls == [workspace]
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert "auto_send_pending" not in payload["bridge_options"]
    assert payload["bridge_options"]["readiness_strategy"] == "fixed_delay"
    assert payload["bridge_options"]["readiness_fixed_delay_ms"] == 15000
    assert payload["bridge_options"]["readiness_fixed_delay_original_ms"] == 25000
    assert (
        payload["bridge_options"][
            "readiness_fixed_delay_elapsed_since_window_launch_ms"
        ]
        == 10000
    )
    assert (
        payload["bridge_options"]["readiness_fixed_delay_started_at_window_launch"]
        is True
    )
    assert (
        payload["bridge_options"]["readiness_fixed_delay_timer_source"]
        == "screph_bridge_state"
    )
    assert "skip_fixed_delay_for_existing_window" not in payload["bridge_options"]


def test_codex_vscode_bridge_start_retry_materializes_without_reopening_window(
    monkeypatch,
    tmp_path,
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    settings_manager = _FakeSettingsManager(
        {"codex_vscode.workspace": str(workspace)}
    )
    now_ms = int(time.time() * 1000)
    _write_codex_bridge_window_state(
        workspace,
        started_ms=now_ms - 1_000,
        heartbeat_ms=now_ms,
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    interaction.open = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        AssertionError("bridge-start retry must not open VS Code again")
    )
    interaction._start_codex_bridge_monitor = lambda _request_path: None
    interaction._trigger_bridge_request_scan = (
        lambda _workspace, _request_path: None
    )

    request_path = interaction.materialize_prompt_message_after_bridge_start(
        "selection payload",
        workspace=workspace,
        kind="selection_text",
        project_label="Demo",
    )

    assert request_path is not None
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert payload["kind"] == "selection_text"
    assert payload["project_label"] == "Demo"


def test_codex_vscode_startup_grace_survives_short_lived_cli_process(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    interaction = CodexVSCodeInteraction(
        settings_manager=_FakeSettingsManager(
            {"codex_vscode.workspace": str(workspace)}
        )
    )

    class _ExitedCli:
        def poll(self):
            return 0

    interaction._process = _ExitedCli()
    interaction._active_workspace = workspace
    interaction._active_workspace_started_at_epoch_ms = int(time.time() * 1000)
    interaction._active_workspace_started_at_monotonic = time.monotonic()

    request_path = interaction.materialize_prompt_message_after_bridge_start(
        "selection payload",
        workspace=workspace,
        kind="selection_text",
    )

    assert request_path is None
    assert interaction.last_request_error_code == "adapter_starting"


def test_codex_vscode_existing_window_request_skips_delay_after_startup_timer(
    monkeypatch,
    tmp_path,
    bridge_clock,
):
    workspace = tmp_path / "workspace"
    settings_manager = _FakeSettingsManager(
        {
            "codex_vscode.workspace": str(workspace),
            "codex_vscode.readiness_strategy": "fixed_delay",
            "codex_vscode.readiness_fixed_delay_ms": 25000,
        }
    )
    launch_calls = []

    class _FakeProcess:
        def poll(self):
            return None

    def fake_launch(self, target_workspace, extra_args=None):
        launch_calls.append(Path(target_workspace))
        _write_codex_bridge_window_state(
            workspace,
            started_ms=100_000,
            heartbeat_ms=129_500,
        )
        return _FakeProcess()

    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher._ensure_codex_bridge_installed",
        lambda executable_path, settings_manager=None: True,
    )
    monkeypatch.setattr(
        "ide_interaction.codex_vscode.codex_vscode_launcher.CodexVSCodeLauncher.launch",
        fake_launch,
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)
    interaction._start_codex_bridge_monitor = lambda request_path: None

    assert interaction.open(workspace)
    bridge_clock.now = 130.0
    request_path = interaction.send_prompt_message(
        "selection payload",
        workspace=workspace,
        kind="selection_text",
    )

    assert request_path is not None
    assert launch_calls == [workspace]
    payload = json.loads(request_path.read_text(encoding="utf-8"))
    assert "auto_send_pending" not in payload["bridge_options"]
    assert payload["bridge_options"]["readiness_fixed_delay_ms"] == 0
    assert payload["bridge_options"]["readiness_fixed_delay_original_ms"] == 25000
    assert (
        payload["bridge_options"][
            "readiness_fixed_delay_elapsed_since_window_launch_ms"
        ]
        == 30000
    )
    assert (
        payload["bridge_options"]["skip_fixed_delay_for_existing_window"]
        is True
    )
    assert (
        payload["bridge_options"]["readiness_fixed_delay_timer_source"]
        == "screph_bridge_state"
    )


def test_codex_vscode_missing_bridge_state_leaves_delay_for_bridge_runtime(tmp_path):
    workspace = tmp_path / "workspace"
    settings_manager = _FakeSettingsManager(
        {
            "codex_vscode.workspace": str(workspace),
            "codex_vscode.readiness_strategy": "fixed_delay",
            "codex_vscode.readiness_fixed_delay_ms": 25000,
        }
    )
    interaction = CodexVSCodeInteraction(settings_manager=settings_manager)

    payload = interaction._codex_bridge_options_payload(target_workspace=workspace)

    assert "auto_send_pending" not in payload
    assert payload["readiness_fixed_delay_ms"] == 25000
    assert payload["readiness_fixed_delay_original_ms"] == 25000
    assert (
        payload["readiness_fixed_delay_timer_source"]
        == "bridge_extension_runtime"
    )
    assert "readiness_fixed_delay_started_at_window_launch" not in payload
    assert "skip_fixed_delay_for_existing_window" not in payload


def test_codex_vscode_bridge_extension_accepts_ad_hoc_request_kinds():
    source = Path(
        "ide_interaction/codex_vscode/codex_vscode_bridge_extension/src/extension.ts"
    ).read_text(encoding="utf-8")

    assert "if (raw === undefined || raw === null)" in source
    assert "requestAlreadyHandled" in source
    assert "inFlight" in source
    assert "pendingRequests" in source
    assert "pending_user_send" in source
    assert "pending_codex_readiness_unconfirmed" in source
    assert "screph.codex.preparePendingForUser" in source
    assert "screph.codex.sendPendingToCodex" not in source
    assert "screph.codex.autoSendPending" not in source
    assert "auto_send_setting_" not in source
    assert "shouldAutoSendPendingRequest" not in source
    assert "autoSendPending" not in source
    assert "skipFixedDelayForExistingWindow" in source
    assert "fixedDelayElapsedSinceWindowLaunchMs" in source
    assert "BRIDGE_WINDOW_STARTED_AT_MS" in source
    assert "bridge_window_started_at_epoch_ms" in source
    assert "last_heartbeat_epoch_ms" in source
    assert "resolveFixedDelayAgainstBridgeWindowTimer" in source
    assert "fixedDelayTimerSource" in source
    assert "fixedDelayCountdownStatus" in source
    assert "delayWithStatusCountdown" in source
    assert "readiness_fixed_delay_started_at_window_launch" in source
    assert "fixed_delay_skipped_existing_window" in source
    assert "screph.codex.readiness.strategy" in source
    assert "uia_visual_detect" not in source
    assert "cdp_devtools" not in source
    assert "command_surface" not in source
    assert "runPowerShellJsonHelper" not in source
    assert "payload_path" in source
    assert "bridge_options" in source


def test_codex_vscode_bridge_contract_is_manual_and_truthful():
    extension_root = Path(
        "ide_interaction/codex_vscode/codex_vscode_bridge_extension"
    )
    source = (extension_root / "src" / "extension.ts").read_text(
        encoding="utf-8"
    )
    compiled = (extension_root / "out" / "extension.js").read_text(
        encoding="utf-8"
    )
    package = json.loads(
        (extension_root / "package.json").read_text(encoding="utf-8")
    )

    for text in (source, compiled):
        assert f'BRIDGE_EXTENSION_VERSION = "{package["version"]}"' in text
        assert 'BRIDGE_PROTOCOL = "screph.codex_bridge.v1"' in text
        assert "latestMarkerStatus" in text
        assert "bridge_version" in text
        assert (
            "Paste the copied prompt into Codex, review it, then press Send."
            in text
        )
        assert "the model is not running" in text
        assert "autoSendPending" not in text
        assert "requestKindLabel" in text
        assert "projectLabel" in text
        assert 'case "selection_text"' in text
        assert "normalizeAttachmentManifest" in text
        assert "validateAttachmentManifestBeforeComposer" in text
        assert "failed_attachment_changed" in text
        assert "NON_RETRYABLE_PREPARATION_STATUSES" in text
        assert "userFacingBridgeFailure" in text
        assert "create a new task." in text
        assert "task_context" in text
        assert "validateSelectionContextV2" in text
        assert "attached visual resource correlation" in text

    assert "screph_log_endpoint" in source
    assert "isFinalBridgeStatus" in source
    assert "SAFE_REQUEST_ID" in source
    assert "failed_invalid_request_id" in source
    assert "bridgeEventId" in source
    assert "context_commands_accepted_visual_unverified" not in source
    assert "context_attached_prompt_copied_for_user" in source
    assert "waitForCodexCommandSurface" in source
    assert "showInformationMessage" in source
    assert "clipboard.writeText" in source
    assert 'executeCommand("type"' not in source
    assert "workbench.action.chat.open" not in source
    assert '"**/codex_artifacts/requests/*.json"' not in source


def test_compiled_codex_bridge_file_and_workspace_lifecycle(tmp_path):
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the compiled bridge contract")
    script = Path(__file__).with_name("js") / "codex_bridge_io.cjs"
    result = subprocess.run([node, str(script), str(tmp_path)], capture_output=True,
                            text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
