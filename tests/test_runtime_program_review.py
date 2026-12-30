"""An independent check of a sealed trial uses only the owner's reference and explicit changes."""

from dataclasses import replace
import json
import sqlite3
import subprocess
import sys

import pytest

from runtime.agent_hosts.program_history import ProgramHistoryTools
from runtime.program.history import HistoryError, HistoryView, RunHistory
from runtime.program.review import review_recording
from runtime.program.commands import Decision
from runtime.program.session import Observation, ProgramSession
from runtime.program.testing import RecordingExecutor
from tests.test_runtime_program import Camera, record


def _trial(path, *, version="a", confirmed=True, skip=False, context="count", value=True):
    history = RunHistory(path, run_id=path.stem, versions={"project": "p1", "reader": version * 64},
                         fields=("count",))
    camera = Camera()
    clock = [105]
    executor = RecordingExecutor(operations=("record",))
    program = ProgramSession(run_id=history.run_id, session_id="session", source=camera, executor=executor,
                             recognize=lambda p: Observation(p.frame_ref, {"count": value}),
                             clock_ns=lambda: clock[0], context={"entry": context}, history=history)
    if skip:
        sent = program.step(lambda _: Decision("nothing_needed"), timeout=0)
    else:
        sent = program.step(record, timeout=0, confirm=lambda _: confirmed)
        for i in [2, 3]:
            clock[0] += 1
            camera.packet = replace(camera.packet, frame_ref=replace(
                camera.packet.frame_ref, frame_id=f"image-{i}", sequence=i, captured_at_ns=clock[0]))
            if program.verify(timeout=0).status == "confirmed":
                break
    history.close()
    return HistoryView.open(path), sent.step_id


@pytest.mark.parametrize("kwargs", [{}, {"confirmed": False}, {"skip": True}])
def test_review_from_an_unrelated_interpreter_and_scoped_tools(tmp_path, kwargs):
    first, second = tmp_path / "accepted.db", tmp_path / "trial.db"
    a, left = _trial(first, **kwargs)
    b, right = _trial(second, version="b", **kwargs)
    argv = [sys.executable, "-B", "-S", "-m", "runtime.program", "review", "--file", first,
            "--step-id", left, "--candidate", second, "--candidate-step-id", right]
    failed = subprocess.run(argv, capture_output=True)
    assert failed.returncode == 1 and not json.loads(failed.stdout)["expected_versions_match"]
    changes = {"reader": "b" * 64}
    ok = json.loads(subprocess.check_output([*argv, "--expect", "reader", changes["reader"]]))
    assert ok["ok"] and not ok["versions_match"]
    args = {"step_id": left, "candidate_step_id": right}
    assert ProgramHistoryTools(a, candidate=b).call("program.review", args).is_error
    tools = ProgramHistoryTools(a, candidate=b, review_changes=changes)
    changes.clear()
    assert "program.review" in {s.name for s in tools.catalog()}
    assert tools.call("program.review", dict(args, expected_changes={})).is_error
    assert json.loads(tools.call("program.review", args).content[0]["text"]) == ok


@pytest.mark.parametrize("alter", [
    {"context": "different"}, {"confirmed": False}, {"skip": True}, {"value": 1},
])
def test_changed_rule_wrong_value_type_and_all_skips_do_not_pass(tmp_path, alter):
    a, left = _trial(tmp_path / "a.db")
    b, right = _trial(tmp_path / "b.db", **alter)
    result = review_recording(a, left, b, right, expected_changes={})
    assert not result["ok"]
    if "value" in alter:
        assert result["first_difference"]["field"] == "values"


@pytest.mark.parametrize(("seq", "key", "value"), [
    (3, "frame_id", "unrelated"), (4, "command_id", "wrong"),
    (4, "completed_at_ns", 106), (4, "status", "unknown"), (5, "command_id", "another"),
    (6, "frame_id", "wrong"), (6, "confirmation_required", True),
])
def test_unlinked_receipt_or_stale_proof_cannot_pass_even_with_matching_pixels(tmp_path, seq, key, value):
    a, left = _trial(tmp_path / "a.db")
    path = tmp_path / "b.db"
    b, right = _trial(path)
    with sqlite3.connect(path) as db:
        data = json.loads(db.execute("SELECT data FROM events WHERE seq=?", (seq,)).fetchone()[0])
        data[key] = value
        db.execute("UPDATE events SET data=? WHERE seq=?", (json.dumps(data), seq))
    with pytest.raises(HistoryError, match="review[.]"):
        review_recording(a, left, b, right, expected_changes={})


def test_one_trial_cannot_hide_a_second_step_or_use_itself_as_reference(tmp_path):
    a, left = _trial(tmp_path / "a.db")
    path = tmp_path / "b.db"
    b, right = _trial(path)
    with pytest.raises(HistoryError, match="same_run"):
        review_recording(a, left, a, left, expected_changes={})
    with pytest.raises(HistoryError, match="invalid_change"):
        review_recording(a, left, b, right, expected_changes={"other": "a" * 64})
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO events(step, session, phase, data) VALUES ('again','s','intent','{}')")
    with pytest.raises(HistoryError, match="single_step_required"):
        review_recording(a, left, b, right, expected_changes={})


@pytest.mark.parametrize("change", ["new_geometry", "same_frame"])
def test_identical_pixels_require_the_same_coordinate_revision_and_a_distinct_proof(tmp_path, change):
    a, left = _trial(tmp_path / "a.db")
    path = tmp_path / "b.db"
    b, right = _trial(path)
    with sqlite3.connect(path) as db:
        rows = {seq: json.loads(data) for seq, data in db.execute("SELECT seq, data FROM events")}
        if change == "new_geometry":
            rows[1]["binding"]["coordinate_space_revision"] = "moved"
            for seq in (2, 5):
                rows[seq]["frame"]["coordinate_space_revision"] = "moved"
        else:
            rows[5]["frame"]["frame_id"] = rows[6]["frame_id"] = rows[2]["frame"]["frame_id"]
        db.executemany("UPDATE events SET data=? WHERE seq=?",
                       [(json.dumps(data), seq) for seq, data in rows.items()])
    if change == "new_geometry":
        outcome = review_recording(a, left, b, right, expected_changes={})
        assert not outcome["scope_match"] and not outcome["ok"]
    else:
        with pytest.raises(HistoryError, match="stale_verification"):
            review_recording(a, left, b, right, expected_changes={})
