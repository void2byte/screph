"""Compact chat preserves task authority, user choice and the action's viewport."""

from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, QSize, Qt, QTranslator
from PySide6.QtGui import QColor, QPalette, QTextCursor
from PySide6.QtWidgets import QAbstractSlider, QApplication, QLineEdit, QWidget

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus, AgentContextSnapshot
from ai_agent.ui import compact_chat_controller
from ai_agent.ui.compact_chat import AgentCompactChat, compact_chat_geometry, compact_response
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_workspace_chat_runtime import _FakeWorkspaceActionRuntime


class _Runtime(_FakeWorkspaceActionRuntime):
    def __init__(self):
        super().__init__()
        self.release = Event()
        self.settings_manager.set_setting("ai_agent.enabled", True)

    def run_chat_request(self, request, *, stream_delta_callback=None,
                         progress_callback=None, should_stop=None, **kwargs):
        if progress_callback:
            progress_callback("Служебный лог")
        if stream_delta_callback:
            stream_delta_callback("Проверяю выбранные рамки. ")
        while not self.release.wait(.01):
            if should_stop and should_stop():
                return AgentChatResult(request.request_id, request.session_id, "cancelled", "Остановлено")
        return AgentChatResult(request.request_id, request.session_id, "completed", "Готово: найдено три рамки.")


@pytest.fixture
def surface(qtbot, tmp_path):
    owner = QWidget()
    owner.setObjectName("compact_test_selector")
    owner.resize(620, 470)
    owner.move(20, 20)
    target = QLineEdit(owner)
    target.setGeometry(35, 60, 250, 120)
    owner.show()
    qtbot.waitExposed(owner)
    runtime = _Runtime()
    runtime.action_router.adapters["selector_commands"] = SimpleNamespace(canvas=SimpleNamespace(view=target))
    window = AgentWorkspaceWindow(
        runtime=runtime, parent=owner, context=AgentContextSnapshot(source="selector", competence="canvas"),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="compact", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "workspace.json"),
    )
    def drain(widget):
        if widget._delegated_execution.waiter.active:
            widget.stop_task()
        runtime.release.set()
        qtbot.waitUntil(lambda: not widget.is_chat_busy())
        widget.close()
    qtbot.addWidget(window, before_close_func=drain)
    qtbot.addWidget(owner)
    window.show()
    qtbot.waitExposed(window)
    yield owner, target, window, runtime


def _canvas_receipt(qtbot, window):
    window._action_presentation.execute(
        ActionRequest("canvas.rename_elements"),
        lambda: ActionResult(ActionStatus.APPLIED, "canvas.rename_elements", "canvas"),
    )
    qtbot.waitUntil(lambda: window._compact_chat.compact)
    return window._compact_chat.overlay


def _send(qtbot, window, *, compact=True, manual=False):
    window.views.task_edit.setPlainText("Найди рамки")
    qtbot.mouseClick(window.views.send_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(window.is_chat_busy)
    assert window.isVisible() and not window._compact_chat.compact
    if not compact:
        return None
    if manual:
        window._compact_chat.compact_manually()
        return window._compact_chat.overlay
    return _canvas_receipt(qtbot, window)


def test_dispatch_keeps_full_chat_until_real_canvas_work_and_restores_after_idle(surface, qtbot, monkeypatch):
    owner, target, window, runtime = surface
    observed = []
    original = window._resolve_artifact_consent_for_turn
    def consent(context):
        observed.append((window.isVisible(), window._compact_chat.compact, window.is_chat_busy()))
        return original(context)
    monkeypatch.setattr(window, "_resolve_artifact_consent_for_turn", consent)
    _send(qtbot, window, compact=False)
    assert observed == [(True, False, False)]
    qtbot.waitUntil(lambda: "Проверяю выбранные рамки" in window._compact_chat._response)
    assert window.isVisible() and window.is_chat_busy() and not window._compact_chat.compact
    overlay = _canvas_receipt(qtbot, window)
    assert not window.isVisible() and window.is_chat_busy()
    assert overlay.parentWidget() is owner and overlay.isWindow() and overlay.isVisible()
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert overlay.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    qtbot.waitUntil(lambda: "Проверяю выбранные рамки" in overlay.text_view.toPlainText())
    assert "Служебный лог" not in overlay.text_view.toPlainText()
    assert not overlay.geometry().intersects(QRect(target.mapToGlobal(QPoint()), target.size()))
    runtime.release.set()
    qtbot.waitUntil(lambda: not window.is_chat_busy())
    assert window._task_state.phase == "completed"
    assert overlay.text_view.toPlainText() == "Готово: найдено три рамки."
    window.store.append_message(role="assistant", content="Apply log", metadata={"action_kind": "canvas.rename_elements"})
    window._refresh_transcript_view()
    assert overlay.text_view.toPlainText() == "Готово: найдено три рамки."
    qtbot.waitUntil(lambda: not window._compact_chat.compact)
    assert window.isVisible() and not window._action_presentation.active


def test_manual_restore_stays_full_across_following_receipt(surface, qtbot):
    owner, target, window, runtime = surface
    overlay = _send(qtbot, window)
    qtbot.mouseClick(overlay.restore_button, Qt.MouseButton.LeftButton)
    assert window.isVisible() and not window._compact_chat.compact and window.is_chat_busy()
    seen, mutations = [], []
    window._action_presentation.presenter.step_presented.connect(lambda *_: seen.append(True))
    def operation():
        mutations.append(True)
        return ActionResult(ActionStatus.APPLIED, "canvas.rename_elements", "canvas")
    window._action_presentation.execute(ActionRequest("canvas.rename_elements"), operation)
    qtbot.waitUntil(lambda: bool(seen))
    assert mutations == [True] and window.isVisible() and not window._compact_chat.compact
    window._action_presentation.cancel()
    qtbot.mouseClick(window.views.compact_chat_btn, Qt.MouseButton.LeftButton)
    assert window._compact_chat.compact and window._compact_chat.overlay.isVisible()


def test_quiet_restores_automatic_compact_and_preserves_manual_choice(surface, qtbot):
    _owner, _target, window, runtime = surface
    _send(qtbot, window)
    runtime.settings_manager.set_setting("ai_agent.action_display_mode", "quiet")
    window._action_presentation.apply_settings()
    assert window.isVisible() and not window._compact_chat.compact
    qtbot.mouseClick(window.views.compact_chat_btn, Qt.MouseButton.LeftButton)
    assert window._compact_chat.compact
    window._action_presentation.apply_settings()
    assert window._compact_chat.compact
    qtbot.mouseClick(window._compact_chat.overlay.restore_button, Qt.MouseButton.LeftButton)
    runtime.settings_manager.set_setting("ai_agent.action_display_mode", "full")
    window._action_presentation.apply_settings()
    window._compact_chat.present_target(_target)
    assert window.isVisible() and not window._compact_chat.compact


@pytest.mark.parametrize("ending", ["stop", "workspace_close", "selector_close"])
def test_compact_stop_and_close_cancel_the_same_worker_without_late_overlay(surface, qtbot, monkeypatch, ending):
    from ui_common.application_shutdown import application_shutdown_barrier
    monkeypatch.setattr(application_shutdown_barrier(), "_ask_task_confirmation", lambda *_: True)
    owner, _target, window, _runtime = surface
    overlay = _send(qtbot, window)
    if ending == "stop":
        qtbot.mouseClick(overlay.stop_button, Qt.MouseButton.LeftButton)
    elif ending == "workspace_close":
        window.close()
    else:
        owner.close()
    qtbot.waitUntil(lambda: not window.is_chat_busy())
    assert window._task_state.phase == "cancelled"
    assert not window._compact_chat.compact and window._compact_chat.overlay is None
    assert not window._compact_chat._watch.isActive()
    assert not window._action_presentation.active
    assert not owner.findChildren(AgentCompactChat)


def test_scope_change_hides_projection_while_metadata_refresh_preserves_manual_restore(surface, qtbot):
    _owner, _target, window, runtime = surface
    overlay = _send(qtbot, window)
    qtbot.mouseClick(overlay.restore_button, Qt.MouseButton.LeftButton)
    window.set_invocation_context(replace(window.context, metadata={"task_grant": "current"}))
    window._compact_chat.present_target(_target)
    assert not window._compact_chat.compact
    window.set_invocation_context(replace(window.context, source="cv", competence="cv", project_path="saved-project"))
    window._compact_chat.present_target(_target)
    assert window.isVisible() and not window._compact_chat.compact
    qtbot.mouseClick(window.views.compact_chat_btn, Qt.MouseButton.LeftButton)
    window.set_invocation_context(replace(window.context, source="workspace", competence="agent"))
    assert not window._compact_chat.compact and window._compact_chat.overlay is None
    assert not window.views.compact_chat_btn.isVisible()
    runtime.release.set()
    qtbot.waitUntil(lambda: not window.is_chat_busy())


def test_question_and_review_restore_existing_full_surfaces_and_sound(surface, qtbot, monkeypatch):
    _owner, _target, window, runtime = surface
    _send(qtbot, window, manual=True)
    runtime.release.set()
    qtbot.waitUntil(lambda: not window.is_chat_busy())
    from ai_agent.adapters.user_input import REQUEST_USER_INPUT_ACTION
    sounds = []
    monkeypatch.setattr(QApplication, "beep", lambda: sounds.append(True))
    question = {"id": "reply", "action_kind": REQUEST_USER_INPUT_ACTION, "metadata": {"preview_payload": {
        "questions": [{"id": "choice", "question": "Какую рамку выбрать?", "options": []}],
    }}}
    window._pending_preview_tokens["reply"] = ("question-token", "user_input")
    window._task_interaction.present(question)
    assert window.isVisible() and not window._compact_chat.compact
    assert window._task_interaction._dialog.isVisible() and sounds == [True]
    window._task_interaction.clear()
    window._pending_preview_tokens.clear()
    window._compact_chat.task_state_changed()
    window._task_state.phase = "awaiting_confirmation"
    window._task_state.pending_action_ids = {"review-action"}
    window._compact_chat.task_state_changed()
    window._compact_chat.compact_manually()
    assert window._compact_chat.compact
    window._task_interaction.notify_review()
    assert window.isVisible() and window.views.tabs.currentIndex() == 2
    assert not window._compact_chat.compact and sounds == [True, True]
    window._task_state.pending_action_ids.clear()


@pytest.mark.parametrize("bounds,target", [
    (QRect(0, 0, 800, 600), QRect(20, 20, 460, 400)),
    (QRect(-1600, 120, 1600, 900), QRect(-1520, 200, 1080, 640)),
    (QRect(900, -200, 640, 480), QRect(920, -170, 600, 260)),
])
def test_placement_is_bounded_and_avoids_target_even_on_offset_and_small_screens(bounds, target):
    rectangle = compact_chat_geometry(bounds, bounds, target, QSize(360, 190), QSize(220, 110))
    assert rectangle is not None and bounds.contains(rectangle)
    assert not rectangle.intersects(target.adjusted(-12, -12, 12, 12))
    assert rectangle.width() >= 220 and rectangle.height() >= 110


def test_fullscreen_target_has_no_false_safe_placement():
    bounds = QRect(0, 0, 800, 600)
    assert compact_chat_geometry(bounds, bounds, bounds, QSize(360, 190), QSize(220, 110)) is None


def test_growing_target_restores_full_chat_so_stop_and_restore_stay_reachable(surface, qtbot):
    _owner, _target, window, _runtime = surface
    _send(qtbot, window)
    window._compact_chat._target_rect = lambda: _owner.screen().availableGeometry()
    window._compact_chat.apply_settings()
    assert window.isVisible() and not window._compact_chat.compact
    assert window.is_chat_busy() and window.views.stop_btn.isVisible()


def test_compact_text_follows_bottom_until_user_scrolls_up(qtbot):
    owner = QWidget()
    qtbot.addWidget(owner)
    overlay = AgentCompactChat(owner)
    qtbot.addWidget(overlay)
    overlay.resize(overlay.sizeHint())
    content = "\n".join(f"Ответ {index}" for index in range(40))
    overlay.set_response(content, streaming=True)
    overlay.show()
    qtbot.waitUntil(lambda: overlay.text_view.verticalScrollBar().maximum() > 0
                   and overlay.text_view.verticalScrollBar().value() == overlay.text_view.verticalScrollBar().maximum())
    scrollbar = overlay.text_view.verticalScrollBar()
    assert scrollbar.maximum() > 0 and scrollbar.value() == scrollbar.maximum()
    last_line = QTextCursor(overlay.text_view.document())
    last_line.movePosition(QTextCursor.MoveOperation.End)
    assert overlay.text_view.viewport().rect().contains(overlay.text_view.cursorRect(last_line))
    scrollbar.actionTriggered.emit(QAbstractSlider.SliderAction.SliderSingleStepSub.value)
    scrollbar.setValue(scrollbar.minimum())
    overlay.set_response(content + "\nПродолжение", streaming=True)
    assert scrollbar.value() == scrollbar.minimum()
    scrollbar.actionTriggered.emit(QAbstractSlider.SliderAction.SliderSingleStepAdd.value)
    scrollbar.setValue(scrollbar.maximum())
    overlay.set_response(content + "\nПродолжение\nГотово", streaming=False)
    assert scrollbar.value() == scrollbar.maximum()


class _Translator(QTranslator):
    def translate(self, context, sourceText, disambiguation=None, n=-1):
        if context == "AgentCompactChat" and sourceText == "Открыть чат":
            return "Open chat"
        return sourceText


def test_translucent_palette_language_change_and_font_sizing(qtbot):
    owner = QWidget()
    qtbot.addWidget(owner)
    overlay = AgentCompactChat(owner)
    qtbot.addWidget(overlay)
    overlay.resize(overlay.sizeHint())
    overlay.set_response("Готово: найдены рамки. Полный ответ доступен в чате.")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(30, 33, 38))
    palette.setColor(QPalette.ColorRole.Text, QColor(238, 240, 244))
    overlay.setPalette(palette)
    image = overlay.grab().toImage()
    assert image.pixelColor(0, 0).alpha() == 0
    assert 0 < image.pixelColor(6, 25).alpha() < 255
    qtbot.mouseClick(overlay.transparency_button, Qt.MouseButton.LeftButton)
    assert overlay.transparent and overlay.transparency_button.isChecked()
    assert not overlay.transparency_button.icon().isNull()
    transparent_image = overlay.grab().toImage()
    assert transparent_image.pixelColor(6, 25).alpha() == 0
    assert overlay.text_view.graphicsEffect().isEnabled()
    assert not overlay.title_label.isVisible() and not overlay.restore_button.autoRaise()
    translator = _Translator()
    QApplication.instance().installTranslator(translator)
    try:
        QCoreApplication.sendEvent(overlay, QEvent(QEvent.Type.LanguageChange))
        assert overlay.restore_button.text() == "Open chat"
        assert overlay.restore_button.accessibleName() and overlay.stop_button.accessibleName()
        font = overlay.font()
        font.setPointSize(font.pointSize() + 4)
        overlay.setFont(font)
        overlay.resize(overlay.sizeHint())
        assert overlay.width() >= overlay.minimumSizeHint().width()
        assert overlay.text_view.height() >= overlay.text_view.minimumHeight()
    finally:
        QApplication.instance().removeTranslator(translator)


def test_latest_model_response_is_bounded_and_receipts_do_not_replace_it(surface, qtbot):
    _owner, _target, window, _runtime = surface
    window._compact_chat.compact_manually()
    overlay = window._compact_chat.overlay
    size = overlay.size()
    answer = "Начало ответа\n" + "длинный ответ модели " * 60 + "\nПоследний результат."
    window._compact_chat.update_messages([
        {"role": "assistant", "content": "Первый ответ", "metadata": {"chat_request_id": "first"}},
        {"role": "assistant", "content": answer, "metadata": {"chat_request_id": "last"}},
        {"role": "assistant", "content": "receipt", "metadata": {"action_kind": "cv.run_current"}},
        {"role": "assistant", "content": "service log"},
        {"role": "tool", "content": "tool output"},
    ])
    assert overlay.text_view.toPlainText() == "…" + answer[-399:]
    assert len(overlay.text_view.toPlainText()) == 400 and overlay.size() == size
    window._compact_chat.update_messages([
        {"role": "assistant", "content": answer, "metadata": {"chat_request_id": "last"}},
        {"role": "assistant", "kind": "stream", "content": "Новый поток"},
    ])
    assert overlay.text_view.toPlainText() == "Новый поток" and overlay.size() == size
    assert compact_response("x" * 400) == "x" * 400


def test_transparency_choice_survives_context_reset_and_overlay_recreation(surface, qtbot):
    _owner, _target, window, _runtime = surface
    window._compact_chat.compact_manually()
    overlay = window._compact_chat.overlay
    qtbot.mouseClick(overlay.transparency_button, Qt.MouseButton.LeftButton)
    window.set_invocation_context(replace(window.context, source="cv", competence="cv"))
    assert window._compact_chat.overlay is None
    window._compact_chat.compact_manually()
    replacement = window._compact_chat.overlay
    assert replacement is not overlay and replacement.transparent and replacement.transparency_button.isChecked()
    qtbot.mouseClick(replacement.restore_button, Qt.MouseButton.LeftButton)
    window._compact_chat.compact_manually()
    assert window._compact_chat.overlay.transparent


def test_work_in_a_window_nobody_opened_brings_no_window(surface, qtbot, monkeypatch):
    _owner, _target, window, runtime = surface
    _send(qtbot, window, compact=False)
    window.hide()
    _canvas_receipt(qtbot, window)
    runtime.release.set()
    qtbot.waitUntil(lambda: not window._compact_chat.compact)
    assert not window.isVisible()

    monkeypatch.setattr(type(compact_chat_controller.conversation_coordinator()), "shown_elsewhere", lambda *_: True)
    window._compact_chat._compact_window(manual=False)  # the panel shows this dialogue already
    assert not window._compact_chat.compact
