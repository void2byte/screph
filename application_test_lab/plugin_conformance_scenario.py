"""Live UI conformance over an explicitly connected external test fixture.

No fixture implementation imports, model turns, main settings/account windows,
input backends, capture recording or training. Runtime uses only a Lab memory target.
"""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import monotonic
import psutil

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget
from shiboken6 import isValid

from .journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from .journeys.local_tasks import worker
from .plugin_conformance_catalog import ABSENT_ID, EXERCISE_ID, IDS
from .plugin_conformance_fixture import verify_fixture
from .plugin_scenario import (_OwnedWindow, _capture, _drain, _open_manager, _require,
                              _reveal, _select, _show_contribution)
from .runtime_cleanup import register_runtime_cleanup

KINDS = frozenset({"application", "mode", "code", "selector", "capture", "cv", "learning", "agent", "runtime"})


def create(context, parameters=None, parent=None, *, scenario_id=EXERCISE_ID):
    if scenario_id not in IDS:
        raise ValueError("Unknown plugin conformance scenario")
    return LiveJourneyExecution(context, scenario_id=scenario_id, parameters=parameters or {},
        journey=_exercise if scenario_id == EXERCISE_ID else _absent, parent=parent,
        prepare=False, manage_canvas=False)


def _kinds(value):
    values = tuple(item.strip() for item in str(value).split(",") if item.strip())
    if len(values) != len(set(values)) or set(values) - KINDS:
        raise ValueError("Unknown or duplicate conformance workspace kind")
    return values


def _load_fixture(run):
    from .journeys.explorer_items_runtime import require_disposable_settings
    require_disposable_settings(run)
    root = Path(str(run.parameters.get("fixture_path", ""))).expanduser()
    digest = str(run.parameters.get("fixture_receipt_sha256", ""))
    if not root.is_absolute() or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise PrerequisiteUnavailable("Select an external fixture path and exact fixture-receipt.json SHA-256")
    def read():
        source = root / "fixture-receipt.json"
        with source.open("rb") as stream:
            raw = stream.read(128001)
        if len(raw) > 128000 or sha256(raw).hexdigest() != digest:
            raise ValueError("Conformance receipt integrity mismatch")
        receipt = verify_fixture(root, allow_owned_changes=True)
        return receipt
    receipt = yield from worker(run, read, operation="plugins.conformance.verify", timeout_seconds=15)
    if receipt["plugin_id"] != "lab.conformance":
        raise ValueError("Unexpected conformance fixture identity")
    run.fixture, run.fixture_root = receipt, root.resolve(strict=True)
    run.final_evidence.update(fixture_path=str(run.fixture_root), fixture_receipt_sha256=digest,
        manifest_sha256=receipt["manifest_sha256"], operations=[], workspaces={}, model_requests=0,
        protected_windows="main settings and account are not accessed", runtime_target_execution=False,
        process_id=os.getpid(), process_create_time=psutil.Process().create_time())
    return receipt


def _panel(host, kind):
    if host is None:
        return None
    errors = getattr(host, "errors", {}) or getattr(host, "error", "")
    if errors:
        raise AssertionError("Host install errors: " + str(errors))
    mount = host.mounts.get("lab.conformance")
    if mount is None:
        return None
    roots = (list(mount.containers.values()) if hasattr(mount, "containers") else list(mount.widgets))
    name = "conformance" + kind.title() + "Panel"
    matches = []
    for root in roots:
        if root.objectName() == name:
            matches.append(root)
        # Actual root type is QWidget, discovered only inside this mount.
        candidate = root.findChild(QWidget, name)
        if candidate is not None:
            matches.append(candidate)
    unique = {id(widget): widget for widget in matches}
    if len(unique) > 1:
        raise AssertionError("Ambiguous conformance panel within one mount")
    return next(iter(unique.values()), None)


def _receipt(panel):
    status = panel.findChild(QLabel, panel.objectName().removesuffix("Panel") + "Status")
    if status is None:
        raise AssertionError("Conformance status control is missing")
    raw = status.property("conformanceReceipt")
    if not isinstance(raw, str):
        raise AssertionError("Conformance callback receipt is missing")
    if len(raw) > 12000:
        raise ValueError("Conformance status is oversized")
    return json.loads(raw)


def _describe_control(panel):
    name = panel.objectName().removesuffix("Panel") + "Describe"
    button = panel.findChild(QAbstractButton, name)
    if button is None:
        raise AssertionError("Conformance Describe control is missing")
    return button


def _click(run, panel, operation, *, expected=None, writable=False):
    name = panel.objectName().removesuffix("Panel") + operation
    button = panel.findChild(QAbstractButton, name)
    kind = panel.objectName().removeprefix("conformance").removesuffix("Panel").lower()
    if button is None:
        record = {"workspace_kind": kind, "operation": operation, "status": "unavailable",
                  "value": {"reason": "capability_button_absent"}}
    else:
        yield from _reveal(run, button, control=True)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
        # Freeze the synchronous callback receipt before a bounded job's queued
        # completion can replace the status label in the next event-loop turn.
        record = {"workspace_kind": kind, **_receipt(panel)}
        _require(run, "Actual fixture callback: " + name, operation, record["operation"])
    run.final_evidence["operations"].append(record)
    if record["status"] == "error":
        raise AssertionError("Conformance operation failed: " + json.dumps(record, ensure_ascii=False))
    if expected is not None and record["status"] != "unavailable":
        _require(run, "Public capability outcome: " + name, expected, record["status"])
    if writable and run.parameters.get("require_writable", False) and record["status"] == "unavailable":
        raise PrerequisiteUnavailable("Owned writable prerequisite missing: " + name)
    return record


def _poll_document(run, panel):
    for _ in range(40):
        record = yield from _click(run, panel, "DocumentStatus", expected="ok")
        if record["status"] == "unavailable":
            return record
        state = record["value"].get("state")
        if state == "completed":
            return record
        if state in {"failed", "cancelled"}:
            raise AssertionError("Document operation did not complete: " + json.dumps(record))
        yield run.settle(.1)
    raise TimeoutError("Owned document operation exceeded bounded UI polling")


def _seed_owned_data(run):
    """Owner bootstrap only: one image/frame/sample; no model or live source."""
    from PySide6.QtGui import QImage
    from .canvas.scene import CanvasScene
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from learning_workspace.workflows.datasets import create_empty_dataset
    from learning_data import CLASSIFICATION_TASK_REF, ClassificationDraftStore, ImageSampleImport, MediaSourceKind
    from project_core import ArtifactStore
    from .plugin_conformance_fixture import bind_fixture_data
    capture = run.selector.screen_capture_widget
    if capture.get_frame_count() or capture.has_pending_media_import() or capture.is_recording():
        raise PrerequisiteUnavailable("Owned conformance bootstrap requires an empty idle disposable Capture timeline")
    coordinator = run.context.ensure_learning()
    if coordinator._training_data_locked():
        raise PrerequisiteUnavailable("Learning must be idle for owned fixture bootstrap")
    scene = CanvasScene(run.selector, run.context, performance=run.performance)
    scene.prepare()
    run.defer(scene.close)
    run.canvas.set_image_source(CanvasImageSource.from_qimage(QImage(str(run.fixture_root / "source.png"))))
    previous_selection = capture.get_timeline_selection_snapshot()
    run.audit.watch("conformance.capture_frame_count", capture.get_frame_count)
    def restore_capture():
        capture.controller.clear_frames()
        capture.controller.apply_timeline_selection_snapshot(previous_selection)
    run.defer(restore_capture)
    if not capture.controller.source_controller.replace_media_sources([str(run.fixture_root / "source.png")]):
        raise AssertionError("Capture rejected the owned PNG fixture")
    yield run.wait(lambda: capture.get_frame_count() == 1 and not capture.has_pending_media_import(),
                   "Owned single-frame Capture bootstrap completed", 30)
    # Imported Capture data can replace the Canvas image; retain exactly the
    # known pixels as canonical source before public authoring actions begin.
    run.canvas.set_image_source(CanvasImageSource.from_qimage(QImage(str(run.fixture_root / "source.png"))))
    coordinator._ensure_project_scope(open_canvas_sample=False)
    scope = Path(coordinator._scope_root).resolve()
    if not scope.is_relative_to(run.context.workspace_root.resolve()):
        raise ValueError("Learning bootstrap scope is outside the owned Lab workspace")
    previous_database = coordinator._current_database_path
    def restore_learning():
        coordinator._close_store()
        if previous_database:
            coordinator._open_dataset(previous_database, open_canvas_sample=False)
    run.defer(restore_learning)
    database, draft_id, _revision, _classes = create_empty_dataset(coordinator,
        name="Conformance disposable", task_ref=CLASSIFICATION_TASK_REF,
        class_names=("Conformance",), open_canvas_sample=False)
    artifact_root = Path(coordinator._artifacts.root_dir)
    fixture_id = run.fixture["fixture_id"]
    def seed_sample():
        raw = (run.fixture_root / "source.png").read_bytes()
        artifact = ArtifactStore(artifact_root).write_bytes("conformance/" + fixture_id + "/source.png", raw,
            media_type="image/png", file_ext="png", producer="application_test_lab.conformance")
        with ClassificationDraftStore.open(database) as store:
            store.add_samples((ImageSampleImport(sample_id="sample:conformance-" + fixture_id,
                artifact=artifact, width=64, height=48, original_name="source.png",
                source_kind=MediaSourceKind.FILE, source_ref="lab:conformance:" + fixture_id),),
                expected_revision=store.revision)
        return {"database": database, "draft_id": draft_id, "sample_count": 1}
    sample = yield from worker(run, seed_sample, operation="plugins.conformance.seed_sample", timeout_seconds=15)
    coordinator._refresh_dataset_choices(preferred_path=database, open_canvas_sample=False)
    if coordinator.current_store is None or coordinator.current_store.draft_id != draft_id:
        coordinator._open_dataset(database, open_canvas_sample=False)
    _require(run, "Learning bound the one-sample disposable draft", draft_id, coordinator.current_store.draft_id)
    project_id = run.canvas.data_manager.current_project_id
    timeline_id = capture.temporal_source_service.revision_snapshot()["timeline_id"]
    original_digest = run.parameters["fixture_receipt_sha256"]
    def bind():
        result = bind_fixture_data(run.fixture_root, expected_receipt_sha256=original_digest,
            project_id=project_id, capture_timeline_id=timeline_id, learning_draft_id=draft_id)
        previous = run.output / "original-fixture-receipt.json"
        previous.write_bytes(result.pop("previous_receipt_bytes"))
        result["previous_receipt_path"] = str(previous)
        return result
    binding = yield from worker(run, bind, operation="plugins.conformance.bind_owned_data", timeout_seconds=15)
    run.fixture = binding["receipt"]
    run.final_evidence.update(seed={**sample, "project_id": project_id, "capture_timeline_id": timeline_id,
                                   "source_image_sha256": sha256((run.fixture_root / "source.png").read_bytes()).hexdigest()},
        rebound_fixture_receipt_sha256=binding["receipt_sha256"],
        original_fixture_receipt_path=binding["previous_receipt_path"],
        manifest_unchanged=binding["manifest_unchanged"])


def _exercise_panel(run, host, kind):
    panel = _panel(host, kind)
    if panel is None:
        return False
    run.final_evidence["workspaces"][kind] = {"state": "mounted", "object_name": panel.objectName()}
    yield from _reveal(run, _describe_control(panel), control=True)
    for operation in ("Describe", "Increment", "Increment", "MutateChild", "HideChild", "AddChild"):
        record = yield from _click(run, panel, operation, expected="ok")
        if operation == "Increment":
            counter = panel.findChild(QLabel, panel.objectName().removesuffix("Panel") + "Counter")
            _require(run, "Counter widget reflects each real click", str(record["value"]["counter"]), counter.text())
        if operation == "MutateChild":
            child = panel.findChild(QLabel, panel.objectName().removesuffix("Panel") + "Child")
            _require(run, "Owned child text changed in actual widget", "Changed owned child", child.text())
        if operation == "HideChild":
            child = panel.findChild(QLabel, panel.objectName().removesuffix("Panel") + "Child")
            _require(run, "Owned child is genuinely hidden", True, child.isHidden())
        if operation == "AddChild":
            child = panel.findChild(QLabel, panel.objectName().removesuffix("Panel") + "AddedChild")
            _require(run, "Owned child was actually added", True, child is not None and child.isVisible())
    mount = host.mounts["lab.conformance"]
    for action in mount.actions:
        if action.objectName().startswith(panel.objectName().removesuffix("Panel")):
            _require(run, "Published plugin QAction is available", True, action.isVisible() and action.isEnabled())
            previous = panel.findChild(QLabel, panel.objectName().removesuffix("Panel") + "Counter").text()
            action.trigger()
            _require(run, "Actual plugin QAction changes counter", str(int(previous) + 1),
                     panel.findChild(QLabel, panel.objectName().removesuffix("Panel") + "Counter").text())
    for operation in ("UnknownService", "InvalidSlot"):
        yield from _click(run, panel, operation, expected="rejected")
    description = (yield from _click(run, panel, "Describe", expected="ok"))["value"]
    services = set(description.get("services", ()))
    run.final_evidence["workspaces"][kind]["capabilities"] = description
    if "plugin.preferences" in services:
        for operation in ("PreferencesRead", "PreferencesWrite", "PreferencesStale", "PreferencesRestore"):
            yield from _click(run, panel, operation, expected="rejected" if operation == "PreferencesStale" else "ok")
    if "settings.appearance" in services:
        record = yield from _click(run, panel, "AppearanceRead", expected="ok")
        _require(run, "Appearance exposes only configured language and theme", ["language", "ui.theme"],
                 sorted(record["value"]["values"]))
        _require(run, "Appearance contract is read-only", "read_only", record["value"]["access"])
    if "ui.workspace" in services:
        before = yield from _click(run, panel, "UiCatalog", expected="ok")
        for operation in ("UiHide", "UiStale", "UiRename", "UiReset", "UiUnknownAction"):
            yield from _click(run, panel, operation, expected="rejected" if operation in {"UiStale", "UiUnknownAction"} else "ok")
        after = yield from _click(run, panel, "UiCatalog", expected="ok")
        baseline = [(row["id"], row["visible"], row["title"]) for row in before["value"]["surfaces"]]
        restored = [(row["id"], row["visible"], row["title"]) for row in after["value"]["surfaces"]]
        _require(run, "Presentation overrides restore owner state: " + kind, baseline, restored)
        for _ in range(2):
            yield from _click(run, panel, "UiAction", expected="ok")
    for service, operation in (("selector.commands", "SelectorRead"), ("capture.workspace", "CaptureRead"),
            ("learning.workspace", "LearningRead"), ("runtime.workspace", "RuntimeRead")):
        if service in services:
            yield from _click(run, panel, operation, expected="ok")
    if "runtime.workspace" in services:
        yield from _click(run, panel, "RuntimeActions", expected="ok")
        yield from _click(run, panel, "RuntimeUnknownAction", expected="rejected")
        if kind == "runtime":
            control = run.runtime_controller
            _require(run, "Harmless Runtime counter starts at zero", 0, control.state.control_snapshot.state["counter"])
            for expected in (1, 2):
                record = yield from _click(run, panel, "RuntimeIncrement", expected="ok", writable=True)
                _require(run, "Actual owner acknowledges memory increment", "applied", record["value"]["status"])
                _require(run, "Independent public Runtime state reflects the increment", expected,
                         control.state.control_snapshot.state["counter"])
                yield from _click(run, panel, "RuntimeStale", expected="rejected")
                _require(run, "Stale command leaves memory counter unchanged", expected,
                         control.state.control_snapshot.state["counter"])
            run.final_evidence["runtime_target_execution"] = "lab_memory_counter_only"
    if "selector.commands" in services:
        for operation in ("SelectorQuery", "SelectorQueryPage", "SelectorInspect", "SelectorPreviewRename", "SelectorDiscard",
                          "SelectorReuseToken", "SelectorPreviewRename", "SelectorApply", "SelectorReuseToken"):
            yield from _click(run, panel, operation, expected="rejected" if operation == "SelectorReuseToken" else "ok",
                              writable=operation in {"SelectorPreviewRename", "SelectorApply"})
    if "capture.workspace" in services:
        for operation in ("CapturePreview", "CaptureDiscard", "CaptureReuseToken", "CapturePreview", "CaptureApply", "CaptureReuseToken", "CaptureRestore"):
            yield from _click(run, panel, operation, expected="rejected" if operation == "CaptureReuseToken" else "ok", writable=True)
    if "learning.workspace" in services:
        for operation in ("LearningPreviewExcluded", "LearningDiscard", "LearningReuseToken", "LearningPreviewExcluded", "LearningApply",
                          "LearningReuseToken", "LearningPreviewReview", "LearningApply", "LearningPreviewLabel", "LearningApply", "LearningRestore"):
            yield from _click(run, panel, operation, expected="rejected" if operation == "LearningReuseToken" else "ok", writable=True)
    if "agent.workspace" in services:
        for operation in ("AgentRead", "AgentStale", "AgentStage"):
            record = yield from _click(run, panel, operation, expected="rejected" if operation == "AgentStale" else "ok")
            if operation == "AgentStage" and record["status"] == "ok":
                _require(run, "Agent draft does not submit a task", False, record["value"]["task_submitted"])
    # Every host owns its own finite job. Polling uses actual Lifecycle buttons.
    yield from _click(run, panel, "StartJob", expected="ok")
    cancelled = yield from _click(run, panel, "CancelJob", expected="ok")
    _require(run, "Explicit cancel reached a running bounded job: " + kind, True, cancelled["value"]["requested"])
    for _ in range(12):
        lifecycle = yield from _click(run, panel, "Lifecycle", expected="ok")
        if not lifecycle["value"]["running"]:
            break
        yield run.settle(.05)
    _require(run, "Bounded plugin job drained: " + kind, False, lifecycle["value"]["running"])
    if run.parameters.get("screenshots", True):
        yield from _reveal(run, _describe_control(panel), control=True)
        run.final_evidence["workspaces"][kind]["screenshot"] = _capture(run, panel.window(), "conformance-" + kind)
    return True


def _exercise_mode(run):
    from screen_selector.cv.extension_policy import panel_context, panel_policy
    from mode_plugins.surfaces import CV_BLOCK_SURFACES, available_surfaces
    picker = run.selector.program_mode_combo
    original = picker.selection(picker.currentIndex())
    run.defer(_select, picker, *original)
    _select(picker, "gui_automation", "default")
    yield run.wait(lambda: panel_context(run.panel) == ("gui_automation", "default"), "Default context ready")
    yield run.settle()
    baseline = {key: getattr(run.panel, CV_BLOCK_SURFACES[key]).isHidden() for key in available_surfaces(run.panel)}
    _select(picker, "gui_automation", "lab_conformance")
    yield run.wait(lambda: panel_context(run.panel) == ("gui_automation", "lab_conformance"), "Conformance mode context ready")
    yield run.settle()
    declared = panel_policy(run.panel).hidden_surfaces & baseline.keys()
    _require(run, "Fixture declares both intended CV restrictions", True,
             {"cv.automatic", "cv.secondary"} <= declared)
    hidden = {key: getattr(run.panel, CV_BLOCK_SURFACES[key]).isHidden() for key in declared}
    _require(run, "Mode policy hides the declared surfaces", {key: True for key in declared}, hidden)
    _select(picker, "gui_automation", "default")
    yield run.wait(lambda: panel_context(run.panel) == ("gui_automation", "default"), "Conformance policy removed before authoring")
    yield run.settle()
    restored = {key: getattr(run.panel, CV_BLOCK_SURFACES[key]).isHidden() for key in baseline}
    _require(run, "Mode policy restores the previous surfaces", baseline, restored)
    _select(picker, "gui_automation", "lab_conformance")
    yield run.wait(lambda: panel_context(run.panel) == ("gui_automation", "lab_conformance"), "Conformance authoring context ready")
    host = run.panel.extension_host
    mounted = yield from _exercise_panel(run, host, "mode")
    if mounted:
        panel = _panel(host, "mode")
        for operation in ("TargetRead", "TargetSelect", "TargetInvalid", "TargetRestore"):
            yield from _click(run, panel, operation, expected="rejected" if operation == "TargetInvalid" else "ok", writable=True)
        for operation in ("ImageSnapshot", "TargetRead", "Capture", "PreviewRegions", "DiscardRegions", "ReuseRegionToken",
                          "PreviewRegions", "ApplyRegions", "ReuseRegionToken", "CVRead", "CVPreview", "CVDiscard",
                          "CVReuseToken", "CVPreview", "CVApply", "CVReuseToken", "CVInvalid", "CVPublish", "CVPublishAgain"):
            if operation == "PreviewRegions":
                yield from _click(run, panel, "Capture", expected="ok", writable=True)
            yield from _click(run, panel, operation, expected="rejected" if operation in {
                "ReuseRegionToken", "CVReuseToken", "CVInvalid", "CVPublishAgain"} else "ok", writable=operation not in {"TargetRead", "CVRead", "ImageSnapshot"})
    _select(picker, "gui_automation", "default")
    yield run.wait(lambda: panel_context(run.panel) == ("gui_automation", "default"), "Conformance policy removed")
    # Applying a pipeline intentionally changes the owner's processing mode and
    # therefore its available panels. The unchanged-owner round trip above
    # checks policy restoration without mistaking authoring effects for leaks.
    cached = host.mounts["lab.conformance"]
    yield run.wait(lambda: all(container.isHidden() and not container.isEnabled()
                              for container in cached.containers.values()),
                   "Inactive cached mode contribution is hidden and disabled")
    _require(run, "Inactive mode actions are hidden and disabled", True,
             all(not action.isVisible() and not action.isEnabled() for action in cached.actions))
    try:
        panel.host.describe()
    except RuntimeError as error:
        _require(run, "Previous mode host rejects access after context switch", "extension_context_inactive", str(error))
    else:
        raise AssertionError("Inactive cached mode host still authorizes access")
    _select(picker, *original)
    yield run.wait(lambda: panel_context(run.panel) == original, "Original context restored")
    return mounted


def _exercise_code(run, *, seed_probe=True):
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    from ide_interaction.codegen.local_state_service import get_codegen_local_state_path
    if QApplication.platformName() != "windows" or not inspect_monaco_widget_prerequisites().ready_for_runtime:
        return False
    if any(isinstance(window, CodegenWindow) for window in QApplication.topLevelWidgets()):
        raise PrerequisiteUnavailable("Close pre-existing Code windows before owned conformance")
    local_state = Path(get_codegen_local_state_path())
    old_state = local_state.read_bytes() if local_state.is_file() else None
    def restore_local_state():
        if old_state is None:
            local_state.unlink(missing_ok=True)
        else:
            local_state.parent.mkdir(parents=True, exist_ok=True)
            local_state.write_bytes(old_state)
    run.defer(restore_local_state)
    root = run.fixture_root / "workspace"
    source = root / "probe.txt"
    # A previous successful run leaves the reviewed replacement on disk. Seed
    # only this receipt-owned probe so every run tests an actual text change.
    if seed_probe:
        expected = run.fixture["files"]["workspace/probe.txt"]
        baseline = next((raw for raw in (b"Disposable conformance probe.\n",
                                         b"Disposable conformance probe.\r\n")
                         if sha256(raw).hexdigest() == expected), None)
        _require(run, "Code seed matches the original emitted probe", True, baseline is not None)
        yield from worker(run, lambda: source.write_bytes(baseline),
                          operation="plugins.conformance.seed_owned_probe", timeout_seconds=10)
    window = open_codegen_workspace_file(root, source, settings_manager=run.selector.settings_manager)
    lease = _OwnedWindow(window, "conformance.code")
    register_runtime_cleanup(run, lease)
    window.resize(1440, 900)
    window.showNormal()
    widget = window.codegen_widget
    yield run.wait(lambda: widget.editor_session_controller.is_bound_to_path(source), "Owned Code probe opened", 40)
    bridge = widget.editor_session_controller.host.bridge
    yield run.wait(lambda: bool(bridge.is_ready and bridge.applied_configuration), "Actual Monaco ready", 40)
    host = widget.code_plugin_host
    panel = _panel(host, "code")
    if panel is None:
        run.final_evidence["workspaces"]["code"] = {"state": "absent", "actual_owner_opened": True}
        yield from _drain(run, lease)
        return False
    yield from _show_contribution(run, panel)
    if widget.code_panel.isVisible():
        QTest.mouseClick(window.runtime_console_dock.maximize_button, Qt.MouseButton.LeftButton)
    mounted = yield from _exercise_panel(run, host, "code")
    for operation in ("Snapshot", "OpenFile", "OutsidePath", "BadGeneration", "InvalidTask", "StageTask"):
        yield from _click(run, panel, operation, expected="rejected" if operation in {"OutsidePath", "BadGeneration", "InvalidTask"} else "ok")
    services = run.final_evidence["workspaces"]["code"]["capabilities"].get("services", ())
    if "code.documents" in services:
        changed = False
        for operation in ("Documents", "DocumentRead", "DocumentStale", "DocumentPreview", "DocumentDiscard", "DocumentReusePreview",
                          "DocumentPreview", "DocumentApply", "DocumentReusePreview", "DocumentSave", "DocumentRead"):
            record = yield from _click(run, panel, operation, expected="rejected" if operation in {"DocumentStale", "DocumentReusePreview"} else "ok", writable=True)
            if record["status"] == "ok" and record["value"].get("state") == "pending":
                completed = yield from _poll_document(run, panel)
                if operation == "DocumentApply":
                    changed = True
                    _require(run, "Owned document replacement acknowledged", True, completed["value"]["mutation_applied"])
                if operation == "DocumentSave":
                    _require(run, "Owned document saved through editor", False, completed["value"].get("dirty"))
                if operation == "DocumentRead" and changed:
                    _require(run, "Read returns the exact edited document", "Conformance reviewed replacement.\n", completed["value"].get("text"))
        if changed:
            text = yield from worker(run, lambda: source.read_text(encoding="utf-8"), operation="plugins.conformance.saved_probe", timeout_seconds=10)
            _require(run, "Saved file independently matches the editor edit", "Conformance reviewed replacement.\n", text)
            run.final_evidence["saved_probe_sha256"] = sha256(text.encode()).hexdigest()
    _require(run, "Code conformance did not run a model", False, widget._tasks.any_running())
    yield from _drain(run, lease)
    return mounted


def _exercise(run):
    receipt = yield from _load_fixture(run)
    from application_plugins.preferences import list_connections
    row = next((row for row in list_connections() if row["id"] == receipt["plugin_id"]), None)
    if row is None or not row["enabled"] or row["manifest_sha256"] != receipt["manifest_sha256"]:
        raise PrerequisiteUnavailable("Connect this exact fixture through Extensions, then restart before exercise")
    required = _kinds(run.parameters.get("required_kinds", "application,mode,code,selector,capture,cv"))
    optional = _kinds(run.parameters.get("optional_kinds", "learning,agent,runtime"))
    requested = tuple(dict.fromkeys((*required, *optional)))
    if run.parameters.get("require_writable", False):
        yield from _seed_owned_data(run)
    for kind in requested:
        mounted = False
        if kind == "application":
            yield from _open_manager(run)
            run.manager.resize(1200, 900)
            mounted = yield from _exercise_panel(run, run.manager.plugin_host, kind)
            yield from _drain(run, run.manager_lease)
        elif kind == "mode":
            mounted = yield from _exercise_mode(run)
        elif kind == "code":
            mounted = yield from _exercise_code(run)
        else:
            owner = {"selector": run.selector, "capture": run.selector.screen_capture_widget,
                     "cv": run.panel}.get(kind)
            if kind == "learning":
                coordinator = run.context.ensure_learning()
                owner = coordinator
            if kind == "agent":
                from ai_agent.ui.selector_integration import open_selector_agent_workspace
                from ai_agent.ui.workspace import AgentWorkspaceWindow
                if any(isinstance(window, AgentWorkspaceWindow) for window in QApplication.allWidgets()):
                    raise PrerequisiteUnavailable("Close pre-existing Agent windows before owned conformance")
                run.preserve_setting("ai_agent.enabled", True)
                try:
                    owner = open_selector_agent_workspace(run.selector)
                except RuntimeError as error:
                    run.final_evidence["workspaces"][kind] = {"state": "unavailable", "reason": str(error)}
                if owner is not None:
                    owner.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
                    owned_agent = owner
                    def release_agent_cache():
                        if isValid(run.selector) and getattr(run.selector, "ai_agent_workspace", None) is owned_agent:
                            run.selector.ai_agent_workspace = None
                    owner.destroyed.connect(release_agent_cache)
                    lease = _OwnedWindow(owner, "conformance.agent")
                    register_runtime_cleanup(run, lease)
                    owner.resize(1280, 840)
                    owner.showNormal()
                    previous_session = owner.store.session_id
                    yield from _reveal(run, owner.views.history_panel.new_button, control=True)
                    QTest.mouseClick(owner.views.history_panel.new_button, Qt.MouseButton.LeftButton)
                    yield run.wait(lambda: owner.store.session_id != previous_session and not owner.is_chat_busy(),
                                   "Owned Agent conversation created without inference", 15)
            if kind == "runtime":
                from runtime.workbench.ui import RunInspectionWindow
                from .plugin_conformance_runtime import create_controller
                run.runtime_controller = create_controller()
                owner = RunInspectionWindow(run.runtime_controller, run.selector)
                owner.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
                owner.show()
                lease = _OwnedWindow(owner, "conformance.runtime")
                register_runtime_cleanup(run, lease)
            host = getattr(owner, "workspace_plugin_host", None) if owner is not None else None
            if owner is not None and kind in {"agent", "runtime"}:
                owner.resize(1280, 840)
                owner.showNormal()
            mounted = yield from _exercise_panel(run, host, kind)
            if owner is not None and kind in {"agent", "runtime"}:
                yield from _drain(run, lease)
        if not mounted:
            run.final_evidence["workspaces"].setdefault(kind, {"state": "unavailable", "reason": "owner_mount_not_available"})
            if kind in required:
                raise PrerequisiteUnavailable("Required owner contribution unavailable: " + kind)
    run.final_evidence["not_exercised"] = [
        "project.target.prepare/open_code/open_package: separate save/handoff UI flows; controls exist but are not invoked here",
        "code.documents.cancel during an unfinished native operation: owned cancel control exists; no forced slow editor operation",
    ]
    run.final_evidence["coverage"] = {status: sum(row["status"] == status for row in run.final_evidence["operations"])
                                      for status in ("ok", "rejected", "unavailable", "error")}
    if run.parameters.get("disable_after", False):
        yield from _disable_fixture(run)


def _disable_fixture(run):
    from application_plugins.preferences import list_connections
    yield from _open_manager(run)
    manager = run.manager
    matches = [index for index, row in enumerate(manager._connections)
               if row["id"] == run.fixture["plugin_id"] and Path(row["path"]).resolve() == run.fixture_root]
    _require(run, "One exact fixture connection appears in actual manager", 1, len(matches))
    item = manager.list_widget.item(matches[0])
    manager.list_widget.scrollToItem(item)
    yield from _reveal(run, manager.list_widget, control=True)
    rectangle = manager.list_widget.visualItemRect(item)
    _require(run, "Fixture connection row is reachable", True, manager.list_widget.viewport().rect().contains(rectangle.center()))
    QTest.mouseClick(manager.list_widget.viewport(), Qt.MouseButton.LeftButton, pos=rectangle.center())
    _require(run, "Selected connection is exact fixture", run.fixture["plugin_id"], manager._selected()["id"])
    _require(run, "Fixture is enabled before actual UI toggle", True, manager._selected()["enabled"])
    yield from _reveal(run, manager.toggle_button, control=True)
    QTest.mouseClick(manager.toggle_button, Qt.MouseButton.LeftButton)
    def persisted():
        row = next((row for row in list_connections() if row["id"] == run.fixture["plugin_id"]), None)
        return not manager._jobs and row is not None and row["enabled"] is False
    yield run.wait(persisted, "Actual Extensions toggle persisted disabled connection", 30)
    expected = manager.tr("Изменения сохранены. Перезапустите Screph для применения.")
    _require(run, "Owner displays restart-required status", expected, manager.status.text())
    row = next(row for row in list_connections() if row["id"] == run.fixture["plugin_id"])
    data = {"format": "screph.conformance-disable.v1", "plugin_id": row["id"], "connection": row,
            "manifest_sha256": run.fixture["manifest_sha256"], "fixture_path": str(run.fixture_root),
            "fixture_receipt_sha256": run.final_evidence.get("rebound_fixture_receipt_sha256", run.parameters["fixture_receipt_sha256"]),
            "restart_required": True, "process_id": os.getpid(), "process_create_time": psutil.Process().create_time(),
            "restart_notice": manager.status.text()}
    path = run.output / "disable.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    run.final_evidence.update(disable_receipt=str(path), disable_receipt_sha256=sha256(path.read_bytes()).hexdigest(),
                              disabled_connection=row, restart_required=True)
    yield from _drain(run, run.manager_lease)


def _absent(run):
    receipt = yield from _load_fixture(run)
    from application_plugins.catalog import load_contributions, load_mode_plugins
    from application_plugins.preferences import list_connections
    from mode_plugins.catalog import get_registry
    path = Path(str(run.parameters.get("disable_receipt", "")))
    digest = str(run.parameters.get("disable_receipt_sha256", ""))
    if not path.is_absolute() or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise PrerequisiteUnavailable("Select the exact disable receipt and SHA-256 from exercise")
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536 or sha256(raw).hexdigest() != digest:
        raise ValueError("Disable receipt integrity mismatch")
    disabled = json.loads(raw)
    if (disabled.get("format") != "screph.conformance-disable.v1" or disabled.get("plugin_id") != receipt["plugin_id"]
            or disabled.get("fixture_receipt_sha256") != run.parameters["fixture_receipt_sha256"]
            or disabled.get("manifest_sha256") != receipt["manifest_sha256"]):
        raise ValueError("Disable receipt does not identify this exact fixture")
    _require(run, "Absence runs after a genuine native process restart", False,
             (disabled["process_id"], disabled["process_create_time"]) == (os.getpid(), psutil.Process().create_time()))
    row = next((row for row in list_connections() if row["id"] == receipt["plugin_id"]), None)
    _require(run, "Fixture connection is disabled or disconnected", True, row is None or row["enabled"] is False)
    for kind in ("application", "code", "workspace"):
        _require(run, "Fresh catalog excludes fixture: " + kind, False,
                 any(item.id == receipt["plugin_id"] for item in load_contributions(kind)))
    modes, errors = load_mode_plugins()
    _require(run, "Fresh mode catalog excludes fixture", False, any(item.id == receipt["plugin_id"] for item in modes))
    _require(run, "Fresh mode registry excludes fixture context", False,
             any(item.id == receipt["plugin_id"] for item in get_registry().contexts("gui_automation")))
    for kind, owner in (("selector", run.selector), ("capture", run.selector.screen_capture_widget), ("cv", run.panel)):
        host = getattr(owner, "workspace_plugin_host", None)
        _require(run, "Actual owner mount excludes fixture: " + kind, False,
                 host is not None and receipt["plugin_id"] in host.mounts)
    _require(run, "Disconnected fixture sources remain on disk", True, (run.fixture_root / "screph-plugin.json").is_file())
    yield from _open_manager(run)
    _require(run, "Actual Extensions host excludes disabled fixture", False, receipt["plugin_id"] in run.manager.plugin_host.mounts)
    yield from _drain(run, run.manager_lease)
    opened = yield from _exercise_code(run, seed_probe=False)
    _require(run, "Actual Code owner excludes disabled fixture", False, opened)
    run.final_evidence["catalog_errors"] = errors


__all__ = ["create", "KINDS"]
