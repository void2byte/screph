"""One cold CV settings navigation through the real model-free Agent owner."""

import cProfile
import io
import pstats
from time import perf_counter
from uuid import uuid4

from PySide6.QtCore import QTimer


def cv_settings_open(ex):
    from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
    from ai_agent.chat.session_runtime import proposed_action_from_payload
    from ai_agent.chat.tool_session import AgentToolSession
    from ai_agent.contracts import ActionStatus
    from ai_agent.ui.selector_integration import open_selector_agent_workspace
    from gui.agent_settings_navigation import open_registered_page, registered_pages

    main = ex.context.application.main_window
    original_page, original_visible = main.pages.currentIndex(), main.isVisible()
    ex.defer(main.setVisible, original_visible)
    ex.defer(main._select_page_index, original_page)
    page_id = "cv_settings_tab"
    page = next(item for item in registered_pages(main) if item["page_id"] == page_id)
    ex.check("CV Settings is cold in the real application", False, page["loaded"],
             matches=not page["loaded"])
    ex.preserve_setting("ai_agent.enabled", True)
    ex.preserve_setting("ai_agent.action_display_mode", "full")
    window = open_selector_agent_workspace(ex.selector)
    ex.defer(window.close)
    ex.defer(window.stop_task)
    yield ex.wait(lambda: not window.is_chat_busy(), "Agent workspace is idle without inference", 10)
    previous = window.store.session_id
    window.views.history_panel.new_button.click()
    yield ex.wait(lambda: previous != window.store.session_id and not window.is_chat_busy(),
                  "Isolated model-free Agent conversation", 10)
    controller = window._action_presentation

    def proposal_records():
        request = AgentChatRequest(request_id="lab-cv-open-" + uuid4().hex,
                                   session_id=window.store.session_id, text="Open CV Settings")
        window._task_state.begin(request, {"context_payload": window._context_payload()})
        tools = AgentToolSession(window.runtime, request, window.context)
        ex.defer(tools.cancel)
        switched = tools.invoke("agent.use_competence", {"competence": "settings_dependencies"})
        if switched.payload.get("status") != "applied":
            raise AssertionError(repr(switched.payload))
        proposals = []
        # A sibling remains pending, preventing an inference continuation.
        for _ in range(2):
            result = tools.invoke("settings.open_page", {"page": page_id})
            if result.payload.get("status") != "preview":
                raise AssertionError(repr(result.payload))
            proposals.extend(result.proposed_actions)
        window._task_state.observe(AgentChatResult(request_id=request.request_id,
            session_id=request.session_id, status="completed", proposed_actions=tuple(proposals),
            diagnostics={"code": "agent.tool_action_prepared"}))
        return window._append_proposed_action_records(
            proposed_actions=tuple(proposed_action_from_payload(p) for p in proposals),
            context_payload=window._context_payload(), agent_message={})

    samples = []
    last_tick = [perf_counter()]
    heartbeat = QTimer(ex)
    heartbeat.setInterval(20)

    def tick():
        now = perf_counter()
        samples.append((now - last_tick[0]) * 1000)
        last_tick[0] = now

    heartbeat.timeout.connect(tick)
    ex.defer(heartbeat.stop)
    heartbeat.start()
    records = proposal_records()
    ex.check("Preview leaves the CV page unmounted", False,
             getattr(main, page_id, None) is not None, matches=getattr(main, page_id, None) is None)
    yield ex.settle(.12)
    profile_enabled = ex.parameters["profile_open"]
    measurements = []

    for label in ("cold", "warm"):
        if label == "warm":
            open_registered_page(main, next(item["page_id"] for item in registered_pages(main)
                                           if item["page_index"] == original_page))
            records = proposal_records()
            yield ex.settle(.12)
        start_sample = len(samples)
        profiler = cProfile.Profile() if profile_enabled else None
        started = perf_counter()
        if profiler is not None:
            profiler.enable()
        try:
            applied = window._approve_action_record(records[0])
        finally:
            if profiler is not None:
                profiler.disable()
        elapsed_ms = (perf_counter() - started) * 1000
        if profiler is not None:
            profiler.dump_stats(str(ex.output / (label + "-open.prof")))
            stream = io.StringIO()
            pstats.Stats(profiler, stream=stream).strip_dirs().sort_stats("cumulative").print_stats(40)
            (ex.output / (label + "-open-profile.txt")).write_text(stream.getvalue(), encoding="utf-8")
        ex.check(label + " Agent navigation selects the real CV Settings widget", page["page_index"],
                 main.pages.currentIndex(), matches=applied.status is ActionStatus.APPLIED
                 and main.pages.currentWidget() is getattr(main, page_id, None)
                 and main.pages.currentIndex() == page["page_index"])
        yield ex.settle(.12)
        gaps = samples[start_sample:]
        measurements.append({"phase": label, "navigation_ms": round(elapsed_ms, 3),
            "heartbeat_interval_ms": 20, "heartbeat_count": len(gaps),
            "max_gui_gap_ms": round(max(gaps, default=0), 3), "profile_open": profile_enabled})
        yield ex.wait(lambda: not controller.active, label + " native navigation presentation finishes", 7)
        window.stop_task()
        ex.check(label + " Stop clears Agent navigation authority", "cancelled, idle",
                 window._task_state.phase, matches=window._task_state.phase == "cancelled"
                 and not window.is_chat_busy() and not controller.active)

    heartbeat.stop()
    ex.final_evidence.update(cv_settings_open=measurements, page_id=page_id,
        navigation_call="AgentWorkspace._approve_action_record(settings.open_page)",
        profile_scope="only synchronous native approval/navigation; cProfile overhead included",
        model_requests=0)
