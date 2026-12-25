"""Saved experiment UI reads historical A/B evidence without live side effects."""

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QAbstractItemView

from screen_selector.cv.sequences.contracts import (
    SequenceBaselineRef, SequenceBooleanLane, SequenceBooleanPoint,
    SequenceContext, SequenceExperimentParameterComparison, SequenceExperimentReadPresentation, SequenceOutputColumn,
    SequenceOutputPresentation, SequenceOutputRow, SequenceOutputViewKind,
    SequencePlotPoint, SequencePlotSeries, SequencePresentationStatus,
    SequenceResultPresentation, SequenceSampleComparison,
    SequenceSampleComparisonValue, SequenceScope,
)
from test_cv_sequence_workspace_ui import _PresentationQuery, _workspace


def _saved_read():
    origin = SequenceContext("project-a", 0, "old-timeline", 0, 25, SequenceScope(0, 24, 17))
    columns = (SequenceOutputColumn("score", "Score", "float"),
               SequenceOutputColumn("boundary", "Boundary", "boolean"))

    def result(run, boundary):
        output = SequenceOutputPresentation(
            status=SequencePresentationStatus.READY, view_kind=SequenceOutputViewKind.PLOT,
            output_kind="metric", schema_version="persisted.v1", alignment="frame",
            coordinate_space="none", clock_domain="timeline", input_kind="sample",
            input_start_frame=17, input_end_frame=17, anchor_frame=17,
            columns=columns, rows=(SequenceOutputRow(17, 17, (0.0, boundary), selected=True),),
            series=(SequencePlotSeries("score", "Score", "", (
                SequencePlotPoint(16, 16, 99.0), SequencePlotPoint(17, 17, 0.0, selected=True),
                SequencePlotPoint(18, 18, 99.0),
            )),),
            boolean_lanes=(SequenceBooleanLane("boundary", "Boundary", (
                SequenceBooleanPoint(16, 16, False), SequenceBooleanPoint(17, 17, boundary, selected=True),
                SequenceBooleanPoint(18, 18, None),
            )),),
        )
        return SequenceResultPresentation(origin.digest, run, SequencePresentationStatus.READY,
                                          16, 18, 17, output_presentation=output)

    baseline = SequenceBaselineRef("project-a", 0, "old-timeline", 0, "old-a", "a" * 64)
    sample = SequenceSampleComparison(
        baseline, "old-b", SequencePresentationStatus.READY, "metric", SequenceOutputViewKind.TABLE,
        "sample", 17, 17, 17,
        values=(SequenceSampleComparisonValue(columns[1], False, True),),
    )
    return SequenceExperimentReadPresentation(
        "saved-experiment", SequencePresentationStatus.READY, origin,
        result("old-a", False), result("old-b", True), sample_comparison=sample,
        parameters=(
            SequenceExperimentParameterComparison("threshold", 0.35, 0.35),
            SequenceExperimentParameterComparison("minimum_gap", 8, 3),
        ),
    )


def test_readonly_saved_a_b_keeps_live_selection_and_actions_and_local_clicks(qtbot, monkeypatch):
    widget, _activated = _workspace(qtbot, run_query=_PresentationQuery())
    live = widget.snapshot
    read = _saved_read()
    monkeypatch.setattr(widget._view_model, "clear_saved_experiment", lambda: live)
    action_state = (widget.run_button.isEnabled(), widget.save_experiment_button.isEnabled(), widget.pin_baseline_button.isEnabled(),
                    widget.open_replay_program_button.isEnabled())
    playhead = QSignalSpy(widget.playhead_requested)
    widget._snapshot = replace(live, experiment_read=read)
    widget._render(widget.snapshot)
    assert not widget.experiment_read_panel.isHidden()
    assert "только чтение" in widget.experiment_read_status.text()
    assert "old-timeline" in widget.experiment_read_status.text()
    assert "отключён" in widget.experiment_read_status.text()
    assert widget.snapshot.selected_run_id == live.selected_run_id
    assert widget.snapshot.baseline_ref == live.baseline_ref
    assert widget.snapshot.selection == live.selection
    assert widget.typed_output_plot.series == live.presentation.output_presentation.series
    assert action_state == (widget.run_button.isEnabled(), widget.save_experiment_button.isEnabled(), widget.pin_baseline_button.isEnabled(),
                            widget.open_replay_program_button.isEnabled())
    assert [point.value for point in widget.experiment_read_plots["baseline"].boolean_lanes[0].points] == [False, False, None]
    assert [point.value for point in widget.experiment_read_plots["candidate"].boolean_lanes[0].points] == [False, True, None]
    differences = widget.experiment_read_tables["comparison"]
    assert differences.item(0, 2).text() == "нет"
    assert differences.item(0, 3).text() == "да"
    assert differences.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
    parameters = widget.experiment_read_parameters
    assert parameters.rowCount() == 2
    assert parameters.item(0, 0).data(Qt.ItemDataRole.UserRole) == "threshold"
    assert [parameters.item(0, column).text() for column in (1, 2)] == ["0.35", "0.35"]
    assert parameters.item(1, 0).data(Qt.ItemDataRole.UserRole) == "minimum_gap"
    assert [parameters.item(1, column).text() for column in (1, 2)] == ["8", "3"]
    widget.experiment_read_plots["candidate"].frame_activated.emit(17)
    differences.cellClicked.emit(0, 0)
    assert "17" in widget.experiment_read_selection.text()
    assert playhead.count() == 0
    assert widget.snapshot.selection == live.selection
    widget.experiment_read_clear_button.click()
    assert widget.experiment_read_panel.isHidden()
    assert widget.snapshot == live


@pytest.mark.parametrize("dark", [False, True])
def test_saved_read_widgets_retranslate_and_render_both_palettes(qtbot, dark):
    widget, _activated = _workspace(qtbot, run_query=_PresentationQuery())
    read = _saved_read()
    widget._snapshot = replace(widget.snapshot, experiment_read=read)
    widget._render(widget.snapshot)
    widget.presentation_tabs.setCurrentIndex(3)
    widget.resize(1000, 800)
    palette = QPalette(widget.palette())
    palette.setColor(QPalette.ColorRole.Base, QColor("#161616" if dark else "#ffffff"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#eeeeee" if dark else "#202020"))
    widget.setPalette(palette)
    widget.experiment_read_panel.setTitle("stale text")
    widget.experiment_read_tabs.setTabText(0, "stale tab")
    widget.experiment_read_parameters.item(0, 0).setText("stale parameter")
    widget.retranslate_ui()
    assert widget.experiment_read_panel.title() != "stale text"
    assert widget.experiment_read_tabs.tabText(0) != "stale tab"
    assert widget.experiment_read_panel.accessibleName() == widget.experiment_read_panel.title()
    assert widget.experiment_read_tables["candidate"].accessibleName()
    assert widget.experiment_read_parameters.item(0, 0).text() == "Порог"
    assert widget.experiment_read_parameters.item(1, 0).text() == "Минимальный интервал"
    assert widget.experiment_read_parameters.item(0, 1).text() == "0.35"
    widget.show()
    qtbot.waitExposed(widget)
    assert not widget.experiment_read_panel.grab().isNull()


def test_unavailable_saved_read_is_explicit_and_clear_hides_old_evidence(qtbot):
    widget, _activated = _workspace(qtbot, run_query=_PresentationQuery())
    widget._render_experiment_read(_saved_read())
    widget._render_experiment_read(SequenceExperimentReadPresentation(
        "saved-experiment", SequencePresentationStatus.UNAVAILABLE, message="artifact_hash_mismatch",
    ))
    assert "artifact_hash_mismatch" in widget.experiment_read_status.text()
    assert all(not plot.boolean_lanes for plot in widget.experiment_read_plots.values())
    assert all(table.rowCount() == 0 for table in widget.experiment_read_tables.values())
    assert widget.experiment_read_parameters.rowCount() == 0
    widget._render_experiment_read(None)
    assert widget.experiment_read_panel.isHidden()


def test_selecting_live_run_and_context_invalidation_remove_historical_pane(qtbot):
    widget, _activated = _workspace(qtbot, run_query=_PresentationQuery())
    live = widget.snapshot
    widget._snapshot = replace(live, experiment_read=_saved_read())
    widget._render(widget.snapshot)
    assert not widget.experiment_read_panel.isHidden()
    widget.select_run(live.selected_run_id)
    assert widget.experiment_read_panel.isHidden()
    assert widget.snapshot.experiment_read is None
    widget._render_experiment_read(_saved_read())
    widget._render_invalidated_context()
    assert widget.experiment_read_panel.isHidden()
    assert all(not plot.boolean_lanes for plot in widget.experiment_read_plots.values())


def test_nested_saved_parameters_use_bounded_summaries_without_json_dump(qtbot):
    widget, _activated = _workspace(qtbot, run_query=_PresentationQuery())
    read = replace(_saved_read(), parameters=(
        SequenceExperimentParameterComparison("graph", {"nodes": [{"large": "private-details" * 1000}]},
                                              ["private-details" * 1000] * 20),
        SequenceExperimentParameterComparison("description", "x" * 5000, "saved scalar"),
    ))
    widget._render_experiment_read(read)
    table = widget.experiment_read_parameters
    assert table.item(0, 1).text() == "Поля объекта: 1 (nodes)"
    assert table.item(0, 2).text() == "Элементы списка: 20"
    assert all(len(table.item(row, column).text()) <= 192
               for row in range(2) for column in (1, 2))
    assert "private-details" not in table.item(0, 1).text()
    assert table.item(1, 1).text().endswith("…")
    assert table.item(1, 2).text() == "saved scalar"
