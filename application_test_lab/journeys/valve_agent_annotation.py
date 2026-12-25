"""Show real agent-authored Canvas markup and selection on an exact CV result."""
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from ..agent_composer import activate_composer_action
from ..guided_tour.recording import rgba_bytes
from ..recorded_agent_demo.authoring_consent import OwnedRecordingConsent
from . import cv
from .agent_setup import prepare_agent
from .base import PrerequisiteUnavailable
from .valve_agent_demo import show_recording_window


def _regions(ex):
    path = Path(ex.parameters["region_evidence"])
    if path.stat().st_size > 8192:
        raise PrerequisiteUnavailable("Слишком большой список рамок для демонстрации")
    evidence = json.loads(path.read_text(encoding="utf-8"))
    if evidence["image_sha256"] != ex.final_evidence["image_sha256"]:
        raise PrerequisiteUnavailable("Рамки вычислены на другом снимке")
    boxes = evidence["boxes"]
    if len(boxes) != 12 or any(len(b) != 4 or any(type(v) is not int for v in b) or
                               not (0 <= b[0] < b[2] <= 241 and 0 <= b[1] < b[3] <= 311) for b in boxes):
        raise PrerequisiteUnavailable("Ожидаются 12 областей внутри исходного кадра")
    return [(x, y, r - x, b - y) for x, y, r, b in boxes]


def _begin(recording, ex, key, host):
    if recording:
        recording.end_step()
        ex.host = host
        show_recording_window(host)
        recording.start_step({"id": key}, "", record=True)


def _proposal(window, kind):
    from ai_agent.ui.action_card import AgentActionRecordCard

    cards = [card for card in window.findChildren(AgentActionRecordCard)
             if card.apply_btn.isEnabled() and card.record().get("action_kind") == kind]
    if len(cards) != 1:
        raise AssertionError(f"Ожидалось одно актуальное предложение агента {kind}, получено {len(cards)}")
    window.views.tabs.setCurrentWidget(window.views.actions_scroll)
    window.views.actions_scroll.ensureWidgetVisible(cards[0])
    return cards[0]


def _settle_agent(ex, window):
    return ex.wait(lambda: not window.is_chat_busy() and not window._pending_chat_turns,
                   "Предложение встроенного агента готово",
                   ex.context.model_budget.limits.native_request_seconds + 20)


def _show_cv(ex, subject, recording):
    selector = ex.selector
    selector.capture_tabs.setCurrentWidget(selector.cv_panel_scroll)
    selector.resizeDocks([selector.capture_dock], [570], Qt.Orientation.Vertical)
    selector.cv_panel_scroll.verticalScrollBar().setValue(0)
    _begin(recording, ex, "canvas-source", selector)
    yield ex.settle(2 if recording else 0)
    runs = yield from cv.apply(ex, subject)
    ex.final_evidence["cv_run_ids"] = sorted(runs)
    linear = ex.panel.pipeline_editor.linear_editor
    steps = linear.get_spec().steps
    card = linear.step_presentation_widget(steps[0].id)
    yield ex.wait(lambda: card is not None and card.settings_btn.isEnabled(), "Параметры HSV доступны")
    if recording:
        selector.cv_panel_scroll.ensureWidgetVisible(card.settings_btn)
        _begin(recording, ex, "cv-order", selector)
        yield ex.settle(3)
    QTest.mouseClick(card.settings_btn, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: steps[0].id in linear._step_settings_windows,
                  "Открыт настоящий редактор параметров первого шага")
    dialog = linear._step_settings_windows[steps[0].id]
    if recording:
        _begin(recording, ex, "cv-params", dialog)
        for key in ("s_max", "v_min"):
            control = dialog._widgets[key]
            widget = control.primary_widget() if hasattr(control, "primary_widget") else control
            dialog._scroll.ensureWidgetVisible(widget)
            yield ex.settle(2)
        recording.end_step()
    dialog.close()
    selector.resizeDocks([selector.capture_dock], [250], Qt.Orientation.Vertical)
    selector.fit_image_action.trigger()


def annotate_recognized_valves(ex, subject, image, recording, presentation):
    boxes = _regions(ex)
    yield from _show_cv(ex, subject, recording)
    for key, value in (("ai_agent.agent.execution_surface", "embedded"),
                       ("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.context.attachment_retention_mode", "full_project_artifacts"),
                       ("codex_agent.permission_mode", "confirm")):
        ex.preserve_setting(key, value)
    window = yield from prepare_agent(ex, require_image=True)
    ex.defer(window.stop_task)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    if recording:
        presentation.set_host(window)
        ex.presentation = presentation
        _begin(recording, ex, "markup-task", window)
    yield from activate_composer_action(ex, window, window.views.frame_attachment.capture_action,
                                        present=bool(recording))
    frame = window.views.frame_attachment.frame
    if frame is None or frame.rgba != rgba_bytes(image):
        raise AssertionError("Вложенный кадр отличается от снимка, на котором посчитаны рамки")
    window.set_initial_task(
        "Обработка нашла 12 клапанов на прикреплённом кадре. Перенеси её результат в разметку Canvas. "
        "Используй canvas.describe_region_tools, затем один canvas.create_regions на подтверждение. "
        "Для каждого прямоугольника создай обычный элемент с именем «Клапан 01», «Клапан 02» и так далее. "
        "Используй исходные координаты x, y, ширина, высота. Сохрани размеры без расширения. "
        "Результат схемы: " + json.dumps(boxes) + ". Ответь по-русски."
    )
    if recording:
        yield ex.settle(4)
    with OwnedRecordingConsent(window, ex, frame):
        QTest.mouseClick(window.views.send_btn, Qt.MouseButton.LeftButton)
    if recording:
        yield ex.settle(1)
        recording.end_step()
    yield _settle_agent(ex, window)
    card = _proposal(window, "canvas.create_regions")
    preview = card.record()["metadata"]["preview_payload"]
    ex.check("Предложение содержит 12 рамок на исходном снимке", 12, preview.get("count"),
             matches=preview.get("count") == 12 and preview.get("image_id") == frame.image_id)
    if recording:
        _begin(recording, ex, "markup-review", window)
        yield ex.settle(2)
        QTest.mouseClick(card.inspect_btn, Qt.MouseButton.LeftButton)
        yield ex.wait(lambda: window._region_review is not None and window._region_review.isVisible(),
                      "Рамки агента открыты на исходном снимке")
        dialog = window._region_review
        _begin(recording, ex, "markup-preview", dialog)
        yield ex.settle(4)
        recording.end_step()
        dialog.close()
        _begin(recording, ex, "markup-apply", ex.selector)
        yield ex.settle(1)
    QTest.mouseClick(card.apply_btn, Qt.MouseButton.LeftButton)
    expected = {(x, y, x + w, y + h) for x, y, w, h in boxes}

    def elements():
        return [e for e in ex.canvas.elements_map.values() if e.name.startswith("Клапан ")]

    yield ex.wait(lambda: len(elements()) == 12, "Агент добавил двенадцать элементов на Canvas", 20)
    actual = {(e.x1, e.y1, e.x2, e.y2) for e in elements()}
    ex.check("Геометрия разметки совпала с расчётом", sorted(expected), sorted(actual), matches=actual == expected)
    if recording:
        yield ex.settle(3)
        recording.end_step()
    window.stop_task()
    yield _settle_agent(ex, window)
    window.conversations.new()
    window.views.tabs.setCurrentIndex(0)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    if recording:
        _begin(recording, ex, "selection-task", window)
    window.set_initial_task("Выдели на Canvas все рамки клапанов. Вызови canvas.query_elements с name_contains «Клапан », "
                            "проверь, что найдено 12, затем подготовь canvas.select_elements с полученным query_ref. "
                            "Это единственное изменение. Ответь по-русски.")
    if recording:
        yield ex.settle(3)
    QTest.mouseClick(window.views.send_btn, Qt.MouseButton.LeftButton)
    if recording:
        yield ex.settle(1)
        recording.end_step()
    yield _settle_agent(ex, window)
    card = _proposal(window, "canvas.select_elements")
    if recording:
        _begin(recording, ex, "selection-apply", ex.selector)
        yield ex.settle(1)
    QTest.mouseClick(card.apply_btn, Qt.MouseButton.LeftButton)
    ids = {e.id for e in elements()}
    yield ex.wait(lambda: {s.id for s in ex.canvas.selection_set} == ids,
                  "Агент выделил ровно 12 размеченных клапанов", 20)
    ex.final_evidence["annotated_and_selected"] = sorted(ids)
    ex.screenshot("valves-selected")
    if recording:
        yield ex.settle(4)
        recording.end_step()
    window.stop_task()
    yield _settle_agent(ex, window)
    if recording:
        recording.close()
