"""Real model reads Canvas objects and its Capture timeline on demand."""

import json
from dataclasses import asdict

from PySide6.QtGui import QColor, QPixmap

from .agent_setup import prepare_agent
from .base import PrerequisiteUnavailable


def agent_context(ex):
    from ai_agent.ui.selector_integration import open_selector_agent_workspace
    from screen_selector.cv.timeline.selection.models import (
        TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot,
    )

    window = yield from prepare_agent(ex)
    capture = ex.selector.screen_capture_widget
    controller = capture.controller
    if capture.get_frame_count() or capture.has_pending_media_import():
        raise PrerequisiteUnavailable("Context qualification requires an empty disposable Capture timeline")
    previous_selection = capture.get_timeline_selection_snapshot()
    ex.audit.watch("capture_frame_count", capture.get_frame_count)
    ex.audit.watch("capture_selection", lambda: asdict(capture.get_timeline_selection_snapshot()))
    try:
        for color in ("#304050", "#506070", "#708090"):
            frame = QPixmap(640, 360)
            frame.fill(QColor(color))
            controller.model.frame_manager.add_frame(frame)
        capture.go_to_frame(2)
        selection = TimelineIntervalSelection(TimelineInterval(1, 2), selection_id="lab-context-range")
        controller.apply_timeline_selection_snapshot(TimelineSelectionSnapshot((selection,), selection))
        yield ex.settle()
        ex.check("Capture fixture exposes three frames and a selected interval", (3, 2, ((1, 2),)),
                 (capture.get_frame_count(), controller.model.get_current_frame_number(),
                  capture.get_selected_timeline_frame_ranges()),
                 matches=capture.get_frame_count() == 3 and controller.model.get_current_frame_number() == 2
                 and capture.get_selected_timeline_frame_ranges() == ((1, 2),))
        for index in range(55):
            x, y = 10 + (index % 11) * 50, 10 + (index // 11) * 50
            ex.scene.add("ordinary", (x, y, x + 35, y + 30), name=f"context_{index:02d}", publish=False)
        first = ex.scene.add("feature", (10, 280, 60, 310), name="context_feature_a", publish=False)
        second = ex.scene.add("feature", (80, 280, 130, 310), name="context_feature_b", publish=False)
        ex.scene.link(first, second)
        ex.scene.hide(second)
        yield ex.settle()
        names = lambda: {key: frame.name for key, frame in ex.canvas.elements_map.items()}
        before = names()
        expected = {
            "elements": len(before), "last_name": before[sorted(before)[-1]],
            "features": ["context_feature_a", "context_feature_b"], "edges": 1,
            "timeline_frames": 3, "current_frame": 2, "selected_frames": 2,
        }
        prior_events = {row["request_id"] for row in window.runtime.history_store.load_recent(limit=200)
                        if "request_id" in row}
        window = open_selector_agent_workspace(ex.selector)
        window.submit_task_text(
            "Прочитай данные текущего Canvas инструментами, ничего не меняй. Посчитай все рамки, "
            "включая скрытые, и узнай имя последней рамки в полном результате поиска с учётом всех страниц. "
            "Прочитай имена всех признаков, включая скрытые, и число связей. Для таймлайна этого Canvas "
            "узнай число кадров, текущий индекс кадра (с нуля) и число выделенных кадров. "
            "Для последнего числа обязательно прочитай выделение инструментом "
            "capture.summarize_timeline_selection; не выводи его из общего числа кадров. "
            'Ответь только JSON без markdown: {"elements":число,"last_name":"имя",'
            '"features":["имена по алфавиту"],"edges":число,"timeline_frames":число,'
            '"current_frame":число,"selected_frames":число}.')
        snapshots = [row for row in window.store.load_context_snapshots(limit=10) if row["reason"] == "user_message"]
        initial = snapshots[-1]["payload"]
        ex.check("Initial context contains origin and selection only", "Selector origin without bulk data", initial,
                 matches=initial.get("source") == "selector" and initial.get("competence") == "canvas"
                 and set(initial.get("metadata", {})) <= {"selected_element_ids", "subject_source",
                                                          "agent_workspace_origin"}
                 and not any(key in initial for key in ("elements", "features", "timeline", "images", "capture_state"))
                 and "context_feature" not in json.dumps(initial) and "context_00" not in json.dumps(initial))
        with ex.performance.measure("agent.context_to_answer"):
            yield ex.wait(lambda: not window.is_chat_busy(), "Agent finished reading Canvas and timeline", 240)
        messages = window.store.load_messages(limit=20)
        result = next(row for row in reversed(messages) if row["role"] == "assistant")
        timeline = next(row for row in reversed(window.store.load_timeline()) if row["kind"] == "agent_response")
        diagnostics = timeline["metadata"]["diagnostics"]
        ex.final_evidence["agent_diagnostics"] = diagnostics
        ex.check("Context task completed", "completed", result["metadata"].get("chat_result_status"),
                 matches=result["metadata"].get("chat_result_status") == "completed")
        answer = json.loads(result["content"].strip())
        ex.check("Model reports the actual Canvas and timeline state", expected, answer, matches=answer == expected)
        reads = [row for row in window.runtime.history_store.load_recent(limit=200)
                 if row.get("request_id") not in prior_events and row.get("event") == "action_apply"
                 and row.get("status") == "applied"]
        kinds = {row["action_kind"] for row in reads}
        required = {"canvas.query_elements", "canvas.read_query_page", "canvas.inspect_objects",
                    "capture.explain_state", "capture.summarize_timeline_selection"}
        ex.check("Model called the real Canvas and Capture owners", sorted(required), sorted(kinds),
                 matches=required <= kinds)
        pages = [row["output_payload"] for row in reads if row["action_kind"] == "canvas.read_query_page"]
        ex.check("Model inspected elements after the first page", True, [row.get("offset") for row in pages],
                 matches=any(row.get("offset", 0) >= 50 and row.get("displayed_count", 0) > 0 for row in pages))
        ex.check("Reads preserve objects and timeline", True, names() == before,
                 matches=names() == before and capture.get_frame_count() == 3
                 and controller.model.get_current_frame_number() == 2
                 and capture.get_timeline_selection_snapshot() == TimelineSelectionSnapshot((selection,), selection))
        if ex.parameters["backend"] == "codex":
            ex.check("Context was read through a native Codex turn", "thread and turn identity", diagnostics,
                     matches=bool(diagnostics.get("native_thread_id") and diagnostics.get("native_turn_id")))
        screenshot = ex.output / "agent-context.png"
        if not window.grab().save(str(screenshot)):
            raise RuntimeError("Could not capture Agent context evidence")
        ex.final_evidence.update(agent_screenshot=str(screenshot), answer=answer,
            tool_kinds=sorted(kinds), initial_context_is_lightweight=True,
            coverage="Selector origin → model tools → paginated elements/features/relations → attached Capture timeline; no images attached")
    finally:
        controller.clear_frames()
        controller.apply_timeline_selection_snapshot(previous_selection)
