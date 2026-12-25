"""Element accents cannot select stale, ambiguous or foreign UI targets."""
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QWidget
from shiboken6 import delete

from application_test_lab.demo_visual_cues import VisualCue
from application_test_lab.demo_visual_targets import resolve_visual_target
from application_test_lab.demo_choreography import resolve_target, widget_target


def surface(qtbot):
    host = QWidget()
    host.resize(500, 300)
    qtbot.addWidget(host)
    host.show()
    return host


def child(parent, name, x=5):
    widget = QWidget(parent)
    widget.setObjectName(name)
    widget.setGeometry(x, 5, 90, 40)
    widget.show()
    return widget


def test_exact_target_is_unambiguous_and_parent_scoped(qtbot):
    host = surface(qtbot)
    first = child(host, "first")
    second = child(host, "second", 150)
    target = child(first, "same")
    child(second, "same")
    execution = SimpleNamespace(host=host)
    assert resolve_visual_target(execution, VisualCue("scene", "after", "same")) is None
    assert resolve_visual_target(execution, VisualCue("scene", "after", "same", parent="first")) is target


def test_hidden_clipped_and_deleted_targets_are_unavailable(qtbot):
    host = surface(qtbot)
    target = child(host, "target")
    execution = SimpleNamespace(host=host)
    cue = VisualCue("scene", "after", "target")
    target.hide()
    assert resolve_visual_target(execution, cue) is None
    target.show()
    target.move(600, 5)
    assert resolve_visual_target(execution, cue) is None
    target.move(5, 5)
    assert resolve_visual_target(execution, cue) is target
    delete(target)
    assert resolve_visual_target(execution, cue) is None


def test_sequence_gap_accent_captures_compact_value_field(qtbot):
    from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
    host = surface(qtbot)
    host.resize(1200, 300)
    owner = child(host, "sequence-authoring")
    owner.resize(1100, 90)
    param = SimpleNamespace(kind="int", name="minimum_gap", label="Минимальный интервал сцен",
                            minimum=1, maximum=1000, default=8, step=1)
    control = NumericParamControl(param, 8, owner)
    control.resize(1000, 40)
    control.show()
    owner.sequence_parameter_widget = lambda name: control if name == "minimum_gap" else None
    execution = SimpleNamespace(host=host, navigation=SimpleNamespace(host=owner))
    qtbot.waitUntil(lambda: control.primary_widget().width() < control.width() / 2)
    target = resolve_visual_target(execution, VisualCue("scene", "after", "semantic:sequence-minimum-gap"))
    assert target is control.primary_widget()
    assert target.value() == 8 and target.isVisible()


def test_deleted_host_uses_current_presentation_host(qtbot):
    host = surface(qtbot)
    target = child(host, "target")
    stale = QWidget()
    delete(stale)
    execution = SimpleNamespace(host=stale, presentation=SimpleNamespace(host=host))
    assert resolve_visual_target(execution, VisualCue("scene", "after", "target")) is target


def test_semantic_target_must_belong_to_current_host_and_parent(qtbot):
    host = surface(qtbot)
    foreign = surface(qtbot)
    target = child(foreign, "target")
    execution = SimpleNamespace(host=host, cv_demo=SimpleNamespace(after=target))
    cue = VisualCue("scene", "after", "semantic:practice-result")
    assert resolve_visual_target(execution, cue) is None
    target.setParent(host)
    target.show()
    assert resolve_visual_target(execution, cue) is target
    child(host, "unrelated", 150)
    assert resolve_visual_target(execution, VisualCue("scene", "after", cue.target, parent="unrelated")) is None
    assert resolve_visual_target(execution, VisualCue("scene", "after", "semantic:unknown")) is None


def tile(series, run_id, x):
    widget = child(series, "InfoPanelOutputTile", x)
    widget._output_data = {"cv_run_id": run_id, "kind": "mask"}
    preview = QLabel(widget)
    preview.setGeometry(1, 1, 30, 30)
    pixels = QPixmap(2, 2)
    pixels.fill()
    preview.setPixmap(pixels)
    preview.show()
    widget._preview_label = preview
    return preview


def test_saved_mask_uses_exact_accepted_run_and_rejects_duplicates(qtbot):
    host = surface(qtbot)
    series = child(host, "series")
    series.resize(400, 80)
    tile(series, "previous", 1)
    accepted = tile(series, "accepted", 100)
    execution = SimpleNamespace(host=host, scenario_id="demo.applied-coins",
        selector=SimpleNamespace(info_panel_widget=SimpleNamespace(image_series=series)),
        navigation=SimpleNamespace(runs={"adjusted": {"run_id": "accepted"}}))
    cue = VisualCue("coins.result", "after", "semantic:roi-mask-preview")
    assert resolve_visual_target(execution, cue) is accepted
    # Real InfoPanel tiles share their object name. The captured path records
    # the matching sibling index and must round-trip the accepted run's tile.
    assert resolve_target(host, widget_target(host, accepted)) is accepted
    tile(series, "accepted", 200)
    assert resolve_visual_target(execution, cue) is None
    execution.navigation.runs = {}
    assert resolve_visual_target(execution, cue) is None


@pytest.mark.parametrize('scenario,scene,case', [
    ('demo.canvas-project', 'GT-030', 'search'),
    ('demo.guided-tour', 'GT-030', 'search'),
    ('demo.guided-tour', 'GT-032', 'template'),
])
def test_tour_mask_accent_uses_the_completed_roi_result(qtbot, scenario, scene, case):
    host = surface(qtbot)
    series = child(host, 'series')
    series.resize(400, 80)
    previews = {name: tile(series, name+'-run', x)
                for name, x in [('search', 1), ('template', 100)]}
    execution = SimpleNamespace(host=host, scenario_id=scenario,
        selector=SimpleNamespace(info_panel_widget=SimpleNamespace(image_series=series)),
        cv_records={name: {'run_id': name+'-run'} for name in previews})
    cue = VisualCue(scene, 'after', 'semantic:roi-mask-preview')
    assert resolve_visual_target(execution, cue) is previews[case]
    execution.cv_records[case] = {}
    assert resolve_visual_target(execution, cue) is None
