"""Managed source fixture; external actions still pass through authenticated MCP."""
from hashlib import sha256
import json
from pathlib import Path
import re

from PySide6.QtCore import Qt

from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.journeys.explorer_items_runtime import prepare_cv_runtime
from application_test_lab.journeys.cv import jobs
from application_test_lab.guided_tour.io_utils import write_json
from application_test_lab.guided_tour.recording import image_digest
from . import SCENARIO_ID, story
from .presentation import close_recording, phases, prepare, signal_received


ORIGINAL_NAMES = frozenset({"green_scene", "source_controls", "export_button"})


def observe_cv(ex):
    """Observe new immutable completions, independently of the MCP controller."""
    rows = ex.final_evidence.setdefault("cv_completions", [])
    errors = ex.final_evidence.setdefault("cv_observation_errors", [])

    def completed(request, result, publication):
        if len(rows) >= 64:
            if not errors:
                errors.append("CV completion evidence exceeded its finite budget")
            return
        try:
            token = request.roi_input_token()
            recipe = request.execution_recipe()
            frame = result.value.frame if result.value is not None else None
            rows.append({
                "job_id": result.request.job_id,
                "accepted": bool(publication and publication.accepted),
                "publication_recipe_hash": publication.execution_recipe_hash if publication else "",
                "recipe_hash": recipe.recipe_hash,
                "source": recipe.lineage.to_dict(),
                "source_sha256": str(token.get("canonical_source_sha256") or "").removeprefix("sha256:"),
                "context_revision": request.context_revision,
                "element_id": request.series_target_element_id,
                "roi_rect": list(request.roi_rect),
                "explicit": not request.automatic and not request.live_preview,
                "worker_status": result.status.value,
                "status": str(frame.normalized_status()) if frame is not None else "",
                "text": str(frame.text or "")[:8192] if frame is not None else "",
            })
        except Exception as error:
            # Qt signal callbacks must not leak exceptions past the scenario.
            # The final acceptance rejects incomplete observation evidence.
            if len(errors) < 8:
                errors.append(type(error).__name__ + ": " + str(error)[:512])

    port = jobs(ex)
    port.completed.connect(completed)
    def disconnect():
        from shiboken6 import isValid
        if isValid(port):
            port.completed.disconnect(completed)
    ex.defer(disconnect)


def source_file(project_path, document):
    source = next(row for row in document["source_images"] if row.get("is_primary"))
    path = (project_path.parent / source["path"]).resolve(strict=True)
    if not path.is_relative_to(project_path.parent):
        raise ValueError("Shotcut source is outside its disposable project")
    actual = sha256(path.read_bytes()).hexdigest()
    if actual != source["sha256"]:
        raise ValueError("Shotcut canonical source integrity mismatch")
    return path, actual


def verify_result(ex, broker, baseline, input_path, input_checksum):
    from schemas.project_validation import validate_canonical_project_schema
    elements = {element.name: element for element in ex.canvas.elements_map.values()}
    names = ORIGINAL_NAMES | {"scene_label"}
    ex.check("MCP создал ровно один новый объект", sorted(names), sorted(elements),
             matches=len(ex.canvas.elements_map) == 4 and set(elements) == names)
    identities = {name: element.id for name, element in elements.items()}
    ex.check("MCP сохранил исходные объекты", baseline["identities"], identities,
             matches=all(identities[name] == identity for name, identity in baseline["identities"].items())
             and identities["scene_label"] not in baseline["identities"].values())
    annotation = elements["export_button"].description_human
    ex.check("MCP добавил русскую аннотацию экспорта", "новый русский текст", annotation,
             matches=bool(re.search("[А-Яа-яЁё]", annotation))
             and annotation != baseline["export_annotation"])
    current_digest = image_digest(ex.canvas.image_source.image)
    source_digest = sha256(baseline["source_path"].read_bytes()).hexdigest()
    ex.check("Исходные пиксели Shotcut не изменены", baseline["pixels_sha256"], current_digest,
             matches=current_digest == baseline["pixels_sha256"]
             and source_digest == baseline["source_sha256"])
    rows = ex.final_evidence["cv_completions"]
    accepted = [row for row in rows if row["accepted"] and row["explicit"]
                and row["worker_status"] == "succeeded"
                and row["recipe_hash"] == row["publication_recipe_hash"]
                and row["source"]["canonical_source_ref"] and row["context_revision"]
                and row["source_sha256"] == baseline["source_sha256"]]
    ex.check("Новые явные запуски CV приняты владельцем", "не менее трёх", len(accepted),
             matches=len({row["job_id"] for row in accepted}) >= 3
             and not ex.final_evidence["cv_observation_errors"])
    ocr = [row for row in accepted if "экспорт" in row["text"].casefold()]
    ex.check("OCR прочитал русскую кнопку", "Экспорт", [row["text"] for row in ocr], matches=bool(ocr))
    current = Path(ex.canvas.current_project_file_path).resolve(strict=True)
    if not current.is_relative_to(ex.context.workspace_root):
        raise ValueError("Saved project is outside the Lab workspace")
    saved = json.loads(current.read_text(encoding="utf-8"))
    errors = validate_canonical_project_schema(saved)
    ex.check("MCP сохранил настоящий canonical JSON", [], list(errors), matches=not errors)
    saved_elements = {row["name"]: row for row in saved["gui_elements"]}
    saved_source, saved_source_digest = source_file(current, saved)
    ex.check("Сохранённый проект содержит результат MCP", sorted(names), sorted(saved_elements),
             matches=len(saved["gui_elements"]) == 4 and set(saved_elements) == names
             and all(str(saved_elements[name]["id"]) == str(identity) for name, identity in identities.items())
             and saved_elements["export_button"]["description_human"] == annotation
             and saved_source_digest == baseline["source_sha256"]
             and (current != input_path or sha256(current.read_bytes()).hexdigest() != input_checksum))
    statuses = [broker._task_status(identity) for identity in broker._tasks]
    latest = statuses[-1] if statuses else {}
    ex.check("Текущая задача MCP завершена и освобождена", "completed/drained/released", latest,
             matches=bool(latest) and latest["status"] == "completed" and latest["drained"]
             and latest["control_released"] and not latest["busy"]
             and broker._tasks[latest["control_task_id"]].terminal is not None)
    ex.final_evidence.update(
        objects=identities, export_annotation=annotation, accepted_explicit_cv_jobs=[row["job_id"] for row in accepted],
        saved_project=str(current), saved_project_sha256=sha256(current.read_bytes()).hexdigest(),
        source={"path": str(saved_source), "sha256": saved_source_digest,
                "pixels_sha256": current_digest}, task_terminal=latest,
        physical_input_qualified=False, shotcut_gui_input_qualified=False)


def journey(ex):
    from ai_agent.external.bootstrap import ApplicationControl
    from i18n.translation_manager import get_translation_manager

    document, story_checksum = story()
    path = Path(ex.parameters["project_path"]).resolve(strict=True)
    if not path.is_relative_to(ex.context.workspace_root):
        raise ValueError("The movie uses a disposable project inside its Lab workspace")
    checksum = sha256(path.read_bytes()).hexdigest()
    if checksum != ex.parameters["project_sha256"]:
        raise ValueError("Project changed before qualification")
    yield from prepare_cv_runtime(ex)
    # The disposable Lab profile explicitly exercises the Agent, like the
    # existing prepare_agent journey; personal preferences remain untouched.
    ex.preserve_setting("ai_agent.enabled", True)
    ex.preserve_setting("ai_agent.context.allow_images", True)
    ex.preserve_setting("ai_agent.context.default_payload_mode", "text_with_images")
    ocr = Path(ex.parameters["tesseract_path"]).resolve(strict=True)
    ex.preserve_setting("cv.ocr.tesseract_path", str(ocr))
    manager = get_translation_manager()
    original_language = manager.get_current_language()
    ex.defer(manager.change_language, original_language, persist=False)
    if not manager.change_language("ru_RU", persist=False):
        raise RuntimeError("Russian interface is unavailable")
    if not ex.canvas.load_project(str(path)):
        raise RuntimeError("Selector could not open the disposable project")
    ex.selector.showMaximized()
    ex.selector.resizeDocks([ex.selector.capture_dock], [450], Qt.Orientation.Vertical)
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
    yield ex.settle()
    ex.selector.fit_image_action.trigger()
    yield ex.settle()
    names = {element.name for element in ex.canvas.elements_map.values()}
    ex.check("Сохранённые рамки доступны для редактирования", 3, len(names),
             matches=names == {"green_scene", "source_controls", "export_button"})
    source_path, source_checksum = source_file(path, json.loads(path.read_text(encoding="utf-8")))
    baseline = {"identities": {element.name: element.id for element in ex.canvas.elements_map.values()},
                "export_annotation": next(e.description_human for e in ex.canvas.elements_map.values()
                                          if e.name == "export_button"),
                "source_path": source_path, "source_sha256": source_checksum,
                "pixels_sha256": image_digest(ex.canvas.image_source.image)}
    observe_cv(ex)
    control_dir = ex.output / "application-control"
    control_dir.mkdir()
    broker = ApplicationControl(ex.context.application, control_dir)
    ex.defer(broker.close)
    broker.mark_ready()
    prepare(ex, document)
    (ex.output / "phase").mkdir()
    ready = {"scenario_id": SCENARIO_ID, "output": str(ex.output),
             "connection": str(broker.descriptor), "project": str(path),
             "project_sha256": checksum, "record_video": ex.parameters["record_video"],
             "stages": [scene["id"] for scene in document["scenes"]],
             "phase_directory": str(ex.output / "phase"), "story_sha256": story_checksum}
    write_json(ex.context.workspace_root / "shotcut-mcp-ready.json", ready)
    ex.screenshot("project-ready")
    yield from phases(ex, document)
    # The final controller signal only bounds shutdown. Acceptance below reads
    # actual owner state and never trusts a controller's success assertion.
    done = ex.output / "controller-finished.json"
    yield ex.wait(lambda: signal_received(done, {"finished": True}), "Контроллер закончил работу", 120)
    yield ex.wait(lambda: bool(broker._tasks) and list(broker._tasks.values())[-1].terminal is not None
                  and not jobs(ex).is_running, "Задача MCP и CV освободили ресурсы", 30)
    verify_result(ex, broker, baseline, path, checksum)
    ex.screenshot("project-completed")
    ex.final_evidence.update(ready, interface_language=manager.get_current_language(),
                             controller_completion=True, physical_input_qualified=False)
    if ex.recording is not None:
        close_recording(ex.recording)


def create_execution(context, parameters, parent=None):
    selected_journey = journey
    if parameters.get("manual_temporal"):
        from .manual_temporal import manual_journey
        selected_journey = manual_journey
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=selected_journey, parent=parent, prepare=False)
