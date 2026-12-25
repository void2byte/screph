"""Synthetic unit results test publication guards, never author film responses."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from application_test_lab.intro_film.agent_recordings.code import publish_code_for_review, verify_code_review
from application_test_lab.intro_film.agent_recordings.inputs import scene_prompt, prepare_inputs, native_context
from application_test_lab.recorded_agent_demo.authoring import export_result, verified_inputs
from application_test_lab.recorded_agent_demo.contracts import digest_text, load_recording


def result(answer="unit reply"):
    from ai_agent.chat.contracts import AgentChatResult
    return AgentChatResult(request_id="unit-request", session_id="unit-session", status="completed",
        answer=answer, created_at="2026-10-07T00:00:00Z",
        metadata={"backend": "codex", "connection": "unit-profile", "model_id": "unit-model",
                  "native_thread_id": "unit-thread", "native_turn_id": "unit-turn"},
        usage={"turn": {"total_tokens": 12, "usage_complete": True}, "private": "UNIT-SECRET"})


def test_finite_film_text_publication_preserves_exact_result_and_rejects_actions(tmp_path):
    entry = {"prompt": "Unit prompt", "prompt_sha256": digest_text("Unit prompt"),
             "inputs": [{"file": "inputs/unit.png", "sha256": "1" * 64, "size_bytes": 2, "kind": "image"}]}
    export_result(result(), recording_id="film-parts-cv", entry=entry, output=tmp_path / "good", backend="codex")
    reply = load_recording("film-parts-cv", root=tmp_path / "good")
    assert reply.answer == "unit reply" and reply.receipt["native_turn_id"] == "unit-turn"
    assert reply.provenance["usage"] == {"total_tokens": 12, "usage_complete": True}
    with pytest.raises(ValueError, match="содержит действия"):
        export_result(replace(result(), proposed_actions=({"kind": "canvas.create_regions"},)),
            recording_id="film-parts-cv", entry=entry, output=tmp_path / "denied")
    assert not (tmp_path / "denied").exists()


def test_text_capture_still_requires_completed_answer_without_proposals():
    from application_test_lab.recorded_agent_demo.authoring import capture_result_is_accepted, production_result_document
    assert capture_result_is_accepted(result())
    assert not capture_result_is_accepted(result(), annotation_proposal=True)
    entry = {"prompt": "Unit prompt", "inputs": [{"file": "unit.png", "kind": "image",
        "sha256": "1" * 64, "size_bytes": 1}]}
    for changed in (replace(result(), status="awaiting_confirmation"),
                    replace(result(), proposed_actions=({"kind": "canvas.create_regions"},))):
        assert not capture_result_is_accepted(changed)
        with pytest.raises(ValueError, match="завершённый настоящий"):
            production_result_document(changed, recording_id="film-parts-cv", entry=entry)


def test_exact_python_fence_is_saved_without_execution(tmp_path):
    source = '\nprint("unit only")\n'
    answer = "Unit explanation\n```python\n" + source + "```"
    evidence = publish_code_for_review(answer, tmp_path)
    assert Path(evidence["file"]).read_bytes() == source.encode()
    assert evidence["sha256"] == sha256(source.encode()).hexdigest()
    assert evidence["review_required"] and evidence["executed"] is False
    assert verify_code_review(answer, tmp_path)["verified"] is True
    Path(evidence["file"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="exact recorded model answer"):
        verify_code_review(answer, tmp_path)
    with pytest.raises(ValueError, match="exactly one"):
        publish_code_for_review("```python\na=1\n```\n```python\nb=2\n```", tmp_path)


def test_real_annotation_asset_and_exact_short_prompt_are_integrity_bound(tmp_path):
    entry, receipt = prepare_inputs("16", output=tmp_path)
    inputs = verified_inputs(entry, fixtures_root=tmp_path)
    assert entry["prompt"] == scene_prompt("16") == "Выдели бананы и людей"
    assert len(inputs) == 1 and inputs[0][0]["kind"] == "image"
    assert "expected_objects" not in json.dumps(entry) and "CC BY 2.0" in receipt["attribution"]
    inputs[0][1].write_bytes(b"changed")
    with pytest.raises(ValueError, match="изменён"):
        verified_inputs(entry, fixtures_root=tmp_path)


def test_capture_preserves_submitted_frame_after_composer_clears(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QObject, Signal, QTimer
    from PySide6.QtGui import QImage, QColor
    from PySide6.QtWidgets import QPushButton, QComboBox, QTabWidget, QVBoxLayout, QWidget
    from ui_common.agent_chat.controls import ChatMenuButton
    from ai_agent.chat.transient_images import AgentTransientImage
    from ai_agent.ui.frame_attachment import AgentFrameAttachment
    from application_test_lab.journeys import agent_setup
    from application_test_lab.recorded_agent_demo import authoring_consent
    from application_test_lab.recorded_agent_demo.authoring import capture_agent_reply

    image = QImage(7, 5, QImage.Format.Format_RGBA8888)
    image.fill(QColor(23, 45, 67))
    path = tmp_path / "source.png"
    assert image.save(str(path))
    data = path.read_bytes()
    frame = AgentTransientImage("unit-frame", 7, 5, bytes(image.constBits()), {"revision": "unit-rev"})
    attachment = AgentFrameAttachment(SimpleNamespace(capture_canvas_frame=lambda: frame))
    qtbot.addWidget(attachment)
    send, modes = QPushButton(), QComboBox()
    modes.addItem("Manual", "manual")
    qtbot.addWidget(send)
    qtbot.addWidget(modes)

    class ExecutionSignals(QObject):
        result = Signal(object)

    signals, messages = ExecutionSignals(), []
    host = QWidget()
    qtbot.addWidget(host)
    tabs = QTabWidget(host)
    page = QWidget()
    tools = ChatMenuButton(page)
    tools.menu().addAction(attachment.capture_action)
    tabs.addTab(page, "Chat")
    QVBoxLayout(host).addWidget(tabs)
    page_layout = QVBoxLayout(page)
    page_layout.addWidget(attachment)
    page_layout.addWidget(tools)
    window = SimpleNamespace(
        views=SimpleNamespace(frame_attachment=attachment, task_mode_combo=modes, send_btn=send,
                              tabs=tabs, composer_menu_button=tools, composer_menu=tools.menu()),
        show=host.show, raise_=host.raise_,
        store=SimpleNamespace(session_id="unit-session", load_messages=lambda **_: messages),
        _chat_execution=signals, is_chat_busy=lambda: False,
        set_initial_task=lambda text: messages.append({"role": "user", "content": text}))

    def dispatch():
        signals.result.emit(result())
        attachment.clear()  # The production composer releases its preview after Send.
    send.clicked.connect(dispatch)

    def prepare_agent(_ex, **_kwargs):
        yield None
        return window
    monkeypatch.setattr(agent_setup, "prepare_agent", prepare_agent)

    class UnitConsent:
        def __init__(self, _window, _ex, submitted):
            assert submitted is frame
            self.clicks = [True]
        def __enter__(self): return self
        def __exit__(self, *_args): return False
    monkeypatch.setattr(authoring_consent, "OwnedRecordingConsent", UnitConsent)
    count = [0]
    capture = SimpleNamespace(get_frame_count=lambda: count[0], has_pending_media_import=lambda: False,
                              go_to_frame=lambda _: None)
    def import_photo(_path):
        count[0] = 1
        return True
    cleanup = []
    def wait(predicate, _label, _timeout):
        return predicate
    ex = SimpleNamespace(
        selector=SimpleNamespace(screen_capture_widget=capture),
        scene=SimpleNamespace(canvas=SimpleNamespace(image_source=SimpleNamespace(
            source_ref="unit-source", context=SimpleNamespace(source_image_sha256="1" * 64)))),
        preserve_setting=lambda *_: None, cancel_requested=False, final_evidence={},
        defer=lambda callback, *args: cleanup.append((callback, args)), wait=wait,
        context=SimpleNamespace(model_budget=SimpleNamespace(limits=SimpleNamespace(native_request_seconds=1))))
    entry = {"prompt": "Unit prompt", "inputs": [{"file": path.name, "kind": "image",
        "size_bytes": len(data), "sha256": sha256(data).hexdigest()}]}
    flow = capture_agent_reply(ex, entry=entry, fixtures_root=tmp_path,
                              capture_scope=SimpleNamespace(replace_photo=import_photo))
    state = {"waiting": None, "result": None, "error": None}
    timer = QTimer(host)
    def advance():
        try:
            if callable(state["waiting"]) and not state["waiting"]():
                return
            state["waiting"] = next(flow)
        except StopIteration as finished:
            state["result"] = finished.value
            timer.stop()
        except Exception as error:
            state["error"] = error
            timer.stop()
    timer.timeout.connect(advance)
    timer.start(20)
    try:
        qtbot.waitUntil(lambda: state["result"] is not None or state["error"] is not None, timeout=10_000)
        if state["error"] is not None:
            raise state["error"]
        _reply, _entry, actual_window, submitted = state["result"]
    finally:
        timer.stop()
        flow.close()
        for callback, args in reversed(cleanup):
            callback(*args)
    assert attachment.frame is None and attachment.frames == ()
    assert actual_window is window and submitted is frame
    assert ex.final_evidence["recording_image_ids"] == [frame.image_id]


@pytest.mark.parametrize("damage", ["failed", "partial", "receipt", "project", "process", "live", "shutdown"])
def test_native_context_rejects_unqualified_or_changed_inputs(tmp_path, monkeypatch, damage):
    from application_test_lab.intro_film import inputs as parts_inputs
    from application_test_lab.journeys import delegated_workflow_fixture as saved
    receipt = {"paths_file": "unit-paths", "paths_file_sha256": "1" * 64,
               "ordered_paths": ["unit.png"], "source_sha256": ["2" * 64]}
    frozen = {"project_sha256": "3" * 64, "project_id": "unit-project", "bindings": [
        {"subject_id": "1", "mode": "Contours", "binding_sha256": "4" * 64}]}
    evidence = {"overview_scenes": [{"status": "passed"} for _ in range(7)],
        "qualification": {"native_canvas_capture_cv_save_batch": "verified_by_steps"},
        "parts_input_receipt": dict(receipt), "parts_saved_project": {
            **frozen, "project_path": "unit-canonical", "subject_id": "1", "binding_sha256": "4" * 64}}
    report = {"format": "screph.application-test-run-report.v1", "status": "passed", "process_exit_code": 0,
        "shutdown_status": "passed", "results": [
        {"scenario_id": "experimental.intro-film-parts", "status": "passed", "evidence": evidence}]}
    if damage == "failed": report["results"][0]["status"] = "failed"
    elif damage == "partial": evidence["overview_scenes"][0]["status"] = "failed"
    elif damage == "receipt": evidence["parts_input_receipt"]["paths_file_sha256"] = "5" * 64
    elif damage == "project": evidence["parts_saved_project"]["project_sha256"] = "5" * 64
    elif damage == "process": report["process_exit_code"] = 1
    elif damage == "live": report.pop("process_exit_code")
    else: report["shutdown_status"] = "failed"
    path = tmp_path / "unit-report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(parts_inputs, "load_inputs", lambda _: ([SimpleNamespace()], receipt))
    monkeypatch.setattr(saved, "freeze_saved_cv_bindings", lambda _: frozen)
    with pytest.raises(ValueError): native_context(path, "13")


def test_complete_task_has_no_agent_character_quota(tmp_path, monkeypatch):
    from application_test_lab.intro_film.agent_recordings import inputs
    task = "X" * (1024 * 1024 + 1)
    monkeypatch.setattr(inputs, "scene_prompt", lambda _: task)
    entry, receipt = prepare_inputs("16", output=tmp_path)
    assert entry["prompt"] == task
    assert receipt["delivered_task_chars"] >= len(task)
    assert "owner_task_char_bound" not in receipt


def source_relation_fixture(tmp_path):
    from PySide6.QtGui import QImage
    image = QImage(3, 2, QImage.Format.Format_RGB32)
    image.fill(0xff123456)
    source_path = tmp_path / "unit-source.png"
    assert image.save(str(source_path))
    source = SimpleNamespace(path=source_path, width=3, height=2,
        sha256=sha256(source_path.read_bytes()).hexdigest())
    # Owner publication may encode the same pixels into different PNG bytes.
    image.setText("origin", "unit native publication")
    root = tmp_path / "artifacts"
    root.mkdir()
    artifact = root / "native.png"
    assert image.save(str(artifact))
    native_hash = sha256(artifact.read_bytes()).hexdigest()
    assert native_hash != source.sha256
    document = {"source_images": [{"sha256": native_hash, "artifact_ref": "native.png",
        "size_px": {"w": 3, "h": 2}}], "artifact_root": "artifacts"}
    project = tmp_path / "unit-project.json"
    project.write_text(json.dumps(document), encoding="utf-8")
    frame = {"sha256": source.sha256, "source_image_sha256": native_hash,
        "source_ref": "historical-source", "frame_ref": "historical-frame"}
    return source, frame, project, document, artifact


def test_source_relation_proves_content_equivalence_without_equating_capture_ids(tmp_path):
    from application_test_lab.intro_film.agent_recordings.source_relation import source_attachment_relation
    from application_test_lab.guided_tour.recording import image_digest
    from PySide6.QtGui import QImage
    source, frame, project, _, _ = source_relation_fixture(tmp_path)
    relation = source_attachment_relation(source, frame, project, sha256(project.read_bytes()).hexdigest())
    assert relation["input_file"] == "inputs/unit-source.png"
    assert relation["rgba_sha256"] == image_digest(QImage(str(source.path)))
    assert "IDs are not equated" in relation["relation"]
    assert "historical accepted CV run" in relation["relation"]
    assert "actual attachment RGBA and dimensions" in relation["relation"]
    assert "expected" not in json.dumps(relation) and "count" not in json.dumps(relation)


@pytest.mark.parametrize("damage", ["input_bytes", "input_size", "project", "artifact_bytes", "artifact_size", "pixels", "root"])
def test_source_relation_rejects_changes_before_claiming_equivalence(tmp_path, damage):
    from application_test_lab.intro_film.agent_recordings.source_relation import source_attachment_relation
    from PySide6.QtGui import QImage
    source, frame, project, document, artifact = source_relation_fixture(tmp_path)
    if damage == "input_bytes": source.path.write_bytes(b"changed")
    elif damage == "input_size": source.width = 4
    elif damage == "artifact_bytes": artifact.write_bytes(b"changed")
    elif damage == "artifact_size": document["source_images"][0]["size_px"]["w"] = 4
    elif damage == "pixels":
        image = QImage(3, 2, QImage.Format.Format_RGB32)
        image.fill(0xff654321)
        assert image.save(str(artifact))
        frame["source_image_sha256"] = document["source_images"][0]["sha256"] = sha256(artifact.read_bytes()).hexdigest()
    elif damage == "root": document["artifact_root"] = "../outside"
    project.write_text(json.dumps(document), encoding="utf-8")
    project_hash = sha256(project.read_bytes()).hexdigest()
    if damage == "project": project.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        source_attachment_relation(source, frame, project, project_hash)


def test_native_input_change_between_verification_and_publication_is_rejected(tmp_path, monkeypatch):
    from application_test_lab.intro_film.agent_recordings import inputs
    source = tmp_path / "unit-source.png"
    source.write_bytes(b"changed")
    output = tmp_path / "recording"
    monkeypatch.setattr(inputs, "native_context", lambda *_: (source, {"source_sha256": "1" * 64}, {}))
    with pytest.raises(ValueError, match="before recording input publication"):
        inputs.prepare_inputs("13", output=output, report_path="unit-report")
    assert not (output / "inputs" / source.name).exists()


def test_film_view_always_shows_prepared_reply_model(qtbot):
    from application_test_lab.recorded_agent_demo.contracts import RecordedAgentReply
    from application_test_lab.recorded_agent_demo.viewer import RecordedAgentDialog
    reply = RecordedAgentReply("film-parts-cv", "Unit prompt", "Unit answer",
        {"backend": "codex", "provider": "unit-provider", "model": "unit-model", "recorded_at": "unit-date"},
        (), {}, "1" * 64)
    dialog = RecordedAgentDialog(reply, show_origin=False)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.recorded_label.isVisible() and dialog.metadata_label.isHidden()
    assert dialog.recorded_label.text() == "Заранее подготовленный ответ модели · unit-model"
    assert dialog.reply.provenance["model"] == "unit-model"
    assert "Unit prompt" in dialog.transcript.toPlainText() and "Unit answer" in dialog.transcript.toPlainText()


def test_film_player_import_does_not_import_recording_authoring():
    import subprocess
    import sys
    script = """
import sys
import application_test_lab.intro_film.agent_recordings.playback
assert 'application_test_lab.intro_film.agent_recordings.authoring' not in sys.modules
assert 'application_test_lab.recorded_agent_demo.authoring' not in sys.modules
"""
    process = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert process.returncode == 0, process.stdout + process.stderr
