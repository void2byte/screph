"""An open history does not convey execution authority. Checkpoints never bypass the session."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFileDialog
from shiboken6 import isValid
from xxhash import xxh3_128_hexdigest

from runtime.program.control import ProgramControl
from runtime.program.history import ActivityReader, HistoryView, RunHistory
from runtime.program.markup import describe_element
from runtime.program.commands import Decision
from runtime.program.session import Observation, ProgramSession
from runtime.workbench.ui.observed_frame import verified_image
from runtime.workbench.ui.project_map import ProjectMapWindow
from screen_selector.selector.application.runtime_map import project_link
from tests.test_runtime_program import Camera, Counter, record
from tests.test_runtime_workbench_agent_binding import _close, _window

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def project_history(tmp_path):
    project = tmp_path / "source.json"
    first = {"uuid_val": "object", "name": "Indicator",
             "geometry": {"bbox": dict(x=1, y=2, w=8, h=9)},
             "properties": {"geometry_source_sha256": "a" * 64, "geometry_source_ref": "secret",
                            "cv_compute_binding": {
                                "format": "screph.cv-compute-binding.v2", "mode": "Color", "ui_mode": "single_method",
                                "cv_mode": "general", "params": {"threshold": 70, "code": "secret"},
                                "pipeline": {}, "graph": {}, "full_image": False}}}
    project.write_text(json.dumps({"project_info": {"project_id": "project"},
                                   "gui_elements": [first, {"name": "Other", "uuid_val": "extra"}]}))
    history = RunHistory(tmp_path / "run.db", run_id="run", versions={"markup": sha256(
        project.read_bytes()).hexdigest()}, fields=("count", "element_ids", "regions"))
    with history:
        yield history, project, {"project_id": "project", "elements": [describe_element(first)]}


def test_element_is_described_without_the_vision_package(monkeypatch):
    import sys

    for name in [key for key in sys.modules if key.partition(".")[0] == "screen_selector"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "screen_selector", None)
    row = {"uuid_val": "object", "name": "Indicator", "properties": {
        "geometry_source_sha256": "sha256:" + "a" * 64, "cv_compute_binding": {"mode": "Color", "params": {"threshold": 3}}}}
    described = describe_element(row)
    assert (described["method"], described["parameters"], described["source_sha256"]) == (
        "Color", {"threshold": 3}, "a" * 64)


def _session(history, context, *, control=None, clock=lambda: 105):
    camera, counter = Camera(), Counter()
    session = ProgramSession(
        run_id="run", session_id="session", source=camera, executor=counter, clock_ns=clock,
        history=history, context=context, control=control, recognize=lambda frame: Observation(
            frame.frame_ref, {"count": 3}, {"element_ids": ["object"], "regions": {"object": [0, 0, 1, 1]}}))
    return camera, counter, session


def test_workbench_opens_one_journal_window_without_a_session_or_an_agent(qtbot, project_history, monkeypatch):
    history, project, context = project_history
    _, counter, program = _session(history, context)
    result = program.step(record, timeout=0)
    workbench, controller, _ = _window(qtbot, attached=False)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(history.path), ""))
    qtbot.mouseClick(workbench.map_button, LEFT)
    win = workbench.findChild(ProjectMapWindow)
    assert win.isVisible() and win.isWindow() and win.control is None
    qtbot.mouseClick(workbench.map_button, LEFT)
    assert workbench.findChildren(ProjectMapWindow) == [win]
    qtbot.mouseClick(win.open_file, LEFT)
    qtbot.waitUntil(lambda: win.activity is not None, timeout=4000)
    assert win.activity.step_id == result.step_id and not win.reveal.isEnabled()
    qtbot.mouseClick(win.stages.button(4), LEFT)
    assert win.details.topLevelItem(0).text(1) == "counter"
    assert len(counter.calls) == 1
    _close(workbench, controller, qtbot)
    qtbot.waitUntil(lambda: not isValid(win) or not win.isVisible())


def test_catalog_is_exact_selection_follows_the_step_and_reveal_uses_project_uuid(qtbot, project_history):
    history, project, context = project_history
    camera, _, program = _session(history, context)
    refs = []

    def reveal(ref):
        refs.append(ref)
        return SimpleNamespace(message="ok")

    view = HistoryView.open(history.path)
    link = project_link(project, SimpleNamespace(reveal=reveal))
    win = ProjectMapWindow(source=view, project=link, frame_provider=lambda f: camera.packet.pixels)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitUntil(lambda: win.activity is not None)
    assert not win.activity.step_id
    first = program.step(record, timeout=0)
    qtbot.waitUntil(lambda: not win.picture.image.isNull())
    assert win.activity.used == {"object"} and win.elements.topLevelItemCount() == 1
    assert b"secret" not in history.path.read_bytes()
    assert b"secret" not in history.path.with_suffix(".db-wal").read_bytes()
    qtbot.mouseClick(win.zoom, LEFT)
    assert win.picture.grab().width() > 0
    qtbot.mouseClick(win.all_elements, LEFT)
    qtbot.waitUntil(lambda: win.elements.topLevelItemCount() == 2)
    win.search.setText("Other")
    qtbot.mouseClick(win.reveal, LEFT)
    assert (refs[0].project_id, refs[0].object_id) == ("project", "extra")
    qtbot.mouseClick(win.follow, LEFT)
    second = program.step(record, timeout=0)
    qtbot.waitUntil(lambda: win.steps.topLevelItemCount() == 2)
    assert win.activity.step_id == first.step_id
    QApplication.sendEvent(win, QEvent(QEvent.Type.LanguageChange))
    assert win.elements.currentItem().text(0) == "Other"
    qtbot.mouseClick(win.follow, LEFT)
    qtbot.waitUntil(lambda: win.activity.step_id == second.step_id)
    assert len(refs) == 1
    project.write_text(project.read_text() + " ")
    with pytest.raises(ValueError, match="project_changed"):
        link.catalog(*win.activity.scope)
    assert not win.picture.isVisible()
    win.close()


@pytest.mark.parametrize("outcome", ["completed", "operator_stopped", "slow_read", "target_changed"])
def test_operator_pauses_before_capture_decision_and_submission(qtbot, tmp_path, outcome, project_history):
    history, _, context = project_history
    control = ProgramControl("run", paused=True)
    time = [105]
    camera, counter, program = _session(history, context, control=control, clock=lambda: time[0])
    view = HistoryView.open(history.path)
    win = ProjectMapWindow(source=view, control=control)
    qtbot.addWidget(win)
    win.show()
    with pytest.raises(ValueError, match="control_bound"):
        win.open_history(tmp_path / "other.db")
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(program.step, record, timeout=0)
        try:
            def at(stage):
                return control.state.checkpoint == stage and win.advance.isEnabled()

            qtbot.waitUntil(lambda: at("capture"))
            previous = control.state
            assert not camera.reads
            qtbot.mouseClick(win.advance, LEFT)
            qtbot.waitUntil(lambda: at("decision"))
            assert camera.reads == 1 and not counter.calls
            qtbot.mouseClick(win.advance, LEFT)
            qtbot.waitUntil(lambda: at("dispatch"))
            assert not control.advance(previous) and not control.resume(previous)
            assert win.activity.intent["operation"] == "record" and not counter.calls
            if outcome == "slow_read":
                time[0] = 10**12
                outcome = "completed"
            if outcome == "target_changed":
                counter.target = type(counter.target)("counter", "two", ("record",))
            qtbot.mouseClick(win.stop if outcome == "operator_stopped" else win.resume, LEFT)
            result = job.result(timeout=3)
            assert result.status == outcome or (result.status == "blocked" and result.reason == outcome)
            assert len(counter.calls) == int(outcome == "completed")
            if outcome == "operator_stopped":
                assert not control.resume(previous) and not control.advance(previous)
                assert program.step(record, timeout=0).reason == outcome and camera.reads == 1
        finally:
            control.stop()


def test_verified_image_strips_qt_padding_but_refuses_wrong_pixels(tmp_path):
    path = tmp_path / "one.png"
    pixels = bytes([18, 30, 55])
    assert QImage(pixels, 1, 1, 3, QImage.Format.Format_BGR888).save(str(path))
    frame = dict(width=1, height=1, stride=3, pixel_format="bgr8", xxh3_128=xxh3_128_hexdigest(pixels))
    assert verified_image(path, frame).pixelColor(0, 0).blue() == 18
    with pytest.raises(ValueError, match="wrong_frame"):
        verified_image(lambda _: bytes(3), frame)


def test_activity_pages_and_late_verification(project_history):
    history, _, context = project_history
    view = HistoryView.open(history.path)
    for i in range(3):
        history.append(str(i), "s", "begin", context=context)
        history.append(str(i), "s", "decision", reason="ok", status="skipped")
    with ActivityReader(view) as reader:
        latest = reader.read(limit=2)
        assert [s["step_id"] for s in latest["steps"]] == ["2", "1"]
        assert reader.read(limit=2) is None
        assert reader.read(before=latest["older"])["events"][0]["step_id"] == "0"
        assert reader.read()["seq"] == latest["seq"]
        for _ in range(103):
            history.append("0", "s", "verification", status="unconfirmed", reason="waiting")
        page = reader.read()
    assert page["omitted"] == 5 and page["events"][0]["phase"] == "begin"
    assert page["events"][-1]["seq"] == page["seq"]
    assert page["steps"][0]["issue"] == "waiting"
