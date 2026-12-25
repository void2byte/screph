"""Native Save/reopen chapter using the owner's public async read identity."""
from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtTest import QTest

from ..demo_timing import emit_timing
from .evidence import (
    SequenceDemoOwnerGap, presentation_evidence, require_reachable_runs, verify_experiment, verify_saved_read,
)
from .project import read_saved_library, reopen_project, save_project_with_experiment
from .composition import show_result


def save_reopen_experiment(nav):
    ex, workspace = nav.ex, nav.workspace
    existing = {item.experiment_id for item in workspace.snapshot.experiment_library.experiments}
    yield ex.wait(workspace.save_experiment_button.isEnabled, "Сравнение готово к сохранению", 15)
    yield from ex.presentation.click(workspace.save_experiment_button)

    def new_manifests():
        library = workspace.snapshot.experiment_library
        if library.status.value in {"failed", "unavailable"}:
            raise SequenceDemoOwnerGap(library.message)
        return [item for item in library.experiments if item.experiment_id not in existing]

    yield ex.wait(lambda: bool(new_manifests()), "Эксперимент записан владельцем проекта", 15)
    manifests = new_manifests()
    if len(manifests) != 1:
        raise AssertionError("One Save click must create one exact experiment")
    manifest = manifests[0]
    verify_experiment(manifest, nav.runs["A"], nav.runs["B"])
    yield from save_project_with_experiment(nav, manifest)
    ex.final_evidence["sequence_experiment_saved"] = dict(
        manifest=manifest.to_dict(), screenshot=ex.screenshot("sequence-experiment-saved"))
    # Clear the live comparison visibly before loading. The final chapter must
    # obtain its presentation from saved dependencies in the new session.
    yield from ex.presentation.click(workspace.clear_baseline_button)
    yield ex.wait(lambda: workspace.snapshot.baseline_ref is None, "Текущее сравнение закрыто", 10)
    reopened = yield from reopen_project(nav)
    workspace = nav.workspace
    _package, library = read_saved_library(nav.project_path)
    restored = next((item for item in library.experiments if item.experiment_id == manifest.experiment_id), None)
    if restored is None or restored.to_dict() != manifest.to_dict():
        raise AssertionError("Project reopen changed the saved experiment")
    yield from nav.result_tab(3)
    yield ex.wait(lambda: any(item.experiment_id == manifest.experiment_id
                             for item in workspace.snapshot.experiment_library.experiments),
                  "Библиотека открытого проекта содержит эксперимент", 15)
    request = yield from open_experiment_row(nav, manifest.experiment_id)
    read = workspace.snapshot.experiment_read
    if read.status.value != "ready":
        raise SequenceDemoOwnerGap("Saved experiment read unavailable: " + read.message)
    if read.navigation_available and not reopened["capture_exact_identity"]:
        raise AssertionError("Saved result navigation was enabled without an exact current Capture identity")

    # Issue a fresh bounded read through the currently loaded project owner.
    # No previous query, cached result body or manually constructed authority.
    scope = ex.selector.sequence_experiment_persistence_adapter.issue_experiment_read(
        workspace.snapshot.context, manifest.experiment_id)
    current_query = ex.selector.temporal_project_run_query_service
    reader = current_query.immutable_experiment_reader(scope.authority)
    with reader.operation() as operation:
        receipts = require_reachable_runs(scope.manifest, operation, nav.frozen,
                                           boundary_frames=nav.truth["boundary_frames"])
    parameters = verify_saved_read(read, manifest, receipts)
    screenshots = yield from present_saved_evidence(nav)
    pool = QThreadPool.globalInstance()
    yield ex.wait(lambda: not nav.host.controller.is_running and pool.activeThreadCount() == 0,
                  "Обработка и фоновые чтения завершены", 15)
    scope.authority.assert_current()
    receipt = dict(**reopened, saved=True, reopened=True, dependencies_verified=True,
                   manifest=manifest.to_dict(), parameters=parameters, runs=receipts,
                   presentation=presentation_evidence(read), screenshots=screenshots,
                   read_request=request,
                   selected_source_frame_ref=receipts["A"]["observations"][9]["source_frame_ref"],
                   sequence_worker_running=nav.host.controller.is_running,
                   qt_pool_active_workers=pool.activeThreadCount(),
                   capture_navigation_available=read.navigation_available)
    ex.final_evidence["sequence_experiment_roundtrip"] = receipt
    emit_timing(ex, "action_complete", action="sequence_experiment_reopened",
                experiment_id=manifest.experiment_id, generation=reopened["generation_after"])
    return [receipt]


def open_experiment_row(nav, experiment_id):
    ex, workspace = nav.ex, nav.workspace
    previous = workspace.snapshot.experiment_read
    previous_id = previous.request_id if previous is not None else ""
    table = workspace.experiment_table
    item = next((table.item(row, 0) for row in range(table.rowCount())
                 if table.item(row, 0).data(Qt.ItemDataRole.UserRole) == experiment_id), None)
    if item is None:
        raise AssertionError("Native experiment table does not contain the saved experiment")
    table.scrollToItem(item)
    point = table.visualItemRect(item).center()
    yield from ex.presentation.point(table.viewport(), position=lambda: point)
    ex.presentation.cursor.click_pulse()
    # Match the shared Explorer gesture: QAbstractItemView needs a preceding
    # press/release before the native double-click event.
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseDClick(table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseRelease(table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    started = workspace.snapshot.experiment_read
    if (started is None or started.experiment_id != experiment_id
            or not started.request_id or started.request_id == previous_id):
        raise SequenceDemoOwnerGap("Native Open did not publish a new exact request identity")
    request_id = started.request_id
    receipt = dict(experiment_id=experiment_id, request_id=request_id, states=[started.status.value])
    ex.final_evidence["sequence_experiment_read_request"] = receipt
    emit_timing(ex, "action_complete", action="sequence_experiment_read_observed", **receipt)

    def completed():
        read = workspace.snapshot.experiment_read
        if read is None or read.request_id != request_id or read.experiment_id != experiment_id:
            raise SequenceDemoOwnerGap("Saved experiment read was replaced before completion")
        status = read.status.value
        if receipt["states"][-1] != status:
            receipt["states"].append(status)
        return status != "loading"

    yield ex.wait(completed,
                  "Открыто сохранённое сравнение A/B", 30)
    return receipt


def present_saved_evidence(nav):
    ex, workspace = nav.ex, nav.workspace
    table = workspace.experiment_read_parameters
    yield from show_result(nav, table, "saved-parameters")
    row = next((row for row in range(table.rowCount())
                if table.item(row, 0).data(Qt.ItemDataRole.UserRole) == "minimum_gap"), None)
    if row is None or (table.item(row, 1).text(), table.item(row, 2).text()) != ("8", "3"):
        raise AssertionError("Native saved parameter table does not display minimum_gap 8/3")
    yield ex.settle(ex.presentation.timing.result_hold)
    screenshots = [ex.screenshot("sequence-reopened-parameters")]
    before_selection = workspace.snapshot.selection
    before_frame = ex.selector.screen_capture_widget.get_current_frame_number()
    tabs = workspace.experiment_read_tabs
    for index, key in enumerate(("baseline", "candidate", "comparison")):
        yield from ex.presentation.click(tabs.tabBar(), position=lambda index=index: tabs.tabBar().tabRect(index).center())
        plot = workspace.experiment_read_plots[key]
        if plot.isVisible():
            yield from show_result(nav, plot, "saved-plot-" + key)
            screenshots.append(ex.screenshot("sequence-reopened-plot-" + key))
        table = workspace.experiment_read_tables[key]
        yield from show_result(nav, table, "saved-table-" + key)
        if table.rowCount() == 0:
            raise AssertionError("Native saved result table is empty")
        item = table.item(0, 0)
        if item.data(Qt.ItemDataRole.UserRole) != 9:
            raise AssertionError("Native saved result table shows another frame")
        point = table.visualItemRect(item).center()
        yield from ex.presentation.click(table.viewport(), position=lambda: point)
        if (not workspace.snapshot.experiment_read.navigation_available
                and (workspace.snapshot.selection != before_selection
                     or ex.selector.screen_capture_widget.get_current_frame_number() != before_frame)):
            raise AssertionError("Readonly experiment selection changed live Capture or run selection")
        yield ex.settle(ex.presentation.timing.result_hold)
        screenshots.append(ex.screenshot("sequence-reopened-" + key))
    return screenshots
