from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QTextEdit, QWidget

from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.codegen.gui import external_handoff_controller as controller_module
from ide_interaction.codegen.gui.external_handoff_controller import (
    CodegenExternalHandoffController,
)
from ide_interaction.codegen.session_runtime import (
    CODEGEN_TRUSTED_WORKSPACE_ENV_NAME,
)
from optional_features import codegen_context


pytestmark = pytest.mark.usefixtures("qapp")


def _project_payload() -> dict:
    return {
        "$schema": (
            "https://screph.local/schemas/"
            "screph-project-0.3.0.schema.json"
        ),
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": str(uuid.uuid4()),
            "name": "external-handoff-controller",
            "version": "2.0.0",
            "annotation_timestamp": "2026-07-25T00:00:00Z",
        },
        "artifact_root": "external_handoff_artifacts",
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


class _Harness:
    def __init__(self):
        self.parent = QWidget()
        self.chat_input = QTextEdit(self.parent)
        self.project_json = None
        self.output_dir = None
        self.project_calls = []
        self.guide_paths = ()
        self.include_options = None
        self.send_calls = 0
        self.controller = CodegenExternalHandoffController(
            parent=self.parent,
            get_project_json=lambda: self.project_json,
            get_output_dir=lambda: self.output_dir,
            set_project=self.set_project,
            set_guide_paths=self.set_guide_paths,
            set_include_options=self.set_include_options,
            set_message=self.chat_input.setPlainText,
            dispatch=self.dispatch,
        )

    def set_project(self, project_json, output_dir):
        self.project_json = Path(project_json)
        self.output_dir = Path(output_dir)
        self.project_calls.append((self.project_json, self.output_dir))

    def set_guide_paths(self, paths):
        self.guide_paths = tuple(paths)

    def set_include_options(self, include_project_json, include_guides):
        self.include_options = (include_project_json, include_guides)

    def dispatch(self):
        self.send_calls += 1


@pytest.fixture
def v2_mailbox(monkeypatch, tmp_path):
    context_path = tmp_path / "session" / "context.json"
    project = tmp_path / "project.json"
    project.write_text(json.dumps(_project_payload()), encoding="utf-8")
    guide = tmp_path / "guide.md"
    guide.write_text("# Guide", encoding="utf-8")
    monkeypatch.setenv(CODEGEN_TRUSTED_WORKSPACE_ENV_NAME, str(tmp_path))
    monkeypatch.setattr(
        controller_module,
        "resolve_codegen_context_path",
        lambda: context_path,
    )
    monkeypatch.setattr(
        codegen_context,
        "get_runtime_file",
        lambda *_parts: context_path,
    )
    control_store = ControlStore(tmp_path / "control.sqlite3")
    monkeypatch.setattr(controller_module, "ControlStore", lambda: control_store)
    envelope = codegen_context.build_codegen_context_payload(
        workspace=tmp_path,
        project_json_path=project,
        guide_path=guide,
        message="Generate automation.",
        publish=False,
        control_store=control_store,
    )
    context_path.parent.mkdir(parents=True, exist_ok=True)
    return context_path, envelope.payload


def test_external_v2_context_is_validated_and_applied(v2_mailbox):
    context_path, payload = v2_mailbox
    context_path.write_text(json.dumps(payload), encoding="utf-8")
    harness = _Harness()

    assert harness.controller.apply() is True
    assert harness.project_calls == [
        (Path(payload["project_json"]), Path(payload["output_dir"]))
    ]
    assert harness.controller.state.schema == "screph.agent_handoff.v2"
    assert harness.controller.state.payload["task"]["objective"] == (
        "Generate automation."
    )
    assert harness.controller.state.attachment_paths == tuple(
        Path(item) for item in payload["attachment_paths"]
    )
    assert harness.guide_paths
    assert harness.chat_input.toPlainText().startswith("Generate automation.")
    assert not context_path.exists()


def test_external_v2_context_auto_dispatches_once(v2_mailbox):
    context_path, payload = v2_mailbox
    context_path.write_text(json.dumps(payload), encoding="utf-8")
    harness = _Harness()

    assert harness.controller.apply() is True
    QApplication.processEvents()
    assert harness.send_calls == 1


def test_external_context_rejects_unknown_field(v2_mailbox):
    context_path, payload = v2_mailbox
    payload["legacy"] = True
    context_path.write_text(json.dumps(payload), encoding="utf-8")
    harness = _Harness()

    assert harness.controller.apply() is False
    assert harness.controller.state.payload == {}
    assert context_path.exists()


def test_external_context_rejects_tampered_bundle(v2_mailbox):
    context_path, payload = v2_mailbox
    Path(payload["project_json"]).write_text("{}", encoding="utf-8")
    context_path.write_text(json.dumps(payload), encoding="utf-8")
    harness = _Harness()

    assert harness.controller.apply() is False
    assert harness.project_calls == []


def test_external_draft_keeps_complete_context_without_dispatch(v2_mailbox):
    context_path, payload = v2_mailbox
    payload["auto_generate"] = False
    context_path.write_text(json.dumps(payload), encoding="utf-8")
    harness = _Harness()
    assert harness.controller.apply()
    QApplication.processEvents()
    assert harness.send_calls == 0
    assert harness.controller.state.payload["task"] == payload["project_handoff"]["task"]
    assert harness.controller.state.attachment_paths
    assert harness.chat_input.toPlainText()


@pytest.mark.parametrize("value", ["false", 0, 1, None])
def test_external_draft_rejects_non_boolean_autostart(v2_mailbox, value):
    context_path, payload = v2_mailbox
    payload["auto_generate"] = value
    context_path.write_text(json.dumps(payload), encoding="utf-8")
    harness = _Harness()
    assert not harness.controller.apply()
    QApplication.processEvents()
    assert harness.send_calls == 0
