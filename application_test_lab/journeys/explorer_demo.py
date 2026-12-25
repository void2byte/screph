"""Narrated native-agent authoring and virtual clicks on an owned live Explorer.

The fixture and oracle supply no detection code or geometry to either agent.
"""

from hashlib import sha256
import json
from pathlib import Path
import sys

from PySide6.QtCore import QCoreApplication, QObject, QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QDockWidget

from .agent_demo_presentation import DemoPresentation
from .base import PrerequisiteUnavailable
from .delegated_workflow import DelegatedWorkflowExecution
from .delegated_workflow_fixture import FixtureImage
from .explorer_demo_authoring import author_click_program
from .explorer_demo_content import SCENES
from .explorer_items_evidence import runtime_items
from .explorer_items_runtime import prepare_cv_runtime
from .generated_code_runtime import run_generated_code
from .llm_services import worker
from application_test_lab.demo_timing import emit_timing
from application_test_lab.demo_script_runtime import SceneCommands, scene_values
from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.recording import TourRecording
from application_test_lab.narration import finish_speaking


def validate_click_trace(trace, frozen, frame, visible_items):
    if trace.get("format") != "screph.explorer-demo-trace.v1":
        raise ValueError("Program did not return an actual bounded Execution trace")
    items = runtime_items(trace.get("observations", []), frozen, frame)
    records = trace.get("actuation")
    if (not isinstance(records, list) or len(records) != 2
            or [row.get("action") for row in records] != ["move", "click"]):
        raise ValueError("Program must execute exactly one virtual move and click")
    click = records[1]["payload"]
    point, area = click.get("point"), click.get("area")
    if (not isinstance(point, list) or len(point) != 2 or not isinstance(area, list) or len(area) != 4
            or any(type(value) is not int for value in point + area)
            or click.get("button") != "left" or click.get("clicks") != 1):
        raise ValueError("Runtime did not record a single finite left click")
    x, y, width, height = area
    if point != [x + max(1, width) // 2, y + max(1, height) // 2]:
        raise ValueError("Runtime click point differs from its selected area")
    match = next((row for row in items if row["kind"] == "folder"
                  and row["bbox_xyxy"] == [x, y, x + width, y + height]), None)
    if match is None or records[0]["payload"].get("area") != area:
        raise ValueError("Recorded movement/click is not backed by saved-project CV geometry")
    if not isinstance(visible_items, list) or not visible_items:
        raise PrerequisiteUnavailable("Independent visible-folder oracle is unavailable")
    hit = next((row for row in visible_items
        if row["box"][0] <= point[0] < row["box"][0] + row["box"][2]
        and row["box"][1] <= point[1] < row["box"][1] + row["box"][3]), None)
    if hit is None:
        raise ValueError("Runtime click did not hit an independently observed visible folder")
    return {"passed": True, "point": point, "area": area, "selected_folder": hit["name"],
            "actuation_mode": "record", "cv_candidates": len(items)}


def explorer_demo(ex):
    if sys.platform != "win32":
        raise PrerequisiteUnavailable("The live Explorer demonstration requires Windows")
    from .explorer_demo_fixture import OwnedExplorerFixture, NativeWindowPreview
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"], viewport=(1600, 1000),
                                 fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    from application_test_lab.guided_tour.introduction import show_introduction
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle)

    active_scene = None
    def finish():
        nonlocal active_scene
        scene, active_scene = active_scene, None
        if scene is not None:
            yield from scene.after_action()
        else:
            yield from finish_speaking(ex, completed=ex.overlay.description_finished.emit)
        ex.recording.end_step()

    def present(host, key):
        nonlocal active_scene
        yield from finish()
        title, visible, spoken = SCENES[key]
        ex.host = host
        host.showMaximized()
        host.raise_()
        ex.presentation.set_host(host)
        values = scene_values(ex, key, {"title": QCoreApplication.translate('ExplorerAgentDemo', title), "visual_text": QCoreApplication.translate('ExplorerAgentDemo', visible), "speech_text": QCoreApplication.translate('ExplorerAgentDemo', spoken)})
        ex.recording.start_step({"id": key}, values["speech_text"], record=True)
        active_scene = SceneCommands(ex, key, defaults=values,
                                     present=lambda current: ex.presentation.present(current["title"], current["visual_text"]),
                                     completed=ex.overlay.description_finished.emit)
        yield from active_scene.before_action()
        emit_timing(ex, "scene_ready", surface=type(host).__name__)

    yield from prepare_cv_runtime(ex)
    fixture = OwnedExplorerFixture(ex.output)
    ex.defer(fixture.close)
    identity = yield from worker(ex, fixture.open, operation="explorer.demo_open")
    ex.final_evidence["live_window"] = identity
    yield from worker(ex, lambda: fixture.resize(1300, 820), operation="explorer.demo_initial_size")
    preview = NativeWindowPreview()
    preview_state = {"frame": None}
    preview_connection = preview.frame_ready.connect(lambda value: preview_state.update(frame=value))
    ex.defer(QObject.disconnect, preview_connection)
    preview.set_source(fixture.hwnd, fixture.owns_window)
    ex.defer(preview.close)
    yield ex.wait(lambda: preview_state["frame"] is not None
                  and preview_state["frame"]["hwnd"] == fixture.hwnd
                  and not preview.image_label.pixmap().isNull(),
                  "Owned Explorer preview published its first real frame", 30)
    ex.final_evidence["source_preview_ready"] = dict(preview_state["frame"])
    resumed = bool(ex.parameters.get("resume_report"))
    prepared = not resumed and ex.parameters.get("code_response_mode", "prepared") == "prepared"
    replay = resumed or prepared
    yield from present(preview, "source")
    yield ex.settle(1)
    initial = yield from worker(ex, lambda: fixture.capture(ex.output / "construction.png"),
                                operation="explorer.demo_capture")
    ex.final_evidence["construction_capture"] = initial
    source = ex.selector.screen_capture_widget
    from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
    capture_scope = OwnedPhotoCaptureScope(ex, audit_name="explorer_photo_capture")
    ex.fixture_capture_scope = capture_scope
    capture_scope.replace_photo(initial["path"])
    yield ex.wait(lambda: source.get_frame_count() == 1 and not source.has_pending_media_import(),
                  "Live Explorer pixels imported with their Capture identity", 30)
    source.go_to_frame(0)
    ex.selector.fit_image_action.trigger()
    yield ex.settle()
    if replay:
        yield from present(preview, "replay")
        if resumed:
            from .explorer_demo_checkpoint import prepare_demo_checkpoint
            checkpoint = yield from worker(ex, lambda: prepare_demo_checkpoint(
                ex.parameters["resume_report"], ex.output / "resumed-checkpoint"), operation="explorer.demo_checkpoint")
            save = checkpoint["save"]
        else:
            from .explorer_demo_recording import materialize
            try:
                checkpoint = yield from worker(ex, lambda: materialize(ex.output / "recorded-checkpoint",
                    ex.parameters.get("code_recording_path", "")), operation="explorer.demo_recording")
            except (OSError, ValueError) as error:
                raise PrerequisiteUnavailable("Запись проекта и ответа Code не готова: " + str(error)) from error
            save = None
        frozen, candidate = checkpoint["frozen"], checkpoint["candidate"]
        from screen_selector.cv.programmable.runtime_selection import selected_cv_python
        frozen["python_executable"] = selected_cv_python(panel=ex.panel)
        capture_scope.close()
        from application_test_lab.program_overview.capture_scope import ProjectCaptureScope
        project_capture_scope = ProjectCaptureScope(ex)
        ex.fixture_capture_scope = project_capture_scope
        if not project_capture_scope.load_project(checkpoint["project_path"]):
            raise ValueError("Selector could not open the exact native-authored project")
        ex.selector.fit_image_action.trigger()
        yield ex.settle()
        ex.final_evidence.update(resumed_checkpoint=checkpoint["evidence"], frozen_cv=frozen, frozen_code=candidate,
            trusted_project_save=save, code_native_execution=checkpoint["evidence"]["code_native_execution"])
        if prepared:
            from .explorer_demo_code_chat import present_recorded_code
            yield from present_recorded_code(ex, checkpoint, finish)
    else:
        frozen, candidate, save = yield from author_click_program(ex, present)
    source_texts = []
    edge_steps = []
    from screen_selector.selector.persistence.project_location import read_project_document
    from screen_selector.cv.deferred_binding import PROPERTY_KEY
    document, _ = read_project_document(Path(frozen["project_path"]))
    for element in document["gui_elements"]:
        pipeline = ((element.get("properties") or {}).get(PROPERTY_KEY) or {}).get("pipeline") or {}
        for step in pipeline.get("steps", []):
            source_texts.append(str((step.get("params") or {}).get("source", "")))
            if step.get("type") == "Edges" and step.get("enabled", True):
                edge_steps.append(step["id"])
    # The actual source and recipe are retained for review. Dynamic tests, not
    # this source inspection, decide whether the selected geometry generalizes.
    if not edge_steps and not any("Canny(" in text for text in source_texts):
        raise ValueError("Saved agent recipe has no Edges/Canny boundary computation")
    ex.final_evidence["edges_source_review"] = {"edge_steps": edge_steps,
        "source_sha256": [sha256(text.encode()).hexdigest() for text in source_texts if text]}
    yield from present(ex.selector, "recipe")
    # Present the agent's exact saved recipe through the regular CV owner.
    # Restoring an editor is independent of running or authoring its code.
    from screen_selector.cv.deferred_binding import validate_binding
    from ai_agent.adapters.cv_saved_binding import verify_restored
    bound = next(row for row in document["gui_elements"]
                 if (row.get("properties") or {}).get(PROPERTY_KEY))
    binding = validate_binding(bound["properties"][PROPERTY_KEY])
    from screen_selector.selector.application.geometry_edit_session import ElementGeometrySnapshot
    element = ex.canvas.elements_cache[str(bound["id"])]
    geometry_before = ElementGeometrySnapshot.capture(element)
    for name in ("auto_recalculate_result_chk", "auto_apply_future_chk"):
        ex.preserve_check(getattr(ex.panel, name), False)
    ex.selector.selection_coordinator.on_element_selected_from_panel(str(bound["id"]))
    yield ex.wait(lambda: str(ex.panel.current_selection_context_token().element_id) == str(bound["id"]),
                  "Saved recipe's Canvas subject is active", 10)
    if not ex.selector.deferred_cv_binding.restore(str(bound["id"])):
        raise ValueError("CV owner rejected presentation of the saved recipe")
    verify_restored(ex.panel, binding)
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
    yield ex.settle()
    linear = ex.panel.pipeline_editor.linear_editor
    card = linear.steps_list.itemWidget(linear.steps_list.item(0))
    if card is None:
        raise ValueError("The saved linear recipe has no visible step card")
    yield from ex.presentation.point(card)
    ex.selector.fit_image_action.trigger()
    yield ex.settle()
    ex.check("Presenting the saved recipe preserves Canvas geometry", "unchanged", "unchanged",
             matches=not geometry_before.differs_from(element))
    ex.final_evidence["presented_recipe"] = {"subject_id": str(bound["id"]),
        "saved_recipe_verified": True, "ui_mode": binding["ui_mode"],
        "step_ids": [step["id"] for step in binding["pipeline"]["steps"]]}
    if not ex.selector.grab().save(str(ex.output / "editable-recipe.png")):
        raise RuntimeError("Could not capture the visible editable recipe")
    yield from finish()
    ex.check("Viewing the saved recipe preserves Canvas geometry", "unchanged", "unchanged",
             matches=not geometry_before.differs_from(element))
    if ex.presentation.panel_focus is not None:
        yield from ex.presentation.panel_focus.restore()
    reports = []
    for stage in ("runtime", "resize", "scroll"):
        if stage == "resize":
            yield from worker(ex, lambda: fixture.resize(1024, 660), operation="explorer.demo_resize")
        elif stage == "scroll":
            yield from worker(ex, lambda: fixture.scroll(8), operation="explorer.demo_scroll")
        yield from present(preview, stage)
        yield ex.settle(.8)
        capture = yield from worker(ex, lambda stage=stage: fixture.capture(ex.output / (stage + ".png")),
                                    operation="explorer.demo_capture_" + stage)
        visible = yield from worker(ex, fixture.visible_item_bounds, operation="explorer.demo_oracle_" + stage)
        image = QImage(capture["path"])
        frame = FixtureImage(stage, Path(capture["path"]), capture["sha256"], image.width(), image.height(),
                             {"file_area": (0, 0, image.width(), image.height())})
        result_root = ex.output / ("runtime-output-" + stage)
        result_root.mkdir()
        trace_path, output = result_root / "trace.json", result_root / "click.json"
        wrapper = Path(__file__).with_name("explorer_demo_validation.py")
        evaluation = {}

        def ready(session):
            # The live image and the virtual action are presented inside the
            # actual Run and inspect, using its normal generated-code target.
            dock = QDockWidget(QCoreApplication.translate("ExplorerAgentDemo", "Живое окно и виртуальный курсор"), session.window)
            dock.setObjectName("explorerDemoRuntimePreview")
            dock.setWidget(preview)
            session.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
            dock.setMinimumWidth(650)
            # Keep the current scene and speech across the surface transition,
            # rather than replaying one Runtime explanation for all three cases.
            ex.host = session.window
            session.window.showMaximized()
            session.window.raise_()
            ex.presentation.set_host(session.window)
            emit_timing(ex, "scene_ready", surface=type(session.window).__name__)
            yield ex.settle()

        def completed(session, evidence):
            if not trace_path.is_file() or trace_path.stat().st_size > 512_000:
                raise ValueError("Runtime produced no bounded CV/input trace")
            trace = json.loads(trace_path.read_text(encoding="utf-8"))
            evaluation.update(validate_click_trace(trace, frozen, frame, visible))
            if not output.is_file() or output.stat().st_size > 16384:
                raise ValueError("Agent program did not publish bounded click JSON")
            declared = json.loads(output.read_text(encoding="utf-8"))
            if (declared.get("mode") != "record" or declared.get("box") != evaluation["area"]
                    or declared.get("point") != evaluation["point"]):
                raise ValueError("Program output differs from its actual recorded action")
            point = QPoint(*evaluation["point"])
            # This is presentation of recorded input, never another input call.
            yield from ex.presentation.point(preview.image_label,
                position=lambda: preview.image_point(point, image.size()))
            ex.cursor.mouse_press()
            yield ex.settle(ex.presentation.timing.feedback)
            ex.cursor.mouse_release()
            emit_timing(ex, "action_complete", target="Runtime recorded virtual click", point=evaluation["point"],
                        folder=evaluation["selected_folder"], actuation_mode="record")
            snapshot = ex.output / ("verified-click-" + stage + ".png")
            session.window.grab().save(str(snapshot))
            evaluation["screenshot"] = str(snapshot)
            yield from finish()

        def closing(session):
            # Also detach on a failed result or cancellation, before deletion.
            if preview.parentWidget() is not None:
                preview.setParent(None)
            ex.host = ex.selector
            ex.presentation.set_host(ex.selector)

        runtime = yield from run_generated_code(ex, str(wrapper), expected_digest=sha256(wrapper.read_bytes()).hexdigest(),
            script_arguments=("--candidate", candidate["path"], "--candidate-sha256", candidate["sha256"],
                "--project", frozen["project_path"], "--project-sha256", frozen["project_sha256"],
                "--cv-python", frozen["python_executable"], "--image", capture["path"], "--output", str(output),
                "--trace", str(trace_path)),
            project_id=frozen["project_id"], project_revision=frozen["project_sha256"],
            output=ex.output / ("automation-runtime-" + stage), on_ready=ready, on_completed=completed, on_close=closing)
        reports.append({"stage": stage, "capture": capture, "runtime": runtime, "evaluation": dict(evaluation)})
        ex.final_evidence["runtime_cases"] = reports
    ex.check("Resizing changed the live frame dimensions", "different dimensions",
        [row["capture"]["bounds"][2:] for row in reports],
        matches=reports[0]["capture"]["bounds"][2:] != reports[1]["capture"]["bounds"][2:])
    ex.check("Scrolling selected a newly visible folder", "different folder",
        [row["evaluation"]["selected_folder"] for row in reports],
        matches=reports[1]["evaluation"]["selected_folder"] != reports[2]["evaluation"]["selected_folder"])
    ex.check("Runtime presentation preserves Canvas geometry", "unchanged", "unchanged",
        matches=not geometry_before.differs_from(ex.canvas.elements_cache[str(bound["id"])]))
    yield from present(ex.selector, "result")
    yield from finish()
    ex.recording.close()
    ex.final_evidence["movie_manifest"] = str(ex.output / "movie.json")
    (ex.output / "tour-report.json").write_text(json.dumps({"status": "passed", "preset": "explorer-agent",
        "actuation_mode": "record", "cases": 3}, ensure_ascii=False), encoding="utf-8")


class ExplorerDemoExecution(DelegatedWorkflowExecution):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.failed.connect(lambda error, _details: self._record_terminal("failed", error))
        self.blocked.connect(lambda error, _details: self._record_terminal("blocked", error))

    def _record_terminal(self, status, error):
        (self.output / "tour-report.json").write_text(json.dumps({"status": status,
            "preset": "explorer-agent", "error": str(error)}), encoding="utf-8")

    def _finish(self, error="", details="", *, blocked=False):
        voice = getattr(self, "demo_narration", None)
        if voice is not None:
            voice.stop()
        recording = getattr(self, "recording", None)
        if recording is not None:
            recording.end_step()
        report = self.output / "tour-report.json"
        if (error or blocked) and not report.exists():
            report.write_text(json.dumps({"status": "blocked" if blocked else "failed", "error": str(error)}), encoding="utf-8")
            self.final_evidence["movie_manifest"] = str(self.output / "movie.json")
        super()._finish(error, details, blocked=blocked)
