"""Durable state across real process restarts; destructive checks own a child session."""

import hashlib
import json
from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QAbstractButton, QApplication, QMessageBox
from PySide6.QtGui import QColor

from ..controller import LaunchSettings, TestLabController
from ..execution import ScenarioExecution
from ..plans import RunPlan
from ..reports import write_document
from . import cv


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def observe_timeline_restore(ex):
    """Detect obsolete import prompts without approving a project mutation."""
    title = QCoreApplication.translate("ProjectTimelineStateService", "Сохранённый таймлайн проекта")
    body = QCoreApplication.translate("ProjectTimelineStateService",
        "В проекте сохранено состояние таймлайна с путями к исходным файлам и выполненной нарезкой.")
    timer = QTimer(ex)
    timer.setInterval(20)
    ex.timeline_decisions = 0
    seen = set()
    def observe():
        for dialog in QApplication.topLevelWidgets():
            if (isinstance(dialog, QMessageBox) and dialog.isVisible()
                    and dialog.windowTitle() == title and dialog.text() == body
                    and id(dialog) not in seen):
                seen.add(id(dialog))
                ex.timeline_decisions += 1
    timer.timeout.connect(observe)
    ex.defer(timer.stop)
    timer.start()


def view_fingerprints(descriptor):
    """ROI inputs belong to the CV manifest; image-series entries bind outputs."""
    from screen_selector.cv.image_artifacts.reader import ImageArtifactReader, is_image_view
    descriptor = Path(descriptor)
    payload = json.loads(descriptor.read_text(encoding="utf-8"))
    manifest_path = descriptor.parent / payload["cv_result_manifest_path"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    artifact_root = descriptor.parent / manifest["artifact_root"]
    paths = [artifact_root / run["metadata"]["roi_source_asset"]["artifact_ref"]
             for run in manifest["cv_runs"]]
    if not paths or not all(is_image_view(path) for path in paths):
        raise AssertionError("Every test run must preserve its ROI as a source-coordinate view")
    return [hashlib.sha256(ImageArtifactReader().rgba(path, verify=True).tobytes()).hexdigest()
            for path in paths]


def clear(ex, preserve):
    from screen_selector.selector.ui.dialogs.clear_project_dialog import confirm_clear_current_project
    confirm_clear_current_project(ex.selector.action_handler)
    dialog = ex.selector.action_handler._clear_project_dialog
    button = dialog.findChild(QAbstractButton, "clearProjectMarkupButton" if preserve else "clearProjectAllButton")
    ex.check("Clear confirmation exposes the selected scope", True, button is not None, matches=button is not None)
    button.click()
    yield ex.wait(lambda: ex.selector.action_handler._clear_project_dialog is None, "Explicit clear confirmation completed")


def phase(ex):
    manager = ex.canvas.data_manager
    root = ex.context.workspace_root
    receipt = root / "persistence.json"
    named = root / "saved/project.json"
    if ex.parameters["phase"] == "empty":
        from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state

        capture = ex.selector.screen_capture_widget
        yield ex.wait(lambda: not ex.selector.frame_service.startup_pending
                      and not capture.is_media_import_pending(),
                      "Cleared project completed normal startup")
        yield ex.settle()
        state = read_project_timeline_state(manager.get_auto_save_filepath())
        ex.check("Clear persists an explicit empty timeline", "empty",
                 getattr(state, "kind", None), matches=state is not None and state.kind == "empty")
        ex.check("Opening a cleared project neither restores old frames nor captures the desktop",
                 {"frames": 0, "image": False},
                 {"frames": capture.get_frame_count(), "image": ex.canvas.image_source is not None},
                 matches=capture.get_frame_count() == 0 and ex.canvas.image_source is None)
        ex.check("Empty startup does not request a timeline decision", 0, ex.timeline_decisions,
                 matches=ex.timeline_decisions == 0)
        ex.final_evidence["empty_after_restart"] = True
        return
    if ex.parameters["phase"] == "prepare":
        yield from cv.configure(ex)
        image = cv.source(ex)
        path = root / "timeline"
        path.mkdir()
        for index, color in enumerate(("red", "green", "blue")):
            item = image.copy()
            item.setPixelColor(0, 0, QColor(color))
            if not item.save(str(path / f"frame_{index:06d}.png")):
                raise RuntimeError("Could not prepare timeline image")
        capture = ex.selector.screen_capture_widget.controller
        if not capture.source_controller.replace_media_sources([str(path)]):
            raise RuntimeError("Timeline import failed")
        yield ex.wait(lambda: capture.model.get_frame_count() == 3 and not capture.source_controller.is_media_update_pending,
                      "Persistent timeline imported its image")
        ex.selector.screen_capture_widget.go_to_frame(1)
        yield ex.wait(lambda: ex.canvas.image_context.metadata.get("preview_timeline_context", {}).get("frame_index") == 1,
                      "Selected middle frame reached Canvas")
        yield ex.settle()
        ex.scene.tool("select")
        ex.canvas.set_object_display_mode("all")
        ex.canvas.set_dataset_object_display_mode("all")
        subject = ex.scene.add("ordinary", (10, 10, 620, 340), name="Named revision")
        ex.scene.click(300, 170)
        yield ex.settle()
        yield from cv.apply(ex, subject)
        named.parent.mkdir(parents=True)
        with ex.performance.measure("project.save"):
            if not manager.save_annotations(str(named), project_name="Live persistence"):
                raise RuntimeError("Named project save failed")
        ex.scene.frame(subject).name = "Autosaved revision"
        ex.scene.publish()
        with ex.performance.measure("project.autosave"):
            ok, autosave = manager.save_auto_save_now()
        ex.check("Autosave succeeded", True, ok, matches=ok)
        fingerprints = view_fingerprints(autosave)
        ex.check("Named save and autosave resolve identical ROI pixels", fingerprints, view_fingerprints(named),
                 matches=fingerprints == view_fingerprints(named))
        write_document(receipt, {"id": subject.id, "named": str(named), "named_sha256": digest(named),
                                 "autosave": autosave, "views": fingerprints,
                                 "frame_count": 3, "current_frame": 1,
                                 "timeline_id": capture.model.frame_manager.timeline_id,
                                 "source_sha256": ex.canvas.image_context.source_image_sha256})
        ex.final_evidence.update(named=str(named), autosave=autosave, image_view_count=len(fingerprints))
    else:
        data = json.loads(receipt.read_text(encoding="utf-8"))
        # Selector's normal startup must have recovered the last autosaved revision.
        yield ex.wait(lambda: data["id"] in ex.canvas.elements_map, "Restart restored the autosaved frame")
        restored = ex.canvas.elements_map[data["id"]]
        ex.check("Recovery uses the unsaved revision", "Autosaved revision", restored.name,
                 matches=restored.name == "Autosaved revision")
        capture = ex.selector.screen_capture_widget.controller
        yield ex.wait(lambda: capture.model.get_frame_count() == data["frame_count"]
                      and capture.model.get_current_frame_number() == data["current_frame"]
                      and not capture.source_controller.is_media_update_pending,
                      "Restart restored the selected middle frame and complete timeline")
        yield ex.wait(lambda: ex.canvas.image_context.metadata.get("preview_timeline_context", {}).get("frame_index") == data["current_frame"],
                      "Restored timeline frame reached Canvas")
        ex.check("Restart preserves timeline identity", data["timeline_id"], capture.model.frame_manager.timeline_id,
                 matches=data["timeline_id"] == capture.model.frame_manager.timeline_id)
        ex.check("Restart displays selected pixels without a desktop replacement", "#008000",
                 ex.canvas.image_source.image.pixelColor(0, 0).name(),
                 matches=ex.canvas.image_source.image.pixelColor(0, 0) == QColor("green"))
        ex.check("Autosave startup does not ask for manual timeline import", 0, ex.timeline_decisions,
                 matches=ex.timeline_decisions == 0)
        fingerprints = view_fingerprints(manager.get_auto_save_filepath())
        ex.check("Source-coordinate views survive restart exactly", data["views"], fingerprints, matches=fingerprints == data["views"])
        with ex.performance.measure("project.load"):
            if not ex.canvas.load_project(data["named"]):
                raise RuntimeError("Saved project could not be reopened")
        yield ex.settle()
        ex.check("Explicit reopen loads the named revision", "Named revision", ex.canvas.elements_map[data["id"]].name,
                 matches=ex.canvas.elements_map[data["id"]].name == "Named revision")
        yield ex.wait(lambda: capture.model.get_frame_count() == data["frame_count"]
                      and not capture.source_controller.is_media_update_pending, "Project reopened its timeline")
        ex.check("Named project opens its complete timeline without an import choice", 0, ex.timeline_decisions,
                 matches=ex.timeline_decisions == 0)
        for preserve in (True, False):
            with ex.performance.measure("project.autosave_snapshot"):
                old_snapshot = manager.capture_auto_save_snapshot()
            old_generation = manager._autosave_generation
            old_identity = manager.current_project_id
            source_hash = ex.canvas.image_context.source_image_sha256
            yield from clear(ex, preserve)
            ex.check("Clear removed authoring entities and history", "empty", len(ex.canvas.elements_map),
                     matches=not ex.canvas.elements_map and not ex.canvas.features_map and not ex.canvas.edges_map
                     and not ex.scene.history.stack.count())
            ex.check("Clear changes project identity", "new identity", manager.current_project_id,
                     matches=manager.current_project_id != old_identity)
            ex.check("Selected clear scope controls image and timeline", preserve,
                     {"image": ex.canvas.image_source is not None, "frames": capture.model.get_frame_count()},
                     matches=((ex.canvas.image_source is not None) == preserve
                              and capture.model.get_frame_count() == (data["frame_count"] if preserve else 0)))
            if preserve:
                ex.check("Markup clear preserves exact source", source_hash, ex.canvas.image_context.source_image_sha256,
                         matches=source_hash == ex.canvas.image_context.source_image_sha256)
            autosave = Path(manager.get_auto_save_filepath())
            clean = autosave.read_bytes()
            completed = manager.save_annotations_from_snapshot(old_snapshot, str(autosave),
                          expected_autosave_generation=old_generation)
            # A successfully skipped obsolete snapshot also returns True.
            ex.check("Old queued autosave cannot resurrect cleared objects", "unchanged clean autosave",
                     {"completed": completed, "generation": manager._autosave_generation,
                      "unchanged": autosave.read_bytes() == clean},
                     matches=completed and manager._autosave_generation != old_generation
                     and autosave.read_bytes() == clean)
            ex.check("Named project stays intact after clear", data["named_sha256"], digest(named),
                     matches=digest(named) == data["named_sha256"])
            if preserve:
                ex.scene.add("ordinary", (10, 10, 110, 110))
        ex.final_evidence["recovered_views"] = len(fingerprints)


class PersistenceCycleExecution(ScenarioExecution):
    """One controller, three main.py launches; the final restart proves clear."""
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(parent)
        self.context, self.parameters = context, parameters
        self.root = context.workspace_root / ("r"+uuid4().hex[:6])
        self.controller = TestLabController(LaunchSettings(Path(__file__).parents[2],
            self.root / "c", self.root / "w", context.python_executable), session_root=self.root, parent=self)
        self.controller.report_saved.connect(self._report)
        self.controller.process_finished.connect(self._stopped)
        self.controller.error_received.connect(self._error)
        self.controller.event_received.connect(lambda event: self.progress.emit(
            15 if self.phase == "prepare" else 65, str(event.get("message", event.get("event", "")))))
        self.phase, self.error, self.cancelled, self.done = "prepare", "", False, False
        self.final_evidence = {"child_reports": [], "process_exits": []}

    def start(self):
        self._run()

    def _run(self):
        parameters = dict(self.parameters, phase=self.phase)
        self.controller.run(RunPlan(("project.persistence-cycle",), {"project.persistence-cycle": parameters}))

    def _report(self, report, path):
        if "process_exit_code" in report:
            return
        self.final_evidence["child_reports"].append({"phase": self.phase, "report": report, "path": path})
        if report["status"] != "passed":
            self.error = f"Persistence {self.phase} failed: {path}"
        self.controller.shutdown()

    def _stopped(self, code):
        if self.done:
            return
        self.final_evidence["process_exits"].append(code)
        if code != 0:
            self.error = self.error or f"Child Screph exited with {code}"
        if self.error or self.cancelled or self.phase == "empty":
            self.done = True
            if self.error or self.cancelled:
                self.failed.emit(self.error or "Persistence cycle cancelled", json.dumps(self.final_evidence))
            else:
                self.completed.emit(self.final_evidence)
        else:
            self.phase = "restore" if self.phase == "prepare" else "empty"
            QTimer.singleShot(0, self._run)

    def _error(self, message):
        self.error = str(message)
        self.controller.shutdown()
        if not self.controller.session.is_process_running:
            self._stopped(1)

    def cancel(self):
        self.cancelled = True
        self.controller.shutdown()
        if not self.controller.session.is_process_running:
            self._stopped(0)
