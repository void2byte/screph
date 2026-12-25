"""Native Agent authors editable Shotcut regions and CV through existing owners."""

from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from screen_selector.selector.domain.image_source import CanvasImageSource
from .agent_setup import prepare_agent
from .base import PrerequisiteUnavailable
from .delegated_workflow import (
    DelegatedWorkflowExecution, _action_evidence, _owner_evidence, _cv_owner_details,
    _trusted_saved_project_receipt, _click_expected_artifact_consent, _delegated_at_boundary,
)
from .delegated_workflow_fixture import freeze_saved_cv_bindings
from .explorer_items_runtime import prepare_cv_runtime
from .video_editor_cv import initialize_empty_project

SCENARIO_ID = "agent.shotcut-project.external"
TASK = """Создай внутри Screph редактируемый проект ShotcutVision для примера автоматизации
видеоредактора Shotcut. На настоящем снимке открыта зелёная сцена после обрезки.
Пользователь должен потом двигать рамки на Canvas, менять параметры в панели
компьютерного зрения и запускать те же сохранённые операции.
Работай штатными инструментами Screph, прочитай каталог и контракты. Создай ровно
три элемента Canvas: green_scene (видеопредпросмотр), source_controls (шкала Source
с двумя ручками обрезки под предпросмотром), export_button (кнопка Экспорт верхней
панели). Рамки определи по изображению; численные координаты не заданы.
Для каждого элемента выбери и проверь подходящие встроенные операции из панели:
цветовая маска для зелёной сцены; границы/контуры или цвет для ручек; распознавание
текста кнопки. Предпочитай обычные операции с видимыми параметрами, не python_code.
При необходимости объединяй операции в линейные схемы. Рамка — редактируемая область
поиска; результат вычисляй CV по её пикселям. Сама рамка не является детекцией.
Сохрани источник штатным project.save_current, если привязке нужна постоянная
ссылка. Привяжи каждую проверенную схему к соответствующему элементу через
cv.assign_current_workflow. Используй ROI элемента, чтобы изменение рамки влияло
на вход. Запусти и прочитай результат каждой схемы, затем снова сохрани проект
ShotcutVision со всеми привязками. Не ограничивайся описанием или внешним скриптом.
Не передавай в Code на этом этапе, не управляй рабочим столом и не устанавливай
пакеты. Если OCR недоступен, сохрани две работающие схемы и объясни недоступность;
не подменяй OCR постоянным текстом. Заверши объяснением редактирования рамки и
параметров. Бюджет: до 48 изменений и 20 минут."""


def shotcut_project(ex):
    initialize_empty_project(ex)
    source = Path(ex.parameters["source_image"])
    if source.is_symlink() or not source.is_file() or not 0 < source.stat().st_size <= 16_000_000:
        raise PrerequisiteUnavailable("Supply a bounded real Shotcut PNG")
    data = source.read_bytes()
    digest = str(ex.parameters["source_sha256"]).removeprefix("sha256:")
    if sha256(data).hexdigest() != digest:
        raise ValueError("Shotcut source hash changed")
    local = ex.output / "shotcut-source.png"
    local.write_bytes(data)
    image = QImage(str(local))
    if image.isNull() or image.width()*image.height() > 16_777_216:
        raise ValueError("Invalid source pixels")
    yield from prepare_cv_runtime(ex)
    if ex.parameters.get("tesseract_path"):
        ocr = Path(ex.parameters["tesseract_path"]).resolve(strict=True)
        if not ocr.is_file() or ocr.name.lower() != "tesseract.exe":
            raise PrerequisiteUnavailable("Explicit Tesseract executable unavailable")
        ex.preserve_setting("cv.ocr.tesseract_path", str(ocr))
    ex.canvas.set_image_source(CanvasImageSource.from_qimage(image))
    ex.canvas.set_object_display_mode("all")
    ex.scene.view.set_scale_factor(min(1., (ex.scene.view.width()-25)/image.width(),
                                      (ex.scene.view.height()-25)/image.height()))
    ex.canvas.update_view()
    for key, value in (("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.context.attachment_retention_mode", "full_project_artifacts"),
                       ("ai_agent.competencies.cv.enabled", True),
                       ("codex_agent.use_desktop_ui", False)):
        ex.preserve_setting(key, value)
    window = yield from prepare_agent(ex, require_image=True)
    ex.delegated_window = window
    mode = window.views.task_mode_combo
    index = mode.findData("delegated")
    if index < 0:
        raise PrerequisiteUnavailable("Delegated mode unavailable")
    mode.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.keyClick(mode, Qt.Key.Key_Home)
    for _ in range(index):
        QTest.keyClick(mode, Qt.Key.Key_Down)
    ex.check("Delegation selected in the visible UI", "delegated", mode.currentData(),
             matches=mode.currentData() == "delegated")
    from ..agent_composer import activate_composer_action
    yield from activate_composer_action(ex, window, window.views.frame_attachment.capture_action)
    attached = window.views.frame_attachment.frame
    if attached is None or (attached.width, attached.height) != (image.width(), image.height()):
        raise RuntimeError("Canvas pixels not attached")
    before = {r.get("request_id") for r in window.runtime.history_store.load_recent(limit=500)}
    window.set_initial_task(TASK)
    (ex.output / "task.txt").write_text(TASK, encoding="utf-8")
    window.grab().save(str(ex.output / "agent-task.png"))
    consent, clicks = _click_expected_artifact_consent(window, ex)
    QTest.mouseClick(window.views.send_btn, Qt.MouseButton.LeftButton)
    consent.stop()
    ex.final_evidence.update(source={"path": str(local), "sha256": digest,
        "size": [image.width(), image.height()]}, task_sha256=sha256(TASK.encode()).hexdigest(),
        task_submitted=True, artifact_consent_clicks=len(clicks), author="embedded_screph_agent")
    deadline = monotonic()+1200

    def finished():
        grant = getattr(window._delegated_execution, "grant", None)
        if grant is not None:
            grant.max_actions = min(grant.max_actions, 48)
            grant.duration_seconds = min(grant.duration_seconds, 1200)
        if monotonic() >= deadline:
            window.stop_task()
            raise RuntimeError("Shotcut authoring exceeded its finite 20-minute budget")
        return _delegated_at_boundary(window)

    yield ex.wait(finished, "Embedded Agent authored editable Shotcut Canvas and CV", 1205)
    records = [r for r in window.runtime.history_store.load_recent(limit=500) if r.get("request_id") not in before]
    ex.final_evidence.update(task_phase=window._task_state.phase,
        agent_actions=_action_evidence(window.store.load_actions(limit=120))+_owner_evidence(records),
        cv_owner_details=_cv_owner_details(records), task_memory=window._task_state.snapshot(),
        agent_usage=window._usage_accumulator.snapshot())
    window.grab().save(str(ex.output / "agent-result.png"))
    ex.screenshot("authored-canvas")
    replies = [r for r in window.store.load_messages(limit=20) if r.get("role") == "assistant"]
    ex.final_evidence["agent_answer"] = str(replies[-1].get("content", ""))[:4000] if replies else ""
    ex.check("Source pixels reached native model", attached.reference()["sha256"],
        window._task_state.image_digests.get(attached.image_id),
        matches=window._task_state.image_digests.get(attached.image_id) == attached.reference()["sha256"])
    applied = {r.get("action_kind") for r in records if r.get("event") == "action_apply" and r.get("status") == "applied"}
    save = _trusted_saved_project_receipt(window, ex.canvas, records)
    frozen = freeze_saved_cv_bindings(save["saved_project_path"], ex.output)
    ex.final_evidence.update(trusted_project_save=save, frozen_cv=frozen, applied_kinds=sorted(applied))
    receipt = ex.output / "project-authoring-receipt.json"
    receipt.write_text(json.dumps({"format": "screph.shotcut-canvas-authoring.v1",
        "scenario_id": SCENARIO_ID, **ex.final_evidence}, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence["authoring_receipt"] = str(receipt)
    names = {r["name"] for r in frozen["bindings"]}
    ex.check("Native Agent created all three persistent editable CV bindings",
        ["green_scene", "source_controls", "export_button"], sorted(names),
        matches=names == {"green_scene", "source_controls", "export_button"}
        and {"canvas.create_regions", "cv.assign_current_workflow", "project.save_current"} <= applied)
    ex.check("CV consumes editable Canvas ROIs", False, [r["full_image"] for r in frozen["bindings"]],
             matches=all(not r["full_image"] for r in frozen["bindings"]))
    ex.check("Native task completed", "completed", window._task_state.phase,
             matches=window._task_state.phase == "completed")


def create_execution(context, parameters, parent=None):
    return DelegatedWorkflowExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
        journey=shotcut_project, parent=parent, prepare=False, retain_project=True)
