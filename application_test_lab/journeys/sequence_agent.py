"""Native embedded Agent authors CV recipes, then runs a frozen held-out replay."""

from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest

from .agent_setup import prepare_agent, attach_sequence_samples
from .base import LiveJourneyExecution, PrerequisiteUnavailable
from .delegated_workflow import (_click_expected_artifact_consent, _delegated_at_boundary,
                                _trusted_saved_project_receipt)
from .llm_services import account_ready, selected, worker
from .sequence_agent_fixture import (materialize_sequence_fixture, evaluate_sequence_tracking,
                                     flatten_observations, require_native_sequence_split)
from .sequence_program_execution import (run_published_sequence_program, inspect_sequence_program,
                                         require_same_sequence_recipe, run_generated_sequence_program,
                                         freeze_sequence_code_candidate)


def _account_admission_receipt(ex, stage):
    """Record only non-secret state from the same account owner that refreshed."""
    from llm.core.chatgpt import get_chatgpt_service
    state = get_chatgpt_service(ex.selector.settings_manager).snapshot
    ex.final_evidence.setdefault("account_admissions", []).append({
        "stage": stage, "observed_at": datetime.now(timezone.utc).isoformat(),
        "status": state.status, "revision": state.revision,
        "ordinary_usage_allowed": state.ordinary_usage_allowed,
        "ordinary_usage_available": state.ordinary_usage_available,
        "credit_usage_available": state.credit_usage_available,
        "usage_source": state.usage_source,
        "error_code": state.error_code, "limits_error": state.limits_error,
    })
    return state.usage_available


def _owner_records(window, before):
    return [row for row in window.runtime.history_store.load_recent(limit=500)
            if row.get("request_id") not in before]


def _applied(records, kind):
    return [row for row in records if row.get("event") == "action_apply"
            and row.get("action_kind") == kind and row.get("status") == "applied"]


def _ledger(records):
    keys = ("revision", "provider_id", "scope", "job_id", "runtime_run_id", "recipe_digest", "compiled_plan_digest")
    return [{"kind": row.get("action_kind"), "event": row.get("event"), "status": row.get("status"),
             "error_code": row.get("error_code"), "request_id": row.get("request_id"),
             "receipt": {key: row.get("output_payload", {}).get(key) for key in keys
                         if key in row.get("output_payload", {})}}
            for row in records[-200:]]


def _published_artifacts(window, records, panel):
    port = panel.context_ports.recipe
    saved = _applied(records, "cv.sequence.publish_recipe")
    result = {}
    for row in saved:
        artifact = row.get("output_payload", {}).get("artifact") or {}
        kind = artifact.get("spec_kind")
        if kind not in {"linear_pipeline", "method_graph"}:
            continue
        current = port.capture_compiled_artifact(panel=panel, artifact_ref=artifact["artifact_ref"])
        if current.artifact_digest != artifact["artifact_digest"] or current.compiled_plan_digest != artifact["compiled_plan_digest"]:
            raise ValueError("Published model recipe differs from the current owner artifact")
        result[kind] = current
    if set(result) != {"linear_pipeline", "method_graph"} or result["method_graph"].execution_family != "temporal":
        raise AssertionError("The embedded Agent did not publish both editable CV recipe families")
    if not _applied(records, "cv.create_pipeline_draft") or not _applied(records, "cv.create_graph_draft"):
        raise AssertionError("The Lab requires actual embedded-Agent authoring events")
    return result


def _graph_run(records, compiled, scope):
    runs = [row.get("output_payload", {}) for row in _applied(records, "cv.sequence.run")]
    matched = [run for run in runs if run.get("compiled_plan_digest") == compiled.compiled_plan_digest
               and run.get("scope", {}).get("start_frame") == scope[0]
               and run.get("scope", {}).get("end_frame") == scope[1]]
    if len(matched) != 1:
        raise AssertionError("There is no unique owner run of the frozen graph over the requested interval")
    return matched[0]


def _prepared_program_artifact(window, records, run, graph):
    """Require the Agent's own completed preparation for this exact run."""
    prepared = [row.get("output_payload", {}) for row in _applied(records, "cv.sequence.prepare_replay_program")
                if row.get("output_payload", {}).get("original_run_id") == run["runtime_run_id"]]
    if len(prepared) != 1:
        raise AssertionError("Agent did not prepare exactly one program for its model-authored graph run")
    from ai_agent.contracts import ActionRequest
    result = window.runtime.apply_action(ActionRequest("cv.sequence.replay_status",
        {"job_id": prepared[0]["job_id"]}, context=window.context))
    if result.output_payload.get("state") != "completed":
        raise AssertionError("Agent replay program has no current completed owner receipt")
    artifact = result.output_payload.get("artifact") or {}
    if (artifact.get("original_run_id") != run["runtime_run_id"]
            or artifact.get("compiled_plan_digest") != graph.compiled_plan_digest):
        raise AssertionError("Prepared program differs from the model-authored graph run")
    return artifact


def _execute_program(ex, video, artifact, stage):
    """Execute the published script in a fresh process, retaining its exact bytes."""
    from project_core.storage import ArtifactStore
    manifest = ArtifactStore(video.controller.run_service.store_root / "replay_programs").resolve_ref(
        artifact["artifact_ref"])
    return (yield from worker(ex, lambda: run_published_sequence_program(
        manifest, expected_digest=artifact["artifact_digest"],
        result_store=ex.output / stage / "results", evidence_root=ex.output / stage,
        should_stop=lambda: ex.cancel_requested), operation="fixture.sequence_" + stage))


def _review_program_in_code(ex, workspace, video, artifact, *, author=False, inspected=None):
    """Use the guarded Sequence button; optionally author through Code's composer."""
    from PySide6.QtWidgets import QApplication
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    from screen_selector.cv.temporal.replay import WORKING_PROGRAM_BYTES, read_temporal_replay_files
    from .code_workspace_ux import _close_window
    before = {id(item) for item in QApplication.topLevelWidgets() if isinstance(item, CodegenWindow)}
    button = workspace.open_replay_program_button
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.sequence_workspace_tab_page)
    workspace.show_workbench_section("results")
    workspace.content_scroll.ensureWidgetVisible(button)
    ex.selector.activateWindow()
    yield ex.wait(lambda: button.isVisible(), "Prepared program review button is visible", 10)
    ex.check("Sequence exposes its completed program for review", True, button.isEnabled(), matches=button.isEnabled())
    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())

    def opened():
        return [item for item in QApplication.topLevelWidgets()
                if isinstance(item, CodegenWindow) and id(item) not in before]

    yield ex.wait(lambda: len(opened()) == 1, "Sequence opened its program in the real Code workspace", 30)
    window = opened()[0]
    ex.defer(_close_window, window)
    editor = window.codegen_widget.editor_session_controller
    yield ex.wait(lambda: editor.host.bridge.is_ready and editor.host.bridge.applied_configuration
                  and editor.active_file_path() is not None
                  and editor.active_text() == WORKING_PROGRAM_BYTES.decode("utf-8"),
                  "Monaco has loaded the prepared program", 30)
    path = Path(editor.active_file_path()).resolve(strict=True)
    expected_root = (video.controller.run_service.store_root / "replay_working" / artifact["artifact_digest"]).resolve(strict=True)
    ex.check("Code displays the exact editable driver of the Agent's artifact", "owner working program", str(path),
             matches=path.is_relative_to(expected_root) and path.name == "program.py"
                     and path.read_bytes() == WORKING_PROGRAM_BYTES
                     and editor.active_text() == WORKING_PROGRAM_BYTES.decode("utf-8"))
    yield from worker(ex, lambda: read_temporal_replay_files(path.parent / "recipe" / "manifest.json",
        expected_digest=artifact["artifact_digest"]), operation="fixture.sequence_code_review_integrity")
    window.resize(1440, 900)
    window.raise_()
    window.activateWindow()
    yield ex.settle(0.5)
    screenshot = ex.output / "sequence-program-in-code.png"
    # Bridge readiness precedes the first compositor frame. Capture only this
    # owned widget after its visible layout turn, alongside the exact text proof.
    if not window.grab().save(str(screenshot)):
        raise RuntimeError("Cannot save the actual sequence program Code review")
    ex.final_evidence["code_review"] = {"program_path": str(path), "script_sha256": sha256(path.read_bytes()).hexdigest(),
        "artifact_digest": artifact["artifact_digest"], "screenshot": str(screenshot),
        "capture_surface": "owned-widget",
        "model_dispatched": False, "monaco_ready": True}
    candidate = (yield from _author_sequence_program(ex, window, path.parent, inspected)) if author else None
    ex.final_evidence["code_review"]["model_dispatched"] = bool(author)
    _close_window(window)
    return candidate


def _author_sequence_program(ex, window, working_root, inspected):
    """The embedded Code Agent writes the program; Lab supplies only its contract."""
    from ide_interaction.codegen.agent_core.workspace_actions import get_codegen_llm_status
    from .codegen_codex import _native_ids, _usage, _worker_stopped
    if inspected is None or inspected["source_indices"] != [0, 1, 2]:
        raise ValueError("Code authoring requires the verified three-frame closure")
    status = get_codegen_llm_status(settings_manager=ex.selector.settings_manager, preferred_backend="codex")
    if (not status.get("available") or status.get("backend") != "codex" or status.get("kind") != "chatgpt"
            or status.get("model") != ex.final_evidence["model"]):
        raise PrerequisiteUnavailable("Sequence Code requires the same saved native model as the embedded Agent")
    before = inspect_sequence_program(working_root / "recipe" / "manifest.json",
        expected_digest=inspected["artifact_digest"], expected_indices=[0, 1, 2])
    candidate_path = working_root / "sequence_replay.py"
    if candidate_path.exists():
        raise ValueError("Sequence Code candidate must be newly authored in its owned working copy")
    widget = window.codegen_widget
    combo = widget.codegen_chat_backend_combo
    index = combo.findData("codex")
    if index < 0:
        raise PrerequisiteUnavailable("Sequence Code composer does not offer the native Codex backend")
    combo.setCurrentIndex(index)
    yield ex.settle()
    if combo.currentData() != "codex":
        raise PrerequisiteUnavailable("Sequence Code composer rejected the selected native backend")
    prompt = (
        "Create a new standalone editable Python program sequence_replay.py in this workspace. "
        "The embedded Screph Agent authored the frozen temporal tracking recipe in recipe/manifest.json. "
        "Read that construction-only closure and the existing program.py for the API contract. "
        "Do not change recipe/**, the recipe, seed, provider, parameters, or source objects; do not write a tracker. "
        "The resulting program must accept --manifest PATH --result-store PATH --output PATH. "
        "Execute the supplied manifest through automation_runtime.replay_project_cv_sequence with the supplied "
        "fresh result store and write its exact receipt.to_json() to the UTF-8 output file. "
        "The manifest is supplied by the owner at runtime; avoid a fixed construction manifest path or stored coordinates. "
        "Keep the receipt fields unchanged and do not fabricate success. You may test only recipe/manifest.json "
        "in a fresh result store. Other frames and evaluator data are unavailable to this task. "
        "Do not install components or change the configured model. Return the actual program and limitations."
    )
    widget.chat_input.setPlainText(prompt)
    QTest.keyClick(widget.chat_input, Qt.Key.Key_Return)
    native_worker = widget.agent_chat_controller.state.worker
    if native_worker is None:
        raise RuntimeError("Sequence Code composer did not create a native worker")
    def stop_worker():
        if not _worker_stopped(native_worker):
            native_worker.requestInterruption()
            if not native_worker.wait(15_000):
                ex.context.session_tainted = True
                raise RuntimeError("Sequence Code native worker did not drain")
    ex.defer(stop_worker)
    results = []
    native_worker.finished_signal.connect(results.append)
    yield ex.wait(lambda: bool(results) and _worker_stopped(native_worker),
        "Embedded Code Agent authored the sequence replay program", ex.context.model_budget.limits.native_request_seconds + 30)
    result = results[-1]
    payload = dict(getattr(result, "payload", {}) or {})
    thread, turn = _native_ids(result)
    usage = _usage(result)
    ex.final_evidence["code_authoring"] = {"handoff_type": "sequence_working_copy",
        "native_thread_id": thread, "native_turn_id": turn, "usage": usage,
        "saved_profile_id": status["profile_id"], "saved_model": status["model"],
        "runtime_backend": payload.get("runtime_backend"), "success": bool(getattr(result, "success", False)),
        "workspace_change_count": len(payload.get("workspace_changes") or [])}
    if not bool(getattr(result, "success", False)):
        raise RuntimeError(str(getattr(result, "error", "") or payload.get("error") or "Sequence Code turn failed"))
    if (payload.get("runtime_backend") != "codex" or not thread or not turn
            or payload.get("llm_metrics", {}).get("model") != status["model"]
            or not usage.get("usage_complete") or int(usage.get("total_tokens") or 0) <= 0):
        raise AssertionError("Sequence Code has no exact native model/identity/observed usage proof")
    after = inspect_sequence_program(working_root / "recipe" / "manifest.json",
        expected_digest=inspected["artifact_digest"], expected_indices=[0, 1, 2])
    if before["closure_hashes"] != after["closure_hashes"]:
        raise AssertionError("Code changed the frozen construction recipe or source objects")
    candidate = freeze_sequence_code_candidate(payload, candidate_path, working_root,
        ex.output / "frozen-sequence-code")
    screenshot = ex.output / "sequence-code-authored.png"
    if not window.grab().save(str(screenshot)):
        raise RuntimeError("Cannot retain the actual completed sequence Code workspace")
    ex.final_evidence["code_authoring"]["screenshot"] = str(screenshot)
    ex.final_evidence["frozen_code"] = candidate
    return candidate


def _send(ex, window, prompt):
    before = {row.get("request_id") for row in window.runtime.history_store.load_recent(limit=500)}
    window.set_initial_task(prompt)
    consent_timer, clicks = _click_expected_artifact_consent(window, ex)
    QTest.mouseClick(window.views.send_btn, Qt.MouseButton.LeftButton)
    consent_timer.stop()
    ex.final_evidence["artifact_consent_clicks"] = ex.final_evidence.get("artifact_consent_clicks", 0) + len(clicks)
    deadline = monotonic() + 1140
    def finished():
        grant = getattr(window._delegated_execution, "grant", None)
        if grant is not None:
            grant.max_actions = min(grant.max_actions, 32)
            grant.duration_seconds = min(grant.duration_seconds, 1200)
        if monotonic() >= deadline:
            window.stop_task()
            raise RuntimeError("Finite sequence Agent task exceeded its 20-minute budget")
        return _delegated_at_boundary(window)
    yield ex.wait(finished, "Embedded Agent reached its task boundary", 1140)
    records = _owner_records(window, before)
    ex.final_evidence["owner_actions"].extend(_ledger(records))
    ex.final_evidence["model_requests"] = ex.context.model_budget.snapshot()["requests"]
    if window._task_state.phase != "completed":
        ex.final_evidence["task_phase"] = window._task_state.phase
        raise PrerequisiteUnavailable("Embedded Agent stopped before completing the sequence task; no native success")
    return records


def sequence_agent(ex):
    ex.final_evidence.update(native_agent_qualified=False, native_code_qualified=False,
        handoff_type="sequence_working_copy", model_requests=0, owner_actions=[],
        workflow_stages={"authoring": "pending", "construction": "pending", "program_replay": "pending",
                         "project_save": "pending", "code_review": "pending", "code_authoring": "pending",
                         "code_construction_runtime": "pending", "frozen_replay": "pending",
                         "withheld_program_replay": "pending", "code_withheld_runtime": "pending", "evaluation": "pending"},
        oracle_transmitted=False, withheld_pixels_transmitted=False,
        supported_boundary="Editable independent-frame pipeline plus supported temporal source/provider graph; fresh causal runner per replay")
    manifest_path, oracle_path = ex.parameters["input_manifest"], ex.parameters["evaluator_oracle"]
    if not manifest_path or not oracle_path:
        raise PrerequisiteUnavailable("Supply separate sequence input and evaluator-only oracle manifests")
    if ex.parameters["backend"] != "codex":
        raise PrerequisiteUnavailable("This qualification requires the configured native Codex Agent; no fallback")
    from PySide6.QtWidgets import QApplication
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    if (QApplication.platformName() != "windows"
            or not inspect_monaco_widget_prerequisites().ready_for_runtime
            or any(isinstance(item, CodegenWindow) for item in QApplication.topLevelWidgets())):
        raise PrerequisiteUnavailable("Full sequence program qualification requires an available Windows Code/Monaco workspace")
    fixture = yield from worker(ex, lambda: materialize_sequence_fixture(manifest_path, ex.output), operation="fixture.sequence_prepare")
    require_native_sequence_split(fixture)
    ex.final_evidence["fixture"] = {"input_sha256": fixture.input_sha256, "frames": len(fixture.frame_paths),
        "source_size": list(fixture.source_size), "build_range": [0, fixture.build_end],
        "withheld_range": [fixture.withheld_start, len(fixture.frame_paths) - 1],
        "dataset": fixture.manifest.get("dataset"), "license": fixture.manifest.get("license")}
    # prepare_agent refreshes the configured account before any inference and
    # checks included/credit access and the unchanged Test Lab governor.
    for key, value in (("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.context.attachment_retention_mode", "full_project_artifacts"),
                       ("ai_agent.competencies.cv.enabled", True),
                       ("ai_agent.competencies.codegen.enabled", True),
                       ("codex_agent.use_desktop_ui", False)):
        ex.preserve_setting(key, value)
    try:
        window = yield from prepare_agent(ex, require_image=True)
    finally:
        admission = _account_admission_receipt(ex, "construction")
    if not admission:
        raise PrerequisiteUnavailable("Fresh ChatGPT ordinary usage is unavailable; no inference was sent")
    ex.sequence_agent_window = window
    capture = ex.selector.screen_capture_widget
    if capture.get_frame_count() or capture.has_pending_media_import():
        raise PrerequisiteUnavailable("Sequence qualification requires an empty disposable timeline")
    previous_selection = capture.get_timeline_selection_snapshot()
    ex.audit.watch("capture_frame_count", capture.get_frame_count)
    ex.audit.watch("capture_selection", lambda: asdict(capture.get_timeline_selection_snapshot()))
    ex.defer(capture.controller.apply_timeline_selection_snapshot, previous_selection)
    ex.defer(capture.controller.clear_frames)
    if not capture.controller.source_controller.replace_media_sources([str(fixture.frame_paths[0].parent)]):
        raise AssertionError("Capture rejected the verified input folder")
    yield ex.wait(lambda: capture.get_frame_count() == len(fixture.frame_paths) and not capture.has_pending_media_import(),
                  "Capture imported the exact local sequence", 45)
    from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot
    selected_range = TimelineIntervalSelection(TimelineInterval(0, fixture.build_end), selection_id="lab-sequence-build")
    capture.controller.apply_timeline_selection_snapshot(TimelineSelectionSnapshot((selected_range,), selected_range))
    workspace = ex.selector.sequence_workspace
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.sequence_workspace_tab_page)
    workspace.command_snapshot()  # First reveal is asynchronous; read the real owner before selecting.
    workspace.select_timeline_range(0, fixture.build_end, 0)
    ex.sequence_workspace = workspace
    video = ex.panel.video_cv_workspace
    ex.sequence_video = video
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("delegated"))
    images = yield from attach_sequence_samples(ex, window)
    expected_indices = [0, fixture.build_end // 2, fixture.build_end]
    ex.check("Only the three construction samples are approved", expected_indices,
             [image.source["frame_index"] for image in images],
             matches=[image.source["frame_index"] for image in images] == expected_indices)
    ex.final_evidence["approved_samples"] = [image.reference() for image in images]
    construction = yield from _send(ex, window, (
        f"Исследуй выбранную последовательность кадров 0–{fixture.build_end}. "
        "Найди движущийся автомобиль по явно прикреплённым изображениям. Это локальная CV задача Screph. "
        "Сам прочитай каталог методов и параметры. "
        "Через inspect прочитай source_assets. До исходного запуска проверь непроверенные источники "
        "инструментом cv.sequence.verify_source и дождись source_verification_status completed; "
        "затем заново выполни cv.sequence.inspect для актуальной revision. "
        "без подтверждённых хешей программа повторного запуска не создаётся. "
        "Создай и опубликуй две настоящие редактируемые схемы: "
        "линейную схему обработки кадров и поддерживаемый temporal graph для отслеживания автомобиля. "
        "Начальную рамку определи по пикселям кадра 0 в координатах исходного изображения. "
        "Все методы, параметры и названия выбери сам; готового трекера в запросе нет. "
        "Проект пока не сохраняй: сохранение после всех проверок будет отдельной задачей, "
        "чтобы не заменить project/source identity текущих кадров и начальной рамки во время исполнения. "
        "Кодовую задачу пока не отправляй: её продолжит обычный Screph Code workspace. "
        "Выбери свою сохранённую схему temporal graph, выполни её на текущем диапазоне, прочитай историю "
        "объекта и его реальные координаты через инструменты. Перемести указатель хотя бы на другой кадр. "
        "После чтения результатов и перемещения указателя подготовь воспроизводимую Python-программу "
        "этого завершённого запуска через cv.sequence.prepare_replay_program, дождись replay_status completed "
        "и прочитай receipt. Подготовка программы сама по себе не является её выполнением. "
        "Заверши задачу после проверки результатов. Остальные кадры модели не передавай. "
        "Ограничения исчезновения, неоднозначности и повторного обнаружения укажи честно. "
        "Изменения проекта и локальное CV исполнение текущего диапазона разрешены в делегированном режиме; "
        "установка компонентов, замена provider и произвольные команды не входят в задачу."
    ))
    delivered = dict(window._task_state.image_digests)
    ex.check("Approved samples reached the real model", [image.image_id for image in images], delivered,
             matches=all(delivered.get(image.image_id) == image.reference()["sha256"] for image in images))
    artifacts = _published_artifacts(window, construction, ex.panel)
    graph = artifacts["method_graph"]
    ex.final_evidence["workflow_stages"]["authoring"] = "passed"
    build_run = _graph_run(construction, graph, (0, fixture.build_end))
    status = window.runtime.apply_action(_status_request(build_run["job_id"], window.context))
    ex.check("Model-authored graph completed its construction publication", "completed", status.output_payload,
             matches=status.output_payload.get("state") == "completed")
    if not _applied(construction, "cv.sequence.read_observations") or not _applied(construction, "cv.sequence.select_frame"):
        raise AssertionError("Agent did not inspect tracking results and operate the sequence playhead")
    ex.final_evidence["workflow_stages"]["construction"] = "passed"
    program_artifact = _prepared_program_artifact(window, construction, build_run, graph)
    program_execution = yield from _execute_program(ex, video, program_artifact, "program-replay")
    program_result = program_execution["receipt"]
    original_record = ex.panel.temporal_run_query_service.get_run(build_run["runtime_run_id"])
    ex.check("Prepared model recipe executes with fresh state and identical frozen input",
        {"input_snapshot_hash": original_record.input_snapshot_hash, "visited_count": fixture.build_end + 1}, program_result,
        matches=program_result["status"] == "completed"
            and program_result["run_id"] != build_run["runtime_run_id"]
            and program_result["input_snapshot_hash"] == original_record.input_snapshot_hash
            and program_result["compiled_plan_digest"] == graph.compiled_plan_digest
            and program_result["coverage"]["visited_count"] == fixture.build_end + 1)
    ex.final_evidence.update(program_artifact=program_artifact, program_replay=program_result,
                             program_execution=program_execution)
    construction_closure = yield from worker(ex, lambda: inspect_sequence_program(
        program_execution["manifest_path"], expected_digest=program_artifact["artifact_digest"],
        expected_indices=range(3)), operation="fixture.sequence_construction_code_scope")
    ex.final_evidence["construction_code_scope"] = {
        key: construction_closure[key] for key in ("artifact_digest", "source_indices", "closure_hashes")}
    ex.final_evidence["construction_code_scope"]["sandbox_isolation_qualified"] = False
    context = workspace.command_snapshot().context
    project_binding = {"project_id": ex.canvas.data_manager.current_project_id,
        "project_revision": str(context.project_revision)}
    source_binding = construction_closure["manifest"]["recipe"]["source"]
    if (context.project_ref != source_binding["project_ref"]
            or context.project_revision != source_binding["project_generation"]):
        raise AssertionError("Final Code binding differs from the exact Sequence project revision")
    ex.final_evidence["runtime_project_binding"] = {**project_binding,
        "project_ref": context.project_ref, "binding_source": "sequence_owner"}
    ex.final_evidence["workflow_stages"]["program_replay"] = "passed"
    candidate = yield from _review_program_in_code(ex, workspace, video, program_artifact,
        author=True, inspected=construction_closure)
    ex.final_evidence["workflow_stages"]["code_review"] = "passed"
    ex.final_evidence["workflow_stages"]["code_authoring"] = "passed"
    # Both construction and withheld runs share one environment restoration
    # owner. Registering it per run would duplicate the StateAudit entry.
    from runtime.dependencies import RuntimeDependencyService
    policy = RuntimeDependencyService(settings_manager=ex.selector.settings_manager).load_policy()
    policy["script.runtime"].update(enabled=True, selected_source="custom", custom_path=str(ex.context.python_executable))
    ex.preserve_setting("runtime_dependencies.components", policy)
    generated_build = yield from run_generated_sequence_program(ex, candidate, construction_closure,
        project_binding, "code-construction-runtime")
    ex.final_evidence["generated_code_construction"] = generated_build
    ex.final_evidence["workflow_stages"]["code_construction_runtime"] = "passed"
    frozen = {item.spec_kind: {"artifact_ref": item.artifact_ref, "artifact_digest": item.artifact_digest,
                              "compiled_plan_digest": item.compiled_plan_digest} for item in artifacts.values()}
    ex.final_evidence["frozen_recipes"] = frozen
    (ex.output / "frozen-model-temporal-graph.json").write_text(json.dumps(graph.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    # Refresh included/credit admission again without changing the account,
    # budget, backend or giving the model oracle feedback.
    service, profile, model = selected(ex, role="agent")
    try:
        yield from account_ready(ex, service, profile, model, image=True)
    finally:
        admission = _account_admission_receipt(ex, "frozen_replay")
    if not admission:
        raise PrerequisiteUnavailable("Fresh ChatGPT included/credit usage is unavailable; frozen replay was not sent")
    replay = yield from _send(ex, window, (
        f"Продолжи проверку того же автомобиля: разрешено локально выбрать диапазон 0–{len(fixture.frame_paths) - 1} "
        f"и выполнить свежий причинный проход сохранённой схемы {graph.artifact_name!r}. "
        "Рецепт уже заморожен: не меняй и не создавай схемы, параметры, начальную рамку или provider. "
        "Через инструменты выбери диапазон и эту же именованную схему, запусти её заново, дождись публикации, "
        f"прочитай наблюдения кадров {fixture.withheld_start}–{len(fixture.frame_paths) - 1} и перемести указатель "
        "на один из этих кадров. После чтения результатов и перемещения указателя подготовь программу "
        "именно этого нового завершённого запуска через cv.sequence.prepare_replay_program, дождись "
        "replay_status completed и прочитай receipt. Не меняй замороженную схему при подготовке программы. "
        "Модель не получает дополнительные изображения и эталонную разметку. "
        "Проверь фактическую историю и заяви реальные ограничения; не полагайся на одно название tracked."
    ))
    forbidden = {"cv.create_pipeline_draft", "cv.patch_pipeline_spec", "cv.create_graph_draft", "cv.patch_graph_spec",
                 "cv.sequence.configure", "cv.sequence.publish_recipe", "cv.apply_param_patch"}
    if any(_applied(replay, kind) for kind in forbidden):
        raise AssertionError("The Agent changed the frozen recipe during withheld replay")
    for item in artifacts.values():
        current = ex.panel.context_ports.recipe.capture_compiled_artifact(panel=ex.panel, artifact_ref=item.artifact_ref)
        if current.artifact_digest != item.artifact_digest or current.compiled_plan_digest != item.compiled_plan_digest:
            raise AssertionError("Frozen CV artifact changed during replay")
    replay_run = _graph_run(replay, graph, (0, len(fixture.frame_paths) - 1))
    if replay_run["runtime_run_id"] == build_run["runtime_run_id"]:
        raise AssertionError("Causal replay reused the previous temporal run")
    record = ex.panel.temporal_run_query_service.get_run(replay_run["runtime_run_id"])
    ex.check("Independent replay was accepted and covers every source frame", len(fixture.frame_paths), record.coverage.visited_count,
             matches=str(record.status.value) == "completed" and not record.stale
                     and record.coverage.visited_count == record.coverage.requested_count == len(fixture.frame_paths))
    ex.final_evidence["workflow_stages"]["frozen_replay"] = "passed"
    if not _applied(replay, "cv.sequence.read_observations") or not _applied(replay, "cv.sequence.select_frame"):
        raise AssertionError("Agent did not inspect the withheld result and navigate its timeline")
    samples = workspace.read_observation_window(replay_run["runtime_run_id"], start_frame=fixture.withheld_start,
                                               end_frame=len(fixture.frame_paths) - 1, output_kind="")
    observations = flatten_observations(samples)
    frozen_input = ex.selector.capture_temporal_source_service.freeze_range(0, len(fixture.frame_paths) - 1)
    frame_ids = {index: entry.source_frame_ref.to_dict() for index, entry in enumerate(frozen_input.entries)}
    evaluation = evaluate_sequence_tracking(fixture, oracle_path, observations, frame_ids)
    withheld_artifact = _prepared_program_artifact(window, replay, replay_run, graph)
    withheld_execution = yield from _execute_program(ex, video, withheld_artifact, "withheld-program-replay")
    replay_closure = yield from worker(ex, lambda: inspect_sequence_program(
        withheld_execution["manifest_path"], expected_digest=withheld_artifact["artifact_digest"],
        expected_indices=range(len(fixture.frame_paths))), operation="fixture.sequence_replay_code_scope")
    ex.final_evidence["frozen_program_recipe"] = require_same_sequence_recipe(construction_closure, replay_closure)
    generated_replay = yield from run_generated_sequence_program(ex, candidate, replay_closure,
        project_binding, "code-withheld-runtime")
    ex.final_evidence["generated_code_withheld"] = generated_replay
    ex.final_evidence["workflow_stages"]["code_withheld_runtime"] = "passed"
    withheld_receipt = withheld_execution["receipt"]
    from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
    from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
    program_query = SequenceResultQueryAdapter(
        TemporalRunStoreService(withheld_receipt["result_store"]).query_service(),
        require_output_schema_presentation=True)
    program_samples = program_query.query_context_observation_window(workspace.command_snapshot().context,
        withheld_receipt["run_id"], start_frame=fixture.withheld_start,
        end_frame=len(fixture.frame_paths) - 1, output_kind="")
    program_observations = flatten_observations(program_samples)
    program_evaluation = evaluate_sequence_tracking(fixture, oracle_path, program_observations, frame_ids)
    generated_query = SequenceResultQueryAdapter(
        TemporalRunStoreService(generated_replay["receipt"]["result_store"]).query_service(),
        require_output_schema_presentation=True)
    generated_samples = generated_query.query_context_observation_window(workspace.command_snapshot().context,
        generated_replay["receipt"]["run_id"], start_frame=fixture.withheld_start,
        end_frame=len(fixture.frame_paths) - 1, output_kind="")
    generated_observations = flatten_observations(generated_samples)
    generated_evaluation = evaluate_sequence_tracking(fixture, oracle_path, generated_observations, frame_ids)
    ex.final_evidence["generated_code_evaluation"] = generated_evaluation
    (ex.output / "generated-code-observations.json").write_text(
        json.dumps(generated_observations, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.check("Exact Code-authored program executed through Final Code tracks every withheld source",
        generated_evaluation["thresholds"], generated_evaluation, matches=generated_evaluation["passed"])
    ex.final_evidence.update(withheld_program_artifact=withheld_artifact,
                             withheld_program_execution=withheld_execution,
                             program_evaluation=program_evaluation)
    (ex.output / "independent-program-observations.json").write_text(
        json.dumps(program_observations, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.check("Exact published program independently tracks the withheld car in a fresh process",
             program_evaluation["thresholds"], program_evaluation, matches=program_evaluation["passed"])
    ex.final_evidence["workflow_stages"]["withheld_program_replay"] = "passed"
    ex.final_evidence.update(evaluation=evaluation, construction_run=build_run, replay_run=replay_run,
                             observation_sha256=sha256(json.dumps(observations, sort_keys=True).encode()).hexdigest(),
                             observation_count=len(observations), replay_recipe_unchanged=True)
    (ex.output / "independent-observations.json").write_text(json.dumps(observations, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.check("Frozen model recipe tracks the held-out car by independent geometry and source identity",
             evaluation["thresholds"], evaluation, matches=evaluation["passed"])
    ex.final_evidence["workflow_stages"]["evaluation"] = "passed"
    # A new image-free conversation saves only after all source-bound temporal
    # jobs and Code executions are finished. No stale seed is resumed after Save.
    window = yield from prepare_agent(ex, require_image=False)
    ex.sequence_agent_window = window
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("delegated"))
    if window.views.frame_attachment.frames:
        raise AssertionError("Final project save requires a fresh conversation without image attachments")
    saved = yield from _send(ex, window, (
        "Сохрани текущий редактируемый проект через project.save_current с именем sequence_car. "
        "Актуальную ревизию получи через canvas.inspect_objects. Уже опубликованные именованные схемы "
        "не изменяй и не создавай новые; библиотека temporal graph должна войти в canonical проект. "
        "Не запускай CV или Code и не прикрепляй изображения. Это завершающее сохранение "
        "существующего результата после исполнения; прочитай квитанцию и заверши задачу."
    ))
    save = _trusted_saved_project_receipt(window, ex.canvas, saved)
    from .sequence_program_validation import validate_saved_sequence_project
    saved_project = yield from worker(ex, lambda: validate_saved_sequence_project(save["saved_receipt"], graph),
        operation="fixture.sequence_saved_graph")
    ex.final_evidence.update(trusted_project_save=save, saved_project=saved_project)
    ex.final_evidence["workflow_stages"]["project_save"] = "passed"
    ex.final_evidence["saved_project"]["live_seed_reuse_qualified"] = False
    ex.final_evidence["native_agent_qualified"] = True
    ex.final_evidence["native_code_qualified"] = True
    ex.final_evidence["handoff_type"] = "sequence_working_copy"


def _status_request(job_id, context):
    from ai_agent.contracts import ActionRequest
    return ActionRequest("cv.sequence.run_status", {"job_id": job_id}, context=context)


class SequenceAgentExecution(LiveJourneyExecution):
    """Drain owned native and temporal jobs before restoring the disposable UI."""
    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        self.final_evidence["model_requests"] = self.context.model_budget.snapshot()["requests"]
        window, video = getattr(self, "sequence_agent_window", None), getattr(self, "sequence_video", None)
        busy = bool(window is not None and window.is_chat_busy()) or bool(video is not None and video.controller.is_running)
        if busy:
            if not hasattr(self, "_sequence_drain_deadline"):
                self._sequence_drain_deadline = monotonic() + 8
                if window is not None:
                    window.stop_task()
                if video is not None and video.controller.active_owner_id == "sequence_workspace":
                    video.controller.cancel_owned("sequence_workspace")
            if monotonic() < self._sequence_drain_deadline:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            self.context.session_tainted = True
            self.retain_project = True
            self.cleanup.pop_all()
            self.final_evidence["cleanup_requires_process_restart"] = True
            error, blocked = (error + "; owned Agent/Temporal worker did not stop").lstrip("; "), False
        self.final_evidence["owned_jobs_drained"] = not busy
        super()._finish(error, details, blocked=blocked)
