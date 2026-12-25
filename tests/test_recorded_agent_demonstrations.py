"""Synthetic contract fixtures prove offline playback, never supply demo replies."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QLabel, QWidget

from application_test_lab.recorded_agent_demo.contracts import (
    FORMAT, MANIFEST_FORMAT, ORIGIN, digest_text, load_recording,
)
from application_test_lab.recorded_agent_demo.viewer import RecordedAgentDialog


def fixture_documents(tmp_path):
    prompt, answer = "Unit test prompt", "Unit test reply with **Markdown**."
    inputs = [{"file": "unit/photo.png", "sha256": "1" * 64, "size_bytes": 10, "kind": "image"}]
    receipt = {"origin": ORIGIN, "status": "completed", "request_id": "unit-request",
               "session_id": "unit-session", "native_thread_id": "", "native_turn_id": "",
               "prompt_sha256": digest_text(prompt), "answer_sha256": digest_text(answer)}
    document = {"format": FORMAT, "recording_id": "coins", "prompt": prompt, "answer": answer,
                "prompt_sha256": digest_text(prompt), "answer_sha256": digest_text(answer),
                "inputs": inputs, "origin_receipt": receipt,
                "provenance": {"backend": "custom", "provider": "unit-provider", "model": "unit-model",
                               "recorded_at": "2026-10-05T00:00:00Z", "usage": {"usage_complete": False}}}
    entry = {"status": "recorded", "prompt": prompt, "prompt_sha256": digest_text(prompt),
             "inputs": inputs, "file": "coins.json"}
    publish(tmp_path, document, entry)
    return document, entry


def publish(root, document, entry):
    data = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()
    (root / "coins.json").write_bytes(data)
    row = {**entry, "sha256": sha256(data).hexdigest(), "size_bytes": len(data)}
    (root / "manifest.json").write_text(json.dumps({"format": MANIFEST_FORMAT,
        "recordings": {"coins": row}}), encoding="utf-8")


def test_offline_recording_contract_and_unknown_usage(tmp_path):
    document, _ = fixture_documents(tmp_path)
    reply = load_recording("coins", root=tmp_path)
    assert reply.answer == document["answer"]
    assert reply.evidence()["model_requests"] == 0
    assert reply.evidence()["offline"] is True
    assert reply.provenance["usage"] == {"usage_complete": False}
    assert "total_tokens" not in reply.provenance["usage"]


@pytest.mark.parametrize("recording_id", ("coins", "color", "document", "learning", "code"))
def test_delivered_recordings_match_their_manifest(recording_id):
    assert load_recording(recording_id).answer


@pytest.mark.parametrize("damage", ("file", "answer", "receipt", "input", "native", "extra"))
def test_changed_or_unproven_recording_is_rejected(tmp_path, damage):
    document, entry = fixture_documents(tmp_path)
    if damage == "file":
        (tmp_path / "coins.json").write_bytes(b"{}")
    else:
        if damage == "answer":
            document["answer"] += "edited"
        elif damage == "receipt":
            document["origin_receipt"]["status"] = "failed"
        elif damage == "input":
            document["inputs"] = deepcopy(document["inputs"])
            document["inputs"][0]["sha256"] = "2" * 64
        elif damage == "native":
            document["provenance"]["backend"] = "codex"
        elif damage == "extra":
            document["actions"] = [{"apply": True}]
        publish(tmp_path, document, entry)
    with pytest.raises(ValueError):
        load_recording("coins", root=tmp_path)


def test_unprepared_recording_never_falls_back_to_inference(tmp_path):
    document, entry = fixture_documents(tmp_path)
    publish(tmp_path, document, {**entry, "status": "pending"})
    with pytest.raises(ValueError, match="ещё не записан"):
        load_recording("coins", root=tmp_path)


def test_manifest_cannot_redirect_to_external_file(tmp_path):
    document, entry = fixture_documents(tmp_path)
    publish(tmp_path, document, {**entry, "file": "../coins.json"})
    with pytest.raises(ValueError, match="локальным JSON"):
        load_recording("coins", root=tmp_path)


def test_input_manifest_cannot_read_outside_owned_fixture_root(tmp_path):
    document, entry = fixture_documents(tmp_path)
    entry["inputs"] = [{**entry["inputs"][0], "file": "../private.png"}]
    publish(tmp_path, document, entry)
    with pytest.raises(ValueError, match="каталога fixtures"):
        load_recording("coins", root=tmp_path)


def test_view_uses_shared_transcript_and_persistent_recorded_disclosure(qtbot, tmp_path):
    fixture_documents(tmp_path)
    dialog = RecordedAgentDialog(load_recording("coins", root=tmp_path))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.transcript.isVisible())
    assert dialog.recorded_label.text() == "Заранее подготовленный ответ модели · " + dialog.reply.provenance["model"]
    text = dialog.transcript.toPlainText()
    assert "Unit test prompt" in text and "Unit test reply" in text
    assert dialog.transcript.isReadOnly()
    assert not dialog.transcript._allowed_link("https://example.com")
    dialog.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert "Заранее подготовленный ответ модели" in dialog.recorded_label.text()


def test_playback_import_path_cannot_import_agent_or_llm():
    code = '''
import importlib.abc, sys
class DenyExecution(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'llm', 'ai_agent'}:
            raise AssertionError('Offline playback imported execution: ' + fullname)
sys.meta_path.insert(0, DenyExecution())
import application_test_lab.recorded_agent_demo
from application_test_lab.recorded_agent_demo.viewer import RecordedAgentDialog
from application_test_lab.recorded_agent_demo.presentation import show_recorded_agent
assert 'application_test_lab.recorded_agent_demo.authoring' not in sys.modules
'''
    result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_cancelled_presentation_restores_host_and_closes_owned_dialog(qtbot, tmp_path):
    from application_test_lab.recorded_agent_demo.presentation import show_recorded_agent
    fixture_documents(tmp_path)
    selector = QWidget()
    qtbot.addWidget(selector)
    class Execution:
        def __init__(self):
            self.selector = self.host = selector
            self.final_evidence = {}
            self.cancel_requested = False
            self.cleanup = []
        def defer(self, callback):
            self.cleanup.append(callback)
        def wait(self, predicate, _label, _timeout):
            return predicate
        def settle(self, _seconds):
            return None
    execution = Execution()
    flow = show_recorded_agent(execution, "coins", root=tmp_path)
    ready = next(flow)
    assert ready()
    dialog = execution.host
    assert dialog is not selector
    assert "Заранее подготовленный ответ модели" in dialog.findChild(QLabel, "recordedAgentOriginLabel").text()
    flow.close()
    assert execution.host is selector
    assert not dialog.isVisible()
    # The execution owner may perform its registered cleanup after cancellation.
    for callback in execution.cleanup:
        callback()
    assert not execution.final_evidence.get("recorded_agent_replies")


def test_authoring_export_preserves_exact_native_result_and_excludes_private_metadata(tmp_path):
    from ai_agent.chat.contracts import AgentChatResult
    from application_test_lab.recorded_agent_demo.authoring import export_result
    document, entry = fixture_documents(tmp_path)
    # This object is a synthetic unit fixture, never a shipped demonstration.
    result = AgentChatResult(request_id="unit-native-request", session_id="unit-native-session",
        status="completed", answer=document["answer"], created_at="2026-10-05T00:00:00Z",
        diagnostics={"backend": "codex", "native_thread_id": "unit-thread", "native_turn_id": "unit-turn"},
        metadata={"backend": "codex", "connection": "unit-connection", "model_id": "unit-model",
                  "native_history": "PRIVATE-UNIT-MARKER", "credentials": "PRIVATE-UNIT-MARKER"},
        usage={"total_tokens": 123, "usage_complete": True, "arbitrary": "PRIVATE-UNIT-MARKER"})
    evidence = export_result(result, recording_id="coins", entry=entry, output=tmp_path / "published")
    published = load_recording("coins", root=tmp_path / "published")
    assert published.answer == result.answer
    assert published.provenance["model"] == "unit-model"
    assert published.receipt["native_turn_id"] == "unit-turn"
    assert published.provenance["usage"] == {"total_tokens": 123, "usage_complete": True}
    assert "PRIVATE-UNIT-MARKER" not in Path(evidence["recording_file"]).read_text(encoding="utf-8")


def test_authoring_cannot_publish_failed_or_action_proposal_as_recorded_reply(tmp_path):
    from ai_agent.chat.contracts import AgentChatResult
    from application_test_lab.recorded_agent_demo.authoring import export_result
    _, entry = fixture_documents(tmp_path)
    result = AgentChatResult(request_id="unit-request", session_id="unit-session",
                             status="failed", answer="Synthetic failure")
    with pytest.raises(ValueError, match="завершённый"):
        export_result(result, recording_id="coins", entry=entry, output=tmp_path / "published")
    result = AgentChatResult(request_id="unit-request", session_id="unit-session", status="completed",
        answer="Synthetic action reply", proposed_actions=({"kind": "unit.action"},))
    with pytest.raises(ValueError, match="содержит действия"):
        export_result(result, recording_id="coins", entry=entry, output=tmp_path / "published")
    assert not (tmp_path / "published").exists()
