from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QRect, Qt, Signal, QTranslator
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.capture.application.capture_recovery import CaptureRecoveryCoordinator
from screen_selector.capture.ui.capture_recovery_dialog import CaptureRecoveryDialog


class _Controller(QObject):
    error_occurred = Signal(str)

    def __init__(self, widget):
        super().__init__(widget)
        self.parent_widget = widget
        self._cleanup_started = False
        self.settings = {"scope": "selected_region", "fps": 4}
        self.model = SimpleNamespace(capture_settings=SimpleNamespace(
            get_settings_dict=lambda: deepcopy(self.settings),
        ))
        self.recording = False

    def is_recording(self):
        return self.recording


@pytest.fixture
def recovery(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.show()
    controller = _Controller(parent)
    coordinator = CaptureRecoveryCoordinator(controller)
    calls = []
    owner = SimpleNamespace(
        capture_backend_id="windows-capture-desktop",
        capture_region_snapshot=lambda: QRect(-200, 20, 100, 80),
        retry_capture=calls.append,
    )
    yield controller, coordinator, owner, calls
    coordinator.close()


@pytest.mark.parametrize("choice,expected", [("retry", ["windows-capture-desktop"]),
    ("alternative", ["mss"]), ("cancel", [])])
def test_recovery_is_explicit_nonblocking_and_dispatches_only_chosen_backend(qtbot, recovery, choice, expected):
    controller, coordinator, owner, calls = recovery
    settings = deepcopy(controller.settings)
    coordinator.show_failure(owner, "DXGI access lost <details>")
    dialog = coordinator.dialog
    assert dialog.isVisible() and dialog.parentWidget() is controller.parent_widget
    assert not calls
    assert dialog.detailedText() == "DXGI access lost <details>"
    qtbot.mouseClick(getattr(dialog, choice + "_button"), Qt.LeftButton)
    assert calls == expected and coordinator.dialog is None
    assert controller.settings == settings


@pytest.mark.parametrize("invalidate", ["settings", "region", "recording", "cleanup"])
def test_stale_choice_never_starts_a_different_or_closed_recording(qtbot, recovery, invalidate):
    controller, coordinator, owner, calls = recovery
    coordinator.show_failure(owner, "native error")
    dialog = coordinator.dialog
    if invalidate == "settings":
        controller.settings["scope"] = "selected_monitor"
    elif invalidate == "region":
        owner.capture_region_snapshot = lambda: QRect(0, 0, 20, 20)
    elif invalidate == "recording":
        controller.recording = True
    else:
        controller._cleanup_started = True
    qtbot.mouseClick(dialog.alternative_button, Qt.LeftButton)
    assert not calls and coordinator.dialog is None


def test_duplicate_errors_do_not_create_nested_dialogs_and_escape_preserves_session(qtbot, recovery):
    _, coordinator, owner, calls = recovery
    coordinator.show_failure(owner, "first")
    dialog = coordinator.dialog
    coordinator.show_failure(owner, "second")
    assert coordinator.dialog is dialog
    qtbot.keyClick(dialog, Qt.Key_Escape)
    assert not calls and coordinator.dialog is None
    coordinator.show_failure(owner, "third")
    coordinator.close()
    assert not calls and coordinator.dialog is None


@pytest.mark.parametrize("backend_id,expected", [("mss", "windows-capture-desktop"), (None, None)])
def test_reserve_failure_can_return_to_wgc_but_window_never_substitutes_screen(qtbot, recovery, backend_id, expected):
    _, coordinator, owner, calls = recovery
    owner.capture_backend_id = backend_id
    coordinator.show_failure(owner, "failed")
    dialog = coordinator.dialog
    if backend_id is None:
        assert dialog.alternative_button is None
        qtbot.mouseClick(dialog.retry_button, Qt.LeftButton)
    else:
        qtbot.mouseClick(dialog.alternative_button, Qt.LeftButton)
    assert calls == [expected]


def test_dialog_retranslates_visible_controls_without_losing_choice(qtbot):
    dialog = CaptureRecoveryDialog("native detail", "windows-capture-desktop")
    qtbot.addWidget(dialog)
    dialog.show()
    original = dialog.alternative_button.text()
    collapsed = dialog.details_button.text()
    qtbot.mouseClick(dialog.details_button, Qt.LeftButton)
    assert dialog.isVisible() and dialog.details_button.text() != collapsed
    expanded = dialog.details_button.text()
    for locale in ("en_US", "zh_CN"):
        translator = QTranslator()
        assert translator.load(f"i18n/{locale}_auto.qm")
        QApplication.installTranslator(translator)
        try:
            qtbot.waitUntil(lambda: dialog.alternative_button.text() != original)
            assert dialog.details_button.text() != expanded
            assert dialog.backend_id == "windows-capture-desktop"
            assert dialog.detailedText() == "native detail"
        finally:
            QApplication.removeTranslator(translator)
