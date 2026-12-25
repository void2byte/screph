"""A prepared Code answer cannot drift from its program or source project."""
from hashlib import sha256
from types import SimpleNamespace
import json

import pytest

from application_test_lab.guided_tour.project_code_recording import capture, load, publish, recording_inputs


def recorded_chapter(tmp_path):
    source = tmp_path / "source-manifest.json"
    source.write_text("source project snapshot", encoding="utf-8")
    entry = tmp_path / "main.py"
    entry.write_text("print('authored program')\n", encoding="utf-8")
    chapter = SimpleNamespace(source_manifest=source, entry=entry, hashes={"input.png": "a" * 64},
                              t=SimpleNamespace(output=tmp_path / "output"))
    payload = {"text": "Exact model answer", "runtime_backend": "codex",
        "llm_metrics": {"model": "unit-model", "provider": "unit-provider"},
        "request_id": "request", "handoff_delivery_id": "delivery",
        "recovery": {"native_thread_id": "thread", "native_turn_id": "turn"}}
    document = capture(chapter, payload, SimpleNamespace(session_id="session"))
    receipt = publish(chapter, document)
    return chapter, document, receipt


def test_project_code_recording_preserves_exact_program_and_native_origin(tmp_path):
    chapter, document, receipt = recorded_chapter(tmp_path)
    result, digest = load(receipt["path"], recording_inputs(chapter))
    assert result == document
    assert result["program"].encode("utf-8") == chapter.entry.read_bytes()
    assert result["origin_receipt"]["native_turn_id"] == "turn"
    assert result["provenance"]["model"] == "unit-model"
    assert digest == receipt["sha256"]


def test_recorded_code_rejects_a_different_source_project(tmp_path):
    chapter, _, receipt = recorded_chapter(tmp_path)
    chapter.hashes["input.png"] = "b" * 64
    with pytest.raises(ValueError, match="другому запросу"):
        load(receipt["path"], recording_inputs(chapter))


def test_code_recording_cannot_change_the_program_under_an_old_manifest(tmp_path):
    chapter, document, receipt = recorded_chapter(tmp_path)
    from pathlib import Path
    path = Path(receipt["path"])
    document["program"] += "print('tampered')\n"
    document["program_sha256"] = sha256(document["program"].encode()).hexdigest()
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest"):
        load(path, recording_inputs(chapter))


def test_delivered_recording_belongs_to_the_delivered_canvas_project(tmp_path):
    """A refresh of the example must refresh the recorded answer bound to it."""
    from application_test_lab.guided_tour.project_code_evidence import inspect_delivery, prepare_code_task
    from application_test_lab.guided_tour.project_code_recording import recording_path
    from application_test_lab.guided_tour.saved_project import BUNDLED, copy_snapshot

    descriptor, snapshot = copy_snapshot(BUNDLED, tmp_path / "project")
    _, hashes = prepare_code_task(inspect_delivery(descriptor, snapshot["cv_records"]))
    chapter = SimpleNamespace(source_manifest=BUNDLED, hashes=hashes)
    document, _ = load(recording_path(), recording_inputs(chapter))
    assert document["qualification"]["outputs_verified"]


def test_prepared_code_caption_survives_history_restore_without_dispatch(qtbot):
    from ide_interaction.codegen.gui.chat.transcript import ChatTranscript
    from ui_common.agent_chat.transcript_view import ChatTranscriptView
    from application_test_lab.recorded_agent_demo.code_chat import present_code_reply

    view = ChatTranscriptView()
    qtbot.addWidget(view)
    saved = []
    widget = SimpleNamespace(_chat=ChatTranscript(), chat_view=view,
        chat_history_controller=SimpleNamespace(save=lambda: (saved.append(widget._chat.snapshot()), True)[1]))
    label = present_code_reply(widget, prompt="Recorded prompt", answer="Exact recorded answer", model="unit-model")
    assert saved[0]["messages"] == [{"role": "user", "content": "Recorded prompt"},
                                     {"role": "assistant", "content": "Exact recorded answer"}]
    restored = ChatTranscript()
    restored.restore_snapshot(saved[0], view)
    restored.retranslate_view(view)
    qtbot.waitUntil(lambda: label in view.toPlainText())
    assert "Exact recorded answer" in view.toPlainText()
    assert restored.snapshot()["events"][-1]["meta"]["prepared_model"] == "unit-model"
