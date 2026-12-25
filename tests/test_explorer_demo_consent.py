"""The narrated Send action authorizes only the exact owned Explorer image."""

from hashlib import sha256
from types import MethodType, SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox, QPushButton, QWidget

from ai_agent.chat.transient_images import AgentTransientImage
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.ui.frame_attachment import AgentFrameAttachment
from ai_agent.ui.workspace import AgentWorkspaceWindow
from application_test_lab.dialog_guard import LiveDialogGuard
from application_test_lab.guided_tour.recording import rgba_bytes
from application_test_lab.journeys.explorer_demo_consent import OwnedExplorerConsent


@pytest.fixture
def consent_case(qtbot, tmp_path):
    window = QWidget()
    qtbot.addWidget(window)
    send = QPushButton("Send", window)
    image = QImage(24, 16, QImage.Format.Format_RGBA8888)
    image.fill(QColor("white"))
    path = tmp_path / "construction.png"
    assert image.save(str(path), "PNG")
    attached = AgentTransientImage("owned-frame", image.width(), image.height(), rgba_bytes(image),
        source={"kind": "canvas", "revision": "owned-revision"}, label="Canvas source frame")
    window.store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="fresh")
    window.runtime = SimpleNamespace(settings=SimpleNamespace(
        context_payload_mode="text_with_images", allow_images=True, allow_artifacts=True,
        require_artifact_consent=True), require_current_canvas_frame=lambda _frame: None)
    attachment = AgentFrameAttachment(window.runtime, window)
    attachment.frame, attachment.frames = attached, (attached,)
    window.views = SimpleNamespace(send_btn=send, frame_attachment=attachment)
    context = {"metadata": {}}
    window._context_payload = lambda: context
    window._artifact_consent_dialog_text = MethodType(
        AgentWorkspaceWindow._artifact_consent_dialog_text, window)
    guard = LiveDialogGuard(tmp_path / "dialogs", grace_ms=100)
    guard.start()
    ex = SimpleNamespace(output=tmp_path, cancel_requested=False,
        final_evidence={"construction_capture": {"path": str(path),
            "sha256": sha256(path.read_bytes()).hexdigest()}},
        context=SimpleNamespace(dialog_guard=guard))
    window.resize(200, 120)
    window.show()
    yield SimpleNamespace(window=window, ex=ex, attached=attached, context=context,
        path=path, guard=guard, send=send)
    guard.close()


def test_expected_owned_consent_arms_after_narrated_pointer_hold(consent_case, qtbot, monkeypatch):
    from application_test_lab.journeys import explorer_demo_consent as module
    clock = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    case = consent_case
    results = []
    with OwnedExplorerConsent(case.window, case.ex, case.attached) as consent:
        assert not consent.timer.isActive()
        clock[0] = 10  # Pointer travel/teaching holds exceeded the old 3s deadline.
        qtbot.wait(35)
        assert not consent.timer.isActive() and not consent.clicks
        def send():
            results.append(QMessageBox.question(case.window,
                case.window.tr("Разрешить артефакты?"),
                case.window._artifact_consent_dialog_text(consent.expected_state),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No))
        case.send.clicked.connect(send)
        QTest.mouseClick(case.send, Qt.MouseButton.LeftButton)
        assert results == [QMessageBox.StandardButton.Yes]
        assert consent.clicks == [True] and not consent.timer.isActive()
    assert not case.guard.records and consent.closed


@pytest.mark.parametrize("wrong", ["other_parent", "other_text", "extra_context"])
def test_foreign_or_changed_dialog_is_never_accepted(consent_case, qtbot, wrong):
    case = consent_case
    foreign = QWidget()
    qtbot.addWidget(foreign)
    foreign.show()
    results = []
    with pytest.raises((RuntimeError, ValueError), match="consent"):
        with OwnedExplorerConsent(case.window, case.ex, case.attached) as consent:
            if wrong == "extra_context":
                case.context["metadata"]["artifact_refs"] = [{"id": "unowned", "path": "private.png"}]
            def send():
                text = case.window._artifact_consent_dialog_text(consent.expected_state)
                if wrong == "other_text":
                    text += "\nUnrelated artifact"
                results.append(QMessageBox.question(
                    foreign if wrong == "other_parent" else case.window,
                    case.window.tr("Разрешить артефакты?"), text,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No))
            case.send.clicked.connect(send)
            QTest.mouseClick(case.send, Qt.MouseButton.LeftButton)
            assert results[0] != QMessageBox.StandardButton.Yes
            assert consent.clicks == []
    assert case.guard.records[-1]["failure"]
    assert consent.closed


@pytest.mark.parametrize("changed", ["pixels", "context", "history", "attachment"])
def test_consent_refuses_unowned_preparation(consent_case, changed):
    case = consent_case
    if changed == "pixels":
        image = QImage(str(case.path))
        image.fill(QColor("red"))
        assert image.save(str(case.path), "PNG")
    elif changed == "context":
        case.context["metadata"]["artifact_refs"] = [{"id": "foreign"}]
    elif changed == "history":
        case.window.store.append_action_record({"action_kind": "cv.explain_current_state",
            "status": "preview", "metadata": {"artifact_refs": [{"id": "history-image"}]}})
    else:
        case.window.views.frame_attachment.frames = ()
    with pytest.raises(ValueError, match="Explorer consent"):
        OwnedExplorerConsent(case.window, case.ex, case.attached)


def test_cancelled_pointer_hold_disconnects_consent(consent_case):
    case = consent_case
    with OwnedExplorerConsent(case.window, case.ex, case.attached) as consent:
        case.ex.cancel_requested = True
    assert consent.closed and not consent.clicks
    case.send.pressed.emit()
    assert not consent.clicks  # The temporary Send signal handler was removed.
