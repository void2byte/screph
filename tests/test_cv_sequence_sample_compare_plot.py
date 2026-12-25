"""Real frame-9 A/B projections keep exact boolean values beside numeric deltas."""

from dataclasses import replace
import json

from PySide6.QtWidgets import QAbstractItemView
import pytest

from screen_selector.cv.sequences.application.view_model import SequenceWorkspaceViewModel
from screen_selector.cv.sequences.contracts import SequenceOutputViewKind, SequencePresentationStatus
from screen_selector.cv.sequences.ui.workspace import SequenceWorkspace
from tests.test_cv_sequence_editor_freshness import editor, _ab


@pytest.fixture
def comparison_workspace(editor, qtbot):
    a, b = _ab(editor)
    model = SequenceWorkspaceViewModel(editor.registry.descriptors, editor.bridge,
                                       experiment_adapter=editor.experiment)
    model.refresh(editor.context)
    model.select_provider("screph.native.scene_difference.v1")
    model.set_baseline_run(a)
    model.select_run(b)
    snapshot = model.select_timeline_frame(9)
    widget = SequenceWorkspace(context_adapter=editor.source, view_model=model,
                               authoring_adapter=editor.authoring)
    qtbot.addWidget(widget)
    widget.resize(1400, 1100)
    widget._render(snapshot)
    widget.presentation_tabs.setCurrentWidget(widget.compare_sample_table.parentWidget())
    widget.show()
    qtbot.waitExposed(widget)
    return widget, snapshot.sample_comparison


def _rows(widget):
    table = widget.compare_sample_table
    return {table.item(row, 0).text(): [table.item(row, column).text() for column in range(6)]
            for row in range(table.rowCount())}


def test_real_ab_frame9_plot_keeps_exact_values_and_numeric_delta(comparison_workspace, tmp_path):
    widget, sample = comparison_workspace
    assert sample.anchor_frame == 9 and sample.view_kind is SequenceOutputViewKind.PLOT
    fields = {value.column.path: value for value in sample.values}
    score, boundary = fields["score"], fields["boundary"]
    assert score.baseline_value == score.candidate_value and score.delta == 0
    assert boundary.baseline_value is False and boundary.candidate_value is True
    assert boundary.changed is True and boundary.delta is None
    assert all("boundary" not in series.path for series in sample.delta_series)
    for status in (SequencePresentationStatus.READY, SequencePresentationStatus.PARTIAL):
        widget._render_sample_comparison(replace(sample, status=status))
        assert widget.compare_sample_table.isVisible()
        assert widget.compare_sample_plot.isVisible()
        assert widget.compare_sample_plot.series == sample.delta_series
        assert widget.compare_sample_plot.boolean_lanes == ()
        assert widget.compare_sample_table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
        rows = _rows(widget)
        assert rows[boundary.column.label][2:] == ["нет", "да", "—", "да"]
        assert rows[score.column.label][2:] == ["1", "1", "0", "нет"]
    (tmp_path / "frame9-plot-values.json").write_text(json.dumps({
        "baseline": sample.baseline_ref.run_id, "candidate": sample.candidate_run_id,
        "anchor_frame": sample.anchor_frame, "view": sample.view_kind.value,
        "score": [score.baseline_value, score.candidate_value],
        "boundary": [boundary.baseline_value, boundary.candidate_value],
        "boolean_delta": boundary.delta, "changed": boundary.changed,
        "table_visible": widget.compare_sample_table.isVisible(),
        "plot_visible": widget.compare_sample_plot.isVisible(), "rows": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    widget._render_sample_comparison(replace(sample, view_kind=SequenceOutputViewKind.TABLE, delta_series=()))
    assert widget.compare_sample_table.isVisible() and not widget.compare_sample_plot.isVisible()
    assert _rows(widget)[boundary.column.label][2:] == ["нет", "да", "—", "да"]
    assert widget.compare_sample_plot.series == ()


def test_refused_comparisons_clear_previous_table_and_plot(comparison_workspace):
    widget, sample = comparison_workspace
    for status in (SequencePresentationStatus.FAILED, SequencePresentationStatus.UNAVAILABLE,
                   SequencePresentationStatus.STALE, SequencePresentationStatus.EMPTY):
        widget._render_sample_comparison(sample)
        assert widget.compare_sample_table.rowCount() > 0
        widget._render_sample_comparison(replace(sample, status=status))
        assert not widget.compare_sample_table.isVisible() and not widget.compare_sample_plot.isVisible()
        assert widget.compare_sample_table.rowCount() == 0
        assert widget.compare_sample_plot.series == ()
    widget._render_sample_comparison(None)
    assert not widget.compare_sample_table.isVisible() and not widget.compare_sample_plot.isVisible()
