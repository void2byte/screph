"""Agent replay boundaries over actual Capture bytes and temporal/Qt owners."""

from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, get_ident
from types import SimpleNamespace

import cv2
import pytest
from PySide6.QtWidgets import QWidget
from jsonschema import Draft202012Validator

from project_core.storage import ArtifactStore
from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.ui.task_job_wait import AgentTaskJobWait
from screen_selector.capture.application.frozen_source_catalog import freeze_source_catalog
from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.capture.domain.source_fingerprint import fingerprint_folder_members
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.temporal.service import TemporalRunService
from tests.test_ai_agent_cv_sequence import _ExecutionSource, _apply, _owners, _spec


class _FileSource(_ExecutionSource):
    def __init__(self, root):
        super().__init__()
        root.mkdir()
        paths = []
        for index, frame in enumerate(self.frames):
            path = root / f"{index:02}.png"
            assert cv2.imwrite(str(path), frame)
            paths.append(str(path))
        fingerprint = fingerprint_folder_members(paths, root=root)
        self.media = MediaSourceSpec(
            "image_folder", str(root), asset_id="fixture-asset", asset_revision_id="fixture-v1",
            clip_id="fixture-clip", resolved_frame_paths=tuple(paths), frame_count=len(paths),
            fingerprint_algorithm=fingerprint.algorithm, fingerprint_digest=fingerprint.digest,
            fingerprint_size_bytes=fingerprint.size_bytes,
            fingerprint_verification_level="content_sha256",
        )

    def freeze_replay_sources(self, snapshot, store, **kwargs):
        return freeze_source_catalog(snapshot, (self.media,), store, **kwargs)

    def verification_snapshot(self, _snapshot):
        return {"assets": {"fixture-asset": {"verification_level": "content_sha256"}}}


@pytest.fixture
def owned(qtbot, tmp_path):
    store = TemporalRunStoreService(tmp_path / "runs")
    panel, workspace, video, source = _owners(qtbot, source=_FileSource(tmp_path / "images"),
        run_service=TemporalRunService(store), query=store.query_service())
    adapter = CVAgentAdapter(panel)
    _apply(adapter, "select_method", provider_id="screph.opencv.activity_event.v1")
    _apply(adapter, "configure", patch={"minimum_frames": 1}, direction="backward", stride=2)
    started = _apply(adapter, "run").output_payload
    qtbot.waitUntil(lambda: not video.controller.is_running, timeout=15000)
    status = _read(adapter, "run_status", started["job_id"])
    assert status.output_payload["state"] == "completed", status
    assert status.output_payload["visited_count"] == 4
    try:
        yield SimpleNamespace(adapter=adapter, panel=panel, workspace=workspace, video=video,
                              source=source, store=store, run=started)
    finally:
        video.shutdown()


def _read(adapter, name, job_id):
    return adapter.apply(ActionRequest("cv.sequence." + name, {"job_id": job_id}), _spec(name))


def _terminal(qtbot, owned, job_id):
    qtbot.waitUntil(lambda: _read(owned.adapter, "replay_status", job_id).output_payload.get("state")
                   != "running", timeout=15000)
    result = _read(owned.adapter, "replay_status", job_id)
    assert result.status is ActionStatus.APPLIED, result
    return result.output_payload


def _gate(monkeypatch):
    """Gate the real publisher; cancellation must exit before it can publish."""
    from screen_selector.cv.sequences.application import replay_program
    original = replay_program.prepare_temporal_replay
    entered, release = Event(), Event()
    threads = []

    def execute(*args, **kwargs):
        threads.append(get_ident())
        entered.set()
        assert release.wait(5), "publisher gate did not drain"
        kwargs["cancellation"].checkpoint()
        return original(*args, **kwargs)

    monkeypatch.setattr(replay_program, "prepare_temporal_replay", execute)
    return entered, release, threads


def test_agent_prepare_is_off_gui_opaque_and_program_executes_fresh_twice(owned, qtbot, tmp_path, monkeypatch):
    from screen_selector.cv.sequences.application import replay_program
    gui_thread = get_ident()
    worker_threads, delivery_threads = [], []
    original = replay_program.prepare_temporal_replay

    def observed(*args, **kwargs):
        worker_threads.append(get_ident())
        return original(*args, **kwargs)

    monkeypatch.setattr(replay_program, "prepare_temporal_replay", observed)
    started = _apply(owned.adapter, "prepare_replay_program", job_id=owned.run["job_id"]).output_payload
    controller = owned.adapter.sequence.replay._controller
    controller._jobs.finished.connect(lambda _result: delivery_threads.append(get_ident()))
    status = _terminal(qtbot, owned, started["job_id"])
    assert status["state"] == "completed", status
    assert worker_threads and all(thread != gui_thread for thread in worker_threads)
    assert delivery_threads == [gui_thread]
    artifact = status["artifact"]
    assert "manifest_path" not in artifact and "program_path" not in artifact
    assert str(tmp_path) not in json.dumps(status)
    assert "Preparation is not execution" in status["execution_rule"]
    owner_job = owned.adapter.sequence.replay._jobs[started["job_id"]]["owner_job"]
    owner_record = controller.status(owner_job)
    receipt = owner_record["receipt"]
    working = owner_record["working_copy"]
    working_program = Path(working["paths"]["program.py"])
    from screen_selector.cv.temporal.replay import WORKING_PROGRAM_BYTES
    assert working_program.read_bytes() == WORKING_PROGRAM_BYTES
    assert "recipe/manifest.json" in working["paths"] and any(ref.startswith("recipe/source_objects/") for ref in working["paths"])
    assert Path(working["paths"]["recipe/program.py"]).read_bytes() == Path(receipt["program_path"]).read_bytes()
    assert not working_program.is_relative_to(Path(receipt["manifest_path"]).parent)
    assert owned.workspace.open_replay_program_button.isEnabled()
    from ide_interaction.codegen import workspace_entry
    opens = []
    monkeypatch.setattr(workspace_entry, "open_codegen_workspace_file",
                        lambda *args, **kwargs: opens.append((args, kwargs)))
    owned.workspace.open_replay_program_button.click()
    assert len(opens) == 1 and Path(opens[0][0][1]) == working_program
    # Neither original mutable bytes nor any GUI state are consulted by replay.
    Path(owned.source.media.resolved_frame_paths[0]).write_bytes(b"replaced after original execution")
    run_ids = []
    original_rows = owned.store.query_service().query_run_observations(owned.run["runtime_run_id"])
    for iteration in range(2):
        destination = tmp_path / f"headless-{iteration}"
        code = ("import runpy,sys; from PySide6.QtCore import QCoreApplication; "
                "assert QCoreApplication.instance() is None; path=sys.argv[1]; "
                "sys.argv=sys.argv[1:]; runpy.run_path(path,run_name='__main__'); "
                "assert QCoreApplication.instance() is None")
        if iteration == 1:
            # An edited outer driver remains executable without changing the
            # exact CV recipe or its integrity-checked inner program.
            working_program.write_bytes(working_program.read_bytes() + b"\n# user extension\n")
        program = receipt["program_path"] if iteration == 0 else str(working_program)
        result = subprocess.run([sys.executable, "-c", code, program,
                                 "--result-store", str(destination)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True,
                                text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        replay = json.loads(result.stdout.strip().splitlines()[-1])
        assert replay["status"] == "completed" and replay["coverage"]["visited_count"] == 4
        rows = TemporalRunStoreService(destination).query_service().query_run_observations(replay["run_id"])
        assert tuple(dict.fromkeys(row.source_frame_ref.source_frame_ordinal for row in rows)) == (6, 4, 2, 0)
        assert [(row.source_frame_ref, dict(row.payload)) for row in rows] == [
            (row.source_frame_ref, dict(row.payload)) for row in original_rows]
        run_ids.append(replay["run_id"])
    assert len(set(run_ids + [owned.run["runtime_run_id"]])) == 3
    working_program.write_bytes(b"user edits")
    another = _apply(owned.adapter, "prepare_replay_program", job_id=owned.run["job_id"]).output_payload
    assert _terminal(qtbot, owned, another["job_id"])["state"] == "completed"
    assert working_program.read_bytes() == b"user edits"
    assert Path(receipt["program_path"]).read_bytes() != b"user edits"


def test_missing_catalog_and_foreign_jobs_are_blocked(owned, monkeypatch):
    query = owned.store.query_service()
    monkeypatch.setattr(owned.panel.temporal_run_query_service, "get_run_config",
                        lambda run_id: {**query.get_run_config(run_id), "execution_recipe": {"source": {}}})
    request = ActionRequest("cv.sequence.prepare_replay_program", {
        "job_id": owned.run["job_id"], "expected_revision": owned.adapter.sequence.snapshot()[1]["revision"]})
    preview = owned.adapter.preview(request, _spec("prepare_replay_program"))
    assert preview.status is ActionStatus.BLOCKED and "source_catalog_missing" in preview.error_code
    assert owned.adapter.sequence.replay._controller is None
    for name in ("run_status", "replay_status", "cancel_replay"):
        request = ActionRequest("cv.sequence." + name, {"job_id": "f" * 32})
        result = (owned.adapter.preview(request, _spec(name)) if name == "cancel_replay"
                  else owned.adapter.apply(request, _spec(name)))
        assert result.status is ActionStatus.BLOCKED and "not_owned" in result.error_code


def test_source_change_invalidates_replay_preview_before_worker_start(owned):
    request = ActionRequest("cv.sequence.prepare_replay_program", {
        "job_id": owned.run["job_id"], "expected_revision": owned.adapter.sequence.snapshot()[1]["revision"]})
    preview = owned.adapter.preview(request, _spec("prepare_replay_program"))
    assert preview.status is ActionStatus.PREVIEW
    owned.source.revision += 1
    result = owned.adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token),
                                 _spec("prepare_replay_program"))
    assert result.status is ActionStatus.BLOCKED and "stale" in result.error_code
    assert owned.adapter.sequence.replay._controller is None


def test_tampered_frozen_source_fails_without_path_or_artifact_disclosure(owned, qtbot, tmp_path):
    snapshot = owned.store.query_service().get_run_input_snapshot(owned.run["runtime_run_id"])
    member = snapshot["source_catalog"]["assets"][0]["members"][0]
    source_object = ArtifactStore(owned.store.root).resolve_ref(member["artifact_ref"])
    source_object.write_bytes(b"tampered frozen PNG")
    started = _apply(owned.adapter, "prepare_replay_program", job_id=owned.run["job_id"]).output_payload
    status = _terminal(qtbot, owned, started["job_id"])
    assert status["state"] == "failed" and status["error_code"] == "execution_failed", status
    assert "artifact" not in status and str(tmp_path) not in json.dumps(status)
    assert not list((owned.store.root / "replay_programs").rglob("manifest.json"))


@pytest.mark.parametrize("stop", ["cancel", "source_change", "shutdown", "task_wait_cancel"])
def test_publication_cancel_and_owner_boundaries_have_no_late_receipt(owned, qtbot, monkeypatch, stop):
    entered, release, threads = _gate(monkeypatch)
    started = _apply(owned.adapter, "prepare_replay_program", job_id=owned.run["job_id"]).output_payload
    controller = owned.adapter.sequence.replay._controller
    job_id = started["job_id"]
    owner_job = owned.adapter.sequence.replay._jobs[job_id]["owner_job"]
    try:
        qtbot.waitUntil(entered.is_set, timeout=5000)
        assert threads == [threads[0]] and threads[0] != get_ident()
        if stop == "cancel":
            result = _apply(owned.adapter, "cancel_replay", job_id=job_id)
            assert result.output_payload["cancellation_requested"] is True
        elif stop == "source_change":
            owned.source.revision += 1
            result = _read(owned.adapter, "replay_status", job_id)
            assert result.output_payload["state"] == "stale"
        elif stop == "shutdown":
            # Shutdown waits for the worker, so make the gate leave on its token.
            token = controller._jobs._token
            from threading import Thread
            def release_after_cancel():
                assert token._cancelled.wait(5)
                release.set()
            helper = Thread(target=release_after_cancel)
            helper.start()
            owned.video.shutdown()
            helper.join(5)
            assert not helper.is_alive()
        else:
            host = QWidget()
            qtbot.addWidget(host)
            host.context = None
            host.runtime = SimpleNamespace(action_router=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _kind: _spec("replay_status")),
                adapters={"cv": owned.adapter}))
            waiter = AgentTaskJobWait(host)
            waiter.start("cv.sequence.replay_status", {"job_id": job_id})
            waiter.cancel(cancel_owner=True)
            assert not waiter.active
        release.set()
        qtbot.waitUntil(lambda: controller.status(owner_job)["state"] != "running", timeout=10000)
        status = controller.status(owner_job)
        assert status["state"] == "cancelled", status
        assert "receipt" not in status
        assert not list((owned.store.root / "replay_programs").rglob("manifest.json"))
        assert not owned.adapter.cancel_owned_sequence_replay("f" * 32)
    finally:
        release.set()
        controller.shutdown()


def test_model_tools_reject_paths_and_arbitrary_programs():
    for name in ("prepare_replay_program", "replay_status", "cancel_replay"):
        spec = _spec(name)
        valid = {"job_id": "a" * 32}
        if name == "prepare_replay_program":
            valid["expected_revision"] = "b" * 64
        validator = Draft202012Validator(spec.input_schema)
        assert not list(validator.iter_errors(valid))
        for field in ("manifest_path", "program_path", "destination", "script", "source_catalog"):
            assert list(validator.iter_errors({**valid, field: "model-selected"}))


def test_cancel_inside_actual_artifact_write_keeps_cancelled_terminal_state(owned, qtbot, monkeypatch):
    entered, release = Event(), Event()
    original = ArtifactStore.write_bytes

    def write_then_wait(store, ref, raw, **kwargs):
        result = original(store, ref, raw, **kwargs)
        if "source_objects/" in ref and "replay_programs" in str(store.resolve_ref(ref)):
            entered.set()
            assert release.wait(5), "artifact write did not drain"
        return result

    monkeypatch.setattr(ArtifactStore, "write_bytes", write_then_wait)
    started = _apply(owned.adapter, "prepare_replay_program", job_id=owned.run["job_id"]).output_payload
    controller = owned.adapter.sequence.replay._controller
    try:
        qtbot.waitUntil(entered.is_set, timeout=5000)
        result = _apply(owned.adapter, "cancel_replay", job_id=started["job_id"])
        assert result.output_payload["cancellation_requested"] is True
        release.set()
        status = _terminal(qtbot, owned, started["job_id"])
        assert status["state"] == "cancelled", status
        assert status["error_code"] == "cancelled"
        assert "artifact" not in status
        assert not list((owned.store.root / "replay_programs").rglob("manifest.json"))
    finally:
        release.set()
        controller.shutdown()
