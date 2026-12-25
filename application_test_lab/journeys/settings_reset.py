"""Model-free, isolated review/cancel/confirm of the actual preference reset UI."""

from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


CENTRAL_KEY = "selector.canvas.cursor_hints_enabled"
INPUT_KEY = "INPUT_EMULATION.typing_speed"
TIMELINE_KEY = "timeline_module.implementation"


def _contents(path):
    return path.read_bytes() if path.exists() else None


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()


def _preference_digest(manager, key):
    from settings_core.stores import MISSING, get_nested
    value = get_nested(manager.get_all_settings(), key)
    return _digest({"present": value is not MISSING, "value": None if value is MISSING else value})


def _input_connections(wrapper):
    """Inspect existing finite backends without invoking the lazy input proxy."""
    connected = {}
    for mode, backend in vars(wrapper)["_backends"].items():
        state = vars(backend) if backend is not None else {}
        transport = state.get("transport") if mode != "serial" else state.get("serial")
        connected[mode] = bool(transport is not None and transport.is_open)
    return connected


def preserve_settings_reset_fixture(ex):
    """Save every owner before the shared fixture temporarily suppresses voice."""
    from screph_input import settings as input_owner
    from screen_selector.cv.timeline import settings as timeline_owner
    from settings_modules.change_history import get_settings_history

    raw_config = os.environ.get("SCREPH_CONFIG_DIR")
    main = ex.context.application.main_window
    manager = main.settings_manager
    if (not raw_config or QApplication.instance().property("screph.test_mode") is not True
            or not hasattr(ex.context, "model_budget")):
        raise AssertionError("Settings reset requires the managed isolated Test Lab process")
    config, workspace = Path(raw_config).resolve(), ex.context.workspace_root.resolve()
    source = os.environ.get("SCREPH_TEST_MODEL_SOURCE")
    if (config == workspace or config.is_relative_to(workspace) or workspace.is_relative_to(config)
            or source and (config == Path(source).resolve() or config.is_relative_to(Path(source).resolve()))):
        raise AssertionError("Settings reset requires separate disposable config and workspace roots")
    history = get_settings_history(manager)
    paths = {"central": Path(manager.settings_path).resolve(),
             "input": input_owner.settings_file_path().resolve(),
             "timeline": timeline_owner.timeline_settings_path().resolve(),
             "history": history.path.resolve()}
    if any(not path.is_relative_to(config) for path in paths.values()):
        raise AssertionError("All settings reset stores must belong to isolated configuration")
    contents = {key: _contents(path) for key, path in paths.items()}
    central = deepcopy(manager.get_all_settings())
    input_values = input_owner.load_input_emulation_settings(allow_missing=True)
    timeline_values = timeline_owner.load_timeline_settings_strict()
    ex.reset_fixture = {"paths": paths, "config": config, "workspace": workspace}
    for name, path in paths.items():
        ex.audit.watch("reset fixture " + name + " bytes", lambda p=path:
                       hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None)
    ex.audit.watch("reset fixture central owner", lambda: _digest(manager.get_all_settings()))
    ex.audit.watch("reset fixture input owner", lambda: _digest(input_owner.load_input_emulation_settings(allow_missing=True)))
    ex.audit.watch("reset fixture timeline owner", lambda: _digest(asdict(timeline_owner.load_timeline_settings_strict())))

    def restore_file(path, content):
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(content)

    def restore_owners():
        from settings_core.stores import get_nested
        if manager.save_settings(central) is not True or not manager.flush_pending_save():
            raise AssertionError("Could not restore the isolated central settings")
        input_owner.save_input_emulation_settings(input_values, history=history)
        timeline_owner.save_timeline_settings(timeline_values, history=history)
        patch = {CENTRAL_KEY: get_nested(central, CENTRAL_KEY),
                 INPUT_KEY: input_values["typing_speed"],
                 TIMELINE_KEY: timeline_values.implementation}
        main.notify_agent_settings_committed(patch)
        capture = getattr(ex.context.selector, "screen_capture_widget", None)
        if capture is not None:
            capture.refresh_timeline_implementation()
        for name in ("central", "input", "timeline"):
            restore_file(paths[name], contents[name])

    # Scene cleanup runs first, then owner writes, then exact SQLite restoration.
    ex.defer(restore_file, paths["history"], contents["history"])
    ex.defer(restore_owners)


def settings_reset(ex):
    from screph_input import settings as input_owner
    from gui.agent_setting_bindings import control_target
    from gui.agent_settings_navigation import open_registered_page
    from screen_selector.cv.timeline import settings as timeline_owner
    from screen_selector.voice_annotation_settings import VOICE_ANNOTATION_AUTOSTART_SETTING_KEY
    from settings_core.stores import get_nested
    from settings_modules.change_history import get_settings_history

    main, manager = ex.context.application.main_window, ex.selector.settings_manager
    paths = ex.reset_fixture["paths"]
    ex.check("Real reset shares the managed application settings owner", True,
             main.settings_manager is manager, matches=main.settings_manager is manager)
    original_page, original_visible = main.pages.currentIndex(), main.isVisible()
    ex.defer(main.setVisible, original_visible)
    ex.defer(main._select_page_index, original_page)
    main.show()
    voice_runtime = getattr(ex.context.application, "voice_session_runtime", None)
    voice_service = getattr(voice_runtime, "service", None)
    voice_before = voice_service.active_session_id if voice_service is not None else None
    budget_before = ex.context.model_budget.snapshot()["requests"]
    from screph_input.input_devices.wrapper import input_emulator
    input_state = vars(input_emulator)
    input_active_before, input_override_before = input_state["_active_mode"], input_state["_mode_override"]
    backends_before = dict(input_state["_backends"])
    connections_before = _input_connections(input_emulator)
    ex.audit.watch("reset fixture input runtime", lambda: {
        "mode": vars(input_emulator)["_active_mode"],
        "override": vars(input_emulator)["_mode_override"],
        "allocated": sorted(mode for mode, backend in vars(input_emulator)["_backends"].items()
                            if backend is not None), "connections": _input_connections(input_emulator)})
    ex.check("The managed fixture has no open physical input connections", False, connections_before,
             matches=not any(connections_before.values()))

    def restore_input_fixture():
        for mode, backend in vars(input_emulator)["_backends"].items():
            if backend is not None and backend is not backends_before[mode]:
                backend.cleanup()
        input_emulator._backends = backends_before
        input_emulator._active_mode = input_active_before
        input_emulator._mode_override = input_override_before

    ex.defer(restore_input_fixture)
    source_defaults = {spec.key: spec.default_value() for spec in manager._settings_registry.specs()
                       if spec.has_default}
    source_defaults.update({"INPUT_EMULATION." + key: value
                            for key, value in input_owner.default_input_emulation_settings().items()})
    source_defaults.update({"timeline_module." + key: value
                            for key, value in asdict(timeline_owner.TimelineModuleSettings()).items()})

    # Only ordinary preference controls are edited; no inference or input action.
    open_registered_page(main, "selector_settings_widget")
    page = main.selector_settings_widget
    page.tab_widget.setCurrentWidget(page.selection_tab)
    central_control = control_target(main, CENTRAL_KEY)
    changed_central = not source_defaults[CENTRAL_KEY]
    if central_control.isChecked() != changed_central:
        central_control.click()
    yield ex.wait(lambda: manager.get_setting(CENTRAL_KEY) == changed_central
                  and get_nested(json.loads(paths["central"].read_text(encoding="utf-8")), CENTRAL_KEY) == changed_central,
                  "Ordinary Selector checkbox persists the central preference", 5)

    open_registered_page(main, "input_emulation_tab")
    input_page = main.input_emulation_tab
    input_page.typing_slider.setFocus()
    # Home followed by six arrows selects 1.1 through the actual slider.
    QTest.keyClick(input_page.typing_slider, Qt.Key.Key_Home)
    for _ in range(6):
        QTest.keyClick(input_page.typing_slider, Qt.Key.Key_Right)
    changed_input = input_page.typing_slider.value() / 10
    ex.check("Actual Input slider selects a non-default preference", True, changed_input,
             matches=changed_input != source_defaults[INPUT_KEY])
    if main.save_config() is not True:
        raise AssertionError("The ordinary application Save owner rejected Input preferences")
    yield ex.wait(lambda: input_owner.load_input_emulation_settings(allow_missing=False)["typing_speed"] == changed_input,
                  "Input form saves through its actual module owner", 5)

    capture = ex.selector.screen_capture_widget
    capture.controller.view.ui_manager.advanced_settings_btn.click()
    yield ex.wait(lambda: capture.controller.view._advanced_settings_window is not None,
                  "Capture button opens its actual settings dialog", 5)
    capture_dialog = capture.controller.view._advanced_settings_window
    ex.defer(capture_dialog.close)
    capture_dialog.editor.scroll_area.ensureWidgetVisible(capture_dialog.timeline_legacy_chk)
    capture_dialog.timeline_legacy_chk.click()
    changed_timeline = "legacy" if capture_dialog.timeline_legacy_chk.isChecked() else "advanced"
    ex.check("Actual Timeline checkbox selects the non-default implementation", True, changed_timeline,
             matches=changed_timeline != source_defaults[TIMELINE_KEY])
    capture_dialog.save_btn.click()
    yield ex.wait(lambda: timeline_owner.load_timeline_settings_strict().implementation == changed_timeline
                  and not capture_dialog.has_unsaved_changes,
                  "Capture Save persists Timeline through its actual owner", 5)
    ex.check("Manual Timeline setting reaches the actual Capture adapter", "LegacyTimelineAdapter",
             type(capture.controller.view.ui_manager.capture_bar_adapter).__name__,
             matches=type(capture.controller.view.ui_manager.capture_bar_adapter).__name__ == "LegacyTimelineAdapter")

    fixture_root = ex.reset_fixture["config"] / "settings-reset-preserved" / uuid4().hex
    fixture_root.mkdir(parents=True, exist_ok=False)
    ex.defer(fixture_root.rmdir)
    sentinel_paths = [fixture_root / (name + ".sentinel") for name in ("project", "model", "credentials", "log")]
    sentinel_paths.append(ex.output / "workspace-preserved.sentinel")
    for index, path in enumerate(sentinel_paths):
        path.write_bytes(("settings-reset-excluded-" + str(index)).encode("ascii"))
        ex.defer(path.unlink, missing_ok=True)
    sentinels = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in sentinel_paths}
    # Account/data files are represented only by synthetic bytes in isolated roots.
    history = get_settings_history(manager)
    stored_before = {name: _contents(path) for name, path in paths.items()}
    checkpoint_ids = {row["id"] for row in history.list_checkpoints()}
    groups_before = {row["id"] for row in history.list_changes()}
    # Opening the actual Input form resolves an in-memory backend for monitor
    # metadata. The reset itself must preserve this mode and keep transports shut.
    reset_input_mode_before = vars(input_emulator)["_active_mode"]
    main.settings_reset_action.trigger()
    reset_dialog = main._settings_reset_dialog
    ex.defer(reset_dialog.close)
    preview = deepcopy(reset_dialog.preview)
    if preview is None:
        raise AssertionError("Actual reset dialog has no reviewable preview")
    changed = {row["key"]: row for row in preview["changes"]}
    ex.check("Reset diff covers central, Input and Timeline preferences", [CENTRAL_KEY, INPUT_KEY, TIMELINE_KEY],
             sorted(changed), matches={CENTRAL_KEY, INPUT_KEY, TIMELINE_KEY}.issubset(changed))
    coverage_defaults = {row["key"]: row["default"] for row in preview["coverage"]}
    ex.check("Every preview value is the source owner's real default", True, len(coverage_defaults),
             matches=all(key in source_defaults and value == source_defaults[key]
                         for key, value in coverage_defaults.items())
             and all(row["after"] == source_defaults[row["key"]] for row in preview["changes"]))
    voice_key = VOICE_ANNOTATION_AUTOSTART_SETTING_KEY
    ex.check("Preview uses the real voice default despite temporary fixture suppression", source_defaults[voice_key],
             changed.get(voice_key, {}).get("after"),
             matches=changed.get(voice_key, {}).get("after") == source_defaults[voice_key]
             and manager.get_setting(voice_key) is False)
    ex.check("Real dialog renders the complete diff and explicit scope", len(preview["changes"]),
             reset_dialog.changes_tree.topLevelItemCount(),
             matches=reset_dialog.changes_tree.topLevelItemCount() == len(preview["changes"])
             and reset_dialog.scope_tree.topLevelItemCount() > 0 and reset_dialog.confirm_button.isEnabled())
    excluded = {row["key"]: _preference_digest(manager, row["key"])
                for row in preview["exclusions"]
                if row["store_id"] == "central" and row["reason"] != "registered_children"}
    ex.check("Preview excludes account, permission and local state", True, len(excluded),
             matches={"codex_agent.account_profile", "codex_agent.permission_mode"}.issubset(excluded)
             and any(row["reason"] == "local_state" and row["key"] in excluded
                     for row in preview["exclusions"]))
    reset_dialog.cancel_button.click()
    yield ex.wait(lambda: not reset_dialog.isVisible(), "Cancel closes the real review dialog", 5)
    ex.check("Preview and Cancel preserve every owner file, history and checkpoint", True, True,
             matches=all(_contents(paths[name]) == content for name, content in stored_before.items())
             and {row["id"] for row in history.list_checkpoints()} == checkpoint_ids
             and {row["id"] for row in history.list_changes()} == groups_before)

    main.settings_reset_action.trigger()
    yield ex.wait(lambda: main._settings_reset_dialog is not None and main._settings_reset_dialog.isVisible(),
                  "Tools action reopens actual reset review", 5)
    reset_dialog = main._settings_reset_dialog
    ex.defer(reset_dialog.close)
    confirmed_preview = deepcopy(reset_dialog.preview)
    reset_dialog.confirm_button.click()
    yield ex.wait(lambda: reset_dialog.result is not None, "Explicit reset confirmation returns a receipt", 10)
    receipt = deepcopy(reset_dialog.result)
    ex.check("Confirmed reset completes all three actual owners", "applied, persisted", receipt["status"],
             matches=receipt["status"] == "applied" and receipt["persisted"] is True
             and not receipt["errors"] and {row["store_id"] for row in receipt["receipts"]} == {"central", "input", "timeline"})
    expected = {key: source_defaults[key] for key in (CENTRAL_KEY, INPUT_KEY, TIMELINE_KEY)}
    actual = {CENTRAL_KEY: manager.get_setting(CENTRAL_KEY),
              INPUT_KEY: input_owner.load_input_emulation_settings(allow_missing=False)["typing_speed"],
              TIMELINE_KEY: timeline_owner.load_timeline_settings_strict().implementation}
    ex.check("Defaults reach disk, owner forms and live Canvas/Timeline", expected, actual,
             matches=actual == expected and central_control.isChecked() == expected[CENTRAL_KEY]
             and get_nested(json.loads(paths["central"].read_text(encoding="utf-8")), CENTRAL_KEY) == expected[CENTRAL_KEY]
             and input_page.typing_slider.value() / 10 == expected[INPUT_KEY]
             and ex.selector.canvas_view.cursor_hints_enabled == expected[CENTRAL_KEY]
             and not capture_dialog.timeline_legacy_chk.isChecked()
             and type(capture.controller.view.ui_manager.capture_bar_adapter).__name__ == "AdvancedTimelineAdapter"
             and not manager.is_dirty())
    checkpoint = history.get_checkpoint(receipt["checkpoint"]["id"])
    ex.check("Automatic checkpoint holds every overwritten owner value", True, checkpoint["id"],
             matches=checkpoint["id"] not in checkpoint_ids
             and all(checkpoint["stores"][row["store_id"]][row["key"]] == row["before"]
                     for row in confirmed_preview["changes"]))
    groups = [row for row in history.list_changes() if row["id"] not in groups_before]
    ex.check("One persisted user history operation groups all reset writes", 1, len(groups),
             matches=len(groups) == 1 and groups[0]["id"] == receipt["operation_id"]
             and groups[0]["actor"] == "user" and groups[0]["persisted"] is True
             and {row["store_id"] for row in groups[0]["writes"]} == {"central", "input", "timeline"})
    ex.check("Excluded preferences and unrelated file bytes survive reset", True, True,
             matches=all(_preference_digest(manager, key) == digest for key, digest in excluded.items())
             and all(path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sentinels[str(path)]
                     for path in sentinel_paths))
    execution_state = {"new_model_requests": ex.context.model_budget.snapshot()["requests"] - budget_before,
                       "voice_session_before": voice_before,
                       "voice_session_after": voice_service.active_session_id if voice_service is not None else None,
                       "input_mode_before_reset": reset_input_mode_before,
                       "input_mode_after_reset": vars(input_emulator)["_active_mode"],
                       "input_connections": _input_connections(input_emulator)}
    ex.check("Preference reset starts no model, microphone or physical input connection", True, execution_state,
             matches=execution_state["new_model_requests"] == 0
             and execution_state["voice_session_after"] == voice_before
             and execution_state["input_mode_after_reset"] == reset_input_mode_before
             and execution_state["input_connections"] == connections_before)
    if ex.parameters.get("screenshots", True):
        screenshot = ex.output / "settings-reset-confirmed.png"
        if not reset_dialog.grab().save(str(screenshot)):
            raise AssertionError("Cannot capture actual reset receipt dialog")
        ex.final_evidence["settings_reset_screenshot"] = str(screenshot)
    ex.final_evidence.update(settings_reset={"qt_platform": QApplication.platformName(),
        "checkpoint_id": checkpoint["id"],
        "operation_id": receipt["operation_id"], "receipt": receipt,
        "preview_changes": confirmed_preview["changes"], "source_defaults_verified": len(coverage_defaults),
        "excluded_preferences_preserved": len(excluded), "unrelated_files_preserved": len(sentinels),
        "restored_values": actual, "execution_state": execution_state, "model_requests": 0}, model_requests=0)
