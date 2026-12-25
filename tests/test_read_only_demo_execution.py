from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QMainWindow, QPushButton, QVBoxLayout, QWidget, QLineEdit, QApplication

from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.live_session import BorrowedWindows
from application_test_lab.guided_tour.introduction import show_introduction, DemoIntroduction


@pytest.mark.parametrize("outcome", ["complete", "cancel", "error"])
def test_read_only_execution_leaves_project_history_settings_and_user_jobs_untouched(qtbot, tmp_path, monkeypatch, outcome):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(QWidget())
    window.show()
    operations = []
    history = object()
    window.canvas_controller = SimpleNamespace(history=history, document={"unsaved": "user work"})
    window.cv_panel_widget = SimpleNamespace(
        automatic_compute=SimpleNamespace(invalidate=lambda: operations.append("invalidate")),
        context_ports=SimpleNamespace(jobs=SimpleNamespace(is_running=True, cancel=lambda *_: operations.append("cancel-job"))))
    window.settings_manager = SimpleNamespace(set_setting=lambda *args: operations.append("settings"))
    window.ui_manager = SimpleNamespace(is_magnifier_visible=lambda: False,
                                         toggle_magnifier=lambda *args, **kwargs: None)
    window.screenshot_service = SimpleNamespace(is_screenshot_pending=lambda: False)
    window.frame_service = SimpleNamespace(startup_pending=False)
    window.screen_capture_widget = SimpleNamespace(is_media_import_pending=lambda: False)
    context = SimpleNamespace(workspace_root=tmp_path, ensure_selector=lambda: window, session_tainted=False)
    monkeypatch.setattr("application_test_lab.journeys.base.CanvasScene", lambda *_args, **_kw: pytest.fail("Borrowed project fixture created"))

    def journey(ex):
        ex.defer(operations.append, "restored")
        yield None
        if outcome == "error":
            raise RuntimeError("Narration failed")

    ex = LiveJourneyExecution(context, scenario_id="demo.setup-models-accounts", parameters={"screenshots": False},
                              journey=journey, read_only=True)
    ex.start()
    ex.timer.stop()
    ex._demo_maximized = False
    ex._advance()
    if outcome == "cancel":
        ex.cancel()
    else:
        ex._advance()
    assert ex.done
    assert operations == ["restored"]
    assert window.canvas_controller.history is history
    assert window.canvas_controller.document == {"unsaved": "user work"}
    assert not context.session_tainted
    ex.deleteLater()


def test_read_only_helpers_reject_setting_mutations(qtbot, tmp_path):
    ex = LiveJourneyExecution(SimpleNamespace(workspace_root=tmp_path), scenario_id="demo.setup-models-accounts",
                              parameters={}, journey=lambda _: iter(()), read_only=True)
    with pytest.raises(RuntimeError, match="cannot change settings"):
        ex.preserve_setting("setting", True)
    with pytest.raises(RuntimeError, match="cannot change controls"):
        ex.preserve_check(None, True)
    ex.deleteLater()


def test_borrowed_window_input_esc_and_overlay_cancel_are_restored(qtbot):
    window = QMainWindow()
    content = QWidget()
    layout = QVBoxLayout(content)
    edit = QLineEdit("unsaved user text")
    layout.addWidget(edit)
    overlay = QWidget(content)
    overlay.setObjectName("ScrephTourOverlay")
    button = QPushButton("Stop", overlay)
    layout.addWidget(overlay)
    window.setCentralWidget(content)
    qtbot.addWidget(window)
    window.show()
    cancellations = []
    guard = BorrowedWindows((window,), lambda: cancellations.append("cancel"))
    shortcut = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    shortcut.ignore()
    QCoreApplication.sendEvent(edit, shortcut)
    assert shortcut.isAccepted()
    qtbot.keyClicks(edit, "cannot edit")
    assert edit.text() == "unsaved user text"
    button.clicked.connect(lambda: cancellations.append("button"))
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.keyPress(edit, Qt.Key.Key_Escape)
    assert cancellations == ["button", "cancel"]
    content.close()
    assert cancellations == ["button", "cancel"]
    content.show()
    window.close()
    assert window.isVisible() and cancellations[-1] == "cancel"
    guard.close()
    guard.close()
    qtbot.keyClicks(edit, "restored")
    assert edit.text().endswith("restored")
    guard.deleteLater()


def test_live_introduction_is_embedded_in_borrowed_host(qtbot, tmp_path):
    host = QMainWindow()
    qtbot.addWidget(host)
    host.resize(900, 650)
    host.show()
    before = set(QApplication.topLevelWidgets())
    ex = SimpleNamespace(host=host, read_only=True, parameters={"show_hints": False, "narration_enabled": False},
        output=tmp_path, cancel=lambda: None, cursor=SimpleNamespace(stop=lambda: None),
        overlay=SimpleNamespace(hide=lambda: None), recording=SimpleNamespace())
    flow = show_introduction(ex, "demo.setup-models-accounts", settle=lambda _: None)
    next(flow)
    introduction = host.findChild(DemoIntroduction)
    assert introduction is not None and introduction.isVisible() and not introduction.isWindow()
    assert set(QApplication.topLevelWidgets()) == before
    flow.close()
    assert ex.host is host
