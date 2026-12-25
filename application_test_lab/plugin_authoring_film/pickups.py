"""Presentation pickups of authentic documents, never a second authoring turn.

Run with PluginFilmExecution, phase=pickup and absolute source_report from an
author phase with passed managed shutdown. Reuse that isolated settings root
so its already trusted connection and ordinary Code history remain available.
The coordinator owns scene registration, recording/export and managed exit.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox
from shiboken6 import isValid

from ..journeys.base import PrerequisiteUnavailable
from ..plugin_scenario import _capture, _drain, _input, _open_manager, _read_connection
from . import authoring, processing
from .fixtures import snapshot_sources

SCENE_IDS = ["plugin-film-01", "plugin-film-03d", "plugin-film-04a", "plugin-film-04b",
             "plugin-film-05a", "plugin-film-05b", "plugin-film-05c"]


def _raw(path, limit=4 * 1024 * 1024):
    with Path(path).open("rb") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise ValueError("Pickup evidence exceeds its bounded read: " + str(path))
    return value


def _file(path):
    raw = _raw(path)
    return {"path": str(Path(path).resolve(strict=True)), "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}


def _source_report(ex):
    path = Path(str(ex.parameters.get("source_report", "")))
    if not path.is_absolute():
        raise PrerequisiteUnavailable("Pickups require an absolute passed author source_report")
    path = path.resolve(strict=True)
    report = json.loads(_raw(path, 32 * 1024 * 1024))
    if (report.get("format") != "screph.application-test-run-report.v1"
            or report.get("status") != "passed" or report.get("process_exit_code") != 0
            or report.get("shutdown_status") != "passed" or report.get("model_shutdown_error")):
        raise ValueError("Pickups require passed original authoring and passed process shutdown")
    rows = [r for r in report.get("results", []) if r.get("status") == "passed"
            and r.get("scenario_id") in {"experimental.plugin-authoring-film", "experimental.plugin-authoring-workflow"}]
    if len(rows) != 1:
        raise ValueError("Source report must identify one actual passed plugin authoring journey")
    result = rows[0]
    params = report.get("plan", {}).get("parameters", {}).get(result["scenario_id"], {})
    evidence = result["evidence"]
    original = evidence.get("v1_authoring", {})
    receipt_path = Path(evidence.get("v1_authoring_receipt", ""))
    if not receipt_path.is_absolute():
        raise ValueError("Original authoring requires its absolute v1 receipt")
    receipt_raw = _raw(receipt_path)
    if (sha256(receipt_raw).hexdigest() != evidence.get("v1_authoring_receipt_sha256")
            or json.loads(receipt_raw) != original):
        raise ValueError("Original v1 authoring receipt integrity mismatch")
    if (params.get("phase") != "author" or not original.get("native_thread_id")
            or not original.get("native_turn_id") or evidence.get("model_requests") != 1):
        raise ValueError("Source report is not the original observed native authoring phase")
    records = report.get("model_usage", {}).get("records", [])
    if not any(r.get("status") == "completed" and r.get("thread_id") == original["native_thread_id"]
               and r.get("turn_id") == original["native_turn_id"] and r.get("total_tokens", 0) > 0 for r in records):
        raise ValueError("Original authoring lacks its successful run-owned native usage record")
    ex.parameters.update(plugin_path=evidence["plugin_path"], plugin_id=evidence["plugin_id"],
                         context_id=evidence["context_id"], connection_receipt=evidence["connection_receipt"],
                         connection_receipt_sha256=evidence["connection_receipt_sha256"])
    manifest, config, _settings = _input(ex)
    _read_connection(ex, manifest)
    if (manifest.sha256 != original["manifest_sha256"] or manifest.title != authoring.TITLE
            or Path(original["plugin_path"]).resolve() != manifest.root or manifest.id != manifest.root.name):
        raise ValueError("Connected plugin no longer has the original authored manifest")
    provenance = {"kind": "presentation_pickups", "source_report": str(path),
        "source_report_sha256": sha256(path.read_bytes()).hexdigest(),
        "plugin_path": str(manifest.root), "plugin_id": manifest.id, "scene_ids": list(SCENE_IDS),
        "original_run_id": report["run_id"], "original_native_thread_id": original["native_thread_id"],
        "original_native_turn_id": original["native_turn_id"],
        "v1_authoring_receipt": str(receipt_path.resolve(strict=True)),
        "v1_authoring_receipt_sha256": sha256(receipt_raw).hexdigest(),
        "creation_performed_in_source_report": True, "pickup_creates_plugin": False,
        "pickup_submits_task": False, "original_shutdown_status": report["shutdown_status"],
        "original_process_exit_code": report["process_exit_code"]}
    return manifest, config, original, provenance


def _documents(root, original):
    task = root / "UI_TASK.md"
    saved = original["source_snapshot"]["files"]["UI_TASK.md"]
    raw = _raw(task, 128000)
    original_copy = Path(saved["copy"])
    if (not original_copy.is_absolute() or sha256(raw).hexdigest() != saved["sha256"]
            or raw != _raw(original_copy, 128000)):
        raise ValueError("Current UI_TASK differs from the exact original authoring evidence")
    # Original bytes stay exact; compare authored text using Qt/Python's
    # logical newlines, including the genuine Windows write_text CRLF case.
    text = raw.decode("utf-8").replace("\r\n", "\n")
    prefix = (f"# Задача: {authoring.TITLE}\n\nТип: Работа с кодом\n"
              f"Плагин: `{root.name}`\nHost: `mode`\n\n")
    objective = authoring.objective(root.name)
    if (not text.startswith(prefix)
            or text[len(prefix):].split("\n\nРаботайте только в этой личной папке.", 1)[0] != objective.strip()):
        raise ValueError("Original UI_TASK does not exactly contain the current approved objective")
    cdk_root = root / "cdk"
    catalog = json.loads(_raw(cdk_root / "manifest.json"))
    if catalog.get("format") != "screph.cdk.manifest.v1" or catalog.get("scope") != "entire_application":
        raise ValueError("Pickup CDK manifest is unavailable")
    files = catalog.get("files", {})
    if not isinstance(files, dict) or len(files) > 512:
        raise ValueError("Pickup CDK manifest has invalid members")
    verified = {}
    for relative, expected in files.items():
        member = PurePosixPath(relative)
        path = cdk_root / relative
        if (member.is_absolute() or ".." in member.parts or "\\" in relative
                or not path.resolve(strict=True).is_relative_to(cdk_root.resolve())):
            raise ValueError("Pickup CDK member escapes its delivered root")
        actual = _file(path)
        if actual["sha256"] != expected["sha256"] or actual["bytes"] != expected["bytes"]:
            raise ValueError("Delivered CDK integrity mismatch: " + relative)
        verified[relative] = actual["sha256"]
    if "START_HERE.md" not in verified or "contract.json" not in verified:
        raise ValueError("Delivered CDK is missing the documents shown in this pickup")
    return {"task": _file(task), "original_task_copy": _file(original_copy),
        "objective_sha256": sha256(objective.encode("utf-8")).hexdigest(),
        "cdk_manifest": _file(cdk_root / "manifest.json"), "cdk_files": verified,
        "shown_cdk_document": _file(cdk_root / "START_HERE.md")}


def _archived_reviews(original):
    rows = []
    for scene, relative in (("05a", "screph-plugin.json"), ("05b", "plugin_src/plugin.py"),
                            ("05c", "AUTHORING_REPORT.md")):
        saved = original["source_snapshot"]["files"][relative]
        path = Path(saved["copy"])
        if not path.is_absolute() or path.is_symlink():
            raise ValueError("Original v1 review needs its absolute immutable evidence copy")
        current = _file(path)
        if current["sha256"] != saved["sha256"] or current["bytes"] != saved["bytes"]:
            raise ValueError("Original v1 evidence copy changed: " + relative)
        rows.append({"scene": scene, "relative_source": relative, **current,
                     "version": "v1", "read_only_presentation": True})
    return rows


def _history(config):
    """Read identity/content; normal owner close may update index timestamps."""
    base = config / "runtime" / "codegen"
    native, transcripts, indexes = {}, {}, {}
    for path in sorted((base / "sessions").glob("*/conversations/codex/*.json")):
        native[str(path)] = _file(path)["sha256"]
    for path in sorted((base / "chat_history").glob("*/*.json")):
        raw = _raw(path)
        data = json.loads(raw)
        if path.name == "index.json":
            indexes[str(path)] = {"sha256": sha256(raw).hexdigest(), "selected": data.get("selected"),
                                 "conversation_ids": sorted(r["id"] for r in data.get("chats", []))}
        else:
            content = data.get("transcript", {})
            transcripts[str(path)] = {"sha256": sha256(raw).hexdigest(),
                "content_sha256": sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                "empty": not content.get("messages") and not content.get("events")}
    return {"native_bindings": native, "transcripts": transcripts, "indexes": indexes}


def _history_unchanged(before, after):
    if before["native_bindings"] != after["native_bindings"]:
        raise AssertionError("Presentation pickup changed a native binding")
    for path, row in before["transcripts"].items():
        if after["transcripts"].get(path, {}).get("content_sha256") != row["content_sha256"]:
            raise AssertionError("Presentation pickup changed existing chat contents")
    for path, row in after["transcripts"].items():
        if path not in before["transcripts"] and not row["empty"]:
            raise AssertionError("Presentation pickup created a nonempty conversation")
    for path, row in before["indexes"].items():
        current = after["indexes"].get(path, {})
        if any(current.get(key) != row[key] for key in ("selected", "conversation_ids")):
            raise AssertionError("Presentation pickup changed existing history selection")


def _creation_dialog(ex, manager, manifest):
    from application_plugins.manager_widget import _CreateDialog
    timer = QTimer(ex)
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: QTest.mouseClick(manager.create_button, Qt.MouseButton.LeftButton))
    ex.defer(timer.stop)
    timer.start(0)
    dialogs = lambda: [w for w in QApplication.topLevelWidgets()
                       if isinstance(w, _CreateDialog) and w.isVisible() and w.parentWidget() is manager]
    yield ex.wait(lambda: len(dialogs()) == 1, "Pickup opens the actual Extensions creation dialog", 10)
    dialog = dialogs()[0]
    ex.context.dialog_guard.defer_dialog(dialog, 180)
    ex.defer(ex.context.dialog_guard.release_dialog, dialog)
    ex.defer(lambda: dialog.reject() if isValid(dialog) and dialog.isVisible() else None)
    dialog.identity.setText(manifest.id)
    dialog.title_edit.setText(manifest.title)
    dialog.host.setCurrentIndex(dialog.host.findData("mode"))
    dialog.objective.setPlainText(authoring.objective(manifest.id))
    dialog.objective.moveCursor(QTextCursor.MoveOperation.Start)
    dialog.objective.ensureCursorVisible()
    yield from ex.film_cue("03d", window=dialog, target=dialog.objective)
    yield from ex.film_barrier()
    ex.final_evidence["pickup_create_dialog"] = _capture(ex, dialog, "pickup-create-dialog-rejected")
    ex.set_host(ex.selector)
    QTest.mouseClick(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel),
                     Qt.MouseButton.LeftButton)
    ex.context.dialog_guard.release_dialog(dialog)
    yield ex.wait(lambda: not dialog.isVisible(), "Pickup rejects creation without reserving a new plugin", 10)
    if dialog.result() != QDialog.DialogCode.Rejected:
        raise AssertionError("Presentation pickup unexpectedly accepted creation")
    return {"result": "rejected", "plugin_id": dialog.identity.text(),
            "host": dialog.host.currentData(), "task_sha256": sha256(dialog.objective.toPlainText().encode()).hexdigest()}


def journey(ex):
    """Record setup/documents and archived v1 review; never record another send."""
    manifest, config, original, provenance = _source_report(ex)
    root = manifest.root
    documents = _documents(root, original)
    archived = _archived_reviews(original)
    ex.check("Presentation pickup uses the exact approved original task and delivered CDK", True,
             {"task_sha256": documents["task"]["sha256"], "verified_cdk_files": len(documents["cdk_files"]),
              "archived_v1_scenes": [row["scene"] for row in archived]}, matches=True)
    ex.final_evidence.update(pickup_provenance=provenance, model_requests=0,
                            plugin_path=str(root), plugin_id=manifest.id,
                            qualification="presentation_pickups_only_original_creation_in_source_report")
    if authoring.code_windows():
        raise PrerequisiteUnavailable("Close pre-existing Code windows before presentation pickups")
    # A UI draft is all this route needs. Never inspect/choose a model or send.
    ex.preserve_setting("codex_agent.use_desktop_ui", False)
    cleanup = authoring.cleanup_owner(ex)
    before = snapshot_sources(root, ex.output, "pickup-source-before")
    history_before = _history(config)
    ex.final_evidence.update(pickup_source_before=before, pickup_documents=documents,
                            pickup_archived_v1_reviews=archived)
    budget_before = ex.context.model_budget.snapshot()
    yield from processing.source(ex)
    yield from processing.builtin(ex, "01")
    yield from _open_manager(ex)
    manager = ex.manager
    rejected = yield from _creation_dialog(ex, manager, manifest)
    if manager._jobs or authoring.code_windows():
        raise AssertionError("Rejected pickup unexpectedly prepared a workspace or opened Code")
    row = next((i for i, item in enumerate(manager._connections)
                if Path(item["path"]).resolve() == root and item["id"] == manifest.id), None)
    if row is None:
        raise AssertionError("Original trusted personal plugin is absent from Extensions")
    item = manager.list_widget.item(row)
    manager.list_widget.scrollToItem(item)
    QTest.mouseClick(manager.list_widget.viewport(), Qt.MouseButton.LeftButton,
                     pos=manager.list_widget.visualItemRect(item).center())
    QTest.mouseClick(manager.code_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: len(authoring.code_windows()) == 1, "Pickup opens the connected personal folder in Code", 60)
    window = authoring.code_windows()[0]
    cleanup.windows.append(window)
    widget = window.codegen_widget
    yield ex.wait(lambda: not manager._jobs, "Pickup Code draft delivery finished", 30)
    if Path(widget.code_workspace_owner.binding()[0]).resolve() != root:
        raise AssertionError("Pickup Code workspace differs from the original personal plugin")
    from application_plugins.authoring import authoring_draft
    expected_draft = authoring_draft(root)["message"]
    if widget.agent_chat_controller.state.worker is not None:
        raise AssertionError("Opening the pickup workspace unexpectedly started an agent")
    original_draft = widget.chat_input.toPlainText()
    ex.defer(lambda: widget.chat_input.setPlainText(original_draft) if isValid(widget) else None)
    widget.chat_input.setPlainText(expected_draft)
    chat_before = widget._chat.snapshot()
    yield from authoring.review_file(ex, window, root / "cdk/START_HERE.md")
    yield from ex.film_cue("04a", window=window)
    yield from ex.film_barrier()
    yield from authoring.review_file(ex, window, root / "UI_TASK.md")
    yield from ex.film_cue("04b", window=window, target=widget.chat_input)
    yield from ex.film_barrier()
    if widget.chat_input.toPlainText() != expected_draft:
        raise AssertionError("Pickup changed the exact unsent authoring draft")
    # The following review illustrates the completed original turn. Do not
    # leave the pickup's temporary pre-send draft on that completed screen.
    widget.chat_input.clear()
    for row in archived:
        yield from authoring.review_file(ex, window, Path(row["path"]))
        yield from ex.film_cue(row["scene"], window=window)
        yield from ex.film_barrier()
    if (widget.agent_chat_controller.state.worker is not None or widget._chat.snapshot() != chat_before
            or widget.chat_input.toPlainText()):
        raise AssertionError("Pickup changed chat history or submitted the presentation draft")
    draft_sha = sha256(expected_draft.encode()).hexdigest()
    widget.chat_input.setPlainText(original_draft)
    ex.set_host(ex.selector)
    yield ex.wait(cleanup.cleanup_ready, "Pickup Code window drained without a native turn", 50)
    cleanup.require_complete()
    yield from _drain(ex, ex.manager_lease)
    after = snapshot_sources(root, ex.output, "pickup-source-after")
    history_after = _history(config)
    _history_unchanged(history_before, history_after)
    if ({p: r["sha256"] for p, r in before["files"].items()}
            != {p: r["sha256"] for p, r in after["files"].items()}
            or _documents(root, original) != documents or _archived_reviews(original) != archived):
        raise AssertionError("Presentation pickup changed plugin sources or delivered documents")
    if (_file(provenance["source_report"])["sha256"] != provenance["source_report_sha256"]
            or _file(provenance["v1_authoring_receipt"])["sha256"] != provenance["v1_authoring_receipt_sha256"]):
        raise AssertionError("Original author report/receipt changed during the presentation pickup")
    budget_after = ex.context.model_budget.snapshot()
    if any(budget_before.get(k) != budget_after.get(k) for k in ("requests", "records", "actual_tokens")):
        raise AssertionError("Presentation pickup unexpectedly consumed model usage")
    receipt = {"format": "screph.plugin-authoring-film.pickups.v1", "pickup_provenance": provenance,
        "documents": documents, "archived_v1_reviews": archived,
        "creation_dialog": rejected, "source_before": before, "source_after": after,
        "history_before": history_before, "history_after": history_after,
        "history_contents_unchanged": True, "native_bindings_unchanged": True,
        "history_note": "Normal Code close may save identical transcripts and update index timestamps; no New/select/send.",
        "code_draft_sha256": draft_sha, "task_submitted": False, "plugin_created": False,
        "sources_unchanged": True, "model_requests": 0,
        "checks": {"original_author_passed": True, "original_shutdown_passed": True,
                   "original_task_exact": True, "current_objective_exact": True,
                   "delivered_cdk_integrity": True, "archived_v1_reviews_exact": True,
                   "creation_rejected": True, "code_draft_unsent": True},
        "original_creation_evidence": "source_report; these clips only replace presentation shots"}
    path = ex.output / "presentation-pickups-receipt.json"
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence.update(pickup_receipt=str(path), pickup_receipt_sha256=sha256(path.read_bytes()).hexdigest(),
                             model_requests=0, sources_unchanged=True, native_bindings_unchanged=True,
                             history_contents_unchanged=True)
