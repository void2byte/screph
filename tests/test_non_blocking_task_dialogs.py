"""Optional task dialogs preserve their owner and the operation they describe."""

from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox, QWidget
from shiboken6 import isValid

from ui_common import show_non_blocking_dialog


def test_explicit_widget_owner_adopts_an_unparented_dialog(qtbot):
    owner = QWidget()
    dialog = QDialog()
    show_non_blocking_dialog(dialog, owner=owner)
    assert dialog.parentWidget() is owner and dialog.isWindow()
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(dialog)


@pytest.mark.parametrize("viewer", ("history", "diagnostics"))
def test_codegen_runtime_viewers_return_while_visible(qtbot, viewer):
    from ide_interaction.codegen.gui import dialogs

    owner = QWidget()
    qtbot.addWidget(owner)
    if viewer == "history":
        dialogs.show_runtime_history_dialog(owner, [])
    else:
        dialogs.show_runtime_diagnostics_dialog(owner, [], lambda _path: {})
    (dialog,) = owner._non_blocking_dialogs
    assert dialog.isVisible() and not dialog.isModal()
    dialog.close()


def test_dependency_settings_refresh_after_window_close(qtbot, monkeypatch):
    from gui import runtime_dependencies_tab
    from ide_interaction.codegen.gui.settings_dependencies_controller import (
        CodegenSettingsDependenciesController,
    )

    class SettingsPage(QWidget):
        def __init__(self, _settings, parent=None):
            super().__init__(parent)

    monkeypatch.setattr(
        runtime_dependencies_tab, "RuntimeDependenciesTab", SettingsPage
    )
    owner = QWidget()
    qtbot.addWidget(owner)
    refreshed = []
    controller = SimpleNamespace(
        _parent=owner,
        _settings_manager=object(),
        _translate=str,
        check_all_dependencies=lambda: refreshed.append(True),
    )
    CodegenSettingsDependenciesController.open_runtime_dependencies_dialog(controller)
    (dialog,) = owner._non_blocking_dialogs
    assert dialog.objectName() == "codegenRuntimeDependencies"
    assert not dialog.isModal() and refreshed == []
    dialog.close()
    assert refreshed == [True]


@pytest.mark.parametrize("change", (None, "source", "pixels", "editing"))
def test_comparison_applies_only_to_its_original_image_and_frame(
    qtbot, monkeypatch, change
):
    from screen_selector.cv.processing import algorithm_comparison as comparison

    panel = QWidget()
    qtbot.addWidget(panel)
    panel.last_roi = np.zeros((8, 8, 3), dtype=np.uint8)
    panel.last_mask = None
    context = {"token": "frame:one/source:one/revision:one"}
    panel.current_selection_context_token = lambda: context["token"]
    result = comparison.ComparisonResult(
        mode="Edges", success=True, mask=np.ones((8, 8), dtype=np.uint8)
    )
    monkeypatch.setattr(
        comparison.AlgorithmComparisonRunner, "run_comparison", lambda *_: [result]
    )
    applied, warnings = [], []
    monkeypatch.setattr(
        comparison, "set_current_algo_mode", lambda *_: applied.append("mode")
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.overlay.update_overlay_for_roi",
        lambda *_: applied.append("overlay"),
    )
    monkeypatch.setattr(
        comparison.notifications, "warning", lambda *_: warnings.append(True)
    )
    comparison.open_comparison_dialog(panel)
    (dialog,) = panel._non_blocking_dialogs
    assert not dialog.isModal()
    dialog._run_comparison()
    if change == "source":
        context["token"] = "frame:two/source:two/revision:one"
    elif change == "pixels":
        panel.last_roi[:] = 1
    elif change == "editing":
        panel._selection_context_status = "editing"
    else:
        # Recreating an equivalent buffer does not invalidate its image context.
        panel.last_roi = panel.last_roi.copy()
    dialog._apply_best()
    assert applied == ([] if change else ["mode", "overlay"])
    assert warnings == ([True] if change else [])
    assert (panel.last_mask is None) == bool(change)
    dialog.close()


@pytest.mark.parametrize("finish_before_click", (False, True))
def test_vlm_wait_notice_does_not_block_and_completion_retires_its_actions(
    qtbot, monkeypatch, finish_before_click
):
    from screen_selector.cv.auto_tune.llm_dialog import LLMProgressDialog

    progress = LLMProgressDialog()
    qtbot.addWidget(progress)
    progress.set_timeout_seconds(60)
    progress._next_attention_prompt_at = 60
    cancelled = []
    monkeypatch.setattr(progress, "_on_cancel", lambda: cancelled.append(True))
    progress._maybe_prompt_for_long_wait(61)
    (notice,) = progress._non_blocking_dialogs
    assert not notice.isModal() and progress._attention_prompt_active
    if finish_before_click:
        progress._completion_emitted = True
        progress.task_completed.emit(True, {})
        assert not notice.isVisible()
    else:
        (stop,) = [
            b
            for b in notice.buttons()
            if notice.buttonRole(b) == QMessageBox.ButtonRole.DestructiveRole
        ]
        stop.click()
    assert cancelled == ([] if finish_before_click else [True])
    assert not progress._attention_prompt_active
    progress.close()


def test_vlm_wait_interval_editor_is_modeless_and_uses_accepted_value(qtbot):
    from screen_selector.cv.auto_tune.llm_dialog import LLMProgressDialog

    progress = LLMProgressDialog()
    qtbot.addWidget(progress)
    progress.set_timeout_seconds(60)
    progress._change_attention_timeout(61)
    (editor,) = progress._non_blocking_dialogs
    assert isinstance(editor, QInputDialog) and not editor.isModal()
    assert progress._timeout_seconds == 60
    editor.setIntValue(3)
    editor.accept()
    assert progress._timeout_seconds == 180
    assert not progress._attention_prompt_active
    progress.close()


def test_action_cv_completion_closes_wait_notice_without_cancelling_next_job(qtbot):
    from screen_selector.capture.controller import ScreenCaptureController

    owner = QWidget()
    qtbot.addWidget(owner)
    cancelled = []
    controller = SimpleNamespace(
        parent_widget=owner,
        tr=str,
        _action_cv_wait_prompt_active=False,
        _action_cv_wait_dialog=None,
        _action_cv_wait_check_minutes=1,
        _action_cv_wait_timer=QTimer(owner),
        action_cv_consumer_controller=SimpleNamespace(is_running=True),
        cancel_action_cv_consumer=lambda: cancelled.append(True),
    )
    ScreenCaptureController._show_action_cv_wait_prompt(controller)
    notice = controller._action_cv_wait_dialog
    assert not notice.isModal()
    ScreenCaptureController._stop_action_cv_wait_prompt(controller)
    assert not notice.isVisible() and not cancelled
    assert controller._action_cv_wait_dialog is None
    assert not controller._action_cv_wait_prompt_active


@pytest.mark.parametrize("cancel", (False, True))
def test_batch_returns_without_a_nested_loop_and_releases_owner_on_completion(
    qtbot, monkeypatch, cancel
):
    from screen_selector.cv.tools import batch

    panel = QWidget()
    qtbot.addWidget(panel)
    panel.mw = SimpleNamespace(
        selection_manager=SimpleNamespace(elements={"one": object()})
    )
    monkeypatch.setattr(batch, "real_source_pixmap", lambda *_args, **_kwargs: object())
    tasks = []
    monkeypatch.setattr(
        batch.QThreadPool, "globalInstance", lambda: SimpleNamespace(start=tasks.append)
    )
    assert batch.apply_batch_with_progress(panel) is None
    dialog = panel._batch_progress_dialog
    assert dialog.isVisible() and len(tasks) == 1
    assert dialog.windowModality() == Qt.WindowModality.WindowModal
    batch.apply_batch_with_progress(panel)
    assert len(tasks) == 1
    if cancel:
        dialog.close()
        assert tasks[0]._cancelled and dialog.isVisible()
        tasks[0].signals.cancelled.emit()
        assert not dialog.isVisible()
    else:
        tasks[0].signals.finished.emit(batch.BatchResult(total=1, success_count=1))
        assert not dialog.isModal() and dialog.close_btn.isEnabled()
        assert dialog.isVisible()
        dialog.close()
    assert panel._batch_progress_dialog is None
