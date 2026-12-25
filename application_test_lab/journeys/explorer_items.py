"""Embedded Agent authors a linear code recipe and delegates a real crop program."""

from hashlib import sha256
import json
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from screen_selector.selector.domain.image_source import CanvasImageSource
from .agent_setup import prepare_agent
from .base import PrerequisiteUnavailable
from .delegated_workflow import (
    DelegatedWorkflowExecution, _action_evidence, _owner_evidence, _job_observations,
    _matching_code_observation, _trusted_saved_project_receipt, _click_expected_artifact_consent,
    _delegated_at_boundary,
)
from .delegated_workflow_fixture import materialize_delegated_fixture, release_validation_fixture, verify_fixture_image
from .explorer_items_evidence import freeze_linear_code_project, actual_agent_cv_run, replay_items, validate_found_items, ItemReplayError
from .explorer_items_checkpoint import prepare_explorer_checkpoint, assert_same_recipe
from .explorer_items_program import freeze_candidate, execute_candidate, capture_candidate_gui
from .explorer_items_review import pending_review
from .explorer_items_runtime import prepare_cv_runtime
from .generated_code_runtime import run_generated_code
from .llm_services import worker
from .owned_code_sessions import register_owned_code_cleanup
from .native_code_budget import register_native_code_budget
from .code_candidate_receipt import resolve_code_candidate


PROGRAM_TASK = (
    "Кодовый агент должен подготовить самостоятельный редактируемый Python-файл и нужные "
    "зависимости, который исполняет эту же сохранённую схему через automation_runtime.evaluate_project_cv "
    "с allow_custom_execution=True после проверки исходника и python_executable точного выбранного "
    "CV runtime. Доступность среды проверь через cv.explain_pipeline.execution_runtime. "
    "Программа обязана принимать --cv-python PATH и передавать args.cv_python как python_executable; "
    "точный выбранный путь подаёт владелец при запуске, не подменяй системным Python. "
    "Путь canonical проекта также получай через --project PATH от владельца; не привязывай "
    "его поиск к папке скрипта. Контракт программы: --project PATH --cv-python PATH --image PATH --output PATH записывает UTF-8 JSON "
    '{"found_items":[{"kind":"file|folder","box":[x,y,width,height],"crop":"relative.png"}]}. '
    "box — целые координаты исходного изображения; crop — настоящий PNG-вырез объекта, путь "
    "от каталога JSON. Все найденные объекты и вырезы покажи в окне программы при добавлении "
    "--gui; без --gui программа завершается после JSON и вырезов. Проверь результат и заверши "
    "задачу. Не запускай установку моделей и не заменяй настроенную модель. Работай в пределах "
    "32 действий и 20 минут; реальный блокер опиши без бесконечных повторов."
)


TASK = (
    "На прикреплённом снимке проводника найди файлы и папки только в главной области содержимого. "
    "Панели навигации, адрес, поиск, заголовки и служебные части исключи. Решение должно заново "
    "находить объекты по пикселям при изменении размеров окна и прокрутке, без фиксированных "
    "координат, сетки, заученных имён или рамок первого примера. Сам выбери методы и алгоритм. "
    "Прочитай каталог и контракты инструментов. Выбери именно линейную CV-схему, добавь кодовые "
    "блоки python_code и напиши их сам через публикацию исходника владельцем. Выход схемы: "
    "detections с label=file либо folder и bbox xyxy в пикселях полного исходного кадра. "
    "При необходимости создай один объект Canvas для привязки схемы; его рамка не должна "
    "заменять вычисление границ. После публикации запроси cv.review_pipeline_code для точных "
    "source/contract digests. Проверка выполняется владельцем по выбранным разрешениям; "
    "не подставляй trusted_code самостоятельно. "
    "Затем исполни схему на полном кадре, дождись результата и прочитай его. Для привязки нужна "
    "сохранённая ссылка на источник: если её ещё нет, сначала сохрани проект и заново прочитай "
    "Canvas/CV. Привяжи линейную схему к объекту и сохрани проект с этой привязкой. Передай точную "
    "сохранённую редакцию и требования результата "
    "в настроенный кодовый инструмент Screph Code, дождись реального завершённого результата. "
) + PROGRAM_TASK


RESUME_TASK = (
    "Продолжи сохранённую задачу с текущим проектом ExplorerPixelDetector. Встроенный агент уже "
    "создал, проверил и привязал линейную CV-схему с python_code для динамического нахождения "
    "файлов/папок в главном поле. Сейчас открыт её проверенный неизменённый checkpoint; "
    "прикреплён тот же исходный снимок. Предыдущая передача Code остановилась из-за контракта "
    "квитанции; он исправлен. Алгоритм, исходники, параметры и привязку не изменяй. Прочитай "
    "актуальные Canvas/CV и каталог инструментов. Схема хранится в привязке объекта Canvas; "
    "текущий черновик панели после загрузки может отличаться. Прочитай её через "
    "cv.inspect_bound_workflow и открой через cv.restore_bound_workflow, сохранив точный код "
    "и параметры. Это открытие сохранённой схемы, а не создание нового алгоритма. "
    "Сохрани текущий проект штатным "
    "project.save_current с именем ExplorerPixelDetector, чтобы получить новую saved_receipt "
    "в этой задаче. Передай её целиком, включая receipt_id, в project.handoff_to_code; "
    "canonical_path может быть скрыт, это поле только для отображения. Дождись завершённого "
    "результата кодового агента. "
) + PROGRAM_TASK


def _pending_review_snapshot(ex, window):
    pending = pending_review(window)
    if pending is None:
        return False
    _, receipt = pending
    signature = (receipt["action_id"], receipt["source_digest"], receipt["source_contract_digest"])
    if signature != getattr(ex, "_last_review_signature", None):
        ex._last_review_signature = signature
        path = ex.output / "pending-code-review.json"
        path.write_text(json.dumps({"status": "pending", **receipt}, ensure_ascii=False, indent=2), encoding="utf-8")
        screenshot = ex.output / "pending-code-review.png"
        window.grab().save(str(screenshot))
        ex.final_evidence["pending_code_review"] = {"path": str(path), "screenshot": str(screenshot),
            **{key: receipt[key] for key in ("task_id", "action_id", "step_id", "source_digest", "source_contract_digest")}}
        ex.progress.emit(30, "Ожидается проверка точного кода CV: " + str(path))
    return True


def explorer_items(ex):
    if not ex.parameters["fixture_directory"]:
        raise PrerequisiteUnavailable("Supply construction/validation PNGs and an evaluator-only manifest")
    images = materialize_delegated_fixture(ex.parameters["fixture_directory"], ex.output)
    construction = images["construction"]
    resume = None
    task_text = RESUME_TASK if ex.parameters.get("resume_report") else TASK
    from runtime.agent_hosts.codex.permission_policy import capture_permission_policy
    permission_policy = capture_permission_policy(ex.selector.settings_manager)
    ex.final_evidence.update(task_request={"sha256": sha256(task_text.encode("utf-8")).hexdigest(), "submitted": False},
        oracle_transmitted=False, withheld_pixels_transmitted=False, precision_recall="not_evaluated",
        live_scroll_qualification="not_evaluated", permission_mode=permission_policy.mode,
        fixture={role: {"sha256": item.sha256, "size": [item.width, item.height],
                        "file": str(item.path) if role == "construction" else "withheld"}
                 for role, item in images.items()})
    yield from prepare_cv_runtime(ex)
    image = QImage(str(construction.path))
    if ex.parameters.get("resume_report"):
        resume = yield from worker(ex, lambda: prepare_explorer_checkpoint(
            ex.parameters["resume_report"], ex.output / "resumed-checkpoint", construction),
            operation="explorer.resume_checkpoint")
        ex.final_evidence["resumed_checkpoint"] = resume["evidence"]
        if not ex.canvas.load_project(resume["project_path"]):
            raise ValueError("Native-authored checkpoint could not be loaded by Selector")
        yield ex.settle()
        # Compare the authoritative source pixels, not a pane's display raster
        # or QImage metadata (DPR, color space, density).
        loaded = ex.canvas.image_source.image.convertToFormat(QImage.Format.Format_RGBA8888)
        expected = image.convertToFormat(QImage.Format.Format_RGBA8888)
        actual_sha = sha256(bytes(loaded.constBits())).hexdigest()
        expected_sha = sha256(bytes(expected.constBits())).hexdigest()
        ex.check("Normal project load restored the exact construction pixels", expected_sha, actual_sha,
                 matches=loaded.size() == expected.size() and actual_sha == expected_sha)
    else:
        ex.canvas.set_image_source(CanvasImageSource.from_qimage(image))
    ex.scene.view.set_scale_factor(min(1.0, (ex.scene.view.width() - 25) / image.width(),
                                       (ex.scene.view.height() - 25) / image.height()))
    ex.canvas.update_view()
    for key, value in (("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.context.attachment_retention_mode", "full_project_artifacts"),
                       ("ai_agent.competencies.cv.enabled", True), ("codex_agent.use_desktop_ui", False)):
        ex.preserve_setting(key, value)
    # Only the managed Lab's disposable settings reach the detached Code host.
    from .explorer_items_runtime import require_disposable_settings
    from utils.app_paths import get_default_log_file_path, get_runtime_data_dir
    require_disposable_settings(ex)
    code_log = get_default_log_file_path()
    if not code_log.resolve().is_relative_to(get_runtime_data_dir()):
        raise RuntimeError("Code diagnostic log is outside the Lab configuration")
    for key, value in (("logging.to_file", True), ("logging.module_flags.CODEGEN_LOGGING", True),
                       ("logging.level", "INFO"), ("logging.module_levels.codegen", "INFO")):
        ex.preserve_setting(key, value)
    ex.final_evidence["code_logging_preflight"] = {"log_path": str(code_log), "to_file": True,
                                                 "codegen_logging": True, "level": "INFO"}
    release_code_launch_environment = register_native_code_budget(ex)
    register_owned_code_cleanup(ex)
    window = yield from prepare_agent(ex, require_image=True)
    ex.delegated_window = window
    mode = window.views.task_mode_combo
    index = mode.findData("delegated")
    if index < 0:
        raise PrerequisiteUnavailable("Embedded Agent has no delegated task mode")
    QTest.keyClick(mode, Qt.Key.Key_Home)
    for _ in range(index):
        QTest.keyClick(mode, Qt.Key.Key_Down)
    ex.check("Delegated task mode selected", "delegated", mode.currentData(), matches=mode.currentData() == "delegated")
    attachment = window.views.frame_attachment
    page = attachment
    while page is not None and window.views.tabs.indexOf(page) < 0:
        page = page.parentWidget()
    if page is not None:
        window.views.tabs.setCurrentWidget(page)
    from ..agent_composer import activate_composer_action
    yield from activate_composer_action(ex, window, attachment.capture_action)
    attached = attachment.frame
    ex.check("Only construction pixels attached", [construction.width, construction.height],
             [getattr(attached, "width", None), getattr(attached, "height", None)],
             matches=attached is not None and (attached.width, attached.height) == (construction.width, construction.height))
    before = {row.get("request_id") for row in window.runtime.history_store.load_recent(limit=500)}
    window.set_initial_task(task_text)
    consent, clicks = _click_expected_artifact_consent(window, ex)
    QTest.mouseClick(window.views.send_btn, Qt.MouseButton.LeftButton)
    consent.stop()
    ex.final_evidence["task_request"]["submitted"] = True
    ex.final_evidence["artifact_consent_clicks"] = len(clicks)
    deadline = monotonic() + 1140

    def finished():
        grant = getattr(window._delegated_execution, "grant", None)
        if grant is not None:
            grant.max_actions = min(grant.max_actions, 32)
            grant.duration_seconds = min(grant.duration_seconds, 1200)
        if monotonic() >= deadline:
            window.stop_task()
            raise RuntimeError("Finite Explorer task exceeded its 20-minute budget")
        if not permission_policy.full_access and _pending_review_snapshot(ex, window):
            return False
        return _delegated_at_boundary(window)

    yield ex.wait(finished, "Embedded task completed under its captured permission mode", 1140)
    release_code_launch_environment()
    records = [row for row in window.runtime.history_store.load_recent(limit=500) if row.get("request_id") not in before]
    actions = _action_evidence(window.store.load_actions(limit=120)) + _owner_evidence(records)
    jobs = _job_observations(window._task_state.decisions)
    ex.final_evidence.update(task_phase=window._task_state.phase, agent_actions=actions, job_observations=jobs,
                             agent_usage=window._usage_accumulator.snapshot())
    ex.check("Construction image actually reached selected model", attached.reference()["sha256"],
             window._task_state.image_digests.get(attached.image_id),
             matches=window._task_state.image_digests.get(attached.image_id) == attached.reference()["sha256"])
    if window._task_state.phase != "completed":
        raise PrerequisiteUnavailable("Embedded Agent stopped at an unresolved boundary: " + window._task_state.phase)
    applied = {row.get("action_kind") for row in records if row.get("event") == "action_apply" and row.get("status") == "applied"}
    if resume is None:
        required = {"cv.create_pipeline_draft", "cv.patch_pipeline_spec", "cv.review_pipeline_code", "cv.assign_current_workflow"}
        ex.check("Agent authored and bound the linear code recipe", sorted(required), sorted(applied), matches=required.issubset(applied))
        ex.final_evidence["actual_agent_cv_run"] = actual_agent_cv_run(records)
    else:
        ex.check("Continuation obtained a fresh native owner Save", True, "project.save_current" in applied,
                 matches="project.save_current" in applied)
    save = _trusted_saved_project_receipt(window, ex.canvas, records)
    if resume is not None:
        ex.final_evidence["resumed_recipe"] = assert_same_recipe(
            resume["baseline"], save["saved_project_path"], construction)
    frozen = freeze_linear_code_project(save["saved_project_path"], ex.output)
    from screen_selector.cv.programmable.runtime_selection import selected_cv_python
    frozen["python_executable"] = selected_cv_python(panel=ex.panel)
    ex.final_evidence["trusted_project_save"] = {"source": save["source"], "action_id": save["action_id"],
        "saved_project_path": save["saved_project_path"], "saved_receipt": save["saved_receipt"]}
    ex.final_evidence["frozen_cv"] = frozen
    status = _matching_code_observation(actions, jobs, trusted_receipt=save["saved_receipt"], report_receipt=save["report_receipt"])
    if (status is None or status.get("completion_status") != "completed" or not status.get("result_observed")
            or status.get("observed_state") != "terminal"):
        raise PrerequisiteUnavailable("No completed Code-agent candidate for the exact saved project")
    objective = str(status.get("task_objective") or "").casefold()
    ex.check("Code handoff retained finite crop-program contract", "image/output/found_items/crop/gui", objective,
             matches=all(token in objective for token in ("--project", "--image", "--output", "found_items", "crop", "--gui")))
    candidate_receipt = resolve_code_candidate(window, saved_receipt=save["saved_receipt"], observation=status)
    candidate = freeze_candidate(candidate_receipt, ex.output / "frozen-code")
    ex.final_evidence["frozen_code"] = candidate
    ex.final_evidence["code_native_execution"] = status.get("native_execution", {})
    # Freeze both model-owned artifacts before copying any holdout pixels.
    validation = release_validation_fixture(images["validation"], ex.output)
    ex.final_evidence["fixture"]["validation"]["file"] = str(validation.path)

    def checkpoint():
        if ex.cancel_requested:
            raise RuntimeError("Explorer validation cancelled")

    for role, frame in (("construction", construction), ("validation", validation)):
        try:
            replay = yield from worker(ex, lambda frame=frame: replay_items(frozen, frame,
                python_executable=frozen["python_executable"], checkpoint=checkpoint),
                                       operation="explorer.cv_" + role)
        except ItemReplayError as error:
            ex.final_evidence["cv_" + role] = error.evidence
            raise
        ex.final_evidence["cv_" + role] = replay
        result = yield from worker(ex, lambda frame=frame, role=role: execute_candidate(
            candidate, frame, ex.output / ("code-" + role), frozen, should_stop=lambda: ex.cancel_requested),
            operation="explorer.code_" + role)
        ex.final_evidence["code_" + role] = result
        ex.check("Saved recipe and generated program produce source crops on " + role,
                 "nonempty runtime-backed items inside main field", result["evaluation"], matches=result["evaluation"]["passed"])
        from runtime.dependencies import RuntimeDependencyService
        service = RuntimeDependencyService(settings_manager=ex.selector.settings_manager)
        # prepare_cv_runtime already registered restoration of this typed policy.
        service.set_component_custom_path("script.runtime", ex.context.python_executable)
        service.set_component_enabled("script.runtime", True)
        runtime_output = ex.output / ("runtime-program-" + role)
        runtime_output.mkdir(parents=True, exist_ok=False)
        result_path = runtime_output / "found-items.json"
        runtime = yield from run_generated_code(
            ex, candidate["path"], expected_digest=candidate["sha256"],
            script_arguments=("--project", frozen["project_path"], "--cv-python", frozen["python_executable"], "--image", str(frame.path),
                              "--output", str(result_path)),
            project_id=save["saved_receipt"]["project_id"], project_revision=frozen["project_sha256"],
            output=ex.output / ("automation-runtime-" + role))
        verify_fixture_image(frame)
        if not result_path.is_file() or result_path.stat().st_size > 128_000:
            raise ValueError("Run and inspect candidate did not publish bounded item JSON")
        evaluation = validate_found_items(json.loads(result_path.read_text(encoding="utf-8")),
                                          frame, runtime_output, replay["items"])
        ex.final_evidence["automation_runtime_" + role] = dict(runtime, evaluation=evaluation,
            output_path=str(result_path), output_sha256=sha256(result_path.read_bytes()).hexdigest())
        ex.check("Run and inspect produced the frozen CV source crops on " + role,
                 True, evaluation["passed"], matches=evaluation["passed"])
    gui = yield from worker(ex, lambda: capture_candidate_gui(candidate, validation, ex.output / "program-window", frozen,
                                                               should_stop=lambda: ex.cancel_requested),
                            operation="explorer.generated_gui")
    ex.final_evidence["generated_gui"] = gui
    ex.check("Generated program displayed an owned result window", True, gui["window_observed"], matches=gui["window_observed"])


class ExplorerItemsExecution(DelegatedWorkflowExecution):
    """Reuse native-worker Stop/drain ownership; acceptance remains independent."""
