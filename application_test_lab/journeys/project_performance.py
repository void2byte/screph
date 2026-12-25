"""Measure a copied real project in the normal Selector/Capture composition."""
from __future__ import annotations

import cProfile
from contextlib import ExitStack, contextmanager
import faulthandler
from hashlib import sha256
import json
from pathlib import Path
import pstats
import shutil
from time import perf_counter
from threading import get_ident
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QCursor, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .base import LiveJourneyExecution, PrerequisiteUnavailable

SCENARIO_ID = "selector.project-performance"


def _profile(ex, name, operation):
    profile = cProfile.Profile()
    try:
        return profile.runcall(operation)
    finally:
        profile.dump_stats(str(ex.output / (name + ".prof")))
        with (ex.output / (name + "-profile.txt")).open("w", encoding="utf-8") as stream:
            pstats.Stats(profile, stream=stream).strip_dirs().sort_stats("cumulative").print_stats(35)


@contextmanager
def _save_phase_measurements(ex):
    from screen_selector.selector.persistence import data_manager
    from screen_selector.selector.persistence.project_merge import preservation
    from screen_selector.selector.persistence.project_domain_payload_builder import ProjectDomainPayloadBuilder
    from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter
    from screen_selector.selector.persistence.source_image_context_writer import SourceImageContextWriter
    owner_thread = get_ident()

    def measured(operation, name):
        def call(*args, **kwargs):
            started = perf_counter()
            try:
                return operation(*args, **kwargs)
            finally:
                if get_ident() == owner_thread:
                    ex.performance.observe("project.save." + name, (perf_counter() - started) * 1000)
        return call

    with ExitStack() as scope:
        for owner, method, name in (
            (preservation, "preserve_project_import_materials", "import_materials"),
            (preservation, "relocate_imported_timeline", "timeline_relocation"),
            (SourceImageContextWriter, "snapshot_existing_source_images", "source_snapshot"),
            (SourceImageContextWriter, "write", "source_write"),
            (ProjectDomainPayloadBuilder, "build", "domain"),
            (ProjectPackageWriter, "finalize_and_write", "package"),
            (data_manager, "write_project_timeline_state", "timeline"),
        ):
            scope.enter_context(patch.object(owner, method, measured(getattr(owner, method), name)))
        yield


def _javascript(ex, view, expression):
    result = []
    view._web.page().runJavaScript(expression, 0, result.append)
    yield ex.wait(lambda: bool(result), "Graph browser responded", seconds=30)
    return result[0]


def _graph_details(ex, info, graph, payload):
    node_id = ex.parameters["detail_node_id"] or payload["gui_elements"][0]["id"]
    expected = next(row for row in payload["gui_elements"] if row["id"] == node_id)
    widget = info.element_graph
    children = {}
    for row in payload["gui_elements"]:
        children.setdefault(row.get("parent_id"), []).append(row["id"])
    branch, pending = set(), [node_id]
    while pending:
        current = pending.pop()
        if current not in branch:
            branch.add(current)
            pending.extend(children.get(current, ()))
    original_hidden = set(ex.canvas.hidden_element_ids)
    original_hidden_features = set(ex.canvas.hidden_feature_ids)
    graph._emit_node_visibility_requested(node_id)
    yield ex.settle(.1)
    ex.check("Graph hides the authored hierarchy branch", sorted(original_hidden | branch),
        sorted(ex.canvas.hidden_element_ids),
        matches=set(ex.canvas.hidden_element_ids) == original_hidden | branch)
    undo = ex.canvas.main_window_logic.project_undo_service.undo()
    ex.check("Undo restores branch visibility", True, undo.ok and
        set(ex.canvas.hidden_element_ids) == original_hidden and
        set(ex.canvas.hidden_feature_ids) == original_hidden_features,
        matches=undo.ok and set(ex.canvas.hidden_element_ids) == original_hidden and
        set(ex.canvas.hidden_feature_ids) == original_hidden_features)
    ex.final_evidence["visibility_branch_ids"] = sorted(branch)
    QTest.mouseClick(widget.window_button, Qt.MouseButton.LeftButton)
    yield ex.wait(info.graph_window.isVisible, "Separate graph window opened")
    yield ex.wait(lambda: graph._graph_update_in_flight is None, "Graph projection ready", seconds=30)
    yield from _javascript(ex, graph, "window.graphDetailsPageToken = 'retained'")
    ex.final_evidence["graph_before_details"] = json.loads((yield from _javascript(ex, graph,
        "JSON.stringify({width:graph.width,height:graph.height,scale,viewport:getGraphViewport(),"
        "visible:document.querySelectorAll('.node').length,total:graph.nodes.length})")))
    graph.select_node(node_id)
    QTest.mouseClick(widget.focus_button, Qt.MouseButton.LeftButton)
    for button in widget.detail_buttons.values():
        if not button.isChecked():
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    yield ex.settle(.2)
    graph.focus_selection()
    page = graph._web.page()
    ex.final_evidence["graph_native_visibility"] = {
        "window_visible": info.graph_window.isVisible(),
        "window_minimized": info.graph_window.isMinimized(),
        "web_visible": graph._web.isVisible(), "page_visible": page.isVisible(),
        "lifecycle": page.lifecycleState().name,
    }
    ex.defer(lambda: info.graph_window.grab().save(str(ex.output / "graph-details-final.png")))
    info.graph_window.grab().save(str(ex.output / "graph-details-start.png"))
    clock = [perf_counter()]
    gaps = []
    timer = QTimer(ex)
    def tick():
        now = perf_counter()
        gaps.append((now-clock[0])*1000)
        clock[0] = now
    timer.timeout.connect(tick)
    timer.start(16)
    ex.defer(timer.stop)
    started = perf_counter()
    thumbnail = ""
    for _ in range(250):
        thumbnail = yield from _javascript(ex, graph,
            "String(thumbnails.get(" + json.dumps(node_id) + ") || '')")
        if thumbnail.startswith("data:image/png;"):
            break
        if perf_counter()-started > 60:
            break
        yield ex.settle(.1)
    timer.stop()
    ex.check("Own region thumbnail loaded", True, thumbnail.startswith("data:image/png;"),
             matches=thumbnail.startswith("data:image/png;"))
    ex.final_evidence["thumbnail_wait_ms"] = (perf_counter()-started)*1000
    ex.final_evidence["thumbnail_event_loop_max_gap_ms"] = max(gaps, default=0)
    ex.check("GUI processes events while loading thumbnail", True, len(gaps) > 0,
             matches=len(gaps) > 0)
    details = json.loads((yield from _javascript(ex, graph, """JSON.stringify({
        pageToken: window.graphDetailsPageToken,
        descriptions: document.querySelectorAll('.node-description').length,
        coordinates: document.querySelectorAll('.node-coordinates').length,
        types: document.querySelectorAll('.node-entity-type').length,
        visible: document.querySelectorAll('.node').length,
        total: graph.nodes.length, options: graph.detailOptions
    })""")))
    ex.final_evidence["graph_details"] = details
    ex.final_evidence["thumbnail_node"] = {"id": node_id, "name": expected["name"],
        "source_frame_ref": expected.get("properties", {}).get("geometry_source_frame_ref")}
    ex.check("All node detail sections visible", True,
        all(details[key] > 0 for key in ("descriptions", "coordinates", "types")),
        matches=all(details[key] > 0 for key in ("descriptions", "coordinates", "types")))
    ex.check("Details preserve graph page", "retained", details["pageToken"],
             matches=details["pageToken"] == "retained")
    selector = '.node[data-id=' + json.dumps(node_id) + '] .node-thumbnail'
    selected_node = json.loads((yield from _javascript(ex, graph,
        "JSON.stringify({displayed:Boolean(document.querySelector(" + json.dumps(selector) +
        ")),hidden:nodeHidden(graph.nodes.find(node=>node.id===" + json.dumps(node_id) + "))})")))
    ex.check("Selected node thumbnail is displayed", True, selected_node["displayed"],
             matches=selected_node["displayed"])
    ex.check("Graph restores branch visibility after Undo", node_id in original_hidden,
             selected_node["hidden"], matches=selected_node["hidden"] == (node_id in original_hidden))
    yield ex.settle(.25)
    if not info.graph_window.grab().save(str(ex.output / "graph-details.png")):
        raise RuntimeError("Could not save graph details screenshot")
    QTest.mouseClick(widget.detail_buttons["thumbnails"], Qt.MouseButton.LeftButton)
    yield ex.settle(.2)
    count = yield from _javascript(ex, graph, "document.querySelectorAll('.node-thumbnail').length")
    ex.check("Thumbnails toggle off", 0, count, matches=count == 0)
    info.graph_window.close()
    yield ex.settle(.2)
    ex.check("Graph returns to Inspector", True, widget.isVisible(), matches=widget.isVisible())


@contextmanager
def _span_profile(ex, name):
    """Profile the GUI thread across awaited steps of one interaction."""
    profile = cProfile.Profile()
    started = perf_counter()
    profile.enable()
    try:
        yield
    finally:
        profile.disable()
        ex.performance.observe("interaction." + name, (perf_counter() - started) * 1000)
        profile.dump_stats(str(ex.output / (name + ".prof")))
        with (ex.output / (name + "-profile.txt")).open("w", encoding="utf-8") as stream:
            pstats.Stats(profile, stream=stream).strip_dirs().sort_stats("cumulative").print_stats(70)


def _profile_interactions(ex, info, frame_control, frame_manager, bridge, switches):
    """Record where ordinary timeline, tree and CV panel interactions spend time."""
    from screen_selector.cv.panel.constants import (
        MODE_KEY_ROLE, get_current_algo_ui_mode, restore_algo_mode_selection,
    )
    with _span_profile(ex, "frame-switch"):
        for index in switches:
            frame_control.setValue(index + 1)
            yield ex.wait(lambda: frame_manager.current_frame == index and bridge._loading_frame is None,
                          "Profiled timeline preview finished", seconds=20)
    info.element_tree_tabs.setCurrentWidget(info.element_tree_block)
    yield ex.settle(0.3)
    tree = info.element_tree
    items = [item for item in tree._all_items() if tree._subject_id_for_item(item)][:6]
    ex.final_evidence["profiled_tree_items"] = len(items)
    with _span_profile(ex, "tree-select"):
        for item in items:
            tree.setCurrentItem(item)
            tree._request_item_selection(item, Qt.KeyboardModifier.NoModifier)
            yield ex.settle(0.05)
    panel = ex.selector.cv_panel_widget
    tabs = ex.selector.capture_tabs
    original_tab = tabs.currentIndex()
    original = {"ui_mode": get_current_algo_ui_mode(panel),
                "single_method": panel.single_method_box.currentData(MODE_KEY_ROLE)}
    ex.defer(tabs.setCurrentIndex, original_tab)
    ex.defer(restore_algo_mode_selection, panel, original)
    with _span_profile(ex, "cv-panel-open"):
        tabs.setCurrentWidget(ex.selector.cv_panel_scroll)
        yield ex.settle(0.3)
    with _span_profile(ex, "cv-mode-switch"):
        for mode in ("single_method", "pipeline_linear", "pipeline_graph", "no_processing", "single_method"):
            restore_algo_mode_selection(panel, {"ui_mode": mode, "single_method": "Edges"})
            yield ex.settle(0.2)
    methods = [panel.single_method_box.itemData(index, MODE_KEY_ROLE)
               for index in range(panel.single_method_box.count())]
    methods = [method for method in methods if method][:8]
    ex.final_evidence["profiled_cv_methods"] = methods
    with _span_profile(ex, "cv-method-switch"):
        for method in methods:
            restore_algo_mode_selection(panel, {"ui_mode": "single_method", "single_method": method})
            yield ex.settle(0.1)


def _measure_frame_walk(ex, frame_control, frame_manager, bridge, frame_count):
    """First visit, the neighbours prepared meanwhile, and a return to old frames."""
    start = min(40, frame_count - 4)
    if start < 8:
        return

    def show(index, metric):
        started = perf_counter()
        frame_control.setValue(index + 1)
        yield ex.wait(lambda: frame_manager.current_frame == index and bridge._loading_frame is None,
                      "Timeline walk preview finished", seconds=30)
        ex.performance.observe(metric, (perf_counter() - started) * 1000)

    yield from show(start, "timeline.preview.first_visit")
    yield ex.settle(6.0)  # the user looks at the frame; neighbours are prepared
    yield from show(start + 1, "timeline.preview.prepared_ahead")
    yield ex.settle(6.0)
    yield from show(start + 2, "timeline.preview.prepared_ahead")
    yield ex.settle(0.3)
    # More frames have been shown than the image cache keeps.
    yield from show(2, "timeline.preview.revisit")
    yield from show(start, "timeline.preview.revisit")
    yield from show(3, "timeline.preview.revisit")
    ex.final_evidence["timeline_walk_frames"] = [start, start + 1, start + 2]


def _measure_background_autosave(ex):
    """How long the first background autosave after a frame change blocks the GUI."""
    manager = ex.canvas.data_manager
    clock = [perf_counter()]
    gaps = []
    timer = QTimer(ex)

    def tick():
        now = perf_counter()
        gaps.append((now - clock[0]) * 1000)
        clock[0] = now

    timer.timeout.connect(tick)
    timer.start(10)
    ex.defer(timer.stop)
    yield ex.settle(0.2)
    del gaps[:]
    started = perf_counter()
    manager.trigger_auto_save()
    ex.performance.observe("project.autosave.trigger", (perf_counter() - started) * 1000)
    yield ex.wait(lambda: not manager.autosave_in_progress,
                  "Background autosave finished", seconds=240)
    timer.stop()
    ex.performance.observe("project.autosave.background", (perf_counter() - started) * 1000)
    ex.performance.observe("project.autosave.ui_max_gap", max(gaps, default=0.0))
    ex.final_evidence["autosave_ui_gaps_over_100ms"] = sorted(
        (round(gap) for gap in gaps if gap >= 100), reverse=True)[:10]


def _measure_autosave_snapshot(ex):
    """Time the GUI-thread part of autosave, its copies and collector pauses."""
    import copy as copy_module
    import gc
    from types import SimpleNamespace

    from screen_selector.selector.persistence import autosave_snapshot

    manager = ex.canvas.data_manager
    copies = []
    depth = [0]

    def timed_deepcopy(value, memo=None):
        depth[0] += 1
        started = perf_counter()
        try:
            return copy_module.deepcopy(value) if memo is None else copy_module.deepcopy(value, memo)
        finally:
            depth[0] -= 1
            if depth[0] == 0:
                copies.append({"type": type(value).__name__, "ms": (perf_counter() - started) * 1000})

    pauses = []
    collection = [0.0]

    def observe_collector(phase, info):
        if phase == "start":
            collection[0] = perf_counter()
        else:
            pauses.append({"generation": info["generation"],
                           "ms": (perf_counter() - collection[0]) * 1000})

    from screen_selector.selector.persistence import source_publication as publication

    steps = {}

    def timed(operation, name):
        def call(*args, **kwargs):
            started = perf_counter()
            try:
                return operation(*args, **kwargs)
            finally:
                steps[name] = steps.get(name, 0.0) + (perf_counter() - started) * 1000
        return call

    samples = []
    original = autosave_snapshot.copy
    gc.callbacks.append(observe_collector)
    try:
        for index in range(3):
            del copies[:], pauses[:]
            steps.clear()
            if index == 0:
                # Only the top-level copies are timed; the first snapshot after
                # a frame change is the one a user waits for.
                autosave_snapshot.copy = SimpleNamespace(deepcopy=timed_deepcopy)
            started = perf_counter()
            try:
                with ExitStack() as scope:
                    for owner, method in (
                        (publication, "_rgba"), (publication, "png_image_metadata"),
                        (publication.SourcePublication, "check_current"),
                        (type(manager), "build_capture_context"),
                        (type(manager), "_get_project_timeline_state"),
                        (type(manager), "_get_timeline_selection_snapshot"),
                        (autosave_snapshot, "read_temporal_markup_bytes"),
                    ):
                        scope.enter_context(patch.object(
                            owner, method, timed(getattr(owner, method), method)))
                    manager.capture_auto_save_snapshot()
            finally:
                autosave_snapshot.copy = original
            elapsed = (perf_counter() - started) * 1000
            ex.performance.observe(
                "project.autosave.snapshot_first" if index == 0 else "project.autosave.snapshot",
                elapsed,
            )
            samples.append({
                "ms": elapsed,
                "collector_ms": sum(row["ms"] for row in pauses),
                "collections": [(row["generation"], round(row["ms"], 1)) for row in pauses
                                if row["ms"] >= 5.0],
                "copies": sorted(copies, key=lambda row: -row["ms"])[:8],
                "steps": {name: round(value, 1) for name, value in
                          sorted(steps.items(), key=lambda item: -item[1])},
            })
    finally:
        gc.callbacks.remove(observe_collector)
    ex.final_evidence["autosave_snapshot_samples"] = samples


_VALIDATION_SECTIONS = ("missing_artifacts", "hash_mismatches", "read_errors", "absolute_paths",
                        "schema_errors", "consistency_errors", "coordinate_errors",
                        "asset_state_errors")


def _validation_report(project):
    """Validate the working copy with the current validator before loading it.

    A diagnostic project may predate a stricter rule; the journey proves that
    load, timeline navigation and autosave do not introduce new issues.
    """
    from project_core.storage import ArtifactStore
    from screen_selector.selector.persistence.artifact_index_validator import ArtifactIndexValidator
    project = Path(project).resolve()
    payload = json.loads(project.read_text(encoding="utf-8"))
    artifact_root = str(payload.get("artifact_root") or "")
    return ArtifactIndexValidator(
        project_dir=str(project.parent), artifact_dir_name=artifact_root,
        artifact_store=ArtifactStore(project.parent / artifact_root),
    ).validate_project_payload(payload)


def _validation_issues(report):
    issues = set()
    for section in _VALIDATION_SECTIONS:
        for item in report.get(section) or ():
            if isinstance(item, dict):
                issues.add((section, str(item.get("kind", "")), str(item.get("owner", ""))))
            else:
                # Saved and input copies use different artifact roots.
                issues.add((section, Path(str(item)).name, ""))
    return issues


def _copy_timeline_sources(ex, sidecar, destination, project):
    """Keep relative timeline sources resolvable from the working copy.

    Only the project and its sidecars are copied above; a timeline that cannot
    restore leaves a retained project that refuses autosave on close.
    """
    from screen_selector.capture.domain.project_timeline_state import (
        missing_project_timeline_source_paths, read_project_timeline_state,
    )
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    output = ex.output.resolve()
    copied = []
    for spec in payload.get("sources") or ():
        raw = str(spec.get("path") or "")
        if not raw or Path(raw).is_absolute():
            continue
        origin = (sidecar.parent / raw).resolve()
        target = (destination / raw).resolve()
        if not target.is_relative_to(output):
            raise PrerequisiteUnavailable(
                "Источник таймлайна проекта выходит за рабочую копию: " + raw)
        if origin.is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, target)
            copied.append(raw)
            # The note beside a frame image keeps its layout (the pieces of an assembled frame).
            note = origin.with_suffix(".json")
            if note.is_file() and not target.with_suffix(".json").exists():
                shutil.copy2(note, target.with_suffix(".json"))
        elif origin.is_dir() and not target.exists():
            shutil.copytree(origin, target)
            copied.append(raw)
    ex.final_evidence["timeline_sources_copied"] = copied
    state = read_project_timeline_state(project)
    ex.final_evidence["timeline_frame_count"] = 0 if state is None else int(state.frame_count)
    missing = missing_project_timeline_source_paths(state) if state is not None else ()
    if missing:
        raise PrerequisiteUnavailable(
            "Источники таймлайна проекта недоступны: " + ", ".join(missing[:4]))


def open_project_copy(ex):
    """Open a disposable copy of the requested project through the normal load.

    Shared by the live scenarios that need a real project; the source stays
    untouched and is verified by its digest. Returns what the caller compares.
    """
    from ..reference_project import resolve_project_parameters

    # Empty parameters mean the permanent reference copy, when this checkout pins one.
    path, expected, reference = resolve_project_parameters(ex.parameters)
    if not path or not expected:
        raise PrerequisiteUnavailable("Укажите файл проекта и его SHA-256")
    if reference is not None:
        ex.final_evidence["reference_project"] = reference.to_dict()
        if not Path(path).is_file():
            raise PrerequisiteUnavailable(
                "Постоянная тестовая копия проекта отсутствует: "
                "scripts/dev/testlab_reference_project.py status --restore")
    source = Path(path).resolve(strict=True)
    if not source.is_file():
        raise PrerequisiteUnavailable("Параметр project_path должен указывать на файл проекта")
    digest = sha256(source.read_bytes()).hexdigest()
    if digest != expected:
        raise ValueError("Project digest differs from the requested diagnostic input")
    payload = json.loads(source.read_text(encoding="utf-8"))
    destination = ex.output / "input"
    destination.mkdir()
    project = destination / source.name
    shutil.copy2(source, project)
    if ex.parameters.get("reset_save_profile"):
        from screen_selector.selector.application.save_profile_service import save_profile_to_dict
        ex.final_evidence["original_save_profile"] = payload.get("save_profile")
        payload["save_profile"] = save_profile_to_dict(None)
        project.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    artifacts = source.parent / payload["artifact_root"]
    if artifacts.resolve().parent != source.parent:
        raise ValueError("Diagnostic project artifacts must be a sibling directory")
    shutil.copytree(artifacts, destination / artifacts.name)
    sidecar = source.with_suffix(".timeline-state.json")
    if sidecar.is_file():
        shutil.copy2(sidecar, destination / sidecar.name)
        _copy_timeline_sources(ex, sidecar, destination, project)
    ex.final_evidence.update(input_sha256=digest, working_project=str(project))
    baseline = _validation_report(project)
    ex.final_evidence["input_validation"] = baseline
    started = perf_counter()
    load_result = []
    # Only a hung load: dumping the stacks while the GUI thread runs may crash
    # the process (0xC0000005 during a slow but normal load).
    faulthandler.dump_traceback_later(180)
    profile_load = bool(ex.parameters.get("profile_load"))
    try:
        if profile_load:
            _profile(ex, "project-load", lambda: load_result.append(ex.canvas.load_project(str(project))))
        else:
            load_result.append(ex.canvas.load_project(str(project)))
    finally:
        faulthandler.cancel_dump_traceback_later()
    if not load_result[0]:
        raise RuntimeError("Normal Selector project load failed")
    capture = ex.selector.screen_capture_widget.controller
    issue = getattr(capture, "_project_timeline_restore_issue", "")
    if issue:
        # The retained project would refuse autosave and block shutdown.
        capture.clear_project_timeline()
        raise AssertionError("Project timeline was not restored: " + str(issue))
    ex.performance.observe("project.load.profiled" if profile_load else "project.load",
                           (perf_counter()-started)*1000)
    yield ex.settle(0.5)
    ex.check("Project element count", len(payload["gui_elements"]), len(ex.canvas.elements_cache),
             matches=len(payload["gui_elements"]) == len(ex.canvas.elements_cache))
    return source, digest, payload, baseline


def project_performance(ex):
    source, digest, payload, baseline = yield from open_project_copy(ex)

    info = ex.selector.info_panel_widget
    info.tabs.setCurrentWidget(info.elements_tab)
    info.element_tree_tabs.setCurrentWidget(info.graph_block)
    graph = info.element_graph.graph_view
    yield ex.wait(lambda: graph._page_ready, "Element graph became ready", seconds=30)
    if graph._web is None:
        raise RuntimeError("Project performance requires native Qt WebEngine")
    if ex.parameters["graph_details_only"]:
        yield from _graph_details(ex, info, graph, payload)
        return
    # Measure JS work inside the actual graph page; the result excludes IPC/polling.
    browser_samples = []
    for _ in range(3):
        sample = yield from _javascript(ex, graph, """(() => {
            const start=performance.now(); render(); graphEl.getBoundingClientRect();
            return performance.now()-start;
        })()""")
        browser_samples.append(sample)
    ex.final_evidence["graph_render_ms"] = browser_samples
    viewport = yield from _javascript(ex, graph, """JSON.stringify({
        scale, nodes: graph.nodes.length, renderedNodes: graphEl.querySelectorAll('.node').length,
        width: graphEl.clientWidth, height: graphEl.clientHeight
    })""")
    ex.final_evidence["graph_viewport"] = json.loads(viewport)
    QTest.mouseClick(info.element_graph.window_button, Qt.MouseButton.LeftButton)
    yield ex.wait(info.graph_window.isVisible, "Separate graph window opened")
    started = perf_counter()
    ex.selector.info_panel_controller.refresh_element_tree()
    ex.performance.observe("inspector.refresh", (perf_counter()-started)*1000)
    _profile(ex, "inspector-refresh", ex.selector.info_panel_controller.refresh_element_tree)
    yield ex.settle()
    yield ex.wait(lambda: graph._page_ready and graph._graph_update_in_flight is None,
                  "Separate graph projection became ready", seconds=30)
    graph.fit_graph()
    fitted = yield from _javascript(ex, graph, "JSON.stringify(getGraphViewport())")
    ex.final_evidence["separate_graph_fitted_viewport"] = json.loads(fitted)
    if not info.graph_window.grab().save(str(ex.output / "graph-window.png")):
        raise RuntimeError("Could not save the separate graph window screenshot")
    info.graph_window.close()
    yield ex.settle()

    view = ex.canvas.primary_view
    magnifier = ex.selector.image_inspection_panel.magnifier_view
    manager = ex.selector.ui_manager
    ex.defer(manager.toggle_magnifier, manager.is_magnifier_visible(), persist=False)
    measurements = []
    for enabled in (False, True):
        manager.toggle_magnifier(enabled, persist=False)
        for scale in (1.0, 5.0, 0.5):
            view.set_scale_factor(scale)
            yield ex.settle()
            visible = view.visibleRegion().boundingRect()
            point = visible.center()
            move_samples, paint_samples, magnifier_samples = [], [], []
            for index in range(ex.parameters["samples"]):
                target = point + QPoint(index % 9 - 4, index % 7 - 3)
                started = perf_counter()
                QTest.mouseMove(view, target, delay=0)
                move_samples.append((perf_counter()-started)*1000)
                started = perf_counter()
                view.repaint(visible)
                paint_samples.append((perf_counter()-started)*1000)
                if enabled:
                    started = perf_counter()
                    magnifier.grab()
                    magnifier_samples.append((perf_counter()-started)*1000)
                yield ex.settle(0.01)
            measurements.append(dict(enabled=enabled, scale=scale, move_ms=move_samples,
                                     canvas_paint_ms=paint_samples, magnifier_paint_ms=magnifier_samples))
            if enabled and scale == 1.0:
                _profile(ex, "magnifier-paint", magnifier.grab)
                _profile(ex, "canvas-paint", lambda: view.repaint(visible))
                _profile(ex, "canvas-move", lambda: QTest.mouseMove(view, point+QPoint(15, 10), delay=0))
            # Normal wheel events exercise cursor remapping and scale following.
            for delta in (120, 120, -120, -120):
                QCursor.setPos(view.mapToGlobal(point))
                event = QWheelEvent(QPointF(point), QPointF(view.mapToGlobal(point)),
                                    QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                                    Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
                started = perf_counter()
                QApplication.sendEvent(view, event)
                ex.performance.observe("canvas.wheel.magnifier-"+str(enabled), (perf_counter()-started)*1000)
                yield ex.settle(0.02)
    ex.final_evidence["pointer_measurements"] = measurements

    ex.selector.ensure_capture_ui(show=True)
    frame_manager = ex.selector.screen_capture_widget.controller.model.frame_manager
    expected_frames = ex.final_evidence.get("timeline_frame_count", 0)
    if expected_frames < 2:
        raise PrerequisiteUnavailable("Для замера смены кадров нужен проект с таймлайном не менее чем из двух кадров")
    yield ex.wait(lambda: frame_manager.get_frame_count() == expected_frames,
                  "Capture timeline loaded", seconds=30)
    # Selector shows only marked-up frames by default; the frame field
    # refuses hidden frames, so measure switching over the complete strip.
    timeline = ex.selector.screen_capture_widget.get_timeline_presentation_host()
    graph = ex.selector.info_panel_controller.view.element_graph
    ex.defer(graph.set_show_all, bool(graph.graph_view.show_all))
    graph.set_show_all(True)
    yield ex.wait(lambda: not timeline.frame_projection.is_filtered,
                  "Timeline shows all project frames", seconds=5)
    frame_control = timeline.frame_badge.frame_spin
    if frame_control.maximum() < expected_frames:
        raise AssertionError("The diagnostic project has no usable timeline")
    bridge = ex.selector.capture_bridge
    switches = [index for index in (1, 2, 3, 1) if index < expected_frames]
    ex.final_evidence["timeline_frame_switches"] = switches
    for enabled in (False, True):
        manager.toggle_magnifier(enabled, persist=False)
        for index in switches:
            started = perf_counter()
            frame_control.setValue(index + 1)
            yield ex.wait(lambda: frame_manager.current_frame == index and bridge._loading_frame is None,
                          "Timeline preview finished", seconds=20)
            ex.performance.observe("timeline.preview.magnifier-"+str(enabled), (perf_counter()-started)*1000)
            overlay = bridge._frame_loading_overlay
            ex.check("Loading indicator ended", False, overlay.isVisible(), matches=not overlay.isVisible())
    yield from _measure_frame_walk(ex, frame_control, frame_manager, bridge, expected_frames)
    if ex.parameters["profile_interactions"]:
        yield from _profile_interactions(ex, info, frame_control, frame_manager, bridge, switches)
    yield from _measure_background_autosave(ex)
    _measure_autosave_snapshot(ex)
    saved = []
    started = perf_counter()
    with _save_phase_measurements(ex):
        if ex.parameters["profile_save"]:
            _profile(ex, "project-autosave", lambda: saved.append(ex.canvas.data_manager.save_auto_save_now()))
        else:
            saved.append(ex.canvas.data_manager.save_auto_save_now())
    ex.performance.observe("project.autosave.profiled" if ex.parameters["profile_save"] else "project.autosave",
                           (perf_counter()-started)*1000)
    ok, saved_path = saved[0]
    ex.check("Autosave after timeline changes", True, ok, matches=ok)
    if not ok:
        raise AssertionError(str(ex.canvas.data_manager.current_save_diagnostics))
    saved_payload = json.loads(Path(saved_path).read_text(encoding="utf-8"))
    validation = saved_payload["metadata"]["artifact_validation_report"]
    ex.final_evidence["autosave_validation"] = validation
    introduced = sorted(_validation_issues(validation) - _validation_issues(baseline))
    ex.check("Saved source materials remain as valid as the input",
             {"input_status": baseline["status"], "new_issues": []},
             {"saved_status": validation["status"], "new_issues": introduced},
             matches=not introduced and (validation["status"] == "ok") == (baseline["status"] == "ok"))
    for section in ("gui_elements", "image_features", "edges"):
        ex.check("Autosave preserves " + section, len(payload[section]), len(saved_payload[section]),
                 matches=len(payload[section]) == len(saved_payload[section]))
    ex.final_evidence["original_unchanged"] = sha256(source.read_bytes()).hexdigest() == digest
    ex.check("Diagnostic input remains intact", True, ex.final_evidence["original_unchanged"],
             matches=ex.final_evidence["original_unchanged"])
    ex.screenshot("project-performance")


def create_execution(context, parameters, parent=None):
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=project_performance, parent=parent, prepare=False,
                                retain_project=True)
