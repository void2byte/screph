from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QTextEdit, QWidget

from ide_interaction.codegen.gui.agent_chat_controller import (
    AgentChatPorts,
    CodegenAgentChatController,
)
from ide_interaction.codegen.gui.runtime_diagnostics_controller import (
    CodegenRuntimeDiagnosticsController,
    RuntimeDiagnosticsPorts,
)
from ide_interaction.codegen.gui.agent_request_builder import (
    AgentRequestBuildInput,
    CodegenAgentRequestBuilder,
)
from tests.agents_stop_test_support import stop  # noqa: F401
from ui_common.agent_chat.transcript_view import ChatTranscriptView

pytestmark = pytest.mark.usefixtures("qapp")


class _Settings:
    def __init__(self):
        self.permission_mode = "full_access"

    def get_setting(self, key, default=None, **_):
        if key == "agent_handoff.ask_project_file_policy":
            return False
        return self.permission_mode if key == "codex_agent.permission_mode" else default

    def set_setting(self, key, value, **_):
        if key == "codex_agent.permission_mode":
            self.permission_mode = value
        return True


def test_permission_capture_is_new_request_owned_and_survives_history(tmp_path, qtbot):
    from dataclasses import asdict, FrozenInstanceError
    widget = _DummyRequestWidget(tmp_path)
    qtbot.addWidget(widget)
    widget._chat.messages.append({"role": "assistant", "content": '{"permission_mode":"confirm"}'})
    first = widget._build_chat_request(user_message="inspect")
    assert first.permission_mode == "full_access"
    widget.settings_manager.permission_mode = "confirm"
    second = widget._build_chat_request(user_message="inspect again")
    assert first.permission_mode == "full_access" and second.permission_mode == "confirm"
    assert asdict(second)["permission_mode"] == "confirm"
    with pytest.raises(FrozenInstanceError):
        first.permission_mode = "confirm"


def test_native_recording_sink_is_explicit_and_belongs_to_one_request(tmp_path, qtbot):
    widget = _DummyRequestWidget(tmp_path)
    qtbot.addWidget(widget)
    captured = []
    sink = captured.append
    controller = widget.agent_chat_controller
    controller.capture_next_native_request(sink)
    with pytest.raises(RuntimeError, match="unarmed"):
        controller.capture_next_native_request(sink)
    first = widget._build_chat_request(user_message="record this request")
    second = widget._build_chat_request(user_message="ordinary request")
    assert first.native_capture_sink is sink and second.native_capture_sink is None
    assert captured == []  # Request construction itself never records or dispatches.


def _workspace_temp_dir(prefix: str) -> Path:
    root = Path.cwd() / ".tmp" / f"{prefix}{uuid.uuid4().hex}"
    root.mkdir(parents=True)
    return root


def _canonical_payload() -> dict:
    return {
        "$schema": (
            "https://screph.local/schemas/"
            "screph-project-0.3.0.schema.json"
        ),
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": str(uuid.uuid4()),
            "name": "chat-request",
            "version": "2.0.0",
            "annotation_timestamp": "2026-07-25T00:00:00Z",
        },
        "artifact_root": "chat-request_artifacts",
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
    }


class _DummyChat:
    def __init__(self):
        self.messages = [
            {"role": "user", "content": "older user"},
            {"role": "assistant", "content": "older assistant"},
        ]


class _DummyExternalHandoffController:
    def __init__(self):
        self.clear()

    def clear(self):
        self.state = SimpleNamespace(
            schema="",
            payload={},
            attachment_paths=(),
            auto_pending=False,
        )


class _DummyRequestWidget(
    QWidget,
):
    def __init__(self, root: Path):
        super().__init__()
        self._project_json = root / "project.json"
        self._project_json.write_text(
            json.dumps(_canonical_payload()),
            encoding="utf-8",
        )
        self._output_dir = root / "out"
        self._output_dir.mkdir()
        self._current_code_file = str(self._output_dir / "main.py")
        guide = root / "guide.md"
        guide.write_text("# Guide", encoding="utf-8")
        self._effective_guide_paths = [guide]
        self.chat_attachment_controller = SimpleNamespace(
            last_consumed_stale_paths=(),
            expected_hashes_for=lambda _paths: {},
        )
        self._chat = _DummyChat()
        self._last_context_chips = []
        self.external_handoff_controller = _DummyExternalHandoffController()
        self._builder_include_project_json = True
        self.chat_input = QTextEdit(self)
        self.agent_tool_policy_combo = QComboBox(self)
        self.agent_tool_policy_combo.addItem("Edit", "edit")
        self.agent_terminal_approval_checkbox = QCheckBox(self)
        self.settings_manager = _Settings()
        self._agent_request_builder = CodegenAgentRequestBuilder()
        self.runtime_diagnostics_controller = SimpleNamespace(
            request_context=lambda: (None, None),
            consume_request_context=lambda: (None, None),
        )
        self.agent_chat_controller = self._create_agent_chat_controller()

    def _create_agent_chat_controller(self):
        return CodegenAgentChatController(
            parent=self,
            translate=lambda text: text,
            ports=AgentChatPorts(
                save_project_state=lambda: None,
                set_status=lambda *_args, **_kwargs: None,
                get_project_json=lambda: self._project_json,
                get_output_dir=lambda: self._output_dir,
                get_current_code_file=lambda: self._current_code_file,
                get_active_snapshot=self._get_active_editor_snapshot,
                get_active_file_path=self._get_active_editor_file_path,
                get_active_text=self._get_active_editor_text,
                get_open_snapshots=lambda: self._ensure_document_store().snapshots(),
                get_selected_code=self._get_selected_code,
                get_guide_paths=lambda: tuple(self._effective_guide_paths),
                include_project_json=lambda: bool(self._builder_include_project_json),
                get_task_controller=lambda: None,
            ),
            chat_transcript=self._chat,
            chat_view=ChatTranscriptView(self),
            chat_input=self.chat_input,
            tool_policy_combo=self.agent_tool_policy_combo,
            terminal_approval_checkbox=self.agent_terminal_approval_checkbox,
            action_requests_panel=SimpleNamespace(refresh=lambda: None),
            settings_manager=self.settings_manager,
            request_builder=self._agent_request_builder,
            turn_dispatcher=SimpleNamespace(),
            attachment_controller=self.chat_attachment_controller,
            external_handoff_controller=self.external_handoff_controller,
            runtime_diagnostics_controller=self.runtime_diagnostics_controller,
            agent_activity_controller=SimpleNamespace(),
            task_manager=SimpleNamespace(),
            task_ui=SimpleNamespace(),
            result_presenter=SimpleNamespace(),
            workspace_change_presenter=SimpleNamespace(),
            materials_controller=SimpleNamespace(),
        )

    def _build_chat_request(self, *, user_message, extra_paths=None):
        return self.agent_chat_controller.build_request(
            user_message=user_message,
            extra_paths=extra_paths,
        )

    def _get_selected_code(self):
        return "print('selection')"

    def _get_active_editor_snapshot(self):
        return SimpleNamespace(
            document_id="doc-1",
            file_path=self._current_code_file,
            uri="file:///main.py",
            language="python",
            dirty=True,
            saved_text="print('saved')",
            current_text="print('current')",
            selection=SimpleNamespace(
                start=3,
                end=8,
                selected_text="hello",
            ),
        )

    def _get_active_editor_file_path(self):
        return Path(self._current_code_file)

    def _get_active_editor_text(self):
        return "print('current')"

    def _ensure_document_store(self):
        return SimpleNamespace(snapshots=lambda: (self._get_active_editor_snapshot(),))


@pytest.mark.parametrize('open_result_descriptor', [False, True])
def test_build_chat_request_uses_agent_handoff_v2(open_result_descriptor):
    root = _workspace_temp_dir("screph-chat-v2-")
    try:
        widget = _DummyRequestWidget(root)
        canonical = widget._project_json
        if open_result_descriptor:
            source_dir = root / 'SCREPH_SOURCE_PROJECT'
            source_dir.mkdir()
            saved = source_dir / canonical.name
            saved.write_bytes(canonical.read_bytes())
            canonical = saved
            descriptor = root / 'result.json'
            descriptor.write_text(json.dumps(dict(schema_version='1.0.0', json_role='result_project',
                project_name='chat-request', source_project_ref=canonical.relative_to(root).as_posix())), encoding='utf-8')
            widget._project_json = descriptor
        attachment = root / "attachment.txt"
        attachment.write_text("hello", encoding="utf-8")

        request = widget._build_chat_request(
            user_message="do the thing",
            extra_paths=[attachment],
        )

        assert request.context_source == (
                "agent_handoff_v2:screph_code"
        )
        assert request.preferred_backend == "unavailable"  # No settings manager in this handoff fixture.
        assert request.project_handoff["schema"] == "screph.agent_handoff.v2"
        assert request.project_handoff["schema_version"] == "2.0.0"
        assert request.project_handoff["task"]["objective"] == "do the thing"
        assert request.project_handoff["transport"]["adapter_profile"]["id"] == (
            "screph_code"
        )
        assert Path(request.project_handoff["transport_path"]).is_file()
        assert attachment in request.attachment_paths
        assert request.project_json == canonical
        assert request.project_json.read_bytes() == canonical.read_bytes()
        assert request.selection.selected_text == "hello"
        assert request.unsaved_buffer.current_text == "print('current')"
        assert len(request.open_documents) == 1
        assert request.open_documents[0].document_id == "doc-1"
        assert request.open_documents[0].active is True
        assert request.open_documents[0].dirty is True
        assert tuple(message.role for message in request.history_messages) == (
            "user",
            "assistant",
        )
        serialized = json.dumps(request.project_handoff)
        assert "variant" not in serialized
        assert "voice_annotation_text" not in serialized
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_the_stop_of_all_agents_sends_nothing_and_keeps_the_text(stop, tmp_path):  # noqa: F811
    widget, said = _DummyRequestWidget(tmp_path), []
    controller = widget.agent_chat_controller
    controller._ports = replace(controller._ports, set_status=lambda text, **_options: said.append(text))
    widget.chat_input.setPlainText("Поправь main.py")
    stop.stop()
    controller.send()
    assert widget.chat_input.toPlainText() == "Поправь main.py" and controller.state.worker is None
    assert len(said) == 1 and "Все агенты остановлены" in said[0]


def test_build_chat_request_consumes_staged_runtime_context_once():
    root = _workspace_temp_dir("screph-chat-runtime-")
    try:
        class _Manager:
            def collect_active_debug_context(self, *, max_log_chars=5000):
                return {
                    "runner_id": "python_runner",
                    "display_name": "Python",
                    "path": str(root / "script.py"),
                    "log_path": str(root / "runtime.log"),
                    "is_running": False,
                    "log_tail": "tail text",
                }

            def load_diagnostics_bundle(self, bundle_path):
                return {
                    "bundle_dir": str(bundle_path),
                    "bundle_name": "bundle",
                    "report": {"summary": {"state": "error"}},
                    "summary_text": "summary",
                    "files": ["report.json"],
                }

        widget = _DummyRequestWidget(root)
        manager = _Manager()
        widget.runtime_diagnostics_controller = CodegenRuntimeDiagnosticsController(
            parent=widget,
            manager=manager,
            summary_label=QLabel(widget),
            translate=lambda text: text,
            ports=RuntimeDiagnosticsPorts(
                set_chat_input=lambda *_args, **_kwargs: None,
                show_builder=lambda: None,
                add_material=lambda **_kwargs: "material",
                material_title=lambda material_id: material_id,
                append_chat=lambda *_args: None,
                send_chat=lambda: None,
                add_attachments=lambda _paths: None,
                attachment_path_key=lambda path: str(path).lower(),
                set_status=lambda *_args, **_kwargs: None,
            ),
        )
        widget.runtime_diagnostics_controller.state.last_summary = {"state": "error"}
        widget.runtime_diagnostics_controller.state.last_diagnostics_path = (
            root / "bundle"
        )
        widget.agent_chat_controller = widget._create_agent_chat_controller()

        assert widget.runtime_diagnostics_controller.stage_runtime_context() is True
        request = widget._build_chat_request(user_message="fix it")
        assert request.runtime_debug.state == "error"
        assert request.diagnostics_bundle.files == ("report.json",)
        assert widget.runtime_diagnostics_controller.request_context() == (None, None)

        next_request = widget._build_chat_request(user_message="fix again")
        assert next_request.runtime_debug is None
        assert next_request.diagnostics_bundle is None
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize(
    ("tool_policy", "terminal_access_approved", "error_text"),
    [
        ("legacy", False, "tool_policy must be one of"),
        ("edit", True, "valid only for tool_policy=full"),
        ("full", False, "requires explicit terminal_access_approved"),
    ],
)
def test_agent_request_builder_rejects_invalid_tool_policy_contract(
    tool_policy,
    terminal_access_approved,
    error_text,
):
    build_input = AgentRequestBuildInput(
        user_message="inspect",
        project_json=None,
        output_dir=None,
        current_code_file="",
        current_code="",
        active_file_path=None,
        active_snapshot=None,
        selected_code="",
        tool_policy=tool_policy,
        terminal_access_approved=terminal_access_approved,
    )

    with pytest.raises(ValueError, match=error_text):
        CodegenAgentRequestBuilder().build(build_input)


def test_agent_request_builder_rejects_full_policy_for_dirty_monaco_buffer():
    build_input = AgentRequestBuildInput(
        user_message="edit",
        project_json=None,
        output_dir=None,
        current_code_file="main.py",
        current_code="print('dirty')",
        active_file_path=Path("main.py"),
        active_snapshot=SimpleNamespace(dirty=True),
        selected_code="",
        tool_policy="full",
        terminal_access_approved=True,
    )

    with pytest.raises(ValueError, match="dirty Monaco buffer"):
        CodegenAgentRequestBuilder().build(build_input)


def test_agent_request_builder_rejects_full_policy_for_inactive_dirty_tab():
    build_input = AgentRequestBuildInput(
        user_message="edit",
        project_json=None,
        output_dir=None,
        current_code_file="active.py",
        current_code="clean",
        active_file_path=Path("active.py"),
        active_snapshot=SimpleNamespace(
            document_id="active",
            file_path="active.py",
            dirty=False,
        ),
        open_snapshots=(
            SimpleNamespace(
                document_id="active",
                file_path="active.py",
                dirty=False,
            ),
            SimpleNamespace(
                document_id="inactive",
                file_path="inactive.py",
                dirty=True,
                current_text="dirty",
                saved_text="saved",
            ),
        ),
        selected_code="",
        tool_policy="full",
        terminal_access_approved=True,
    )

    with pytest.raises(ValueError, match="dirty Monaco buffers"):
        CodegenAgentRequestBuilder().build(build_input)


@pytest.mark.parametrize("stage", ["prepare", "dispatch"])
def test_send_failure_preserves_draft_and_attachments(tmp_path, stage):
    from ide_interaction.codegen.gui.chat.transcript import ChatTranscript

    widget = _DummyRequestWidget(tmp_path)
    controller = widget.agent_chat_controller
    controller._chat = ChatTranscript()
    widget.chat_input.setPlainText("Keep my draft")
    attachment = tmp_path / "context.txt"
    attachment.write_text("context", encoding="utf-8")
    restored = []
    controller._attachments = SimpleNamespace(
        pending_count=1, consume=lambda: [attachment], add_paths=restored.extend,
        last_consumed_stale_paths=(),
        expected_hashes_for=lambda _paths: {},
    )

    def fail(**_kwargs):
        raise RuntimeError("test failure")

    if stage == "prepare":
        controller.build_request = fail
    else:
        controller.build_request = lambda **_: SimpleNamespace(preferred_backend="codex", context_source="workspace")
        controller._turn_dispatcher = SimpleNamespace(start=fail)
        controller._agent_activity = SimpleNamespace(replace_plan=lambda _: None, replace_steps=lambda _: None)
        controller._task_manager = SimpleNamespace(clear_worker=lambda _: None)
        controller._task_ui = SimpleNamespace(set_busy=lambda _: None)
    controller.send()
    assert widget.chat_input.toPlainText() == "Keep my draft"
    assert restored == [attachment]
    assert controller._chat.messages == []
    assert "не отправлено" in controller._chat_view.toPlainText().lower()
