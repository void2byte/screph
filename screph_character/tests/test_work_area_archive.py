"""Work exclusion evidence outlives finite actor replacement and host cleanup."""
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QWidget
from shiboken6 import delete

from application_test_lab.demo_timing import emit_timing
from screph_character.demos.companion import attach_character
from screph_character.demos.showcase_director import CharacterDirector
from screph_character.tests.test_demonstration_integration import WaitingDemo


def host(qtbot, name):
    widget = QWidget()
    widget.setObjectName(name)
    widget.resize(1000, 700)
    qtbot.addWidget(widget)
    widget.show()
    return widget


def protect(actor, identity):
    rectangle = QRectF(actor.robot.sceneBoundingRect())
    actor.work_area.protect(identity, lambda: (rectangle,))
    assert actor.work_area.overlapping


def test_actor_replacement_archives_complete_work_receipts_with_stable_host_identity(qtbot):
    first, second = host(qtbot, "firstHost"), host(qtbot, "secondHost")
    director = CharacterDirector(SimpleNamespace(), clock=lambda: 0., capture_phases=False)
    expected = []
    for index, widget in enumerate((first, second, first), 1):
        assert director.set_host(widget)
        actor = director.actor
        protect(actor, f"work-{index}")
        expected.extend(record["identity"] for record in actor.work_area.records
                        if record["overlapping"])
    director.close()
    report = director.work_area_report()
    assert [record["identity"] for record in report if record["overlapping"]] == expected
    assert {record["host_id"] for record in report} == {1, 2}
    assert {record["actor_id"] for record in report} == {1, 2, 3}
    assert {record["host_id"] for record in report if record["host_object_name"] == "firstHost"} == {1}
    assert all(record["release_reason"] in {"host_switch", "closed"} for record in report)
    assert any(record["actor_id"] == 3 and record["reason"] == "released" for record in report)
    assert not director.work_area_dropped
    json.dumps(report)
    report[0]["reason"] = "modified by consumer"
    assert director.work_area_report()[0]["reason"] != "modified by consumer"
    assert director.actor is None and director.host is None


def test_deleted_actor_keeps_existing_python_receipts_without_touching_invalid_qt(qtbot):
    widget = host(qtbot, "deletedActorHost")
    director = CharacterDirector(SimpleNamespace(), clock=lambda: 0., capture_phases=False)
    assert director.set_host(widget)
    actor = director.actor
    protect(actor, "before-deletion")
    delete(actor)
    director.close()
    assert any(record["identity"] == "before-deletion" for record in director.work_area_report())


def test_archive_and_current_guard_are_bounded_and_count_dropped_receipts(qtbot):
    director = CharacterDirector(SimpleNamespace(), clock=lambda: 0., capture_phases=False)
    director.MAX_WORK_AREA_RECEIPTS = 7
    for index in range(3):
        widget = host(qtbot, f"bounded-{index}")
        assert director.set_host(widget)
        actor = director.actor
        actor.work_area.MAX_RECEIPTS = 5
        for event in range(8):
            protect(actor, (index, event))
            actor.work_area.clear()
        assert len(actor.work_area.records) == 5
        assert actor.work_area.dropped_receipts > 0
        assert len(director.work_area_report()) <= 7
    director.close()
    assert len(director.work_area_report()) == 7 and director.work_area_dropped > 0


@pytest.mark.parametrize("replacement", ["host_switch", "temporarily_hidden"])
def test_companion_final_evidence_contains_earlier_and_final_host_receipts(qtbot, replacement):
    first = host(qtbot, "companion-first")
    execution = WaitingDemo(first, parameters={})
    companion = attach_character(execution)
    companion.timer.stop()
    execution.start()
    protect(companion.director.actor, "first-work")
    if replacement == "host_switch":
        execution.host = host(qtbot, "companion-second")
        execution.cursor.set_host(execution.host)
    else:
        first.hide()
        assert not companion._sync_host()
        assert companion.director.actor is None
        first.show()
    emit_timing(execution, "scene_ready", surface="second")
    protect(companion.director.actor, "second-work")
    execution._finish()
    report = execution.final_evidence["character"]["work_area"]
    assert {record["identity"] for record in report if record["overlapping"]} >= {"first-work", "second-work"}
    assert {record["actor_id"] for record in report} == {1, 2}
    assert len({record["host_id"] for record in report}) == (2 if replacement == "host_switch" else 1)
    assert execution.final_evidence["character"]["work_area_dropped"] == 0
    assert companion._scope is None and not companion.timer.isActive()
    execution.deleteLater()
