"""Offline recording integrity and real guarded file application, without a model."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from application_plugins.manifest import FORMAT as MANIFEST_FORMAT
from application_test_lab.plugin_authoring_film.replay import (
    NativeCapture, apply_recording, load_recording, selected_recording, verify_workspace,
)
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService


def _recording(tmp_path):
    root = tmp_path / "personal"
    (root / "plugin_src").mkdir(parents=True)
    (root / "cdk").mkdir()
    (root / "plugin_src/plugin.py").write_bytes(b"# original\r\n")
    (root / "plugin_src/__init__.py").write_bytes(b"")
    (root / "screph-plugin.json").write_text(json.dumps({"format": MANIFEST_FORMAT,
        "id": "film-recording-test", "title": "Film", "api_version": 1,
        "entry_points": {"mode": "plugin_src.plugin:plugin"}}), encoding="utf-8")
    for name in ("AGENTS.md", "README.md", "UI_TASK.md", "CDK_GUIDE.md", "cdk/START_HERE.md"):
        (root / name).write_text("exact supplied context\n", encoding="utf-8")
    (root / "authoring.json").write_text(json.dumps({"format": "screph.plugin-authoring.v1", "locale": "ru-RU"}), encoding="utf-8")
    capture = NativeCapture(root, locale="ru-RU")
    capture({"prompt": "assembled native prompt\r\n", "system_instructions": "native instructions",
        "native_inputs": [], "model": "recorded-model", "provider_source": "chatgpt",
        "request_id": "observed-request", "has_native_history": False, "composer_prompt": "точный запрос"})
    tools, journal = WorkspaceToolService(workspace_root=root), WorkspaceChangeJournal(root, request_id="observed-request")
    for command in ({"command": "str_replace", "path": "plugin_src/plugin.py", "old_str": "# original\r\n",
                     "new_str": "# model-written source\r\n"},
                    {"command": "create", "path": "AUTHORING_REPORT.md", "file_text": "проверки\n"}):
        result = tools.execute(command)
        assert not result.is_error
        journal.record_observation(tool_name="screph_file", observation=SimpleNamespace(**result.data))
    payload = {"runtime_backend": "codex", "request_id": "observed-request", "text": "точный ответ\r\n",
        "llm_metrics": {"model": "recorded-model", "usage": {"usage_complete": True, "total_tokens": 100}},
        "recovery": {"native_thread_id": "observed-thread", "native_turn_id": "observed-turn"},
        "workspace_changes": journal.applied_payload(), "timeline": [], "pending_action_requests": []}
    published = capture.publish(tmp_path / "evidence", version="v1", payload=payload,
                                 saved_model="recorded-model", saved_profile_id="profile")
    recording = load_recording(published["path"], published["sha256"])
    (root / "plugin_src/plugin.py").write_bytes(b"# original\r\n")
    (root / "AUTHORING_REPORT.md").unlink()
    return root, recording, published


def test_exact_recording_applies_through_tools_and_journal_and_keeps_original_bytes(tmp_path):
    root, recording, published = _recording(tmp_path)
    immutable = open(published["path"], "rb").read()
    assert verify_workspace(recording, root)
    result = apply_recording(recording, root)
    assert result["model_requests"] == 0 and result["native_dispatch"] is False
    assert result["mode"] == "recorded" and result["request_id"] != "observed-request"
    assert result["recorded_native_turn_id"] == "observed-turn"
    assert len(result["workspace_changes"]) == 2
    assert {item["change_status"] for item in result["workspace_changes"]} == {"applied"}
    assert (root / "plugin_src/plugin.py").read_bytes() == b"# model-written source\r\n"
    assert recording["native_input"]["prompt"] == "assembled native prompt\r\n"
    assert recording["result"]["text"] == "точный ответ\r\n"
    assert verify_workspace(recording, root, stage="after")
    assert open(published["path"], "rb").read() == immutable
    with pytest.raises(ValueError, match="before snapshot"):
        apply_recording(recording, root)


def test_recording_sha_path_and_workspace_identity_fail_closed(tmp_path):
    root, recording, published = _recording(tmp_path)
    with pytest.raises(ValueError, match="SHA-256"):
        load_recording(published["path"], "0" * 64)
    with pytest.raises(ValueError, match="both"):
        selected_recording({"agent_recording": published["path"]})
    assert selected_recording({}) is None
    other = tmp_path / "different-personal-path"
    other.mkdir()
    # Give it a valid genuine scaffold: only the absolute identity differs.
    import shutil
    shutil.copytree(root, other, dirs_exist_ok=True)
    with pytest.raises(ValueError, match="exact recorded personal"):
        apply_recording(recording, other)
    (root / "plugin_src/plugin.py").write_text("# external edit", encoding="utf-8")
    with pytest.raises(ValueError, match="before snapshot"):
        apply_recording(recording, root)
    assert (root / "plugin_src/plugin.py").read_text() == "# external edit"


@pytest.mark.parametrize("damage", ["protected", "missing-native", "shell", "unexplained", "deletion", "binary", "escape"])
def test_invalid_recordings_cannot_mutate_the_workspace(tmp_path, damage):
    root, original, _published = _recording(tmp_path)
    recording = deepcopy(original)
    if damage == "protected":
        recording["after"]["protected"]["cdk/START_HERE.md"] = "0" * 64
    elif damage == "missing-native":
        recording["result"]["recovery"]["native_turn_id"] = ""
    elif damage == "shell":
        recording["result"]["timeline"] = [{"tool_name": "screph_command"}]
    elif damage == "unexplained":
        recording["result"]["workspace_changes"].pop()
    elif damage == "deletion":
        del recording["after"]["sources"]["plugin_src/plugin.py"]
    elif damage == "binary":
        raw = b"nul\0data"
        recording["after"]["sources"]["plugin_src/plugin.py"] = {"text": raw.decode(), "sha256": sha256(raw).hexdigest()}
    else:
        recording["after"]["sources"]["plugin_src/../../escape.py"] = {"text": "", "sha256": sha256(b"").hexdigest()}
    with pytest.raises(ValueError):
        apply_recording(recording, root)
    assert verify_workspace(original, root)


def test_dirty_editor_guard_rolls_back_earlier_recorded_file_and_preserves_seed(tmp_path):
    root, recording, _published = _recording(tmp_path)
    # AUTHORING_REPORT sorts before plugin_src: its create must be journaled
    # and rolled back if the existing Python editor has unsaved changes.
    with pytest.raises(ValueError, match="rollback=.*success.*True"):
        apply_recording(recording, root, dirty_buffer_guards=[{"workspace_path": "plugin_src/plugin.py"}])
    assert verify_workspace(recording, root)
    assert not (root / "AUTHORING_REPORT.md").exists()


def test_explicit_capture_cannot_silently_replace_an_observed_request(tmp_path):
    root, recording, _published = _recording(tmp_path)
    capture = NativeCapture(root, locale="ru-RU", output=tmp_path / "early-evidence", version="v1")
    capture(recording["native_input"])
    # The exact assembled prompt survives even if the subsequent model turn
    # fails or is cancelled; failure to persist prevents dispatch upstream.
    assert json.loads((tmp_path / "early-evidence/v1-native-input.json").read_bytes()) == recording["native_input"]
    with pytest.raises(ValueError, match="only one"):
        capture(recording["native_input"])


def test_native_capture_and_replay_cannot_change_the_workspace_language(tmp_path):
    root, recording, published = _recording(tmp_path)
    assert recording["authoring_locale"] == "ru-RU"
    with pytest.raises(ValueError, match="locale differs"):
        NativeCapture(root, locale="en-US")
    with pytest.raises(ValueError, match="own language"):
        selected_recording({"agent_recording": published["path"], "agent_recording_sha256": published["sha256"],
                            "narration_locale": "zh-CN"})


def test_completed_native_result_survives_a_rejected_workspace_snapshot(tmp_path):
    root, recording, _published = _recording(tmp_path)
    capture = NativeCapture(root, locale="ru-RU")
    capture(recording["native_input"])
    # A leftover atomic-write file must still fail the strict snapshot check,
    # while the genuine result and the original before-state remain recoverable.
    (root / "plugin_src/.plugin.py.orphan.tmp").write_text("staged bytes", encoding="utf-8")
    output = tmp_path / "rejected-evidence"
    with pytest.raises(ValueError, match="Only Python source"):
        capture.publish(output, version="v2", payload=recording["result"],
                        saved_model="recorded-model", saved_profile_id="profile")
    saved = json.loads((output / "v2-native-result.json").read_bytes())
    assert saved["result"] == recording["result"]
    assert saved["native_input"] == recording["native_input"]
    assert saved["before"] == capture.before
    assert not (output / "v2-authoring-recording.json").exists()
