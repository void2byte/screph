"""Prepare and record a real embedded Agent proposal on an owned valve image."""
from hashlib import sha256
import json
from pathlib import Path
import shutil

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ..agent_composer import activate_composer_action
from ..applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from ..guided_tour.clock import ActiveClock
from ..guided_tour.recording import TourRecording, rgba_bytes
from ..recorded_agent_demo.authoring_consent import OwnedRecordingConsent
from . import cv
from .agent_demo_presentation import DemoPresentation
from .agent_setup import prepare_agent
from .base import LiveJourneyExecution, PrerequisiteUnavailable

TASK = (
    "На прикреплённом снимке клапаны — узкие белые полосы между чёрным контуром и серой заливкой. "
    "Подготовь на подтверждение редактируемую линейную схему для выделения белых полос. "
    "Используй инструменты Screph и переключись на компетенцию cv, если нужно. "
    "Вызови cv.create_pipeline_draft с тремя стандартными шагами: hsv_mask "
    "(H 0–180, S 0–25, V 225–255), connected_components "
    "(площадь 10–400, result_mode structures), shape_analyze "
    "(площадь 1–400, blur 0, max_items 100). Белый фон должен отсеяться по площади. "
    "Согласование этой схемы — единственное изменение. Расчёт я запущу сам. "
    "Используй только стандартные операции CV из панели. Ответь по-русски."
)
METHODS = ("hsv_mask", "connected_components", "shape_analyze")


class ValveAgentDemoExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent):
        super().__init__(context, scenario_id="experimental.valve-agent-demo", parameters=parameters,
                         journey=valve_agent_demo, parent=parent)

    def start(self):
        super().start()
        if self.parameters["record_video"]:
            # Capture the original state before CanvasScene installs its fixture.
            manager = self.selector.ui_manager
            self._owns_demonstration_magnifier = True
            self.audit.watch("demonstration_magnifier", manager.is_magnifier_visible)
            self.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)
            manager.toggle_magnifier(False, persist=False)


def show_recording_window(window):
    if QApplication.platformName() == "offscreen":
        window.resize(1600, 1000)
        window.show()
    else:
        window.showMaximized()


def record_calculation(ex, subject, *, recording=None, presentation=None):
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
    if recording:
        show_recording_window(ex.selector)
        ex.host = ex.selector
        presentation.set_host(ex.selector)
        ex.selector.cv_panel_scroll.verticalScrollBar().setValue(0)
        recording.start_step({"id": "cv"}, "Повторный расчёт по схеме агента.", record=True)
        yield ex.settle(3)
    else:
        ex.selector.show()
    ex.selector.raise_()
    runs = yield from cv.apply(ex, subject)
    ex.final_evidence["cv_run_ids"] = sorted(runs)
    ex.screenshot("agent-valve-cv")
    if recording:
        yield ex.settle(6)
        recording.close()


def valve_agent_demo(ex):
    from ai_agent.ui.action_card import AgentActionRecordCard
    from screen_selector.cv.panel.constants import get_current_algo_ui_mode

    if not ex.parameters["sample_dir"]:
        raise PrerequisiteUnavailable("Укажите папку с собственным снимком clean.png")
    if ex.parameters["region_evidence"] and not ex.parameters["applied_recipe"]:
        raise PrerequisiteUnavailable("Для разметки укажите сохранённую схему из квитанции применения")
    source = Path(ex.parameters["sample_dir"]).resolve(strict=True) / "clean.png"
    path = ex.output / "clean.png"
    if source.stat().st_size > 2_000_000:
        raise PrerequisiteUnavailable("Ожидается небольшой исходный PNG")
    shutil.copyfile(source, path)
    image = QImage(str(path))
    if image.isNull() or (image.width(), image.height()) != (241, 311):
        raise PrerequisiteUnavailable("Исходный снимок клапанов должен иметь размер 241 × 311")
    ex.final_evidence["image_sha256"] = sha256(path.read_bytes()).hexdigest()
    scope = OwnedPhotoCaptureScope(ex, audit_name="valve_capture")
    if not scope.replace_photo(path):
        raise RuntimeError("Capture отклонил исходный снимок")
    capture = ex.selector.screen_capture_widget
    yield ex.wait(lambda: capture.get_frame_count() == 1 and not capture.has_pending_media_import(),
                  "Исходный снимок загружен в Capture", 35)
    capture.go_to_frame(0)
    ex.selector.fit_image_action.trigger()
    ex.preserve_check(ex.panel.auto_recalculate_result_chk, False)
    ex.preserve_check(ex.panel.auto_apply_future_chk, False)
    subject = ex.scene.add("ordinary", (0, 0, image.width(), image.height()), name="Область поиска клапанов")
    ex.selector.selection_coordinator.on_element_selected_from_panel(subject.id)
    recipe_path = ex.parameters["applied_recipe"]
    if recipe_path:
        from screen_selector.cv.panel.constants import set_current_algo_ui_mode
        from screen_selector.cv.panel.params import explicit_parameter_edit
        from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict

        recipe_file = Path(recipe_path)
        if recipe_file.stat().st_size > 32_768:
            raise PrerequisiteUnavailable("Сохранённая схема превышает допустимый размер")
        recipe = recipe_file.read_bytes()
        spec = deserialize_pipeline_spec_strict(json.loads(recipe))
        if tuple(step.type for step in spec.steps) != METHODS:
            raise PrerequisiteUnavailable("Ожидаются три стандартные операции распознавания клапанов")
        editor = ex.panel.pipeline_editor
        with explicit_parameter_edit(ex.panel):
            editor.start_method_chain(spec)
            if not set_current_algo_ui_mode(ex.panel, "pipeline_linear"):
                raise RuntimeError("Панель не открыла сохранённую схему")
            editor.select_runtime_mode("pipeline_linear")
        ex.final_evidence.update(recipe_sha256=sha256(recipe).hexdigest(), mode="reopen_applied_recipe")
        ex.clock, ex.host = ActiveClock(), ex.selector
        video = ex.parameters["record_video"]
        presentation = DemoPresentation(ex, ex.selector) if video else None
        recording = TourRecording(ex, video=True, viewport=(1600, 1000), fps=12) if video else None
        if recording:
            ex.defer(recording.close)
        if ex.parameters["region_evidence"]:
            from .valve_agent_annotation import annotate_recognized_valves

            yield from annotate_recognized_valves(ex, subject, image, recording, presentation)
            return
        yield from record_calculation(ex, subject, recording=recording, presentation=presentation)
        return
    for key, value in (("ai_agent.agent.execution_surface", "embedded"),
                       ("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.context.attachment_retention_mode", "full_project_artifacts"),
                       ("ai_agent.competencies.cv.enabled", True),
                       ("codex_agent.permission_mode", "confirm")):
        ex.preserve_setting(key, value)
    window = yield from prepare_agent(ex, require_image=True)
    ex.defer(window.stop_task)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    ex.clock, ex.host = ActiveClock(), window
    video = ex.parameters["record_video"]
    ex.presentation = presentation = DemoPresentation(ex, window) if video else None
    recording = TourRecording(ex, video=video, viewport=(1600, 1000), fps=12) if video else None
    if recording:
        ex.defer(recording.close)
        show_recording_window(window)
        recording.start_step({"id": "request"}, "Встроенный агент получает снимок и задачу.", record=True)
    yield from activate_composer_action(ex, window, window.views.frame_attachment.capture_action, present=video)
    attached = window.views.frame_attachment.frame
    if attached is None or attached.rgba != rgba_bytes(image):
        raise RuntimeError("Вложение не совпало с исходными пикселями")
    window.set_initial_task(TASK)
    if video:
        yield ex.settle(5)
        yield from presentation.point(window.views.send_btn)
    with OwnedRecordingConsent(window, ex, attached):
        QTest.mouseClick(window.views.send_btn, Qt.MouseButton.LeftButton)
    if recording:
        yield ex.settle(1.5)
        recording.end_step()
    yield ex.wait(lambda: not window.is_chat_busy() and not window._pending_chat_turns,
                  "Встроенный агент подготовил предложение", ex.context.model_budget.limits.native_request_seconds + 30)
    cards = [card for card in window.findChildren(AgentActionRecordCard)
             if card.apply_btn.isEnabled() and card.record().get("action_kind") == "cv.create_pipeline_draft"]
    ex.final_evidence["agent_phase"] = window._task_state.phase
    ex.final_evidence["action_kinds"] = [row.get("action_kind") for row in window.store.load_actions()]
    ex.check("Агент предложил создание схемы", 1, len(cards), matches=len(cards) == 1)
    window.views.tabs.setCurrentWidget(window.views.actions_scroll)
    card = cards[0]
    if recording:
        window.views.actions_scroll.ensureWidgetVisible(card)
        recording.start_step({"id": "review"}, "Пользователь проверяет и применяет предложение агента.", record=True)
        yield ex.settle(4)
        yield from presentation.click(card.apply_btn)
        yield ex.settle(1)
        recording.end_step()
    else:
        QTest.mouseClick(card.apply_btn, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: get_current_algo_ui_mode(ex.panel) == "pipeline_linear",
                  "Панель открыла созданную агентом схему", 25)
    spec = ex.panel.pipeline_editor.get_spec()
    steps = [step.type for step in spec.steps]
    ex.check("Схема содержит три стандартные операции", list(METHODS), steps, matches=tuple(steps) == METHODS)
    ex.final_evidence["pipeline"] = steps
    yield from record_calculation(ex, subject, recording=recording, presentation=presentation)
