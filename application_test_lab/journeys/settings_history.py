"""Real manual and model-free Agent commits, reviewed checkpoint restoration."""

from copy import deepcopy
import cProfile
import hashlib
import io
import json
import os
from pathlib import Path
import pstats
from time import perf_counter
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialogButtonBox, QInputDialog


MANUAL_KEY = "selector.canvas.cursor_hints_enabled"
AGENT_KEY = "selection.geometry.cursor_guides_enabled"


def preserve_settings_history_fixture(ex):
    """Capture before the shared Canvas fixture suspends voice annotation."""
    from settings_core.stores import get_nested
    from settings_modules.change_history import get_settings_history

    main = ex.context.application.main_window
    manager = main.settings_manager
    config = Path(os.environ["SCREPH_CONFIG_DIR"]).resolve()
    path = Path(manager.settings_path).resolve()
    history = get_settings_history(manager)
    if not path.is_relative_to(config) or not history.path.resolve().is_relative_to(config):
        raise AssertionError("History fixture requires managed isolated settings")
    values = deepcopy(manager.get_all_settings())
    content = path.read_bytes() if path.exists() else None
    history_content = history.path.read_bytes()
    digest = lambda target: hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
    ex.audit.watch("settings file contents", lambda: digest(path))
    ex.audit.watch("settings owner values", manager.get_all_settings)
    ex.audit.watch("settings history file contents", lambda: digest(history.path))

    def restore_settings():
        if manager.save_settings(values) is not True:
            raise AssertionError("Could not restore the isolated settings owner")
        main.notify_agent_settings_committed({MANUAL_KEY: get_nested(values, MANUAL_KEY),
                                             AGENT_KEY: get_nested(values, AGENT_KEY)})
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(content)

    # Scene restoration precedes this stack. All fixture owner writes must
    # finish before the exact pre-run SQLite contents are restored.
    ex.defer(history.path.write_bytes, history_content)
    ex.defer(restore_settings)


def settings_history(ex):
    from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
    from ai_agent.chat.session_runtime import proposed_action_from_payload
    from ai_agent.chat.tool_session import AgentToolSession
    from ai_agent.contracts import ActionStatus
    from ai_agent.ui.selector_integration import open_selector_agent_workspace
    from gui.agent_setting_bindings import control_target
    from gui.agent_settings_navigation import open_registered_page
    from settings_core.stores import get_nested

    profile_enabled = ex.parameters.get("profile_history", False)
    measurements = []
    ex.final_evidence["settings_history_operations"] = measurements
    ex.final_evidence["settings_history_profile_scope"] = (
        "Synchronous actual UI/owner callback only; cProfile overhead included. "
        "20 ms heartbeat spans that callback and 80 ms settling; profiler export excluded.")

    def operation(label, callback):
        """Use the existing CV-open profiling pattern for one bounded UI call."""
        samples, last_tick = [], [perf_counter()]
        heartbeat = QTimer(ex)
        heartbeat.setInterval(20)
        def tick():
            now = perf_counter()
            samples.append((now - last_tick[0]) * 1000)
            last_tick[0] = now
        heartbeat.timeout.connect(tick)
        ex.defer(heartbeat.stop)
        heartbeat.start()
        profiler = cProfile.Profile() if profile_enabled else None
        started = perf_counter()
        if profiler is not None:
            profiler.enable()
        try:
            result = callback()
        finally:
            if profiler is not None:
                profiler.disable()
        elapsed_ms = (perf_counter() - started) * 1000
        yield ex.settle(.08)
        heartbeat.stop()
        row = {"operation": label, "wall_ms": round(elapsed_ms, 3),
               "heartbeat_interval_ms": 20, "heartbeat_count": len(samples),
               "max_gui_gap_ms": round(max(samples, default=0), 3),
               "max_gui_lateness_ms": round(max(0, max(samples, default=0) - 20), 3),
               "profile_enabled": profile_enabled}
        if profiler is not None:
            profile_path = ex.output / (label + ".prof")
            profiler.dump_stats(str(profile_path))
            stream = io.StringIO()
            pstats.Stats(profiler, stream=stream).strip_dirs().sort_stats("cumulative").print_stats(40)
            text_path = ex.output / (label + "-profile.txt")
            text_path.write_text(stream.getvalue(), encoding="utf-8")
            row.update(profile_path=str(profile_path), profile_summary_path=str(text_path))
        measurements.append(row)
        return result

    main = ex.context.application.main_window
    manager = ex.selector.settings_manager
    config = Path(os.environ["SCREPH_CONFIG_DIR"]).resolve()
    settings_path = Path(manager.settings_path).resolve()
    ex.check("Real Settings owner belongs to the managed isolated configuration", True,
             main.settings_manager is manager and settings_path.is_relative_to(config),
             matches=main.settings_manager is manager and settings_path.is_relative_to(config))
    original_page, original_visible = main.pages.currentIndex(), main.isVisible()
    ex.defer(main.setVisible, original_visible)
    ex.defer(main._select_page_index, original_page)
    yield from operation("disable-agent", lambda: ex.preserve_setting("ai_agent.enabled", False))
    dialog = yield from operation("open-history", main.open_settings_history)
    ex.defer(dialog.close)
    history = dialog.service.history
    ex.check("History is available with Agent disabled and stored inside isolated config", True,
             dialog.isVisible(), matches=dialog.isVisible() and not manager.get_setting("ai_agent.enabled")
             and history.path.resolve().is_relative_to(config))

    # Create a named checkpoint using the real dialog's naming and OK controls.
    dialog.create_button.click()
    yield ex.wait(lambda: bool(dialog.findChildren(QInputDialog)), "Checkpoint name dialog opens", 5)
    name_dialog = dialog.findChildren(QInputDialog)[0]
    checkpoint_name = "Test Lab settings baseline " + uuid4().hex[:8]
    name_dialog.setTextValue(checkpoint_name)
    buttons = name_dialog.findChild(QDialogButtonBox)
    yield from operation("create-checkpoint", buttons.button(QDialogButtonBox.StandardButton.Ok).click)
    yield ex.wait(lambda: any(row["name"] == checkpoint_name for row in dialog.service.list_checkpoints()),
                  "Named checkpoint is persisted from the real UI", 5)
    checkpoint = next(row for row in dialog.service.list_checkpoints() if row["name"] == checkpoint_name)

    main.show()
    open_registered_page(main, "selector_settings_widget")
    page = main.selector_settings_widget
    page.tab_widget.setCurrentWidget(page.selection_tab)
    manual_control = control_target(main, MANUAL_KEY)
    agent_control = control_target(main, AGENT_KEY)
    baseline_a, baseline_b = manager.get_setting(MANUAL_KEY), manager.get_setting(AGENT_KEY)
    ex.check("Ordinary user controls match their owner baselines", [baseline_a, baseline_b],
             [manual_control.isChecked(), agent_control.isChecked()],
             matches=(manual_control.isChecked(), agent_control.isChecked()) == (baseline_a, baseline_b))
    yield from operation("manual-commit", manual_control.click)
    disk = lambda key: get_nested(json.loads(settings_path.read_text(encoding="utf-8")), key)
    yield ex.wait(lambda: manager.get_setting(MANUAL_KEY) == (not baseline_a)
                  and disk(MANUAL_KEY) == (not baseline_a), "Manual checkbox persists through its normal owner", 5)
    ex.check("Manual setting reaches the actual Canvas", not baseline_a,
             ex.selector.canvas_view.cursor_hints_enabled,
             matches=ex.selector.canvas_view.cursor_hints_enabled == (not baseline_a))
    manual_groups = [row for row in history.list_changes(actor="user")
                     if any(change["key"] == MANUAL_KEY for change in row["changes"])]
    ex.check("Ordinary manual commit appears in persisted user history", True, bool(manual_groups),
             matches=bool(manual_groups) and manual_groups[0]["persisted"] is True)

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
    request = AgentChatRequest(request_id="lab-history-" + uuid4().hex,
                              session_id=window.store.session_id, text="Review one preference")
    window._task_state.begin(request, {"context_payload": window._context_payload()})
    tools = AgentToolSession(window.runtime, request, window.context)
    ex.defer(tools.cancel)
    switched = tools.invoke("agent.use_competence", {"competence": "settings_dependencies"})
    if switched.payload.get("status") != "applied":
        raise AssertionError(repr(switched.payload))
    read = tools.invoke("settings.read_value", {"key": AGENT_KEY}).payload["output"]
    patch = {"key": AGENT_KEY, "value": not baseline_b, "expected_revision": read["revision"]}
    proposals = []
    for _ in range(2):
        proposal = tools.invoke("settings.set_non_secret_value", patch)
        if proposal.payload.get("status") != "preview":
            raise AssertionError(repr(proposal.payload))
        proposals.extend(proposal.proposed_actions)
    window._task_state.observe(AgentChatResult(request_id=request.request_id,
        session_id=request.session_id, status="completed", proposed_actions=tuple(proposals),
        diagnostics={"code": "agent.tool_action_prepared"}))
    records = window._append_proposed_action_records(
        proposed_actions=tuple(proposed_action_from_payload(item) for item in proposals),
        context_payload=window._context_payload(), agent_message={})
    ex.check("Agent preview leaves the second preference unchanged", baseline_b, disk(AGENT_KEY),
             matches=manager.get_setting(AGENT_KEY) == baseline_b and disk(AGENT_KEY) == baseline_b)
    applied = yield from operation("agent-approve", lambda: window._approve_action_record(records[0]))
    ex.check("Real approval persists the Agent preference and projects its actual form", not baseline_b,
             disk(AGENT_KEY), matches=applied.status is ActionStatus.APPLIED
             and applied.output_payload.get("persisted") is True
             and manager.get_setting(AGENT_KEY) == (not baseline_b)
             and disk(AGENT_KEY) == (not baseline_b) and agent_control.isChecked() == (not baseline_b))
    yield ex.wait(lambda: not window._action_presentation.active, "Approved receipt presentation finishes", 7)
    # The second proposal stays pending, preventing native model continuation.
    window.stop_task()
    window.close()
    ex.check("Stop revokes the remaining proposal without native inference", "cancelled, idle",
             window._task_state.phase, matches=window._task_state.phase == "cancelled" and not window.is_chat_busy())

    dialog.show()
    dialog.refresh_button.click()
    groups_by_actor = {}
    for actor in ("all", "agent", "user"):
        dialog.actor_filter.setCurrentIndex(dialog.actor_filter.findData(actor))
        groups_by_actor[actor] = deepcopy(dialog._groups)
        ex.check("History filter " + actor + " renders its actual grouped diff", len(dialog._groups),
                 dialog.history_tree.topLevelItemCount(),
                 matches=dialog.history_tree.topLevelItemCount() == len(dialog._groups)
                 and bool(dialog._groups) and all(actor == "all" or row["actor"] == actor for row in dialog._groups))
    agent_groups = [row for row in groups_by_actor["agent"]
                    if any(change["key"] == AGENT_KEY for change in row["changes"])]
    ex.check("Agent commit has one authoritative persisted settings group", 1, len(agent_groups),
             matches=len(agent_groups) == 1 and agent_groups[0]["persisted"] is True)
    dialog.history_tree.setCurrentItem(dialog.history_tree.topLevelItem(0))
    ex.check("Selected group exposes the exact diff", True, bool(dialog.details.toPlainText()),
             matches=bool(dialog.details.toPlainText()))

    # Keep the Agent filter selected: restoring still reviews all checkpoint settings.
    dialog.actor_filter.setCurrentIndex(dialog.actor_filter.findData("agent"))
    for index in range(dialog.checkpoints_list.count()):
        item = dialog.checkpoints_list.item(index)
        if item.data(Qt.ItemDataRole.UserRole) == checkpoint["id"]:
            dialog.checkpoints_list.setCurrentItem(item)
            break
    yield from operation("restore-preview", dialog.restore_button.click)
    yield ex.wait(lambda: dialog.restore_dialog is not None and dialog.restore_dialog.isVisible(),
                  "Restore opens the real reviewed diff", 5)
    preview_dialog = dialog.restore_dialog
    preview = deepcopy(preview_dialog.preview)
    changed = {item["key"] for item in preview["changes"]}
    ex.check("Restore preview includes manual and Agent changes despite Agent history filter", [MANUAL_KEY, AGENT_KEY],
             sorted(changed), matches={MANUAL_KEY, AGENT_KEY}.issubset(changed)
             and preview_dialog.confirm_button.isEnabled())
    ex.check("Preview alone leaves both persisted preferences unchanged", [not baseline_a, not baseline_b],
             [disk(MANUAL_KEY), disk(AGENT_KEY)],
             matches=(disk(MANUAL_KEY), disk(AGENT_KEY)) == (not baseline_a, not baseline_b))
    yield from operation("restore-confirm", preview_dialog.confirm_button.click)
    yield ex.wait(lambda: dialog.restore_dialog is None, "Explicit restore confirmation completes", 8)
    ex.check("Restore reaches disk, owner, forms and live Canvas", [baseline_a, baseline_b],
             [disk(MANUAL_KEY), disk(AGENT_KEY)],
             matches=(disk(MANUAL_KEY), disk(AGENT_KEY)) == (baseline_a, baseline_b)
             and manual_control.isChecked() == baseline_a and agent_control.isChecked() == baseline_b
             and ex.selector.canvas_view.cursor_hints_enabled == baseline_a
             and not manager.is_dirty())
    restore_groups = [row for row in history.list_changes(actor="user")
                      if any(change["key"] == MANUAL_KEY and change["after"] == baseline_a
                             for change in row["changes"])]
    ex.check("Confirmed restore adds a persisted user history group", True, bool(restore_groups),
             matches=bool(restore_groups) and restore_groups[0]["persisted"] is True)
    dialog.actor_filter.setCurrentIndex(dialog.actor_filter.findData("all"))
    dialog.refresh_button.click()
    dialog.show()
    dialog.raise_()
    yield ex.settle(.15)
    if ex.parameters.get("screenshots", True):
        screenshot = ex.output / "settings-history-restored.png"
        if not dialog.grab().save(str(screenshot)):
            raise AssertionError("Cannot capture the real settings history dialog")
        ex.final_evidence["settings_history_screenshot"] = str(screenshot)
    ex.final_evidence.update(settings_history={"checkpoint_id": checkpoint["id"],
        "manual_key": MANUAL_KEY, "agent_key": AGENT_KEY, "manual_groups": manual_groups,
        "agent_groups": agent_groups, "restore_groups": restore_groups,
        "preview_changes": preview["changes"], "model_requests": 0,
        "restored_values": {MANUAL_KEY: baseline_a, AGENT_KEY: baseline_b}}, model_requests=0)
    timing_path = ex.output / "settings-history-operation-timings.json"
    timing_path.write_text(json.dumps(measurements, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence["settings_history_timings_path"] = str(timing_path)
