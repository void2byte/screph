"""Replay cannot alter a native recipe, program or prior failed outcome."""

from hashlib import sha256
from pathlib import Path

import pytest

from application_test_lab.journeys.explorer_demo_checkpoint import prepare_demo_checkpoint
from application_test_lab.journeys.explorer_items_evidence import freeze_linear_code_project
from test_application_test_lab_explorer_checkpoint import checkpoint, write_json


@pytest.fixture
def demo_checkpoint(checkpoint):
    report_path, output, _construction, project, report = checkpoint
    evidence = report["results"][0]["evidence"]
    evidence.update(task_phase="completed", task_request={"submitted": True, "oracle_transmitted": False},
        actual_agent_cv_run={"job_id": "job", "runtime_job_id": "runtime-job"},
        code_native_execution={"backend": "codex", "model": "gpt-6.1-sol", "request_id": "code-request",
                               "thread_id": "code-thread", "turn_id": "code-turn"},
        runtime_cases=[{"stage": stage, "evaluation": {"passed": True}}
                       for stage in ("runtime", "resize", "scroll")],
        trusted_project_save=evidence["agent_actions"][-1],
        frozen_cv=freeze_linear_code_project(str(project), None))
    program = report_path.parent.parent / "workspace/journeys/owned/program.py"
    program.write_text("pass\n", encoding="utf-8")  # Authorship/transport witness only.
    evidence["frozen_code"] = {"path": str(program), "sha256": sha256(program.read_bytes()).hexdigest()}
    report.update(status="failed", failed=1, results=[{"scenario_id": "demo.explorer-agent", "status": "failed",
        "summary": "cleanup failed: Owned detached Code instances did not stop", "evidence": evidence}],
        model_usage={"records": [
            {"feature": feature, "status": "completed", "model": "gpt-6.1-sol", "native_source": "chatgpt",
             "usage_status": "reported", "thread_id": thread, "turn_id": turn}
            for feature, thread, turn in (("agent", "agent-thread", "agent-turn"), ("codegen", "code-thread", "code-turn"))]})
    write_json(report_path, report)
    return report_path, output, project, program, report


def test_replay_copies_exact_authored_artifacts_and_keeps_failed_source(demo_checkpoint):
    report, output, project, program, _document = demo_checkpoint
    before = report.read_bytes()
    result = prepare_demo_checkpoint(report, output)
    assert Path(result["project_path"]).read_bytes() == project.read_bytes()
    assert Path(result["candidate"]["path"]).read_bytes() == program.read_bytes()
    assert result["evidence"]["prior_report_status"] == "failed"
    assert result["evidence"]["model_called_on_replay"] is False
    assert result["evidence"]["old_receipt_reusable_as_live_authority"] is False
    assert report.read_bytes() == before


@pytest.mark.parametrize("case", ["program", "project", "source", "native-turn", "cleanup", "runtime", "exit"])
def test_replay_rejects_changed_bytes_or_unqualified_source(demo_checkpoint, case):
    report, output, project, program, document = demo_checkpoint
    evidence = document["results"][0]["evidence"]
    if case == "program":
        program.write_text("raise SystemExit(7)\n", encoding="utf-8")
    elif case == "project":
        project.write_bytes(project.read_bytes() + b" ")
    elif case == "source":
        source = project.parent / "project_artifacts/context/base/base_screenshot.png"
        source.write_bytes(b"changed")
    elif case == "native-turn":
        evidence["code_native_execution"]["turn_id"] = "another-turn"
    elif case == "cleanup":
        document["results"][0]["summary"] = "program returned invalid geometry"
    elif case == "runtime":
        evidence["runtime_cases"][2]["evaluation"]["passed"] = False
    else:
        document["process_exit_code"] = 7
    write_json(report, document)
    with pytest.raises(ValueError):
        prepare_demo_checkpoint(report, output)
    assert not output.exists()


def qualified_recording(demo_checkpoint):
    report_path, output, project, program, document = demo_checkpoint
    evidence = document["results"][0]["evidence"]
    native = {**evidence["code_native_execution"], "delivery_id": "native-delivery"}
    prompt, answer = "Transport fixture prompt", "Transport fixture answer"
    evidence["recorded_code_reply"] = {"prompt": prompt, "answer": answer,
        "prompt_sha256": sha256(prompt.encode()).hexdigest(), "answer_sha256": sha256(answer.encode()).hexdigest(),
        "recorded_at": "2026-10-09T12:00:00Z", "origin_receipt": native}
    document.update(status="passed", failed=0)
    document["results"][0].update(status="passed", summary="passed")
    write_json(report_path, document)
    return report_path, output, project, program, document


def test_recorded_explorer_closure_replays_without_source_report_or_model(demo_checkpoint, tmp_path, monkeypatch):
    from application_test_lab.journeys import explorer_demo_recording as recording
    report, output, project, program, document = qualified_recording(demo_checkpoint)
    source_program = program.read_bytes()
    source_project = project.read_bytes()
    before = report.read_bytes()
    archive = recording.publish(report, output)
    report.unlink()  # Ordinary playback cannot depend on an old Lab report.
    program.unlink()
    project.unlink()
    monkeypatch.setattr(recording, "capture_code_reply", lambda *_: pytest.fail("No live request on playback"))
    copied = recording.materialize(tmp_path / "fresh-playback", str(archive))
    assert Path(copied["candidate"]["path"]).read_bytes() == source_program
    assert Path(copied["project_path"]).read_bytes() == source_project
    assert copied["reply"] == document["results"][0]["evidence"]["recorded_code_reply"]
    assert copied["evidence"]["model_called_on_replay"] is False
    assert copied["evidence"]["old_receipt_reusable_as_live_authority"] is False
    from zipfile import ZipFile
    with ZipFile(archive) as bundle:
        assert all("reports/" not in name for name in bundle.namelist())
    assert before  # Transport witness above, not a native demo qualification.


@pytest.mark.parametrize("case", ["archive", "program", "traversal", "native-origin", "qualification"])
def test_recorded_explorer_rejects_changed_or_unqualified_closure(demo_checkpoint, tmp_path, case):
    import json
    from zipfile import ZipFile, ZIP_DEFLATED
    from application_test_lab.journeys import explorer_demo_recording as recording
    report, output, *_ = qualified_recording(demo_checkpoint)
    archive = recording.publish(report, output)
    if case == "archive":
        archive.write_bytes(archive.read_bytes() + b"changed")
    else:
        with ZipFile(archive) as original:
            files = {name: original.read(name) for name in original.namelist()}
        metadata = json.loads(files["recording.json"])
        if case == "program":
            files[metadata["program_file"]] = b"raise SystemExit(7)\n"
        elif case == "traversal":
            files["../outside.py"] = b"pass\n"
        elif case == "native-origin":
            metadata["reply"]["origin_receipt"].pop("turn_id")
        else:
            metadata["qualification"]["runtime_cases"].pop()
        files["recording.json"] = json.dumps(metadata).encode()
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as changed:
            for name, data in files.items():
                changed.writestr(name, data)
        write_json(archive.with_name("explorer-agent-manifest.json"), {"format": recording.FORMAT,
            "file": archive.name, "size_bytes": archive.stat().st_size, "sha256": sha256(archive.read_bytes()).hexdigest()})
    playback = tmp_path / "rejected-playback"
    with pytest.raises(ValueError):
        recording.materialize(playback, str(archive))
    assert not playback.exists()


def test_delivered_explorer_recording_opens(tmp_path):
    from application_test_lab.journeys import explorer_demo_recording as recording
    from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery

    replay = recording.materialize(tmp_path / "playback")
    assert Path(replay["candidate"]["path"]).is_file()
    assert load_cv_project_delivery(replay["project_path"]).index["mode"] == "parameters"


def test_failed_native_explorer_is_not_published_as_recording(demo_checkpoint):
    from application_test_lab.journeys.explorer_demo_recording import publish
    report, output, *_ = demo_checkpoint
    with pytest.raises(ValueError, match="passed native preparation"):
        publish(report, output)
    assert not output.exists()


@pytest.mark.parametrize("different_request", [False, True])
def test_capture_preserves_exact_native_reply_and_request(monkeypatch, different_request):
    import json
    from types import SimpleNamespace
    from ide_interaction.agent_handoff_v2 import control_store
    from application_test_lab.journeys.explorer_demo_recording import capture_code_reply
    native = {"backend": "codex", "model": "gpt-6.1-sol", "request_id": "request",
              "thread_id": "thread", "turn_id": "turn"}
    result = {"success": True, "assistant_text": "Exact native response\n", "native_execution": native,
              "request_id": "another-request" if different_request else "request"}
    monkeypatch.setattr(control_store, "ControlStore", lambda: SimpleNamespace(
        delivery_snapshot=lambda _: {"observed_state": "terminal", "results": [{
            "completion_status": "completed", "result_json": json.dumps(result)}]},
        task_for_delivery=lambda _: SimpleNamespace(objective="Exact delivered task\n")))
    observation = {"delivery_id": "delivery", "native_execution": native}
    if different_request:
        with pytest.raises(ValueError, match="native observation"):
            capture_code_reply(observation)
    else:
        captured = capture_code_reply(observation)
        assert captured["prompt"] == "Exact delivered task\n"
        assert captured["answer"] == result["assistant_text"]
        assert captured["origin_receipt"] == {**native, "delivery_id": "delivery"}
        assert captured["answer_sha256"] == sha256(result["assistant_text"].encode()).hexdigest()
