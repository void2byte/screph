"""Finite Desktop tasks and host-only oracles, sharing the ordinary handoff.

Oracle reads use existing READ_ONLY owner adapters on the GUI thread. They never
call the external transport, issue a model request or provide expected values in
the task. A passing scenario still requires actual Desktop callbacks and finish.
"""
from copy import deepcopy
from hashlib import sha256
import json
from PySide6.QtCore import QCoreApplication

from .agent_codex_desktop_evidence import (
    INSPECTION_PATHS, inspection_projection, verify_inspection_flow,
)
from .journeys.base import PrerequisiteUnavailable
from .state_audit import canvas_signature


TASK_CASES = ("canvas_move", "canvas_skills", "cv_inspection", "capture_inspection",
              "settings_inspection", "project_inspection")
CASE_READS = {
    "canvas_skills": ("canvas.query_elements",),
    "cv_inspection": ("cv.explain_current_state", "cv.explain_pipeline"),
    "capture_inspection": ("capture.explain_state", "capture.summarize_timeline_selection"),
    "settings_inspection": ("settings.explain_registry", "settings.read_value"),
    "project_inspection": ("project.target.current", "project.target.catalog"),
}
SETTING_KEY = "ai_agent.workspace.show_action_timeline"


def case_arguments(case):
    if case not in CASE_READS:
        raise ValueError("Unknown Desktop inspection case")
    return {kind: ({"key": SETTING_KEY} if kind == "settings.read_value" else {})
            for kind in CASE_READS[case]}


def inspection_prompt(case, arguments):
    descriptions = {
        "canvas_skills": "Посчитай объекты синтетического Canvas и прочитай один подходящий доступный навык Screph.",
        "cv_inspection": "Проверь текущий режим и структуру обработки CV без запуска вычислений.",
        "capture_inspection": "Проверь состояние захвата и число выбранных кадров текущего изолированного таймлайна.",
        "settings_inspection": "Проверь реестр настроек и фактическое значение указанной настройки.",
        "project_inspection": "Проверь текущую целевую платформу учебного проекта и каталог доступных платформ, ничего не выбирая.",
    }
    # Exact output paths specify a result format; no fixture answers are sent.
    reads = [{"name": kind, "arguments": values, "answer_fields_from_output": INSPECTION_PATHS[kind]}
             for kind, values in arguments.items()]
    skills = (" Вызови screph_skills с command=list, выбери подходящий enabled навык из результата "
              "и обязательно прочитай его основной SKILL.md через command=read и свежий skill_ref "
              "без relative_path. В финальный JSON добавь skill_name с его настоящим именем."
              if case == "canvas_skills" else "")
    return (descriptions[case] + " Это проверка протокола внешнего агента. Используй только Screph MCP; "
            "не используй shell, файлы, другие сервисы или субагентов и не меняй данные, настройки или UI. "
            "Прочитай screph_context и screph_status, затем screph_catalog. Если нужного инструмента "
            "нет в активной компетенции, выбери его домен через agent.use_competence и заново прочитай "
            "screph_catalog. Выполни следующие чтения с точными аргументами: "
            + json.dumps(reads, ensure_ascii=False) + "." + skills +
            " Верни через screph_finish только JSON с request_id текущего Screph-запроса и observations: "
            "объектом, где ключи — перечисленные имена инструментов, а значения — объекты с указанными "
            "answer_fields_from_output, прочитанными из фактического output каждого ответа (length означает длину массива). "
            "Если чтение недоступно или отклонено, сообщи об этом, не угадывай результат.")


def owner_observations(window, arguments):
    """Host-only preflight/oracle; never inserts rows into Desktop evidence."""
    from ai_agent.contracts import ActionRequest, ActionRiskLevel, ActionStatus

    router = window.runtime.action_router
    expected = {}
    for kind, values in arguments.items():
        spec = router.registry.get(kind)
        if spec is None or spec.risk_level != ActionRiskLevel.READ_ONLY:
            raise PrerequisiteUnavailable("Desktop inspection requires the owner's read-only action: " + kind)
        # The production tool session executes READ_ONLY actions through apply.
        # Some owners also return output_payload during preview; assuming that
        # PREVIEW implies preview_payload would discard their real read result.
        result = router.apply(ActionRequest(kind, deepcopy(values), context=window.context))
        if result.status == ActionStatus.BLOCKED:
            raise PrerequisiteUnavailable("Desktop owner preflight unavailable: " + kind + ": " + result.error_code)
        if result.status != ActionStatus.APPLIED or result.error_code:
            raise AssertionError("Desktop owner preflight failed: " + kind + ": " + result.error_code)
        output = dict(result.output_payload)
        projection = getattr(router.adapters[spec.adapter_key], "tool_output", None)
        if callable(projection):
            output = projection(kind, output)
        try:
            expected[kind] = inspection_projection(kind, output)
        except (KeyError, TypeError, ValueError) as error:
            raise AssertionError("Desktop inspection result projection does not match owner contract: " + kind) from error
    return expected


def owner_invariants(ex):
    from ai_agent.adapters.cv_state import build_cv_state_snapshot
    cv = build_cv_state_snapshot(ex.panel)
    # Hash only authoring state; readiness/jobs and UI focus may settle naturally.
    state = {"canvas": canvas_signature(ex.canvas),
             "undo_index": ex.selector.project_undo_service.stack.index(),
             "cv_authoring": {key: cv[key] for key in ("mode", "method_params", "pipeline")},
             "setting": ex.selector.settings_manager.get_setting(SETTING_KEY),
             "project_id": ex.canvas.data_manager.current_project_id,
             "project_target": ex.canvas.data_manager.current_platform_target}
    return sha256(json.dumps(state, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def inspection_journey(ex):
    from .agent_codex_desktop import prepare_agent_launcher, open_fresh_agent, begin_desktop_handoff

    case = ex.parameters["task_case"]
    if case not in CASE_READS:
        raise ValueError("Unknown Codex Desktop task_case")
    if ex.parameters.get("check_shared_workspace"):
        raise ValueError("check_shared_workspace is supported only by canvas_move")
    yield from prepare_agent_launcher(ex)
    ex.target = ex.scene.add("ordinary", (80, 70, 160, 130), name="Desktop read-only qualification")
    ex.scene.click(100, 90)
    arguments = case_arguments(case)
    yield from open_fresh_agent(ex)
    expected = owner_observations(ex.window, arguments)
    if case == "capture_inspection":
        state = expected["capture.explain_state"]
        if (state["frame_count"] or state["stream_active"] or state["pending_media_import"]
                or state["recording_state"] == "recording"):
            raise PrerequisiteUnavailable("Capture inspection requires an empty idle managed timeline")
    if case == "canvas_skills":
        from runtime.agent_skills import SkillLibrary
        # Avoid a paid turn when no actual enabled skill can be read. This
        # independent scope is closed immediately; model receives fresh refs.
        turn = SkillLibrary(ex.window.runtime.settings_manager, backend="codex", agent="assistant").prepare_turn("")
        try:
            if not turn.call({"command": "list"})["skills"]:
                raise PrerequisiteUnavailable("No enabled Screph skill is available for the Desktop task")
        finally:
            turn.close()
    before = owner_invariants(ex)
    ex.final_evidence.update(task_case=case, expected_owner_observations=expected,
                             owner_state_before_sha256=before)
    yield from begin_desktop_handoff(ex, inspection_prompt(case, arguments))

    def finished():
        ex.remaining()
        ex.observe_transport()
        if ex.window._task_state.phase in {"awaiting_confirmation", "failed", "blocked", "cancelled"}:
            raise AssertionError("Desktop inspection failed or attempted an application change")
        completed = (ex.window._task_state.phase == "completed" and
                     any(row["name"] == "screph_finish" for row in ex.observer.snapshot()))
        if completed and owner_invariants(ex) != before:
            raise AssertionError("Read-only Desktop task changed owner state")
        return completed

    yield ex.wait(finished, QCoreApplication.translate("ApplicationTestLabCatalog", "Desktop завершил настоящее чтение через Screph MCP."), ex.deadlines.total_remaining())
    if ex.observer.overflow:
        raise AssertionError("Desktop call evidence limit exceeded")
    after = owner_observations(ex.window, arguments)
    if after != expected:
        raise AssertionError("Read-only task changed the domain owner's observations")
    verify_inspection_flow(ex.observer.snapshot(), expected=expected, request_id=ex.first_request,
                           skills=case == "canvas_skills")
    ex.final_evidence.update(actual_owner_observations=after, owner_state_after_sha256=owner_invariants(ex),
        operator_assistance_required=["Desktop Send"],
        coverage="Real Desktop task → context/catalog/status → owner reads → exact finish; owner state unchanged")
    ex.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Подтверждены чтения Desktop и неизменность учебных данных владельцев."))
