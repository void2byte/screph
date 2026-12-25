"""Exercise the authored size UI using real result data and native inputs."""
from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton, QComboBox, QSpinBox, QTableWidget, QWidget
from shiboken6 import isValid

from ..plugin_scenario import _capture, _widget
from ..ros_film.workflow_actions import NativeQtActions
from .fixtures import EXPECTED_SELECTED_COUNT, SIZE_MIN, SIZE_MAX
from .processing import click, fill


def _window():
    windows = [w for w in QApplication.topLevelWidgets()
               if isValid(w) and w.objectName() == "filmSizeWindow" and w.isVisible()]
    if len(windows) > 1:
        raise AssertionError("Plugin opened duplicate size windows")
    return windows[0] if windows else None


def _drag_handle(ex, slider, handle, delta):
    """One real held Qt gesture, with the same path driving the film cursor."""
    from ..demo_timing import emit_timing
    from ..guided_tour.visibility import PositionedTarget, VisibleTarget
    presenter = getattr(ex, "presentation", None)
    if presenter is not None:
        yield from presenter.point(handle)
    start = handle.mapTo(slider, handle.rect().center())
    current = QPoint(start)
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=handle.rect().center())
    emit_timing(ex, "drag_start", target=handle.objectName())
    try:
        def move(progress):
            nonlocal current
            current = start + QPoint(round(delta * progress), 0)
            global_point = slider.mapToGlobal(current)
            event = QMouseEvent(QEvent.Type.MouseMove, QPointF(handle.mapFromGlobal(global_point)),
                               QPointF(global_point), Qt.MouseButton.NoButton,
                               Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(handle, event)
        if presenter is not None:
            presenter.cursor.trace(lambda progress: VisibleTarget(PositionedTarget(
                slider, lambda: start + QPoint(round(delta * progress), 0)), presenter.host),
                round(presenter.timing.drag * 1000), on_progress=move,
                reduced_motion=ex.parameters.get("reduced_motion", False))
            yield ex.wait(lambda: not presenter.cursor.tracing, "Size range handle drag completed",
                          presenter.timing.drag + 5)
            if presenter.cursor.trace_error:
                raise RuntimeError(presenter.cursor.trace_error)
        else:
            move(1.)
    finally:
        if presenter is not None and presenter.cursor.tracing:
            presenter.cursor.stop()
        if isValid(handle):
            QTest.mouseRelease(handle, Qt.MouseButton.LeftButton,
                               pos=handle.mapFromGlobal(slider.mapToGlobal(current)))
    emit_timing(ex, "drag_end", target=handle.objectName())


def inspect_sizes(ex, panel, result):
    from screen_selector.cv.pipeline.result_identity import displayed_publication
    before = displayed_publication(ex.panel)
    contours = json.loads(Path(result["contours"]["path"]).read_text(encoding="utf-8"))
    sizes = {index: max(cv2.boundingRect(np.asarray(points, dtype=np.int32))[2:])
             for index, points in enumerate(contours)}
    expected = {index for index, size in sizes.items() if SIZE_MIN <= size <= SIZE_MAX}
    if len(expected) != EXPECTED_SELECTED_COUNT:
        raise AssertionError("Independent actual contour sizes do not separate both tails")
    yield from click(ex, _widget([panel], "filmOpenSizes", QAbstractButton))
    yield ex.wait(lambda: _window() is not None, "Authored size window opens", 10)
    window = _window()
    ex.set_host(window)
    ex.defer(lambda: window.close() if isValid(window) else None)
    reader = _widget([window], "filmReadResults", QAbstractButton)
    yield from click(ex, reader)
    yield ex.wait(lambda: json.loads(window.property("filmSizeSelection") or "{}").get("current") is True,
                  "Plugin reads a current published result", 10)
    lower = _widget([window], "filmSizeLower", QSpinBox)
    upper = _widget([window], "filmSizeUpper", QSpinBox)
    slider = _widget([window], "filmSizeRange")
    lower_handle = _widget([window], "filmSizeLowerHandle")
    upper_handle = _widget([window], "filmSizeUpperHandle")
    table = _widget([window], "filmSizeTable", QTableWidget)
    sort = _widget([window], "filmSortOrder", QComboBox)
    preview = _widget([window], "filmSizePreview")
    reset = _widget([window], "filmResetSizes", QAbstractButton)
    stages = []

    def check_stage(name, *, count=None):
        state = json.loads(window.property("filmSizeSelection"))
        actual_sizes = {int(item["index"]): item["size_px"] for item in state["sizes"]}
        selected = {index for index, size in sizes.items() if lower.value() <= size <= upper.value()}
        order = state["sorted_indices"]
        visible_order = [table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(table.rowCount())]
        descending = sort.currentData() == "descending"
        ordered_sizes = [sizes[index] for index in order]
        if (state.get("current") is not True or state["job_id"] != result["receipt"]["job_id"]
                or actual_sizes != sizes or state["lower"] != lower.value() or state["upper"] != upper.value()
                or set(state["selected_indices"]) != selected or set(order) != set(sizes)
                or order != visible_order or state["sort_order"] != sort.currentData()
                or ordered_sizes != sorted(sizes.values(), reverse=descending)
                or not lower.value() <= upper.value() or not preview.isVisible() or preview.size().isEmpty()
                or ex.panel.context_ports.jobs.is_running or displayed_publication(ex.panel) != before):
            raise AssertionError("Size UI disagrees with actual contours, visible table or current publication: " + name)
        if count is not None and len(selected) != count:
            raise AssertionError("Wrong number of selected objects in " + name)
        stages.append({"name": name, "state": state, "visible_table_indices": visible_order,
                       "screenshot": _capture(ex, window, "sizes-" + name)})
        return state

    check_stage("all", count=6)
    yield from ex.film_cue("09b", window=window, target=slider)
    # Exercise both real handles, including a drag, without calling plugin methods.
    yield from click(ex, lower_handle)
    QTest.keyClick(lower_handle, Qt.Key.Key_Right)
    if lower.value() != 1:
        raise AssertionError("Lower range handle did not accept keyboard input")
    QTest.keyClick(lower_handle, Qt.Key.Key_Home)
    yield from click(ex, upper_handle)
    maximum = math.ceil(max(sizes.values()))
    QTest.keyClick(upper_handle, Qt.Key.Key_Left)
    if upper.value() != maximum - 1:
        raise AssertionError("Upper range handle did not accept keyboard input")
    QTest.keyClick(upper_handle, Qt.Key.Key_End)
    yield from _drag_handle(ex, slider, lower_handle, max(20, slider.width() // 8))
    if lower.value() <= 0:
        raise AssertionError("Lower range handle did not respond to drag")
    check_stage("lower-drag")
    yield from _drag_handle(ex, slider, upper_handle, -max(20, slider.width() // 8))
    if upper.value() >= maximum:
        raise AssertionError("Upper range handle did not respond to drag")
    check_stage("upper-drag")
    yield from click(ex, reset)
    yield from fill(ex, lower, SIZE_MIN)
    check_stage("lower-tail", count=3)
    yield from fill(ex, upper, SIZE_MAX)
    check_stage("both-tails", count=EXPECTED_SELECTED_COUNT)
    actions = getattr(ex, "presentation", None) or NativeQtActions(ex)
    yield from actions.choose(sort, "descending")
    selected = check_stage("descending", count=EXPECTED_SELECTED_COUNT)
    yield from click(ex, reset)
    check_stage("reset", count=6)
    yield from fill(ex, lower, SIZE_MIN)
    yield from fill(ex, upper, SIZE_MAX)
    check_stage("restored", count=EXPECTED_SELECTED_COUNT)
    yield from ex.film_barrier()
    # Closing the inspector must not discard the user's range or duplicate UI.
    window.close()
    ex.set_host(ex.selector)
    yield from click(ex, _widget([panel], "filmOpenSizes", QAbstractButton))
    yield ex.wait(lambda: _window() is window, "The same owned inspector reopens", 10)
    ex.set_host(window)
    final = check_stage("reopened", count=EXPECTED_SELECTED_COUNT)
    evidence = {"format": "screph.plugin-film.size-selection.v1", "job_id": result["receipt"]["job_id"],
                "size_metric": "max_bbox_dimension_px", "sizes": sizes, "selected_indices": sorted(expected),
                "lower": SIZE_MIN, "upper": SIZE_MAX, "stages": stages,
                "actual_slider_drag": True, "both_handles_dragged": True,
                "both_handles_keyboard": True, "no_cv_rerun": True,
                "same_window_reopened": True, "final_state": final}
    path = ex.output / "size-selection.json"
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence["size_selection"] = str(path)
    ex.film_size_window = window
    ex.set_host(ex.selector)
    window.close()
    return evidence
