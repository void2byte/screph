"""The one-run diagnostic observes production decisions without recalculating."""
import json
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QLineEdit, QSizePolicy, QWidget

from screph_character.demos.robot_approach_diagnostic import (
    ApproachObservation, approach_with_diagnostic, _widget_geometry,
)
from screph_character.demos.robot_demo_evidence import pointing_sample
from screph_character.robot_actor import RobotActor
from screph_character.robot_interactions.approach_geometry import approach_candidates
from screph_character.robot_interactions.geometry import Body, Obstacle, Point, Rect, World


def test_observation_preserves_two_sides_and_existing_route_results():
    target = Rect(7, 264, 194, 296)
    world = World(Rect(0, 0, 1280, 756), (Obstacle("thumb", Rect(196, 64, 210, 602)),))
    kwargs = dict(scale=1/3, body=Body(116/3, 220/3), world=world, start=Point(640, 493))
    expected = approach_candidates(target, (), **kwargs)
    previous = sys.getprofile()
    with ApproachObservation() as observation:
        actual = approach_candidates(target, (), **kwargs)
    assert sys.getprofile() is previous
    assert actual == expected
    assert [item.side for item in actual] == ["right"]
    data = observation.data
    assert data["errors"] == []
    assert len(data["offsets"]) == 2
    assert all(item["created"] for item in data["candidate_attempts"])
    assert len(data["candidates"]) == 2
    stages = {entry["side"]: entry["stage"] for entry in data["clearance"]}
    assert stages == {"left": "body_bounds", "right": "clear"}
    assert len(data["routes"]) == 1
    assert data["routes"][0]["result"]["blocked"] is False
    right = next(entry for entry in data["clearance"] if entry["side"] == "right")
    overlap = next(check for check in right["predicates"] if check["predicate"] == "colliding")
    assert overlap["result"] == []
    json.dumps(data)


def test_rejected_offset_is_observed_without_fabricating_a_pose():
    # Right target ray needs 60 units of offset, beyond reachable 38.933.
    world = World(Rect(0, 0, 900, 700), (Obstacle("wall", Rect(530, 180, 590, 350)),))
    kwargs = dict(scale=1/3, body=Body(116/3, 220/3), world=world, start=Point(300, 450))
    target = Rect(450, 220, 550, 260)
    expected = approach_candidates(target, (), **kwargs)
    with ApproachObservation() as observation:
        assert approach_candidates(target, (), **kwargs) == expected
    data = observation.data
    right = next(item for item in data["offsets"] if item["side"] == "right")
    assert right["result"] is None
    assert right["stage"] == "body_clear_offset_exceeds_reach"
    assert right["locals"]["far"] > right["locals"]["maximum"]
    assert [item["side"] for item in data["candidate_attempts"]] == ["left"]
    assert data["errors"] == []


def test_checkbox_style_area_distinct_from_layout_allocation(qtbot):
    host = QWidget()
    host.resize(900, 700)
    qtbot.addWidget(host)
    layout = QFormLayout(host)
    host.layout = layout  # Same QWidget.layout shadowing as Screph BaseTab.
    layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    target = QCheckBox()
    # Exercise allocated blank space explicitly; a native style may keep the
    # actual empty checkbox compact, which the diagnostic must report as-is.
    target.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    layout.addRow(QLabel("Autostart"), target)
    layout.addRow(QLabel("Directory"), QLineEdit())
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    before = target.geometry()
    data = _widget_geometry(actor, target)
    assert target.geometry() == before
    indicator = data["checkbox"]["style_areas"]["SE_CheckBoxIndicator"]["local_rect"]
    assert data["local_rect"][2] > indicator[2]
    assert data["scene_rect"][2:] == data["local_rect"][2:]
    assert data["checkbox"]["style_areas"]["SE_CheckBoxIndicator"]["scene_rect"][2:] == indicator[2:]
    assert data["checkbox"]["text"] == ""
    form = data["ancestors"][0]["layout"]
    assert form["row"] == 0 and form["role"] == "FieldRole"
    assert form["child_item_geometry"] == data["geometry_in_parent"]
    assert form["field_growth_policy"] == "ExpandingFieldsGrow"
    json.dumps(data)
    actor.stop()


def test_region_resolved_once_and_same_request_result(qtbot, tmp_path, monkeypatch):
    host = QWidget()
    host.resize(900, 700)
    qtbot.addWidget(host)
    target = QWidget(host)
    target.setGeometry(450, 220, 100, 40)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(300, 450))
    calls = []
    def region():
        calls.append(True)
        return QRectF(4, 3, 90, 30)
    execution = SimpleNamespace(actor=actor, output=tmp_path, clock=SimpleNamespace(elapsed=lambda: 0.),
                                _pointing_errors=[], _capture=lambda *a, **kw: pytest.fail("Accepted request"))
    monkeypatch.delenv("SCREPH_CHARACTER_APPROACH_DIAGNOSTIC", raising=False)
    baseline = approach_with_diagnostic(execution, target, region=region, avoid=(), target_name="target")
    actor.cancel_approach()
    monkeypatch.setenv("SCREPH_CHARACTER_APPROACH_DIAGNOSTIC", "1")
    previous = sys.getprofile()
    observed = approach_with_diagnostic(execution, target, region=region, avoid=(), target_name="target")
    assert sys.getprofile() is previous
    assert len(calls) == 2  # One for each request, including the observed request.
    assert observed.accepted == baseline.accepted is True
    assert (observed.phase, observed.side) == (baseline.phase, baseline.side)
    data = json.loads((tmp_path / f"approach-diagnostic-{observed.command_id}.json").read_text())
    assert data["errors"] == execution._pointing_errors == []
    assert len(data["snapshots"]) == 1
    assert data["snapshots"][0]["resolved_local_region"] == [4, 3, 90, 30]
    assert data["routes"] and len(data["candidates"]) == 2
    previous_candidate = actor.approach.candidate
    assert pointing_sample(actor, target, ())["candidate_current"] is True
    actor.cancel_approach()
    target.setGeometry(0, 220, 900, 40)  # Both unchanged poses outside the host.
    def failed_capture(*args, **kwargs):
        raise SystemExit("image unavailable")
    execution._capture = failed_capture
    rejected = approach_with_diagnostic(execution, target, region=None, avoid=(), target_name="wide")
    assert not rejected.accepted and rejected.outcome == "blocked"
    assert actor.approach.candidate is previous_candidate  # Core state is unchanged.
    sample = pointing_sample(actor, target, ())
    assert sample["candidate"] is None and sample["candidate_current"] is False
    assert sample["candidate_omitted_reason"] == "rejected_command"
    failed_image = json.loads((tmp_path / f"approach-diagnostic-{rejected.command_id}.json").read_text())
    assert failed_image["errors"] == ["Rejection capture: image unavailable"]
    assert len(failed_image["candidates"]) == 2
    assert sys.getprofile() is previous
    actor.stop()


def test_observer_failure_does_not_replace_original_return_or_exception(monkeypatch):
    def broken(*args):
        raise SystemExit("observer failure")
    monkeypatch.setattr(ApproachObservation, "_read", broken)
    kwargs = dict(scale=1/3, body=Body(116/3, 220/3),
                  world=World(Rect(0, 0, 900, 700), ()), start=Point(300, 450))
    expected = approach_candidates(Rect(450, 220, 550, 260), (), **kwargs)
    previous = sys.getprofile()
    with ApproachObservation() as observation:
        assert approach_candidates(Rect(450, 220, 550, 260), (), **kwargs) == expected
    assert observation.data["errors"]
    assert sys.getprofile() is previous
    with pytest.raises(ValueError, match="finite and positive"):
        with ApproachObservation():
            approach_candidates(Rect(450, 220, 550, 260), (), **{**kwargs, "scale": -1})
    assert sys.getprofile() is previous


def test_existing_profiler_is_preserved():
    previous = sys.getprofile()
    def existing(*args):
        return None
    sys.setprofile(existing)
    try:
        with ApproachObservation() as observation:
            assert sys.getprofile() is existing
        assert sys.getprofile() is existing
        assert observation.data["errors"] == ["Existing profiler preserved; observation skipped"]
    finally:
        sys.setprofile(previous)
