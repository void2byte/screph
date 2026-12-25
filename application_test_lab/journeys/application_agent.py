"""Finite, model-free qualification of the actual application Agent owners."""

import json
import os
import hashlib
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QPoint, Qt


SCENARIO_ID = "agent.application-settings"
SETTING_KEY = "selector.canvas.cursor_hints_enabled"
INPUT_SETTING_KEY = "INPUT_EMULATION.typing_speed"
CAPTURE_SETTING_KEY = "capture.fps"


def application_agent(ex):
    from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
    from ai_agent.chat.session_runtime import proposed_action_from_payload
    from ai_agent.chat.tool_session import AgentToolSession
    from ai_agent.contracts import ActionRequest, ActionStatus
    from ai_agent.ui.selector_integration import open_selector_agent_workspace
    from gui.agent_setting_bindings import control_target
    from settings_core.stores import get_nested
    from ui_common.highlight_overlay import visible_widget_global_rect

    main = ex.context.application.main_window
    settings = ex.selector.settings_manager
    config_root = Path(os.environ["SCREPH_CONFIG_DIR"]).resolve()
    settings_path = Path(settings.settings_path).resolve()
    ex.check("Real Settings and Selector share the isolated settings owner", "same owner in config root",
             str(settings_path), matches=main.settings_manager is settings and settings_path.is_relative_to(config_root))
    baseline = settings.get_setting(SETTING_KEY, True)
    ex.check("The selected setting is a primitive boolean", "bool", type(baseline).__name__,
             matches=type(baseline) is bool)
    # Register notification before preservation so cleanup restores the store
    # first, then projects that restored value through the real UI owner.
    ex.defer(main.notify_agent_settings_committed, {SETTING_KEY: baseline})
    ex.preserve_setting(SETTING_KEY, baseline)
    ex.preserve_setting("ai_agent.enabled", True)
    ex.preserve_setting("ai_agent.action_display_mode", "full")
    main_visible, main_page = main.isVisible(), main.pages.currentIndex()
    ex.defer(main.setVisible, main_visible)
    ex.defer(main._select_page_index, main_page)
    window = open_selector_agent_workspace(ex.selector)
    ex.defer(window.close)
    yield ex.wait(lambda: not window.is_chat_busy(), "Agent workspace is idle", 15)
    previous = window.store.session_id
    window.views.history_panel.new_button.click()
    yield ex.wait(lambda: previous != window.store.session_id and not window.is_chat_busy(),
                  "Real Agent creates an isolated conversation without inference", 10)
    controller, presenter = window._action_presentation, window._action_presentation.presenter
    ex.defer(window.stop_task)

    def turn():
        request = AgentChatRequest(request_id="lab-application-" + uuid4().hex,
                                  session_id=window.store.session_id, text="Application owner qualification")
        window._task_state.begin(request, {"context_payload": window._context_payload()})
        tools = AgentToolSession(window.runtime, request, window.context)
        ex.defer(tools.cancel)
        return request, tools

    def invoke(tools, competence, kind, arguments):
        switched = tools.invoke("agent.use_competence", {"competence": competence})
        if switched.payload.get("status") != "applied":
            raise AssertionError("Competence is unavailable: " + repr(switched.payload))
        execution = tools.invoke(kind, arguments)
        if execution.payload.get("status") not in {"applied", "preview"}:
            raise AssertionError("Application tool failed: " + repr(execution.payload))
        return execution

    def records(request, proposals):
        # Keep a second real proposal pending during approval. The existing
        # task owner therefore never schedules an inference continuation.
        if len(proposals) < 2:
            raise AssertionError("Model-free approval requires a pending sibling")
        window._task_state.observe(AgentChatResult(request_id=request.request_id,
            session_id=request.session_id, status="completed", proposed_actions=tuple(proposals),
            diagnostics={"code": "agent.tool_action_prepared"}))
        return window._append_proposed_action_records(
            proposed_actions=tuple(proposed_action_from_payload(p) for p in proposals),
            context_payload=window._context_payload(), agent_message={})

    request, tools = turn()
    surfaces = invoke(tools, "application", "application.list_surfaces", {}).payload["output"]["surfaces"]
    refs = {surface["kind"]: surface["surface_ref"] for surface in surfaces}
    ex.check("AgentToolSession discovers the real cross-window owners", ["settings", "selector"],
             sorted(refs), matches={"settings", "selector"}.issubset(refs))
    page = main._page_index_for_attr("selector_settings_widget")
    proposals = []
    for competence, kind, arguments in (
        ("application", "application.open_surface", {"surface_ref": refs["settings"]}),
        ("settings_dependencies", "settings.open_page", {"page": page}),
        ("application", "application.open_surface", {"surface_ref": refs["selector"]}),
    ):
        proposals.extend(invoke(tools, competence, kind, arguments).proposed_actions)
    navigation = records(request, proposals)
    first = window._approve_action_record(navigation[0])
    ex.check("Confirmed window navigation shows the real Settings window", "applied, visible",
             getattr(first.status, "value", ""), matches=first.status is ActionStatus.APPLIED and main.isVisible())
    yield ex.wait(lambda: not controller.active, "Window navigation feedback finishes", 7)
    opened = window._approve_action_record(navigation[1])
    ex.check("Confirmed settings navigation mounts the real Selector page", page, main.pages.currentIndex(),
             matches=opened.status is ActionStatus.APPLIED and main.pages.currentIndex() == page)
    yield ex.wait(lambda: control_target(main, SETTING_KEY) is not None and not controller.active,
                  "The actual setting binding is mounted", 7)
    target = control_target(main, SETTING_KEY)
    main.selector_settings_widget.tab_widget.setCurrentWidget(main.selector_settings_widget.selection_tab)
    window.stop_task()

    cues, errors, steps = [], [], []
    receipt_key, cue_enabled = SETTING_KEY, True
    def settled(index, step):
        if not cue_enabled:
            return
        try:
            if step.resolve() is not target:
                raise AssertionError("Settings receipt did not resolve its actual owner control")
            rect = visible_widget_global_rect(target, main).translated(-main.mapToGlobal(QPoint()))
            caption, cursor = presenter.caption, presenter.cursor
            if (rect.isEmpty() or caption is None or cursor is None or not caption.isVisible()
                    or not cursor.isVisible() or cursor.target_rect != rect or not step.is_current()
                    or not cursor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    or not caption.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)):
                raise AssertionError("Settings receipt highlight is not current and visible")
            names = {SETTING_KEY: "settings-agent-receipt.png", INPUT_SETTING_KEY: "input-agent-receipt.png",
                     CAPTURE_SETTING_KEY: "capture-agent-receipt.png"}
            path = ex.output / names[receipt_key]
            if not main.grab().save(str(path)):
                raise AssertionError("Cannot capture the real settings receipt")
            value = (target.isChecked() if hasattr(target, "isChecked") else
                     target.value()/10 if receipt_key == INPUT_SETTING_KEY else target.value())
            cues.append({"key": receipt_key, "text": step.text, "target_rect": list(rect.getRect()),
                         "checked": value if type(value) is bool else None, "value": value,
                         "screenshot": str(path)})
            steps.append(step)
        except Exception as error:
            errors.append(str(error))
    presenter.step_settled.connect(settled)
    ex.defer(presenter.step_settled.disconnect, settled)

    request, tools = turn()
    listing = invoke(tools, "settings_dependencies", "settings.list_values", {"query": SETTING_KEY}).payload["output"]
    read = invoke(tools, "settings_dependencies", "settings.read_value", {"key": SETTING_KEY}).payload["output"]
    ex.check("Allowlisted settings list/read supply the real value and revision", baseline, read["value"],
             matches=read["value"] == baseline and bool(read["revision"])
                     and any(item["key"] == SETTING_KEY for item in listing["settings"]))
    patch = {"key": SETTING_KEY, "value": not baseline, "expected_revision": read["revision"]}
    proposals = tuple(invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions
                      + invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions)
    pending = records(request, proposals)
    ex.check("Preview has no settings mutation or visual cue", baseline, settings.get_setting(SETTING_KEY),
             matches=settings.get_setting(SETTING_KEY) == baseline and not cues and not controller.active)
    applied = window._approve_action_record(pending[0])
    disk = lambda: get_nested(json.loads(settings_path.read_text(encoding="utf-8")), SETTING_KEY)
    actual = lambda: (settings.get_setting(SETTING_KEY), target.isChecked(), ex.selector.canvas_view.cursor_hints_enabled, disk())
    ex.check("Confirmed owner mutation persists once and reaches the live UI and Canvas", [not baseline]*4,
             list(actual()), matches=applied.status is ActionStatus.APPLIED and actual() == (not baseline,)*4
             and applied.output_payload.get("persisted") is True)
    yield ex.wait(lambda: bool(cues) or bool(errors), "Applied settings receipt reaches its actual checkbox", 7)
    ex.check("Cross-window receipt is visible on the real owner field", "actual checkbox, caption and cursor",
             {"cues": cues, "errors": errors}, matches=bool(cues) and not errors and cues[-1]["checked"] is not baseline)
    old_step = steps[-1]
    window.stop_task()
    ex.check("Stop removes the current visuals while preserving the applied setting", [not baseline]*4,
             list(actual()), matches=actual() == (not baseline,)*4 and not controller.active
                     and presenter.caption is None and presenter.cursor is None and not old_step.is_current())
    yield ex.settle(.4)
    ex.check("Stop emits no late receipt and cancels pending task authority", "cancelled, one cue",
             {"phase": window._task_state.phase, "cue_count": len(cues)},
             matches=window._task_state.phase == "cancelled" and len(cues) == 1 and not window.is_chat_busy())

    # A fresh, current revision distinguishes token revocation from stale CAS.
    request, tools = turn()
    read = invoke(tools, "settings_dependencies", "settings.read_value", {"key": SETTING_KEY}).payload["output"]
    patch = {"key": SETTING_KEY, "value": baseline, "expected_revision": read["revision"]}
    proposals = tuple(invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions
                      + invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions)
    records(request, proposals)
    window.stop_task()
    revoked = window.runtime.apply_action(ActionRequest(kind=proposals[0]["kind"], input_payload=patch,
        context=window.context, request_id=proposals[0]["action_id"], confirmed=True,
        preview_token=proposals[0]["preview_token"]))
    ex.check("Stop revokes even a preview whose settings revision remains current", "blocked preview_stale",
             {"status": revoked.status.value, "error_code": revoked.error_code},
             matches=revoked.status is ActionStatus.BLOCKED and revoked.error_code.endswith("preview_stale")
                     and actual() == (not baseline,)*4)
    settings.set_setting(SETTING_KEY, baseline)
    main.notify_agent_settings_committed({SETTING_KEY: baseline})
    ex.check("The isolated store, actual checkbox and Canvas are restored", [baseline]*4, list(actual()),
             matches=actual() == (baseline,)*4)
    ex.final_evidence.update(settings={"key": SETTING_KEY, "before": baseline, "after": not baseline,
                                     "restored": baseline, "settings_path": str(settings_path)},
                             application_surfaces=sorted(refs), cues=cues, model_requests=0,
                             revocation_code=revoked.error_code)

    # Local Input settings retain their own store; opening the real page uses
    # its normal monitor discovery, never its input/connect/firmware controls.
    from screph_input import settings as input_owner
    from screph_input.input_devices.wrapper import input_emulator
    from settings_modules.agent_settings import value_revision
    input_path = input_owner.settings_file_path().resolve()
    ex.check("Input settings use the module's distinct isolated local store", "local path in config root",
             str(input_path), matches=input_path.is_relative_to(config_root) and input_path != settings_path)
    input_bytes = input_path.read_bytes() if input_path.exists() else None
    input_original = input_owner.load_input_emulation_settings(allow_missing=True)
    input_before = input_original["typing_speed"]

    def local_signature():
        content = input_path.read_bytes() if input_path.exists() else None
        return {"exists": content is not None,
                "sha256": hashlib.sha256(content).hexdigest() if content is not None else None}

    original_signature = local_signature()
    ex.audit.watch("input_local_store_exact_bytes", local_signature)
    ex.audit.watch("input_local_owner_values", lambda: value_revision(input_owner.load_input_emulation_settings(allow_missing=True)))

    def restore_input():
        # This raw-byte restoration is confined to the Lab's isolated owner
        # path. Production mutations still use the validated owner service.
        with input_owner._settings_write_lock():
            if input_bytes is None:
                input_path.unlink(missing_ok=True)
            else:
                temporary = input_path.with_suffix(input_path.suffix + ".journey-restore")
                try:
                    temporary.write_bytes(input_bytes)
                    os.replace(temporary, input_path)
                finally:
                    temporary.unlink(missing_ok=True)
        main.notify_agent_settings_committed({INPUT_SETTING_KEY: input_before})
    ex.defer(restore_input)

    cue_enabled = False
    request, tools = turn()
    input_page_index = main._page_index_for_attr("input_emulation_tab")
    proposals = (invoke(tools, "settings_dependencies", "settings.open_page", {"page": input_page_index}).proposed_actions
                 + invoke(tools, "application", "application.open_surface", {"surface_ref": refs["selector"]}).proposed_actions)
    navigation = records(request, proposals)
    opened = window._approve_action_record(navigation[0])
    ex.check("Confirmed navigation creates the real Input settings page", input_page_index, main.pages.currentIndex(),
             matches=opened.status is ActionStatus.APPLIED and main.pages.currentIndex() == input_page_index)
    yield ex.wait(lambda: control_target(main, INPUT_SETTING_KEY) is not None and not controller.active,
                  "The actual Input typing slider binding is mounted", 7)
    window.stop_task()
    target = control_target(main, INPUT_SETTING_KEY)
    input_page = main.input_emulation_tab
    ex.check("Input binding resolves the real scaled slider", input_before, target.value()/10,
             matches=target is input_page.typing_slider and target.value()/10 == input_before)
    runtime_values = lambda: {"mode": input_emulator.current_connection_mode(),
                              "typing_factor": input_emulator.get_typing_speed_factor()}
    runtime_before = runtime_values()
    ex.audit.watch("input_runtime_preferences", runtime_values)
    ex.audit.watch("input_page_typing_draft", lambda: input_page._loaded_input_settings["typing_speed"])
    ex.audit.watch("input_page_typing_slider", lambda target=target: target.value()/10)
    receipt_key, cue_enabled = INPUT_SETTING_KEY, True
    request, tools = turn()
    listing = invoke(tools, "settings_dependencies", "settings.list_values", {"query": INPUT_SETTING_KEY}).payload["output"]
    read = invoke(tools, "settings_dependencies", "settings.read_value", {"key": INPUT_SETTING_KEY}).payload["output"]
    ex.check("AgentToolSession reads local Input value and next-operation boundary", input_before, read["value"],
             matches=read["value"] == input_before and read["store"] == "input_emulation"
                     and read["apply_boundary"] == "next_input_operation"
                     and any(item["key"] == INPUT_SETTING_KEY for item in listing["settings"]))
    input_after = 1.5 if input_before != 1.5 else 1.6
    patch = {"key": INPUT_SETTING_KEY, "value": input_after, "expected_revision": read["revision"]}
    proposals = (invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions
                 + invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions)
    pending = records(request, proposals)
    cue_count = len(cues)
    ex.check("Local Input preview preserves the original file and runtime", original_signature, local_signature(),
             matches=local_signature() == original_signature and runtime_values() == runtime_before
                     and target.value()/10 == input_before and len(cues) == cue_count)
    applied = window._approve_action_record(pending[0])
    input_actual = lambda: (input_owner.load_input_emulation_settings(allow_missing=True)["typing_speed"],
                           target.value()/10, input_page._loaded_input_settings["typing_speed"],
                           get_nested(json.loads(input_path.read_text(encoding="utf-8")), INPUT_SETTING_KEY))
    ex.check("Approved Input setting reaches the local disk and real slider without input execution", [input_after]*4,
             {"values": list(input_actual()), "label": input_page.typing_value_label.text(), "runtime": runtime_values()},
             matches=applied.status is ActionStatus.APPLIED and input_actual() == (input_after,)*4
                     and input_page.typing_value_label.text() == f"{input_after:.1f}"
                     and applied.output_payload.get("persisted") is True
                     and runtime_values() == runtime_before and "INPUT_EMULATION" not in settings.settings)
    yield ex.wait(lambda: len(cues) > cue_count or bool(errors), "The Input receipt highlights the actual slider", 7)
    ex.check("Local Input receipt is visible on the actual owner slider", input_after, cues[-1],
             matches=not errors and len(cues) == cue_count+1
                     and cues[-1]["key"] == INPUT_SETTING_KEY and cues[-1]["value"] == input_after)
    input_step = steps[-1]
    window.stop_task()
    ex.check("Stop removes Input visuals and preserves the confirmed local mutation", input_after, list(input_actual()),
             matches=input_actual() == (input_after,)*4 and not controller.active
                     and presenter.caption is None and presenter.cursor is None and not input_step.is_current())
    stale = window.runtime.preview_action(ActionRequest(kind="settings.set_non_secret_value", input_payload=patch,
                                                        context=window.context))
    ex.check("The prior local Input revision cannot overwrite the new store", "blocked revision_stale",
             {"status": stale.status.value, "error_code": stale.error_code},
             matches=stale.status is ActionStatus.BLOCKED and stale.error_code.endswith("revision_stale")
                     and input_actual() == (input_after,)*4)
    request, tools = turn()
    fresh = invoke(tools, "settings_dependencies", "settings.read_value", {"key": INPUT_SETTING_KEY}).payload["output"]
    restore_patch = {"key": INPUT_SETTING_KEY, "value": input_before, "expected_revision": fresh["revision"]}
    proposals = (invoke(tools, "settings_dependencies", "settings.set_non_secret_value", restore_patch).proposed_actions
                 + invoke(tools, "settings_dependencies", "settings.set_non_secret_value", restore_patch).proposed_actions)
    records(request, proposals)
    window.stop_task()
    input_revoked = window.runtime.apply_action(ActionRequest(kind=proposals[0]["kind"], input_payload=restore_patch,
        context=window.context, request_id=proposals[0]["action_id"], confirmed=True,
        preview_token=proposals[0]["preview_token"]))
    ex.check("Stop revokes a current-revision local Input preview", "blocked preview_stale",
             {"status": input_revoked.status.value, "error_code": input_revoked.error_code},
             matches=input_revoked.status is ActionStatus.BLOCKED and input_revoked.error_code.endswith("preview_stale")
                     and input_actual() == (input_after,)*4)
    restore_input()
    ex.check("Exact local Input file existence/bytes, defaults, UI and runtime are restored", original_signature,
             {"store": local_signature(), "slider": target.value()/10, "runtime": runtime_values()},
             matches=local_signature() == original_signature
                     and input_owner.load_input_emulation_settings(allow_missing=True) == input_original
                     and target.value()/10 == input_before and input_page._loaded_input_settings["typing_speed"] == input_before
                     and runtime_values() == runtime_before)
    ex.final_evidence["input_settings"] = {"key": INPUT_SETTING_KEY, "before": input_before, "after": input_after,
        "restored": input_before, "store": str(input_path), "original_store": original_signature,
        "restored_store": local_signature(), "runtime_before": runtime_before, "runtime_after": runtime_values(),
        "apply_boundary": fresh["apply_boundary"], "stale_code": stale.error_code,
        "revocation_code": input_revoked.error_code}

    # Capture owns a cached runtime model, separate from SettingsManager and
    # the loaded CV settings editor. Qualify its normal owner notifications.
    capture = ex.selector.screen_capture_widget
    capture_model = capture.controller.model.capture_settings
    capture_before = settings.get_setting(CAPTURE_SETTING_KEY)
    ex.check("Capture begins idle with the same cached and stored FPS", capture_before, capture_model.fps,
             matches=capture_model.fps == capture_before and not capture.is_recording())
    ex.defer(main.notify_agent_settings_committed, {CAPTURE_SETTING_KEY: capture_before})
    ex.preserve_setting(CAPTURE_SETTING_KEY, capture_before)
    ex.audit.watch("capture_owner_fps", lambda: capture_model.fps)
    ex.audit.watch("capture_recording_state", capture.is_recording)
    cue_enabled = False
    request, tools = turn()
    cv_page_index = main._page_index_for_attr("cv_settings_tab")
    proposals = (invoke(tools, "settings_dependencies", "settings.open_page", {"page": cv_page_index}).proposed_actions
                 + invoke(tools, "application", "application.open_surface", {"surface_ref": refs["selector"]}).proposed_actions)
    navigation = records(request, proposals)
    opened = window._approve_action_record(navigation[0])
    ex.check("Ordinary Agent navigation loads the actual CV settings owner", cv_page_index, main.pages.currentIndex(),
             matches=opened.status is ActionStatus.APPLIED and main.pages.currentIndex() == cv_page_index)
    main.cv_settings_tab.select_settings_subpage("capture_settings_tab")
    yield ex.wait(lambda: control_target(main, CAPTURE_SETTING_KEY) is not None and not controller.active,
                  "The actual Capture settings editor is mounted", 10)
    window.stop_task()
    editor = main.cv_settings_tab.capture_settings_tab.editor
    target = control_target(main, CAPTURE_SETTING_KEY)
    ex.check("Capture receipt target is the real editor FPS control", capture_before, target.value(),
             matches=target is editor.fps_spin and target.value() == capture_before
                     and editor.capture_settings.fps == capture_before)
    ex.audit.watch("capture_editor_fps", lambda: editor.fps_spin.value())
    ex.audit.watch("capture_source_draft", editor.source_path_edit.text)
    fps_signals, recording_starts = [], []
    fps_notice = fps_signals.append
    capture_model.fps_changed.connect(fps_notice)
    recording_notice = lambda: recording_starts.append(True)
    # Retain and disconnect the exact callback at journey cleanup.
    capture.recording_started.connect(recording_notice)
    ex.defer(capture_model.fps_changed.disconnect, fps_notice)
    ex.defer(capture.recording_started.disconnect, recording_notice)
    receipt_key, cue_enabled = CAPTURE_SETTING_KEY, True
    request, tools = turn()
    read = invoke(tools, "settings_dependencies", "settings.read_value", {"key": CAPTURE_SETTING_KEY}).payload["output"]
    capture_after = 8 if capture_before != 8 else 9
    patch = {"key": CAPTURE_SETTING_KEY, "value": capture_after, "expected_revision": read["revision"]}
    proposals = (invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions
                 + invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions)
    pending = records(request, proposals)
    cue_count = len(cues)
    capture_disk = lambda: get_nested(json.loads(settings_path.read_text(encoding="utf-8")), CAPTURE_SETTING_KEY)
    capture_actual = lambda: (settings.get_setting(CAPTURE_SETTING_KEY), capture_disk(), capture_model.fps,
                              editor.capture_settings.fps, editor.fps_spin.value())
    ex.check("Capture preview does not update the cached model or start recording", [capture_before]*5,
             list(capture_actual()), matches=capture_actual() == (capture_before,)*5 and not fps_signals
                     and not capture.is_recording() and not recording_starts and len(cues) == cue_count)
    applied = window._approve_action_record(pending[0])
    ex.check("Approved Capture FPS reaches disk, real cached owner and loaded editor", [capture_after]*5,
             {"values": list(capture_actual()), "fps_signals": list(fps_signals), "recording_starts": list(recording_starts)},
             matches=applied.status is ActionStatus.APPLIED and applied.output_payload.get("persisted") is True
                     and CAPTURE_SETTING_KEY in applied.output_payload.get("application", {}).get("verified_live_keys", ())
                     and capture_actual() == (capture_after,)*5 and fps_signals == [capture_after]
                     and not capture.is_recording() and not recording_starts)
    yield ex.wait(lambda: len(cues) > cue_count or bool(errors), "Capture receipt reveals its real FPS field", 7)
    ex.check("Capture receipt highlights the actual FPS field without recording", capture_after, cues[-1],
             matches=not errors and len(cues) == cue_count+1 and cues[-1]["key"] == CAPTURE_SETTING_KEY
                     and cues[-1]["value"] == capture_after and not recording_starts)
    capture_step = steps[-1]
    window.stop_task()
    ex.check("Stop removes Capture receipt and retains the committed idle owner state", capture_after,
             list(capture_actual()), matches=capture_actual() == (capture_after,)*5 and not controller.active
                     and presenter.cursor is None and presenter.caption is None and not capture_step.is_current()
                     and not capture.is_recording() and not recording_starts)
    settings.set_setting(CAPTURE_SETTING_KEY, capture_before)
    main.notify_agent_settings_committed({CAPTURE_SETTING_KEY: capture_before})
    ex.check("Original Capture FPS is restored in every owner and disk without recording", [capture_before]*5,
             list(capture_actual()), matches=capture_actual() == (capture_before,)*5
                     and fps_signals == [capture_after, capture_before] and not recording_starts)
    ex.final_evidence["capture_settings"] = {"key": CAPTURE_SETTING_KEY, "before": capture_before,
        "after": capture_after, "restored": capture_before, "fps_signals": list(fps_signals),
        "recording_starts": list(recording_starts), "store": str(settings_path)}

    # Standalone Capture drafts explicitly participate in the same settings
    # preflight/projection contract, without saving the dialog's whole draft.
    from shiboken6 import isValid
    from screen_selector.capture.settings.settings_window import AdvancedSettingsWindow
    from settings_modules.settings_projections import settings_projection_registry

    view = capture.controller.view
    ex.check("Advanced Capture settings start without a borrowed draft window", None,
             type(view._advanced_settings_window).__name__ if view._advanced_settings_window else None,
             matches=view._advanced_settings_window is None)
    ex.audit.watch("advanced_capture_dialog_closed", lambda: view._advanced_settings_window is None)
    capture.controller.show_advanced_settings()
    yield ex.wait(lambda: isinstance(view._advanced_settings_window, AdvancedSettingsWindow)
                  and view._advanced_settings_window.isVisible(), "The actual Advanced Capture settings dialog opens", 10)
    dialog = view._advanced_settings_window

    def discard_dialog():
        if isValid(dialog):
            # QDialog.reject follows done()/deactivation and discards this
            # journey-owned unsaved draft without a save-confirmation popup.
            dialog.reject()
    ex.defer(discard_dialog)
    ex.check("Advanced dialog is bound to the actual cached Capture owner", capture_before, dialog.editor.fps_spin.value(),
             matches=dialog.capture_settings is capture_model and dialog.editor._settings_manager is settings
                     and dialog.editor.fps_spin.value() == capture_before and dialog._agent_projection.is_active())
    source_index = dialog.editor.source_type_combo.findData("media_files")
    if source_index < 0:
        raise AssertionError("Advanced Capture editor has no supported media-file source draft")
    dialog.editor.source_type_combo.setCurrentIndex(source_index)
    draft_source = str(ex.output / "uncommitted-capture-source.png")
    dialog.editor.source_path_edit.setText(draft_source)
    dialog.editor.source_path_edit.editingFinished.emit()
    ex.check("Uncommitted Advanced source edits stay in the real dialog draft", "dirty UI, idle original owner",
             {"dirty": dialog.has_unsaved_changes, "source_type": dialog.editor.source_type_combo.currentData(),
              "source_path": dialog.editor.source_path_edit.text()},
             matches=dialog.has_unsaved_changes and dialog.editor.source_path_edit.text() == draft_source
                     and capture_model.source_settings.source_type == "screen"
                     and capture_model.source_settings.source_path != draft_source and not capture.is_recording())
    cue_enabled = False
    request, tools = turn()
    read = invoke(tools, "settings_dependencies", "settings.read_value", {"key": CAPTURE_SETTING_KEY}).payload["output"]
    patch = {"key": CAPTURE_SETTING_KEY, "value": capture_after, "expected_revision": read["revision"]}
    proposals = (invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions
                 + invoke(tools, "settings_dependencies", "settings.set_non_secret_value", patch).proposed_actions)
    pending = records(request, proposals)
    applied = window._approve_action_record(pending[0])
    projection_receipts = applied.output_payload.get("owner_projections", ())
    ex.check("Approved Agent FPS projects into the actual Advanced dialog and preserves its unrelated source draft",
             [capture_after]*6, list(capture_actual()) + [dialog.editor.fps_spin.value()],
             matches=applied.status is ActionStatus.APPLIED and capture_actual() == (capture_after,)*5
                     and dialog.editor.fps_spin.value() == capture_after and dialog.has_unsaved_changes
                     and dialog.editor.source_type_combo.currentData() == "media_files"
                     and dialog.editor.source_path_edit.text() == draft_source
                     and any(CAPTURE_SETTING_KEY in receipt.get("projected_keys", ()) for receipt in projection_receipts)
                     and not capture.is_recording() and not recording_starts)
    advanced_screenshot = ex.output / "advanced-capture-agent-projection.png"
    if not dialog.grab().save(str(advanced_screenshot)):
        raise AssertionError("Cannot capture the real Advanced Capture settings projection")
    window.stop_task()
    dialog.editor.fps_spin.setValue(10 if capture_after != 10 else 11)
    request, tools = turn()
    read = invoke(tools, "settings_dependencies", "settings.read_value", {"key": CAPTURE_SETTING_KEY}).payload["output"]
    content_before = settings_path.read_bytes()
    conflict = tools.invoke("settings.set_non_secret_value", {"key": CAPTURE_SETTING_KEY, "value": capture_before,
                                                             "expected_revision": read["revision"]})
    ex.check("A targeted unsaved Advanced FPS draft blocks Agent before disk or model write", "blocked ui_draft_conflict",
             conflict.payload, matches=conflict.payload.get("status") == "blocked"
                     and str(conflict.payload.get("error_code", "")).endswith("ui_draft_conflict")
                     and not conflict.proposed_actions and settings_path.read_bytes() == content_before
                     and capture_actual() == (capture_after,)*5 and dialog.editor.fps_spin.value() != capture_after)
    window.stop_task()
    # Put the targeted UI field back at its current baseline before restoring
    # the committed value; preserve the unrelated source draft until reject.
    dialog.editor.fps_spin.setValue(capture_after)
    settings.set_setting(CAPTURE_SETTING_KEY, capture_before)
    settings_projection_registry.notify(settings, {CAPTURE_SETTING_KEY: capture_before})
    main.notify_agent_settings_committed({CAPTURE_SETTING_KEY: capture_before})
    ex.check("Advanced projection and all cached/store FPS owners restore the original value", [capture_before]*6,
             list(capture_actual()) + [dialog.editor.fps_spin.value()],
             matches=capture_actual() == (capture_before,)*5 and dialog.editor.fps_spin.value() == capture_before
                     and dialog.editor.source_path_edit.text() == draft_source and not recording_starts)
    discard_dialog()
    yield ex.wait(lambda: view._advanced_settings_window is None, "The real Advanced dialog closes and releases its owner", 7)
    ex.check("Closing the Advanced draft leaves the persisted source and idle Capture unchanged", "dialog closed, original source",
             {"dialog_closed": view._advanced_settings_window is None, "fps": capture_model.fps,
              "source_path": capture_model.source_settings.source_path},
             matches=view._advanced_settings_window is None and capture_model.fps == capture_before
                     and capture_model.source_settings.source_path != draft_source
                     and not capture.is_recording() and not recording_starts)
    ex.final_evidence["advanced_capture_settings"] = {"owner": "AdvancedSettingsWindow", "key": CAPTURE_SETTING_KEY,
        "before": capture_before, "after": capture_after, "restored": capture_before,
        "projection_receipts": projection_receipts, "draft_preserved": True,
        "conflict": conflict.payload, "dialog_closed": True, "screenshot": str(advanced_screenshot)}
