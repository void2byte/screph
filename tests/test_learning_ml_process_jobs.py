"""QtJob consumers retain finite fake process trees and temporary leases."""
from dataclasses import replace
import io
import json
from pathlib import Path
import threading
from types import SimpleNamespace

from PySide6.QtCore import QObject
import pytest

from learning_data import BinaryInstanceMask
from learning_data.segmentation_store import INSTANCE_SEGMENTATION_TASK_REF
from learning_workspace.ml_process_jobs import MlProcessOperation
from learning_workspace import ml_process_jobs
from learning_workspace.training_process_worker import TrainingProcessWorker
from learning_workspace.workflows import evaluation, inference, mask_propagation, mask_propagation_jobs
from runtime.qt_jobs import JobCancelled, JobStatus, QtJobController


class Owner:
    def __init__(self, *, payload=None, platform="linux", output=None):
        self.platform = platform
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(output if output is not None else json.dumps(payload or {"ok": True}).encode() + b"\n")
        self.stderr = io.BytesIO()
        self.process = self
        self.finish_allowed = threading.Event()
        self.finish_allowed.set()
        self.stop = threading.Event()
        self.starts = []
        self.native_threads = []
        self.temp_root = None
        self.spec = None
        self.finished = False
        self.status = SimpleNamespace(identity=SimpleNamespace(pid=12),
                                      exit_receipt=SimpleNamespace(returncode=0), error_code=None)

    def start(self, command, **options):
        self.native_threads.append(threading.get_ident())
        self.starts.append((tuple(command), options))
        self.temp_root = Path(command[command.index("--spec") + 1]).parent
        self.spec = json.loads((self.temp_root / "spec.json").read_bytes())
        if "output_dir" in self.spec:
            (Path(self.spec["output_dir"]) / "result.scmask").write_bytes(b"retained mask")
        callback = options.get("before_activate")
        if callback:
            callback(self.status.identity)

    def request_stop(self):
        self.stop.set()

    def poll_target_status(self):
        self.native_threads.append(threading.get_ident())
        return self.status

    def has_exited(self):
        return self.status.exit_receipt is not None

    def signal_stop(self):
        self.native_threads.append(threading.get_ident())

    def finish(self, **options):
        self.native_threads.append(threading.get_ident())
        if not self.finish_allowed.is_set():
            return False
        self.finished = True
        if self.platform == "win32":
            self.stdin.close()
            self.stdout.close()
            self.stderr.close()
        return True


@pytest.fixture
def harness(qtbot):
    active = []

    def start(owner, work=None, *, factory_hook=None, starter=None):
        children = []

        def factory(request, **options):
            worker = TrainingProcessWorker(replace(request, cleanup_seconds=0.1),
                                           owner_factory=lambda: owner, platform=owner.platform, **options)
            children.append(worker)
            if factory_hook:
                factory_hook(operation, worker)
            return worker

        operation = MlProcessOperation(worker_factory=factory)
        ui = QObject()
        controller = QtJobController(ui)
        results, blocked = [], []
        controller.finished.connect(results.append)
        controller.cleanup_blocked.connect(lambda *args: blocked.append(args))
        if starter is None:
            controller.start("test.ml.workflow", lambda request, token: operation.execute(
                request, token, lambda: work(operation, token)), resource=operation)
        else:
            starter(controller, operation)
        record = SimpleNamespace(owner=owner, operation=operation, controller=controller,
                                 results=results, blocked=blocked, children=children, ui=ui)
        active.append(record)
        return record

    yield start
    for record in active:
        record.owner.finish_allowed.set()
        record.controller.cancel()
        record.controller.retry_cleanup()
        qtbot.waitUntil(lambda: record.controller.cleanup_complete is True, timeout=5000)
        record.ui.deleteLater()


def infer(operation, token, *, post_cleanup=None):
    return inference.inference_preview_job(("selected-ml-python",), {"format": "test.spec"}, token,
                                          operation, post_cleanup=post_cleanup)


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_inference_selected_command_and_proof_are_preserved(harness, qtbot, platform):
    owner = Owner(platform=platform)
    record = harness(owner, infer)
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.SUCCEEDED
    assert record.results[0].value == {"ok": True}
    command, options = owner.starts[0]
    assert command[0] == "selected-ml-python"
    assert command[command.index("-m") + 1] == "training_experiments.inference_worker"
    assert "--activation-token" in command
    assert record.children[0].request.max_result_bytes == 32 * 1024 * 1024
    assert record.children[0].request.output_mode == "json_result"
    assert record.children[0].request.timeout_seconds == 300
    assert record.operation.cleanup_complete is True
    assert owner.finished and not owner.temp_root.exists()
    assert all(value != threading.get_ident() for value in owner.native_threads)


def test_cleanup_failure_blocks_publication_next_start_and_temp_deletion(harness, qtbot):
    owner = Owner()
    owner.finish_allowed.clear()
    published = []
    record = harness(owner, lambda operation, token: infer(operation, token, post_cleanup=lambda value: published.append(value) or value))
    qtbot.waitUntil(lambda: record.operation.cleanup_error_code == "training_tree_cleanup_incomplete")
    assert owner.temp_root.exists() and not published and not record.results
    assert record.operation.cleanup_complete is False and record.controller.is_running
    child = record.children[0]
    with pytest.raises(RuntimeError, match="already active"):
        record.controller.start("test.second", lambda *args: None)
    owner.finish_allowed.set()
    record.controller.retry_cleanup()
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.children == [child] and len(owner.starts) == 1
    assert published == [{"ok": True}]
    assert owner.stdout.closed and owner.stderr.closed and not owner.temp_root.exists()


def test_cancel_waits_for_original_cleanup_and_keeps_temp(harness, qtbot):
    owner = Owner()
    owner.finish_allowed.clear()
    published = []
    record = harness(owner, lambda operation, token: infer(operation, token, post_cleanup=published.append))
    qtbot.waitUntil(lambda: bool(record.blocked))
    record.controller.cancel("cancel test")
    assert record.operation.cleanup_complete is False and owner.temp_root.exists()
    assert not record.results
    owner.finish_allowed.set()
    record.controller.retry_cleanup()
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.CANCELLED
    assert not published and not owner.temp_root.exists()


def test_cancel_during_child_publication_gap_prevents_native_start(harness, qtbot):
    owner = Owner()
    record = harness(owner, infer, factory_hook=lambda operation, _child: operation.request_stop())
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.CANCELLED
    assert not owner.starts and owner.temp_root is None
    assert record.children[0].cleanup_complete is True


def test_cancel_between_chunks_never_creates_next_child(harness, qtbot):
    owner = Owner()

    def work(operation, token):
        infer(operation, token)
        operation.request_stop()
        return infer(operation, token)

    record = harness(owner, work)
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.CANCELLED
    assert len(record.children) == len(owner.starts) == 1
    assert record.operation.cleanup_complete is True


def test_primary_publication_error_survives_cancel(harness, qtbot):
    owner = Owner()

    def work(operation, token):
        def publish(_payload):
            operation.request_stop()
            raise ValueError("mask digest changed")
        return infer(operation, token, post_cleanup=publish)

    record = harness(owner, work)
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.FAILED
    assert "mask digest changed" in record.results[0].error.message
    assert record.operation.cleanup_complete is True and not owner.temp_root.exists()


def test_expected_cancel_inside_publisher_is_not_primary_failure(harness, qtbot):
    owner = Owner()

    def work(operation, token):
        def publish(_payload):
            token.cancel("cancel during publisher")
            token.checkpoint()
        return infer(operation, token, post_cleanup=publish)

    record = harness(owner, work)
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.CANCELLED
    assert record.children[0].result.error_code is None
    assert record.operation.cleanup_complete is True


def test_sam2_temp_masks_live_through_post_cleanup_publication(harness, qtbot, monkeypatch):
    owner = Owner()
    seen = []

    def publish(spec, payload, output_dir, progress, token):
        assert owner.finished and owner.stdout.closed and owner.stderr.closed
        assert (output_dir / "result.scmask").read_bytes() == b"retained mask"
        seen.append(threading.get_ident())
        return {"published": True}

    monkeypatch.setattr(mask_propagation_jobs, "publish_sam2_propagation_result", publish)
    spec = dict(ordered_frames=[dict(sample_id="sample:1", image_path="image", content_sha256="a" * 64, width=1, height=1)],
                keyframe_mask=BinaryInstanceMask.from_foreground_indices(width=1, height=1, indices=(0,)),
                keyframe_index=0, model_path="selected-model", model_digest="sha256:" + "b" * 64,
                model_asset_id="asset:test", provider_ref="provider:test", config_file="selected-config",
                device="cpu", forward_count=0, reverse_count=0)
    record = harness(owner, lambda operation, token: mask_propagation_jobs.sam2_mask_propagation_batch_job(
        ("selected-ml-python",), spec, token, lambda *args: None, operation))
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].value == {"published": True}
    assert len(seen) == 1 and seen[0] != threading.get_ident()
    assert not owner.temp_root.exists()
    assert record.children[0].request.stage == "sam2"
    assert record.children[0].request.max_result_bytes == 4 * 1024 * 1024


def test_evaluation_publishes_after_proof_with_selected_request(harness, qtbot, monkeypatch):
    owner = Owner()
    calls = []

    def publish(frozen, payload, *, artifact_root):
        assert owner.finished and owner.stdout.closed and owner.stderr.closed
        assert owner.temp_root.exists()
        calls.append((frozen, payload, artifact_root))
        return {"evaluation": True}

    monkeypatch.setattr(evaluation, "publish_final_evaluation_result", publish)
    frozen = SimpleNamespace(spec_ref="evaluation/spec.json", spec_digest="sha256:" + "a" * 64)
    record = harness(owner, lambda operation, token: evaluation.final_evaluation_job(
        ("selected-ml-python",), frozen, "selected-artifacts", token, operation))
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].value == {"evaluation": True}
    assert calls == [(frozen, {"ok": True}, "selected-artifacts")]
    assert "--activation-token" not in owner.starts[0][0]
    assert record.children[0].request.stage == "evaluation"
    assert record.children[0].request.timeout_seconds == 3600
    assert not owner.temp_root.exists()


def test_invalid_result_remains_failure_after_cleanup(harness, qtbot):
    owner = Owner(output=b'{"invalid":\n')
    record = harness(owner, infer)
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.FAILED
    assert record.children[0].result.error_code == "training_result_invalid"
    assert record.operation.cleanup_complete is True and not owner.temp_root.exists()


def test_pending_reader_does_not_release_temporary_lease(harness, qtbot):
    owner = Owner()
    ready = threading.Event()

    class DelayedOutput(io.BytesIO):
        def read(self, limit):
            ready.wait()
            return super().read(limit)

    owner.stdout = DelayedOutput(b'{"ok":true}\n')
    record = harness(owner, infer)
    try:
        qtbot.waitUntil(lambda: record.operation.cleanup_error_code == "training_reader_cleanup_incomplete")
        assert owner.finished and not owner.stdout.closed
        assert owner.temp_root.exists() and not record.results
        assert record.operation.cleanup_complete is False
    finally:
        ready.set()
        record.controller.retry_cleanup()
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.SUCCEEDED
    assert owner.stdout.closed and not owner.temp_root.exists()


def test_temporary_cleanup_retry_does_not_repeat_publication(harness, qtbot, monkeypatch):
    original = ml_process_jobs.tempfile.TemporaryDirectory
    cleanup_calls, publications = [], []

    class RetryDirectory(original):
        def cleanup(self):
            cleanup_calls.append(self.name)
            if len(cleanup_calls) == 1:
                raise PermissionError("temporary directory remains owned")
            return super().cleanup()

    monkeypatch.setattr(ml_process_jobs.tempfile, "TemporaryDirectory", RetryDirectory)
    owner = Owner()
    record = harness(owner, lambda operation, token: infer(operation, token,
        post_cleanup=lambda payload: publications.append(payload) or payload))
    qtbot.waitUntil(lambda: record.operation.cleanup_error_code == "training_lease_cleanup_incomplete")
    assert owner.finished and owner.temp_root.exists()
    assert not record.results and publications == [{"ok": True}]
    child = record.children[0]
    record.controller.retry_cleanup()
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.children == [child] and publications == [{"ok": True}]
    assert len(cleanup_calls) == 2 and not owner.temp_root.exists()


def workspace_ports(controller, root, monkeypatch, operation):
    starts, errors = [], []
    original_start = controller.start

    def start(name, execute, **options):
        assert options["resource"] is operation
        assert operation.cleanup_complete is False
        starts.append(name)
        return original_start(name, execute, **options)

    monkeypatch.setattr(controller, "start", start)
    return SimpleNamespace(
        _active=True, _artifacts=SimpleNamespace(root_dir=root), _main_window=None,
        _job_controller=controller, _job_context_revision=lambda: "", _show_operation_failure=errors.append,
        _runtime_dependency_service=SimpleNamespace(python_command_for_component=lambda component:
            ("selected-ml-python",) if component == "ml.runtime" else ()),
        training_panel=SimpleNamespace(inference_device="cpu", set_inference_busy=lambda message: None,
            clear_inference_preview=lambda: None, set_final_evaluation_busy=lambda message: None),
        dataset_panel=SimpleNamespace(setEnabled=lambda value: None), _starts=starts, _errors=errors,
    )


def test_inference_actual_start_forwards_same_operation(harness, qtbot, tmp_path, monkeypatch):
    class Model(SimpleNamespace):
        pass
    monkeypatch.setattr(inference, "PromotedModel", Model)
    image = tmp_path / "new-image.bin"
    image.write_bytes(b"selected image")
    monkeypatch.setattr(inference.QFileDialog, "getOpenFileNames", lambda *args: ([str(image)], ""))
    workspaces = []

    def starter(controller, operation):
        monkeypatch.setattr(inference, "MlProcessOperation", lambda: operation)
        workspace = workspace_ports(controller, tmp_path, monkeypatch, operation)
        workspace._store = SimpleNamespace(summary=lambda: SimpleNamespace(task_ref="task:test"))
        workspace._inference_preview_job = inference.inference_preview_job
        inference.request_inference_preview(workspace, Model(task_ref="task:test", manifest_ref="model.json", manifest_digest="digest"))
        workspaces.append(workspace)

    owner = Owner()
    record = harness(owner, starter=starter)
    qtbot.waitUntil(lambda: bool(record.results))
    assert workspaces[0]._starts == ["learning.model.inference_preview"] and not workspaces[0]._errors
    assert record.operation.cleanup_complete is True and record.results[0].status is JobStatus.SUCCEEDED


def test_evaluation_actual_start_freezes_artifact_path(harness, qtbot, tmp_path, monkeypatch):
    class Candidate(SimpleNamespace):
        pass
    monkeypatch.setattr(evaluation, "TrainingRunResult", Candidate)
    monkeypatch.setattr(evaluation.QMessageBox, "question", lambda *args: evaluation.QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(evaluation, "prepare_final_evaluation", lambda request:
        SimpleNamespace(spec_ref="evaluation/spec.json", spec_digest="digest"))
    monkeypatch.setattr(evaluation, "publish_final_evaluation_result", lambda frozen, payload, **options: payload)
    workspaces = []

    def starter(controller, operation):
        monkeypatch.setattr(evaluation, "MlProcessOperation", lambda: operation)
        workspace = workspace_ports(controller, tmp_path, monkeypatch, operation)
        workspace._final_evaluation_job = evaluation.final_evaluation_job
        workspace._refresh_final_evaluation = lambda candidate: None
        evaluation.request_final_evaluation(workspace, Candidate(run_id="run:test", candidate_manifest_ref="model.json", candidate_manifest_digest="digest"))
        workspace._artifacts = None  # Teardown cannot change the published request.
        workspaces.append(workspace)

    owner = Owner()
    record = harness(owner, starter=starter)
    qtbot.waitUntil(lambda: bool(record.results))
    assert workspaces[0]._starts == ["learning.model.final_evaluation"] and not workspaces[0]._errors
    assert owner.spec["artifact_root"] == str(tmp_path)
    assert record.operation.cleanup_complete is True and record.results[0].status is JobStatus.SUCCEEDED


def test_sam2_actual_start_forwards_resource_and_retries_original(harness, qtbot, tmp_path, monkeypatch):
    mask = BinaryInstanceMask.from_foreground_indices(width=1, height=1, indices=(0,))
    instance = SimpleNamespace(sample_id="sample:0", instance_id="instance:0", mask=mask,
                               mask_revision=1, mask_sha256="digest", class_id="class:test")

    class Store:
        draft_id, revision = "dataset:test", 1
        def get_instance(self, _identity): return instance
        def list_instances(self, _sample): return ()

    frames = []
    for index in range(2):
        sample = SimpleNamespace(sample_id=f"sample:{index}", artifact_ref=f"image{index}.bin", content_sha256="digest", width=1, height=1)
        (tmp_path / sample.artifact_ref).write_bytes(b"image")
        frames.append(SimpleNamespace(sample=sample, entry_id=f"frame:{index}", sequence_index=index,
            source_frame_ordinal=index, timeline_frame_index=index, source_frame_ref={}))
    sequence = SimpleNamespace(frames=tuple(frames), current_index=0, current=frames[0], evidence_ref="evidence.json",
                               evidence_digest="digest", split_group_id="group:test", timeline_id="timeline:test", timeline_revision=1)
    monkeypatch.setattr(mask_propagation, "SegmentationDraftStore", Store)
    monkeypatch.setattr(mask_propagation, "resolve_temporal_segmentation_sequence", lambda *args: sequence)
    checkpoint = tmp_path / "model.bin"
    checkpoint.write_bytes(b"fixture model boundary")
    monkeypatch.setattr(mask_propagation, "sam2_checkpoint_path", lambda _home: checkpoint)
    monkeypatch.setattr(mask_propagation_jobs, "publish_sam2_propagation_result", lambda *args: {"published": True})
    workspaces, mode_checks = [], []

    def starter(controller, operation):
        monkeypatch.setattr(mask_propagation, "MlProcessOperation", lambda: operation)
        workspace = workspace_ports(controller, tmp_path, monkeypatch, operation)
        workspace._store = Store()
        workspace._artifacts.resolve_ref = lambda ref: tmp_path / ref
        workspace.canvas_adapter = SimpleNamespace(current_sample_id="sample:0")
        workspace.segmentation_canvas = SimpleNamespace(selected_instance_id="instance:0")
        workspace.segmentation_panel = SimpleNamespace(mask_propagation_provider=mask_propagation.SAM2_MASK_PROPAGATION_PROVIDER_REF,
            mask_propagation_device="cpu", mask_propagation_direction="next", mask_propagation_limit=1,
            set_mask_propagation_busy=lambda *args: None)
        workspace._refresh_mask_propagation_provider_status = lambda: "valid"
        workspace._publish_mask_propagation_model_manifest = lambda *args: ("manifest.json", "digest")
        workspace._clear_segmentation_proposals = lambda: None
        workspace.mask_propagation_progress = SimpleNamespace(emit=lambda *args: None)
        workspace._sam2_mask_propagation_batch_job = mask_propagation_jobs.sam2_mask_propagation_batch_job
        workspace.training_panel.training_task_ref = INSTANCE_SEGMENTATION_TASK_REF
        workspace._mode_action_available = lambda action, *, task_ref: mode_checks.append((action, task_ref)) or True
        mask_propagation.request_mask_propagation(workspace)
        workspaces.append(workspace)

    owner = Owner()
    owner.finish_allowed.clear()
    record = harness(owner, starter=starter)
    qtbot.waitUntil(lambda: record.operation.cleanup_error_code is not None)
    assert workspaces[0]._starts == ["learning.segmentation.mask-propagation"] and not workspaces[0]._errors
    assert mode_checks == [("annotation.propagate", INSTANCE_SEGMENTATION_TASK_REF)]
    mask_propagation.cancel_mask_propagation(workspaces[0])
    owner.finish_allowed.set()
    record.controller.retry_cleanup()
    qtbot.waitUntil(lambda: bool(record.results))
    assert record.results[0].status is JobStatus.CANCELLED
    assert len(record.children) == len(owner.starts) == 1 and record.operation.cleanup_complete is True
