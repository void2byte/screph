from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from runtime.inspection import EphemeralPayloadHandle, RuntimeChannelKind
from runtime.workbench import (
    RuntimeCatalogContext,
    RuntimeTargetCatalog,
    RunInspectionController,
    WorkbenchLifecycle,
)
from screen_selector.cv.pipeline.runtime_inspection_projection import (
    build_cv_runtime_trace_snapshot,
)
from screen_selector.cv.pipeline.runtime_target import (
    CV_TRACE_TARGET_ID,
    CvRuntimeTraceTargetProvider,
)
from screen_selector.cv.pipeline.runtime_trace_contracts import CvRuntimeTraceError


def _image(*, width: int, height: int, color: str):
    from PySide6.QtGui import QColor, QImage

    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    return image


def _panel(
    trace,
    *,
    runtime: str = "pipeline_linear",
    program_mode: str = "general",
):
    metrics = {"runtime": runtime}
    mode_result = SimpleNamespace(ok=True, effective_mode=program_mode)
    main_window = SimpleNamespace(
        settings_manager=None,
        program_mode_transition_service=SimpleNamespace(last_result=mode_result),
    )
    return SimpleNamespace(
        _pipeline_step_previews=trace,
        _pipeline_frame=SimpleNamespace(metrics=metrics),
        mw=main_window,
    )


def _linear_snapshot():
    trace = [
        {
            "id": "threshold-1",
            "type": "threshold",
            "title": "Threshold",
            "status": "ok",
            "ms": 1.25,
            "mask_cov": 0.5,
            "qimg": _image(width=3, height=2, color="#e12b2b"),
            "issues": [{"code": "threshold.notice"}],
        },
        {
            "id": "morphology-2",
            "type": "morphology",
            "title": "Morphology",
            "status": "ok",
            "ms": 2.5,
            "qimg": _image(width=4, height=3, color="#245ee8"),
        },
    ]
    return build_cv_runtime_trace_snapshot(
        _panel(trace),
        expected_source="linear",
    )


def test_projection_freezes_exact_linear_trace_and_is_deterministic(qt_application):
    del qt_application
    source_image = _image(width=3, height=2, color="#e12b2b")
    panel = _panel(
        [
            {
                "id": "threshold-1",
                "type": "threshold",
                "title": "Threshold",
                "status": "ok",
                "ms": 1.25,
                "mask_cov": 0.5,
                "qimg": source_image,
                "issues": [{"code": "threshold.notice"}],
            }
        ]
    )

    first = build_cv_runtime_trace_snapshot(panel, expected_source="linear")
    second = build_cv_runtime_trace_snapshot(panel, expected_source="linear")
    original_pixels = first.stages[0].image.pixels
    source_image.fill("black")

    assert first.trace_id == second.trace_id
    assert first.trace_revision == second.trace_revision
    assert first.runtime_kind == "linear"
    assert first.stages[0].stage_id == "threshold-1"
    assert first.stages[0].stage_type == "threshold"
    assert first.stages[0].execution_ms == 1.25
    assert first.stages[0].warnings == ("threshold.notice",)
    assert first.stages[0].image.pixels == original_pixels


def test_projection_preserves_graph_port_payloads(qt_application):
    del qt_application
    panel = _panel(
        [
            {
                "id": "node.detect",
                "type": "object_detection",
                "title": "Detect",
                "runtime_state": "executed",
                "trace_role": "node",
                "runtime_summary": "2 detections",
                "input_payloads": [
                    {
                        "port_key": "image",
                        "label": "Image",
                        "kind": "image",
                        "available": True,
                        "summary": "640x480",
                        "debug": {"source": "node.input"},
                        "table": {},
                    }
                ],
                "output_payloads": [
                    {
                        "port_key": "detections",
                        "label": "Detections",
                        "kind": "detections",
                        "available": True,
                        "summary": "2 rows",
                        "debug": {"count": 2},
                        "table": {"columns": ["class", "confidence"]},
                        "preview_qimg": _image(
                            width=5,
                            height=4,
                            color="#2eb872",
                        ),
                    }
                ],
            }
        ],
        runtime="advanced_method_flow",
    )

    snapshot = build_cv_runtime_trace_snapshot(panel, expected_source="graph")

    assert snapshot.runtime_kind == "graph"
    assert snapshot.stages[0].stage_id == "node.detect"
    assert tuple(
        (payload.direction, payload.port_key, payload.kind)
        for payload in snapshot.stages[0].payloads
    ) == (
        ("input", "image", "image"),
        ("output", "detections", "detections"),
    )
    assert snapshot.stages[0].payloads[1].table["columns"] == (
        "class",
        "confidence",
    )
    assert snapshot.stages[0].image is not None


@pytest.mark.parametrize(
    ("trace", "expected_source", "message"),
    [
        ([{"type": "threshold"}], "linear", "stable id"),
        (
            [{"id": "step-1", "type": "threshold", "qimg": None}],
            "graph",
            "not requested graph",
        ),
    ],
)
def test_projection_rejects_ambiguous_trace(
    trace,
    expected_source,
    message,
    qt_application,
):
    del qt_application
    with pytest.raises(CvRuntimeTraceError, match=message):
        build_cv_runtime_trace_snapshot(
            _panel(trace),
            expected_source=expected_source,
        )


@pytest.mark.parametrize("runtime", ["", "linear", "unknown_runtime"])
def test_projection_rejects_unowned_runtime_identity(runtime, qt_application):
    del qt_application
    with pytest.raises(CvRuntimeTraceError, match="missing or unsupported"):
        build_cv_runtime_trace_snapshot(
            _panel(
                [{"id": "step-1", "type": "threshold"}],
                runtime=runtime,
            ),
            expected_source="linear",
        )


def test_projection_rejects_graph_roles_under_linear_owner(qt_application):
    del qt_application
    with pytest.raises(CvRuntimeTraceError, match="has graph roles"):
        build_cv_runtime_trace_snapshot(
            _panel(
                [
                    {
                        "id": "node-1",
                        "type": "threshold",
                        "trace_role": "node",
                    }
                ]
            ),
            expected_source="linear",
        )


def test_cv_runtime_provider_publishes_owner_trace_without_execution(qt_application):
    del qt_application
    snapshot = _linear_snapshot()
    provider = CvRuntimeTraceTargetProvider(snapshot)
    context = RuntimeCatalogContext(program_mode="general")
    descriptor = provider.descriptors(context)[0]

    assert descriptor.target_id == CV_TRACE_TARGET_ID
    assert descriptor.ready
    assert descriptor.actions == ()
    assert descriptor.metadata["executes_pipeline"] is False
    assert RuntimeChannelKind.DERIVED_FRAME in descriptor.channel_kinds

    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        context,
    )
    attached = controller.open_selected(configuration={})

    assert attached.lifecycle is WorkbenchLifecycle.ATTACHED
    assert attached.control_snapshot.state["state"] == "loaded"
    assert attached.control_snapshot.state["executes_pipeline"] is False
    inspection = attached.inspection_snapshot
    assert inspection is not None
    assert {channel.stage_id for channel in inspection.channels} == {
        "threshold-1",
        "morphology-2",
    }
    preview_sample = next(
        sample
        for sample in inspection.latest_samples
        if isinstance(sample.payload_ref, EphemeralPayloadHandle)
        and sample.inline_payload["stage_id"] == "threshold-1"
    )
    assert controller.resolve_inspection_payload(preview_sample.payload_ref) == (
        snapshot.stages[0].image.pixels
    )
    detail_sample = next(
        sample
        for sample in inspection.latest_samples
        if sample.inline_payload.get("stage_id") == "threshold-1"
        and sample.payload_ref is None
    )
    assert detail_sample.inline_payload["stage_type"] == "threshold"
    controller.close()


def test_cv_runtime_provider_without_owner_snapshot_is_explicitly_unready():
    descriptor = CvRuntimeTraceTargetProvider().descriptors(
        RuntimeCatalogContext(program_mode="general")
    )[0]

    assert descriptor.available
    assert not descriptor.ready
    assert "existing CV pipeline trace" in descriptor.blocking_reason


def test_workbench_channel_selection_switches_exact_stage_viewport(qt_application, qtbot):
    from PySide6.QtCore import Qt
    from runtime.workbench.ui import RunInspectionWindow

    snapshot = _linear_snapshot()
    controller = RunInspectionController(
        RuntimeTargetCatalog((CvRuntimeTraceTargetProvider(snapshot),)),
        RuntimeCatalogContext(program_mode="general"),
    )
    controller.open_selected(configuration={})
    window = RunInspectionWindow(controller)
    qt_application.processEvents()

    inspection = controller.state.inspection_snapshot
    second_channel = next(
        channel
        for channel in inspection.channels
        if channel.stage_id == "morphology-2"
        and channel.kind is RuntimeChannelKind.DERIVED_FRAME
    )
    matches = window.channel_tree.findItems(
        second_channel.display_name,
        Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive,
        0,
    )
    assert len(matches) == 1
    window.channel_tree.setCurrentItem(matches[0])
    qt_application.processEvents()

    rendered = window.viewport_title._image
    assert (rendered.width(), rendered.height()) == (4, 3)
    assert rendered.pixelColor(0, 0).blue() > 200
    assert "morphology-2" in window.channel_detail.toPlainText()
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()


def test_workbench_compares_frozen_stage_with_earliest_prior_stage(
    qt_application,
    qtbot,
):
    from PySide6.QtCore import Qt
    from runtime.workbench.ui import RunInspectionWindow

    snapshot = _linear_snapshot()
    controller = RunInspectionController(
        RuntimeTargetCatalog((CvRuntimeTraceTargetProvider(snapshot),)),
        RuntimeCatalogContext(program_mode="general"),
    )
    controller.open_selected(configuration={})
    window = RunInspectionWindow(controller)
    qt_application.processEvents()

    inspection = controller.state.inspection_snapshot
    preview_channels = {
        channel.stage_id: channel
        for channel in inspection.channels
        if channel.kind is RuntimeChannelKind.DERIVED_FRAME
    }
    preview_samples = {
        sample.inline_payload.get("stage_id"): sample
        for sample in inspection.latest_samples
        if isinstance(sample.payload_ref, EphemeralPayloadHandle)
    }
    first_ref = preview_samples["threshold-1"].frame_ref
    second_ref = preview_samples["morphology-2"].frame_ref
    assert (
        first_ref.session_id,
        first_ref.source_id,
        first_ref.frame_id,
        first_ref.sequence,
    ) == (
        second_ref.session_id,
        second_ref.source_id,
        second_ref.frame_id,
        second_ref.sequence,
    )
    assert (
        first_ref.coordinate_space_revision
        != second_ref.coordinate_space_revision
    )

    second_channel = preview_channels["morphology-2"]
    second_item = window.channel_tree.findItems(
        second_channel.display_name,
        Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive,
        0,
    )[0]
    window.channel_tree.setCurrentItem(second_item)
    window.compare_checkbox.setChecked(True)
    qt_application.processEvents()

    assert window.viewport_title._image.pixelColor(0, 0).blue() > 200
    assert window.compare_viewport._image.pixelColor(0, 0).red() > 200
    assert second_ref.frame_id in window.viewport_caption.text()
    assert "Reference stage · threshold-1" in window.compare_caption.text()
    assert second_ref.frame_id in window.compare_caption.text()

    first_channel = preview_channels["threshold-1"]
    first_item = window.channel_tree.findItems(
        first_channel.display_name,
        Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive,
        0,
    )[0]
    window.channel_tree.setCurrentItem(first_item)
    qt_application.processEvents()

    assert window.compare_viewport._image.isNull()
    assert "недоступен" in window.compare_viewport.text()
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()


def test_workbench_problem_navigates_to_exact_warning_channel(qt_application, qtbot):
    from PySide6.QtCore import Qt
    from runtime.workbench.ui import RunInspectionWindow

    snapshot = _linear_snapshot()
    controller = RunInspectionController(
        RuntimeTargetCatalog((CvRuntimeTraceTargetProvider(snapshot),)),
        RuntimeCatalogContext(program_mode="general"),
    )
    controller.open_selected(configuration={})
    window = RunInspectionWindow(controller)
    qt_application.processEvents()

    assert window.problem_tree.topLevelItemCount() == 1
    problem = window.problem_tree.topLevelItem(0)
    assert problem.text(0) == "WARNING"
    assert problem.text(1) == "threshold-1"
    assert problem.text(2) == "threshold.notice"

    expected_channel = next(
        channel
        for channel in controller.state.inspection_snapshot.channels
        if channel.stage_id == "threshold-1"
        and channel.kind is RuntimeChannelKind.TABLE
    )
    window.problem_tree.itemClicked.emit(problem, 0)
    qt_application.processEvents()

    current = window.channel_tree.currentItem()
    assert current.data(0, Qt.ItemDataRole.UserRole) == expected_channel.channel_id
    assert window.inspector_tabs.currentIndex() == window._channels_tab_index
    assert "threshold.notice" in window.channel_detail.toPlainText()
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()


def test_frozen_graph_revision_and_node_error_are_not_masked(qt_application, qtbot):
    from runtime.workbench.ui import RunInspectionWindow

    panel = _panel(
        [
            {
                "id": "node.fail",
                "type": "threshold",
                "title": "Failing node",
                "runtime_state": "error",
                "trace_role": "node",
                "state_reason": "threshold could not execute",
                "issues": [{"code": "node.failed", "message": "boom"}],
                "qimg": _image(width=3, height=2, color="#e12b2b"),
            },
            {
                "id": "node.downstream",
                "type": "morphology",
                "title": "Downstream node",
                "runtime_state": "inactive",
                "trace_role": "node",
                "state_reason": "upstream failed",
            },
        ],
        runtime="advanced_method_flow",
    )
    frozen = build_cv_runtime_trace_snapshot(panel, expected_source="graph")
    panel._pipeline_step_previews[0]["runtime_state"] = "executed"
    changed = build_cv_runtime_trace_snapshot(panel, expected_source="graph")
    assert changed.trace_revision != frozen.trace_revision

    controller = RunInspectionController(
        RuntimeTargetCatalog((CvRuntimeTraceTargetProvider(frozen),)),
        RuntimeCatalogContext(program_mode="general"),
    )
    state = controller.open_selected(configuration={})
    window = RunInspectionWindow(controller)
    qt_application.processEvents()

    assert state.control_snapshot.state["trace_revision"] == frozen.trace_revision
    assert state.control_snapshot.state["trace_revision"] != changed.trace_revision
    problems = [
        window.problem_tree.topLevelItem(index)
        for index in range(window.problem_tree.topLevelItemCount())
    ]
    node_error = next(
        item
        for item in problems
        if item.text(0) == "ERROR" and item.text(1) == "node.fail"
    )
    assert "error" in node_error.text(2)
    assert all(item.text(1) != "node.downstream" for item in problems)

    window.problem_tree.itemClicked.emit(node_error, 0)
    qt_application.processEvents()
    assert "node.fail" in window.channel_detail.toPlainText()
    assert '"status": "error"' in window.channel_detail.toPlainText()
    window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    qt_application.processEvents()


def test_cv_runtime_contract_and_provider_imports_stay_lightweight():
    code = """
import sys
from screen_selector.cv.pipeline.runtime_trace_contracts import CvRuntimeTraceSnapshot
from screen_selector.cv.pipeline.runtime_target import CvRuntimeTraceTargetProvider

blocked = ("PySide6", "cv2", "numpy", "torch")
loaded = sorted(name for name in sys.modules if name.startswith(blocked))
if loaded:
    raise SystemExit("unexpected CV Runtime imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout
