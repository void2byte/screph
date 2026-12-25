"""Actual extension-manager controls and observed native Code turns."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox
from shiboken6 import isValid

from ..journeys.base import PrerequisiteUnavailable
from ..journeys.codegen_codex import _native_ids, _usage, _worker_stopped
from ..plugin_authoring_scenario import _AuthoringCleanup
from ..plugin_scenario import _capture, _drain, _open_manager
from ..runtime_cleanup import register_runtime_cleanup
from .fixtures import authoring_schema_preflight, snapshot_sources
from . import presentation

from . import authoring_text


def _schema_preflight(ex):
    receipt = authoring_schema_preflight()
    path = ex.output / "offline-schema-preflight.json"
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence.update(offline_schema_preflight=str(path),
                            offline_schema_preflight_sha256=sha256(path.read_bytes()).hexdigest())
    ex.check("Task parameters match the effective industrial pipeline catalog before a model call", True,
             receipt["catalog_sha256"], matches=bool(receipt["checks"]))


def require_code(ex):
    from ide_interaction.codegen.agent_core.workspace_actions import get_codegen_llm_status
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    if QApplication.platformName() != "windows" or not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable("Visible Windows Monaco assets are required")
    from .replay import selected_recording
    recorded = selected_recording(ex.parameters)
    ex.preserve_setting("codex_agent.use_desktop_ui", False)
    if recorded is not None:
        return {"model": recorded["saved_model"], "profile_id": recorded["saved_profile_id"],
                "recorded": True}
    status = get_codegen_llm_status(settings_manager=ex.selector.settings_manager, preferred_backend="codex")
    if not (status.get("available") and status.get("backend") == "codex"
            and status.get("kind") == "chatgpt" and status.get("model")):
        raise PrerequisiteUnavailable("Saved available ChatGPT Code model/profile is required")
    return status


def cleanup_owner(ex):
    cleanup = _AuthoringCleanup(ex)
    register_runtime_cleanup(ex, cleanup)
    ex.defer(cleanup.require_complete)
    return cleanup


def code_windows():
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    return [w for w in QApplication.topLevelWidgets() if isinstance(w, CodegenWindow) and w.isVisible()]


def fresh_refinement_conversation(ex, window):
    """New RunPlan owns a new native turn; retain the old workspace chat."""
    from ..demo_gestures import _click_point
    widget = window.codegen_widget
    history = widget.chat_history_controller
    old = history.identity
    if old is None or history.store is None:
        raise RuntimeError("Code did not bind its workspace history")
    old_native_path = Path(old.persistence_dir) / "codex" / (old.conversation_id + ".json")
    old_native = old_native_path.read_bytes() if old_native_path.is_file() else None
    before_budget = ex.context.model_budget.snapshot()
    saved_controls = (widget.codegen_chat_backend_combo.currentData(),
                      widget.codegen_chat_model_combo.currentData())
    workspace = widget.code_workspace_owner.binding()[0]
    popup = widget.chat_history_popup
    presenter = getattr(ex, "presentation", None)
    if presenter is None:
        # Keep the already-qualified functional input path unchanged.
        opener = QTimer(ex)
        opener.setSingleShot(True)
        open_errors = []
        def open_history():
            if not ex.done and not ex.cancel_requested and isValid(window):
                try:
                    QTest.mouseClick(widget.chat_history_btn, Qt.MouseButton.LeftButton,
                                     pos=_click_point(widget.chat_history_btn, window, None))
                except Exception as error:
                    open_errors.append(str(error))
        opener.timeout.connect(open_history)
        ex.defer(opener.stop)
        ex.defer(lambda: popup.close() if isValid(popup) else None)
        opener.start(0)
        yield ex.wait(lambda: popup.isVisible() or bool(open_errors),
                      "Actual Code History menu opens before a fresh refinement chat", 10)
        if open_errors:
            raise RuntimeError("Cannot open the actual Code History menu: " + open_errors[0])
        button = widget.chat_history_panel.new_button
    else:
        from PySide6.QtCore import QPoint
        yield from presenter.point(widget.chat_history_btn)
        ex.defer(lambda: popup.close() if isValid(popup) else None)
        if ex.done or ex.cancel_requested:
            return
        # InstantPopup's mousePress calls QToolButton::showMenu/exec, retaining
        # the QTest input stack across yielded animations and window captures.
        # Open the same real menu with Qt's nonblocking presentation operation.
        popup.popup(widget.chat_history_btn.mapToGlobal(QPoint(0, widget.chat_history_btn.height())))
        yield ex.wait(popup.isVisible,
                      "Actual Code History menu opens before a fresh refinement chat", 10)
        button = widget.chat_history_panel.new_button
        # A popup is an independent native surface. Clipping through its
        # parent History button loses New, even though New is visibly present.
        # Return overlays/cursor before the actual New click hides this host.
        presentation_host = presenter.host
        presenter.set_host(popup)
        try:
            yield from presenter.point(button)
        finally:
            presenter.set_host(presentation_host)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=_click_point(button, popup, None))
    yield ex.wait(lambda: history.identity is not None and history.identity.conversation_id != old.conversation_id
                  and not popup.isVisible(), "History New creates a distinct workspace conversation", 10)
    new = history.identity
    if old.conversation_id not in {row["id"] for row in history.store.rows()}:
        raise AssertionError("Starting the refinement chat removed the prior conversation")
    if old_native is not None and old_native_path.read_bytes() != old_native:
        raise AssertionError("New refinement chat changed the previous native thread binding")
    new_native_path = Path(new.persistence_dir) / "codex" / (new.conversation_id + ".json")
    new_native = json.loads(new_native_path.read_bytes()) if new_native_path.is_file() else {}
    if (new_native.get("native_thread_id") or widget._chat.snapshot().get("messages")
            or widget.agent_chat_controller.state.worker is not None):
        raise AssertionError("Refinement conversation unexpectedly resumed native history or sent a turn")
    if (saved_controls != (widget.codegen_chat_backend_combo.currentData(), widget.codegen_chat_model_combo.currentData())
            or workspace != widget.code_workspace_owner.binding()[0]):
        raise AssertionError("History New changed the saved model or plugin workspace")
    after_budget = ex.context.model_budget.snapshot()
    if before_budget["records"] != after_budget["records"]:
        raise AssertionError("New conversation imported usage from another run")
    evidence = {"old_conversation_id": old.conversation_id, "new_conversation_id": new.conversation_id,
                "old_native_thread_id": json.loads(old_native).get("native_thread_id", "") if old_native else "",
                "old_native_binding_sha256": sha256(old_native).hexdigest() if old_native else "",
                "previous_chat_preserved": True, "new_native_thread_id": "", "workspace": workspace,
                "backend": saved_controls[0], "model": saved_controls[1],
                "budget_run_id": after_budget["run_id"], "usage_imported": False,
                "requests_before": before_budget["requests"], "requests_after": after_budget["requests"]}
    if presenter is not None:
        evidence.update(history_open_method="qmenu_popup_async", presentation_popup_host_scoped=True)
    path = ex.output / "refinement-conversation.json"
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence["refinement_conversation"] = evidence


def review_file(ex, window, path):
    from .artifact_language import require_text_language
    require_text_language(Path(path).read_text(encoding="utf-8"),
                          ex.parameters.get("narration_locale", "ru-RU"), str(path),
                          prose=Path(path).suffix == ".md")
    controller = window.codegen_widget.editor_session_controller
    controller.open_path(Path(path))
    yield ex.wait(lambda: controller.is_bound_to_path(Path(path)) and controller.host.bridge.is_ready
                  and bool(controller.host.bridge.applied_configuration),
                  "Code displays actual file in the ready Monaco editor: " + Path(path).name, 30)
    ex.final_evidence.setdefault("reviewed_files", []).append(str(path))


def turn(ex, window, root, status, cleanup, *, version, message=None):
    from application_plugins.manifest import read_manifest
    widget = window.codegen_widget
    manifest_sha = read_manifest(root).sha256
    before = snapshot_sources(root, ex.output, version + "-before")
    ex.check("Code workspace is the selected personal plugin", str(root), widget.code_workspace_owner.binding()[0],
             matches=Path(widget.code_workspace_owner.binding()[0]).resolve() == root)
    if message is not None:
        widget.chat_input.setPlainText(message)
    from .artifact_language import require_text_language, workspace_language
    locale = ex.parameters.get("narration_locale", "ru-RU")
    require_text_language(widget.chat_input.toPlainText(), locale, "native composer")
    ex.final_evidence.setdefault("native_artifact_languages", []).append(
        workspace_language(root, locale))
    ex.check("Code composer has an explicit unsent task", True, bool(widget.chat_input.toPlainText()),
             matches=bool(widget.chat_input.toPlainText()) and widget.agent_chat_controller.state.worker is None)
    from .replay import NativeCapture, selected_recording
    recorded = selected_recording(ex.parameters)
    if recorded is not None:
        return (yield from _recorded_turn(ex, window, root, recorded, before=before, version=version))
    capture = NativeCapture(root, locale=ex.parameters.get("narration_locale", "ru-RU"),
                            output=ex.output, version=version)
    widget.agent_chat_controller.capture_next_native_request(capture)
    # A file-only recording must explain every mutation. Terminal writes are
    # outside the native file journal and are not eligible for replay.
    policy = widget.agent_tool_policy_combo
    policy.setCurrentIndex(policy.findData("edit"))
    combo = widget.codegen_chat_backend_combo
    combo.setCurrentIndex(combo.findData("codex"))
    yield ex.wait(lambda: combo.currentData() == "codex", "Composer retains the saved native Code backend", 5)
    widget.chat_input.setFocus()
    QTest.keyClick(widget.chat_input, Qt.Key.Key_Return)
    worker = widget.agent_chat_controller.state.worker
    ex.check("Composer submitted an actual native Code worker", True, worker is not None, matches=worker is not None)
    cleanup.workers.append(worker)
    results = []
    worker.finished_signal.connect(results.append)
    if getattr(ex, "presentation", None) is not None:
        # Keep the scene recording open, but mark only silent model waiting
        # for accelerated editing. Native worker events remain observed.
        from ..narration import finish_speaking
        yield from finish_speaking(ex)
    ex.technical_wait_start("agent-authoring" if version == "v1" else "agent-refine")
    try:
        yield ex.wait(lambda: bool(results) and _worker_stopped(worker), "Native Code turn completed",
                      ex.context.model_budget.limits.native_request_seconds + 30)
    finally:
        ex.technical_wait_end()
    result = results[-1]
    native_thread, native_turn = _native_ids(result)
    usage = _usage(result)
    payload = dict(getattr(result, "payload", {}) or {})
    actual_model = (payload.get("llm_metrics") or {}).get("model")
    success = bool(getattr(result, "success", False))
    outcome = {"success": success, "error": str(getattr(result, "error", "")),
               "native_thread_id": native_thread, "native_turn_id": native_turn, "usage": usage}
    if not success:
        outcome["source_snapshot"] = snapshot_sources(root, ex.output, version + "-failed")
        outcome.update(native_input=capture.native, result_payload=payload)
        (ex.output / (version + "-failed-turn.json")).write_text(
            json.dumps(outcome, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence[version + "_native_outcome"] = outcome
    ex.check("Native Code turn succeeded", True, outcome, matches=success)
    ex.check("Saved Code model authored the plugin", status["model"], actual_model,
             matches=actual_model == status["model"] and bool(native_thread and native_turn))
    ex.check("Actual model usage is complete and nonzero", True, usage,
             matches=bool(usage.get("usage_complete")) and int(usage.get("total_tokens") or 0) > 0)
    after = snapshot_sources(root, ex.output, version)
    ex.check("Observed turn changed plugin sources", before["source_tree_sha256"], after["source_tree_sha256"],
             matches=before["source_tree_sha256"] != after["source_tree_sha256"])
    ex.check("Turn preserved admitted manifest identity", manifest_sha, read_manifest(root).sha256,
             matches=manifest_sha == read_manifest(root).sha256)
    ex.check("Agent supplied its implementation report", True, (root / "AUTHORING_REPORT.md").is_file(),
             matches=(root / "AUTHORING_REPORT.md").is_file())
    receipt = {"version": version, "plugin_path": str(root), "manifest_sha256": manifest_sha,
               "native_thread_id": native_thread, "native_turn_id": native_turn,
               "saved_model": status["model"], "saved_profile_id": status["profile_id"],
               "usage": usage, "source_snapshot": after,
               "screenshot": _capture(ex, window, version + "-agent-completed")}
    recording = capture.publish(ex.output, version=version, payload=payload,
                                saved_model=status["model"], saved_profile_id=status["profile_id"])
    # Preserve the genuine response even when its displayed language fails.
    ex.final_evidence[version + "_recording"] = recording
    require_text_language(payload.get("text", ""), locale, "native response")
    language = workspace_language(root, locale, authored=True)
    if (version == "v2" and capture.before["sources"].get("AUTHORING_REPORT.md", {}).get("sha256")
            == sha256((root / "AUTHORING_REPORT.md").read_bytes()).hexdigest()):
        raise AssertionError("The native refinement did not update its implementation report")
    receipt.update(recording=recording, mode="native", model_requests=1, authoring_locale=locale,
                   artifact_language=language)
    path = ex.output / (version + "-authoring-receipt.json")
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence.update({version + "_authoring": receipt, version + "_authoring_receipt": str(path),
                              version + "_authoring_receipt_sha256": sha256(path.read_bytes()).hexdigest()})
    return receipt


def _recorded_turn(ex, window, root, recording, *, before, version):
    """Apply verified recorded files; keep provenance separate from this run."""
    from .replay import apply_recording
    from .localized_replies import display_reply
    from ..recorded_agent_demo.code_chat import present_code_reply
    widget = window.codegen_widget
    if recording["version"] != version:
        raise ValueError("Selected recording belongs to another authoring phase")
    prompt = widget.chat_input.toPlainText().strip()
    if prompt != recording["native_input"]["composer_prompt"]:
        raise ValueError("Current composer differs from the exact recorded authoring task")
    budget_before = ex.context.model_budget.snapshot()
    dirty = [{"workspace_path": item.file_path}
             for item in widget.editor_session_controller.document_store.snapshots()
             if item.file_path and item.dirty]
    result = apply_recording(recording, root, dirty_buffer_guards=dirty,
                             should_stop=lambda: ex.cancel_requested)
    widget._workspace_change_presenter.present(result)
    display_prompt, display_answer, dialogue_language = display_reply(ex, recording)
    label = present_code_reply(widget, prompt=display_prompt, answer=display_answer,
                               model=recording["saved_model"])
    widget.chat_input.clear()
    budget_after = ex.context.model_budget.snapshot()
    if budget_after["records"] != budget_before["records"]:
        raise AssertionError("Recorded authoring unexpectedly consumed model budget")
    after = snapshot_sources(root, ex.output, version)
    from .artifact_language import workspace_language
    language = workspace_language(root, recording["authoring_locale"], authored=True)
    receipt = {"version": version, "plugin_path": str(root),
               "manifest_sha256": recording["identity"]["manifest_sha256"],
               "mode": "recorded", "model_requests": 0, "native_dispatch": False,
               "recording": {"path": str(ex.parameters["agent_recording"]),
                             "sha256": str(ex.parameters["agent_recording_sha256"])},
               "saved_model": recording["saved_model"], "saved_profile_id": recording["saved_profile_id"],
               "recorded_native_thread_id": result["recorded_native_thread_id"],
               "recorded_native_turn_id": result["recorded_native_turn_id"],
               "recorded_usage": recording["result"]["llm_metrics"]["usage"],
               "source_snapshot": after, "recorded_label": label,
               "authoring_locale": recording["authoring_locale"],
               "dialogue_language": dialogue_language,
               "artifact_language": language,
               "screenshot": _capture(ex, window, version + "-recorded-agent-applied")}
    path = ex.output / (version + "-authoring-receipt.json")
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence.update({version + "_authoring": receipt, version + "_authoring_receipt": str(path),
                             version + "_authoring_receipt_sha256": sha256(path.read_bytes()).hexdigest()})
    ex.check("Recorded Code changes were applied without native dispatch", 0, 0,
             matches=widget.agent_chat_controller.state.worker is None)
    ex.check("Recorded turn changed plugin sources", before["source_tree_sha256"], after["source_tree_sha256"],
             matches=before["source_tree_sha256"] != after["source_tree_sha256"])
    if False:
        yield
    return receipt


def create_personal(ex):
    from application_plugins.authoring import default_plugins_root
    from application_plugins.manager_widget import _CreateDialog
    _schema_preflight(ex)
    status = require_code(ex)
    if code_windows():
        raise PrerequisiteUnavailable("Close pre-existing Code windows before plugin film authoring")
    from .replay import selected_recording
    recorded = selected_recording(ex.parameters)
    identity = recorded["identity"]["plugin_id"] if recorded is not None else "film-planar-" + uuid4().hex[:12]
    root = default_plugins_root() / identity
    if recorded is not None and root.resolve() != Path(recorded["identity"]["plugin_path"]):
        raise ValueError("Replay requires the recorded personal plugin root before creating its workspace")
    if root.exists():
        raise RuntimeError("Personal plugin folder already exists")
    cleanup = cleanup_owner(ex)
    yield from _open_manager(ex)
    manager = ex.manager
    yield from presentation.begin_creation(ex, manager)
    # Enter its genuine modal event loop asynchronously, then operate it from
    # normal live-journey ticks; this preserves presentation cue generators.
    click = QTimer(ex)
    click.setSingleShot(True)
    click.timeout.connect(lambda: QTest.mouseClick(manager.create_button, Qt.MouseButton.LeftButton))
    ex.defer(click.stop)
    click.start(0)
    dialogs = lambda: [w for w in QApplication.topLevelWidgets() if isinstance(w, _CreateDialog) and w.isVisible()]
    yield ex.wait(lambda: bool(dialogs()), "Create with Agent opens its actual dialog", 10)
    dialog = dialogs()[0]
    ex.context.dialog_guard.defer_dialog(dialog, 180)
    ex.defer(ex.context.dialog_guard.release_dialog, dialog)
    ex.defer(lambda: dialog.reject() if isValid(dialog) and dialog.isVisible() else None)
    yield from presentation.creation_fields(ex, dialog, identity=identity, title=authoring_text.title(ex.parameters.get("narration_locale", "ru-RU")),
        objective=authoring_text.objective(identity, ex.parameters.get("narration_locale", "ru-RU")))
    ex.final_evidence["create_dialog"] = _capture(ex, dialog, "plugin-create-dialog")
    yield from ex.film_barrier()
    ex.set_host(ex.selector)
    QTest.mouseClick(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton)
    ex.context.dialog_guard.release_dialog(dialog)
    yield ex.wait(lambda: bool(code_windows()), "Manager prepared a personal CDK workspace and opened Code", 60)
    window = code_windows()[0]
    cleanup.windows.append(window)
    window.resize(1440, 900)
    root = root.resolve(strict=True)
    ex.final_evidence.update(plugin_path=str(root), plugin_id=identity, context_id=identity)
    from .artifact_language import workspace_language
    ex.final_evidence["prepared_artifact_language"] = workspace_language(
        root, ex.parameters.get("narration_locale", "ru-RU"))
    yield from presentation.authoring_documents(ex, window, root, review_file)
    yield from turn(ex, window, root, status, cleanup, version="v1")
    yield from ex.film_barrier()
    yield from presentation.review_authorship(ex, window, root, review_file)
    # Code must drain before a second manager is opened for connection.
    ex.set_host(ex.selector)
    yield ex.wait(cleanup.cleanup_ready, "Authoring Code window drained", 50)
    cleanup.require_complete()
    yield from _drain(ex, ex.manager_lease)
    return root


def refine_personal(ex, root):
    _schema_preflight(ex)
    status = require_code(ex)
    if code_windows():
        raise PrerequisiteUnavailable("Close pre-existing Code windows before refinement")
    cleanup = cleanup_owner(ex)
    yield from _open_manager(ex)
    manager = ex.manager
    row = next((i for i, item in enumerate(manager._connections) if Path(item["path"]).resolve() == root), None)
    if row is None:
        raise AssertionError("Trusted personal plugin is absent from Extensions")
    item = manager.list_widget.item(row)
    QTest.mouseClick(manager.list_widget.viewport(), Qt.MouseButton.LeftButton,
                     pos=manager.list_widget.visualItemRect(item).center())
    QTest.mouseClick(manager.code_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: bool(code_windows()), "Open in Code opens this connected plugin", 60)
    window = code_windows()[0]
    cleanup.windows.append(window)
    window.resize(1440, 900)
    yield from ex.film_cue("08", window=window, target=window.codegen_widget.chat_input)
    # The forthcoming report update must not target the active preview.
    yield from review_file(ex, window, root / "plugin_src/plugin.py")
    yield from fresh_refinement_conversation(ex, window)
    receipt = yield from turn(ex, window, root, status, cleanup, version="v2", message=authoring_text.refinement(ex.parameters.get("narration_locale", "ru-RU")))
    yield from review_file(ex, window, root / "plugin_src/plugin.py")
    yield from review_file(ex, window, root / "AUTHORING_REPORT.md")
    yield from ex.film_barrier()
    ex.set_host(ex.selector)
    yield ex.wait(cleanup.cleanup_ready, "Refinement Code window drained", 50)
    cleanup.require_complete()
    yield from _drain(ex, ex.manager_lease)
    return receipt
