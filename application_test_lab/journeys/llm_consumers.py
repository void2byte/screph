"""Role routing, structured semantics and the real Agent workspace."""

from .llm_services import account_ready, selected, worker


def bind_role(ex, role, profile, model):
    for key, value in (("profile_id", profile.id), ("model_id", model)):
        ex.preserve_setting(f"llm.roles.{role}.{key}", value)


def semantic(ex):
    from selection_semantics.llm_analyzer import SemanticLlmAnalyzer
    service, profile, model = selected(ex, role="semantic_selection")
    yield from account_ready(ex, service, profile, model)
    bind_role(ex, "semantic_selection", profile, model)
    subject = ex.scene.add("ordinary", (40, 40, 120, 90))
    result = yield from worker(ex, lambda: SemanticLlmAnalyzer(settings_manager=service.settings_manager).analyze_text(
        "Это область выделения элементов", {"target_kind": "element", "target_id": str(subject.id)}, [],
        cancel_requested=lambda: ex.cancel_requested))
    ex.check("Semantic consumer accepts the real structured response", "selection_area",
             result.intent.target_state if result.intent else result.to_dict(),
             matches=result.intent is not None and result.intent.target_state == "selection_area")
    ex.check("Semantic decision remains bound to the original target", str(subject.id), result.intent.target_id,
             matches=str(result.intent.target_id) == str(subject.id))
    ex.final_evidence.update(decision=result.intent.to_dict(),
                             coverage="semantic text/visual-summary contract; pixel attachments are intentionally excluded")


def agent(ex):
    from ai_agent.ui.selector_integration import (
        open_selector_agent_workspace, prepare_selector_voice_task, stage_selector_voice_task,
    )
    from .agent_setup import prepare_agent
    window = yield from prepare_agent(ex)
    for x, width in ((20, 40), (150, 90), (290, 70)):
        ex.scene.add("ordinary", (x, 30, x + width, 120))
    before = {key: frame.name for key, frame in ex.canvas.elements_map.items()}
    channel = ex.parameters.get("input_channel", "text")
    task = ("С помощью инструмента поиска посчитай обычные рамки шириной меньше 80 пикселей. "
            "Ничего не меняй. Ответь только числом.")
    if channel == "voice":
        window = stage_selector_voice_task(ex.selector, task, voice_context=prepare_selector_voice_task(ex.selector))
        draft = window.views.task_edit.toPlainText()
        ex.check("Dictated words wait in the unsent message", task, draft,
                 matches=draft == task and not window.is_chat_busy())
        window.submit_task()
    else:
        window = open_selector_agent_workspace(ex.selector)
        window.submit_task_text(task)
    with ex.performance.measure("agent.task_to_answer"):
        yield ex.wait(lambda: not window.is_chat_busy(), "Agent worker and its GUI callbacks finished", 210)
    messages = window.store.load_messages(limit=20)
    result = next(row for row in reversed(messages) if row["role"] == "assistant")
    ex.check("Agent presents a successful model result", "completed", result["metadata"].get("chat_result_status"),
             matches=result["metadata"].get("chat_result_status") == "completed")
    ex.check("Agent counts the actual Canvas geometry", "2", result["content"].strip(),
             matches=result["content"].strip() == "2")
    user = next(row for row in reversed(messages) if row["role"] == "user")
    ex.check("Workspace history keeps the sent task", task, user["content"], matches=user["content"] == task)
    timeline = next(row for row in reversed(window.store.load_timeline()) if row["kind"] == "agent_response")
    diagnostics = timeline["metadata"]["diagnostics"]
    trace = diagnostics.get("tool_trace", [])
    if ex.parameters["backend"] == "codex":
        trace = [{"kind": row.get("tool"), "total_count": row.get("value", {}).get("total_count")}
                 for row in window._task_state.snapshot().get("observations", [])]
        ex.check("Agent completed a native Codex turn", "thread and turn identity", diagnostics,
                 matches=bool(diagnostics.get("native_thread_id") and diagnostics.get("native_turn_id")))
    ex.check("Model called the real Canvas query tool", 2, trace,
             matches=any(row.get("kind") == "canvas.query_elements" and row.get("total_count") == 2 for row in trace))
    ex.check("Read-only task preserves Canvas objects", before, {key: frame.name for key, frame in ex.canvas.elements_map.items()},
             matches=before == {key: frame.name for key, frame in ex.canvas.elements_map.items()})
    screenshot = ex.output / "agent.png"
    if not window.grab().save(str(screenshot)):
        raise RuntimeError("Could not capture Agent evidence")
    ex.final_evidence.update(agent_screenshot=str(screenshot), agent_diagnostics=diagnostics,
                             input_channel=channel, tool_trace=trace,
                             coverage="Selector → selected engine → Canvas query → GUI/history")


def agent_actions(ex):
    from ai_agent.ui.selector_integration import open_selector_agent_workspace
    from ai_agent.ui.action_card import AgentActionRecordCard
    from PySide6.QtCore import Qt
    from .agent_setup import prepare_agent
    window = yield from prepare_agent(ex)
    subjects = [ex.scene.add("ordinary", (x, 30, x + width, 120), name=f"item_{width}")
                for x, width in ((20, 40), (150, 90), (290, 70))]
    names = lambda: {key: frame.name for key, frame in ex.canvas.elements_map.items()}
    before = names()
    window = open_selector_agent_workspace(ex.selector)
    window.submit_task_text(
        'Найди обычные рамки шириной меньше 80 пикселей и добавь суффикс "_checked" к их именам. Подготовь изменение для моего подтверждения.')
    yield ex.wait(lambda: not window.is_chat_busy(), "Agent prepared an operation in the real workspace", 210)
    cards = [card for card in window.findChildren(AgentActionRecordCard)
             if card.record().get("action_kind") == "canvas.rename_elements" and card.apply_btn.isEnabled()]
    ex.check("Model produced one actionable rename preview", 1, len(cards), matches=len(cards) == 1)
    ex.check("Preview does not mutate any frame", before, names(), matches=before == names())
    preview = ex.output / "agent-preview.png"
    window.views.tabs.setCurrentWidget(window.views.actions_scroll)
    yield ex.settle()
    if not window.grab().save(str(preview)):
        raise RuntimeError("Could not capture the agent preview")
    cards[0].apply_btn.click()
    yield ex.settle()
    expected = dict(before)
    for subject in (subjects[0], subjects[2]):
        expected[subject.id] += "_checked"
    ex.check("Confirmation applies only the two matched frames", expected, names(), matches=names() == expected)
    actions = window.store.load_actions(limit=30)
    ex.check("Applied operation is recorded", "applied", [item["status"] for item in actions],
             matches=any(item["status"] == "applied" and item["action_kind"] == "canvas.rename_elements" for item in actions))
    ex.selector.raise_()
    ex.selector.activateWindow()
    yield ex.settle()
    ex.scene.key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    yield ex.settle()
    ex.check("Canvas Undo reverses the confirmed agent command", before, names(), matches=names() == before)
    ex.final_evidence.update(preview_screenshot=str(preview), action_statuses=[item["status"] for item in actions],
        coverage="real model query → preview → explicit UI confirmation → canonical rename → Canvas Undo")


def training(ex):
    from ai_agent.chat.request_builder import build_workspace_chat_request
    from ai_agent.chat.workspace_store import AgentWorkspaceStore
    from ai_agent.chat.llm_bridge import run_agent_llm_chat_request
    from ai_agent.adapters.model_training import ModelTrainingAgentPort, build_model_training_invocation_context
    from ai_agent.settings_access import AIAgentSettingsAccess
    from .training_context import training_context
    service, profile, model = selected(ex, role="model_training")
    yield from account_ready(ex, service, profile, model)
    bind_role(ex, "model_training", profile, model)
    store = AgentWorkspaceStore(sessions_root=ex.output / "sessions", session_id="synthetic", mirror_project_history=False)
    context = training_context()
    snapshot = ModelTrainingAgentPort(lambda: context).capture_snapshot(session_id=store.session_id)
    from dataclasses import asdict
    payload = asdict(snapshot)
    request = build_workspace_chat_request(store, text="Какое значение epochs задано в текущем рецепте? Ответь только числом, действий не предлагай.",
        invocation_context=build_model_training_invocation_context(payload), context_snapshot={"payload": payload},
        settings=AIAgentSettingsAccess(service.settings_manager).load())
    result = yield from worker(ex, lambda: run_agent_llm_chat_request(
        request, settings_manager=service.settings_manager, should_stop=lambda: ex.cancel_requested))
    ex.check("Learning agent reads the sanitized training recipe", "12", result.answer.strip(),
             matches=result.status == "completed" and result.answer.strip() == "12")
    ex.check("Learning explanation cannot propose actions", 0, len(result.proposed_actions), matches=not result.proposed_actions)
    ex.check("Training requests exclude raw dataset images", False, request.attachment_context.allow_images,
             matches=not request.attachment_context.allow_images and not request.attachment_context.image_refs)
    ex.final_evidence.update(agent_diagnostics=dict(result.diagnostics), context_digest=context.canonical_digest,
                             coverage="Learning domain projection → generic agent request builder → model_training role; no training run")
