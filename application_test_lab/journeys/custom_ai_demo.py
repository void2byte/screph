"""A real image-to-text inference through the configurable AI request operation."""

import hashlib
import secrets
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import Qt, QT_TRANSLATE_NOOP
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QLabel, QWidget

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget
from application_test_lab.guided_tour.fixture_source import import_fixture_image
from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope

from ..demo_timing import emit_timing
from . import cv
from .base import PrerequisiteUnavailable
from .custom_code_demo import prepare_subject, _fill_text, frame_source, _finish_description
from .llm_services import account_ready, selected


AI_DESCRIPTIONS = (
    ('ai.source', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Область с четырьмя цифрами'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Четырёхзначное число создано на изображении. Обведём его: именно пиксели области будут переданы модели. Число не подставляется в инструкцию в виде готового ответа.')),
    ('ai.configure', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Модель и формат ответа'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Выбираем подключение с поддержкой изображений. Просим вернуть только четыре цифры в текстовом выходе: пояснения модели здесь не нужны. Это один запрос к модели, а не задача агенту на создание кода.')),
    ('ai.run', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Разрешить отправку и выполнить запрос'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Разрешаем отправку выбранной области и запускаем настоящий запрос. Автоматический пересчёт выключен. Новый запуск может снова расходовать квоту; остановка ожидания не гарантирует отмену работы у поставщика. Дождёмся ответа выбранной модели, не подменяя недоступное подключение другим.')),
    ('ai.result', QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Сверить ответ с изображением'),
     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", 'Ответ получен. Сравниваем все четыре цифры с изображением, затем проверяем текст у той же области Canvas. Наличие ответа само по себе не означает правильное распознавание.')),
)


def require_success(frame):
    from screen_selector.cv.methods.core.types import is_problem_status
    if not is_problem_status(frame.status):
        return
    issues = frame.normalized_issues()
    codes = {issue.code for issue in issues}
    message = "; ".join(f"{issue.code}: {issue.message}" for issue in issues)
    if codes & {"not_configured", "auth_failed", "rate_limited", "budget_exceeded", "model_not_allowed"}:
        raise PrerequisiteUnavailable(message)
    raise AssertionError(message or f"AI request failed: {frame.status}")


def prepare_model_picker(ex, settings):
    """Populate a fresh account's model catalog before pointing at its picker."""
    service, profile, model = selected(ex, role="agent")
    yield from account_ready(ex, service, profile, model, image=True)
    from screen_selector.cv.programmable.model_route import prepare_route
    route = prepare_route({"profile_id": profile.id, "model_id": model},
                          settings_manager=service.settings_manager)
    if not route.accepts_images:
        raise PrerequisiteUnavailable("Selected model does not accept images")
    settings.model_selector.refresh()
    box = settings.model_selector.combo
    index = next((i for i in range(box.count())
                  if box.itemData(i, Qt.ItemDataRole.UserRole + 1) == profile.id
                  and box.itemData(i) == model), -1)
    if index < 0:
        raise PrerequisiteUnavailable("The selected agent model is unavailable in the operation picker")
    return profile, model, box, index


def ai_method_steps(ex):
    yield from cv.configure(ex)
    expected = str(1000 + secrets.randbelow(9000))
    image = QImage(640, 360, QImage.Format.Format_RGBA8888)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.setPen(QColor("black"))
    painter.setFont(QFont("Segoe UI", 84, QFont.Weight.Bold))
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, expected)
    painter.end()
    # The saved result needs an authored binding to the imported source. A
    # memory-only Canvas image can be processed but has no durable CV intent.
    ex.fixture_capture_scope = OwnedPhotoCaptureScope(ex, audit_name="ai_method_capture")
    yield from import_fixture_image(SimpleNamespace(
        selector=ex.selector, scene=ex.scene, _wait=ex.wait),
        image, ex.output / "ai-method-input.png", capture_scope=ex.fixture_capture_scope)
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
    ex.scene.view.set_scale_factor(min(1.0, (ex.scene.view.width()-25)/640,
                                      (ex.scene.view.height()-25)/360))
    if ex.presentation.panel_focus is not None:
        yield from ex.presentation.panel_focus.restore()
    yield from frame_source(ex)
    yield from ex.presentation.point(ex.selector.active_scroll_area.viewport())
    yield from ex.describe("ai.source")
    subject = yield from prepare_subject(ex)

    yield from _finish_description(ex)
    yield from ex.presentation.processing_method(ex.panel, "AIRequest")
    yield ex.settle()
    from application_test_lab.guided_tour.visibility import scroll_bar
    area = ex.selector.cv_panel_scroll
    yield from scroll_bar(ex.presentation, area, area.verticalScrollBar(), 0)
    settings = ex.panel.method_params_editor._programmable_widget
    if not isinstance(settings, ProgrammableOperationSettingsWidget) or settings._operation_type != "ai_request":
        raise AssertionError("AI request settings are unavailable")
    emit_timing(ex, "select", target="CV operation", value="AIRequest")
    profile, model, box, index = yield from prepare_model_picker(ex, settings)
    yield from ex.presentation.point(box)
    yield from ex.describe("ai.configure")
    yield from _fill_text(ex, settings.title_edit, "Чтение числа")
    yield from _fill_text(ex, settings.instruction_edit,
                         "Прочитай четырёхзначное число на изображении. Верни только эти четыре цифры в текстовом выходе.")
    yield from ex.presentation.choose(box, model, index=index)
    yield ex.settle()
    params = settings.get_params()
    ex.check("AI request uses the selected agent route", [profile.id, model],
             [params["profile_id"], params["model_id"]],
             matches=(params["profile_id"], params["model_id"]) == (profile.id, model))
    settings.timeout_seconds.setValue(min(90, ex.context.model_budget.limits.request_seconds))
    emit_timing(ex, "select", target="AI model picker", profile_id=profile.id, model_id=model)

    yield from _finish_description(ex)
    yield from ex.presentation.point(settings.allow_upload)
    yield from ex.describe("ai.run")
    if not settings.allow_upload.isChecked():
        yield from ex.presentation.click(settings.allow_upload)
    ex.check("Connected-image upload is explicitly enabled", True,
             settings.get_params().get("allow_image_upload"),
             matches=settings.get_params().get("allow_image_upload") is True)
    ex.panel.auto_recalculate_result_chk.setChecked(False)
    ex.panel.auto_apply_future_chk.setChecked(False)
    yield ex.wait(lambda: not cv.jobs(ex).is_running and ex.panel.apply_now_btn.isEnabled(),
                  "Explicit AI computation became available")
    before = cv.run_ids(ex, subject)
    from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
    observed = []
    port = cv.jobs(ex)
    def completed(owner, result):
        if owner.owner_id == port.owner_id and isinstance(result.value, CVApplyWorkerResult):
            observed.append(result.value)
    port.scheduler.job_finished.connect(completed)
    ex.defer(port.scheduler.job_finished.disconnect, completed)
    yield from ex.presentation.click(ex.panel.apply_now_btn)
    yield ex.wait(lambda: bool(observed) and not cv.jobs(ex).is_running, "AI request completed",
                  ex.context.model_budget.limits.request_seconds + 30)
    require_success(observed[-1].frame)
    created = cv.run_ids(ex, subject) - before
    ex.check("AI response saved on the selected region", "one new CV run", sorted(created),
             matches=len(created) == 1)
    from screen_selector.selector.application.authoring.cv_state import PROPERTY_KEY
    def saved_lifecycle():
        return ex.scene.frame(subject).properties.get(PROPERTY_KEY, {})
    yield ex.wait(lambda: saved_lifecycle().get("state") == "ready",
                  "Canvas marked the saved text-only result ready", 10)
    ex.check("Canvas readiness belongs to the accepted AI run", next(iter(created)),
             saved_lifecycle().get("result", {}).get("run_id"),
             matches=saved_lifecycle().get("result", {}).get("run_id") in created)
    yield from _finish_description(ex)
    yield from ex.presentation.point(ex.panel.metrics_label)
    yield from ex.describe("ai.result")
    actual = str(ex.panel.last_text or "").strip()
    metrics = dict(ex.panel.last_metrics or {})
    from screen_selector.cv.programmable.contracts import resolve_contract
    expected_digest = resolve_contract(settings.get_params(), "ai_request").digest
    ex.check("Accepted result retains the selected route and contract",
             [profile.id, model, expected_digest],
             [metrics.get("profile_id"), metrics.get("model_id"), metrics.get("custom_method_contract_digest")],
             matches=(metrics.get("profile_id"), metrics.get("model_id"), metrics.get("custom_method_contract_digest"))
                     == (profile.id, model, expected_digest))
    ex.check("Image-only number was recognized by the configured model", expected, actual,
             matches=actual == expected)
    yield from ex.presentation.point(ex.panel.metrics_label)
    yield ex.settle(ex.presentation.timing.result_hold)
    run_id = next(iter(created))
    def saved_text_preview():
        series = ex.selector.info_panel_widget.image_series
        for tile in series.findChildren(QWidget, "InfoPanelOutputTile"):
            data = getattr(tile, "_output_data", {})
            if data.get("cv_run_id") == run_id and data.get("kind") == "text":
                label = getattr(tile, "_preview_label", None)
                return label if isinstance(label, QLabel) else None
        return None
    ex.selector.info_dock_tabs.show_information()
    yield ex.wait(lambda: saved_text_preview() is not None,
                  "InfoPanel displayed text from the accepted AI run", 10)
    text_preview = saved_text_preview()
    ex.check("Saved text is readable in the selected run card", expected, text_preview.text(),
             matches=text_preview.text() == expected)
    yield from ex.presentation.point(text_preview)
    yield ex.settle(ex.presentation.timing.result_hold)
    emit_timing(ex, "action_complete", target="AI request result", run_id=run_id)
    ex.screenshot("ai-method-result")
    pixels = np.asarray(ex.panel.last_roi)
    ex.final_evidence.update(method="AIRequest", expected_text=expected, result_text=actual,
                             run_ids=sorted(created), metrics=dict(ex.panel.last_metrics or {}),
                             input_sha256=hashlib.sha256(pixels.tobytes()).hexdigest(),
                             model_budget=ex.context.model_budget.snapshot())
