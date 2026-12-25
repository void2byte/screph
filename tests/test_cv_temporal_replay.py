from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
import pytest

from project_core.storage import ArtifactStore
from screen_selector.capture.application.frozen_source_catalog import (
    FrozenSourceError, ReplaySourceUnsupported, create_frozen_reader, freeze_source_catalog,
)
from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
)
from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.capture.domain.source_fingerprint import fingerprint_folder_members
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.providers.registry import build_default_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.temporal.contracts import TemporalRunSpec
from screen_selector.cv.temporal.processor_resolver import resolve_temporal_processor
from screen_selector.cv.temporal.replay import prepare_temporal_replay, replay_temporal_artifact
from screen_selector.cv.temporal.runner import TemporalCancellationToken
from screen_selector.cv.temporal.service import TemporalRunService


def _inputs(tmp_path):
    source = tmp_path / "images"
    source.mkdir()
    paths = []
    for index in range(9):
        image = np.zeros((40, 64, 3), dtype=np.uint8)
        image[10:20, 5 + index * 3:15 + index * 3] = 255
        path = source / f"{index:02}.png"
        assert cv2.imwrite(str(path), image)
        paths.append(str(path))
    fingerprint = fingerprint_folder_members(paths, root=source)
    spec = MediaSourceSpec(
        "image_folder", str(source), asset_id="asset", asset_revision_id="revision", clip_id="clip",
        resolved_frame_paths=tuple(paths), frame_count=9,
        fingerprint_algorithm=fingerprint.algorithm, fingerprint_digest=fingerprint.digest,
        fingerprint_size_bytes=fingerprint.size_bytes, fingerprint_modified_ns=fingerprint.modified_ns,
        fingerprint_verification_level="content_sha256",
    )
    entries = []
    for sequence, index in enumerate((8, 6, 4, 2, 0)):
        ref = SourceFrameRef("asset", "revision", index, pts_ns=index * 1_000_000)
        entries.append(TemporalInputEntry(sequence, ref, TimelinePlacement("timeline", 1, "clip", index, ref)))
    return spec, TemporalInputSnapshot("effective_stride2_backward", tuple(entries), "timeline", 1)


def _run(tmp_path):
    source, snapshot = _inputs(tmp_path)
    store = TemporalRunStoreService(tmp_path / "runs")
    source_store = ArtifactStore(store.root)
    catalog = freeze_source_catalog(snapshot, (source,), source_store)
    registry = build_default_temporal_provider_registry()
    provider = "screph.opencv.activity_event.v1"
    resolved = resolve_temporal_processor(
        provider_id=provider, execution_definition={}, compiled_plan_digest="",
        provider_registry=registry, scope="offline_range", params={"minimum_frames": 1},
        gap_policy="reset", direction="backward",
    )
    spec = TemporalRunSpec(
        "original", provider, snapshot, params={"minimum_frames": 1}, gap_policy="reset",
        direction="backward", stride=2, source_catalog=catalog,
        capability_plan=resolved.capability_plan,
    )
    reader = create_frozen_reader(catalog, source_store)
    outcome = TemporalRunService(store).execute(
        run_spec=spec, reader=reader, read_spec=TemporalReadSpec(snapshot, reader.implementation_id),
        processor=resolved.processor,
    )
    assert outcome.status.value == "completed"
    export = ArtifactStore(tmp_path / "exports")
    receipt = prepare_temporal_replay(store.query_service(), "original", source_store_root=store.root,
                                      artifact_store=export)
    return source, store, export, receipt


def test_fixed_program_executes_twice_without_application_and_keeps_effective_input(tmp_path):
    source, original, _export, artifact = _run(tmp_path)
    # Original mutable files no longer participate in replay.
    Path(source.resolved_frame_paths[8]).write_bytes(b"changed after original run")
    outputs = []
    for index in range(2):
        destination = tmp_path / f"program-results-{index}"
        code = "import runpy,sys; from PySide6.QtCore import QCoreApplication; assert QCoreApplication.instance() is None; path=sys.argv[1]; sys.argv=sys.argv[1:]; runpy.run_path(path,run_name='__main__'); assert QCoreApplication.instance() is None"
        result = subprocess.run([sys.executable, "-c", code, artifact.program_path,
                                 "--result-store", str(destination)], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        assert receipt["status"] == "completed"
        assert receipt["coverage"]["visited_count"] == 5
        assert receipt["coverage"]["requested_count"] == 5
        query = TemporalRunStoreService(destination).query_service()
        rows = query.query_run_observations(receipt["run_id"])
        # Activity flush can add one row for the last input, but never another source.
        first_per_frame = dict.fromkeys(row.source_frame_ref.source_frame_ordinal for row in rows)
        assert tuple(first_per_frame) == (8, 6, 4, 2, 0)
        expected = original.query_service().query_run_observations("original")
        assert [(r.source_frame_ref, dict(r.payload)) for r in rows] == [(r.source_frame_ref, dict(r.payload)) for r in expected]
        outputs.append(receipt)
    assert outputs[0]["run_id"] != outputs[1]["run_id"]
    assert outputs[0]["input_snapshot_hash"] == outputs[1]["input_snapshot_hash"]
    assert outputs[0]["source_catalog_digest"] == artifact.source_catalog_digest


def test_freeze_rejects_changed_original_bytes_and_unsupported_sources(tmp_path):
    source, snapshot = _inputs(tmp_path)
    store = ArtifactStore(tmp_path / "source-store")
    Path(source.resolved_frame_paths[0]).write_bytes(b"tampered")
    with pytest.raises(FrozenSourceError, match="replay_source_content_mismatch"):
        freeze_source_catalog(snapshot, (source,), store)
    with pytest.raises(ReplaySourceUnsupported, match="replay_source_unverified"):
        freeze_source_catalog(snapshot, (replace(source, fingerprint_verification_level="metadata"),), store)
    with pytest.raises(ReplaySourceUnsupported, match="captured_session_unsupported"):
        freeze_source_catalog(snapshot, (), store)


def test_code_review_closure_is_verified_without_execution(tmp_path):
    from screen_selector.cv.temporal.replay import read_temporal_replay_files
    _source, _store, _export, artifact = _run(tmp_path)
    files = read_temporal_replay_files(artifact.manifest_path, expected_digest=artifact.artifact_digest)
    manifest = json.loads(files["manifest.json"])
    refs = {member["artifact_ref"] for asset in manifest["input_snapshot"]["source_catalog"]["assets"]
            for member in asset["members"]}
    assert set(files) == refs | {"program.py", "manifest.json"}
    assert files["program.py"] == Path(artifact.program_path).read_bytes()
    with pytest.raises(ValueError, match="receipt_mismatch"):
        read_temporal_replay_files(artifact.manifest_path, expected_digest="0" * 64)
    member = next(iter(refs))
    (Path(artifact.manifest_path).parent / member).write_bytes(b"changed")
    with pytest.raises((FrozenSourceError, ValueError), match="content|limit|exceed"):
        read_temporal_replay_files(artifact.manifest_path, expected_digest=artifact.artifact_digest)


def test_single_file_capture_catalog_has_exact_hash_and_source_identity(tmp_path):
    from screen_selector.capture.domain.source_fingerprint import fingerprint_file
    path = tmp_path / "one.png"
    assert cv2.imwrite(str(path), np.full((10, 12, 3), 77, dtype=np.uint8))
    fingerprint = fingerprint_file(path)
    spec = MediaSourceSpec("image_file", str(path), asset_id="single", asset_revision_id="single-v1",
                           fingerprint_algorithm=fingerprint.algorithm, fingerprint_digest=fingerprint.digest,
                           fingerprint_size_bytes=fingerprint.size_bytes,
                           fingerprint_verification_level="content_sha256")
    ref = SourceFrameRef("single", "single-v1", 0)
    snapshot = TemporalInputSnapshot("single-input", (TemporalInputEntry(0, ref),))
    store = ArtifactStore(tmp_path / "source-store")
    catalog = freeze_source_catalog(snapshot, (spec,), store)
    member = catalog["assets"][0]["members"][0]
    assert member["sha256"] == fingerprint.digest
    assert member["source_frame_ref"] == ref.to_dict()
    reader = create_frozen_reader(catalog, store)
    reader.open(TemporalReadSpec(snapshot, reader.implementation_id))
    packet = reader.read_next()
    assert packet.source_frame_ref == ref
    assert np.all(packet.image == 77)
    reader.close("tested")


def test_replay_rejects_tampered_manifest_program_and_input_object(tmp_path):
    _source, _original, _export, artifact = _run(tmp_path)
    manifest_path = Path(artifact.manifest_path)
    manifest = json.loads(manifest_path.read_bytes())
    member = manifest["input_snapshot"]["source_catalog"]["assets"][0]["members"][0]
    member_path = manifest_path.parent / member["artifact_ref"]
    old = member_path.read_bytes()
    member_path.write_bytes(old + b"tampered")
    with pytest.raises((FrozenSourceError, ValueError), match="content|limit|exceed"):
        replay_temporal_artifact(manifest_path, result_store=tmp_path / "no-run")
    member_path.write_bytes(old)
    program = Path(artifact.program_path)
    program.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="program_integrity"):
        replay_temporal_artifact(manifest_path, result_store=tmp_path / "no-run")
    manifest["config_hash"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest_integrity"):
        replay_temporal_artifact(manifest_path, result_store=tmp_path / "no-run")
    assert not (tmp_path / "no-run").exists()


def test_prepare_cancel_deadline_and_uncommitted_run_do_not_publish_receipt(tmp_path):
    _source, original, _export, _artifact = _run(tmp_path)
    export = ArtifactStore(tmp_path / "cancelled-export")
    token = TemporalCancellationToken()
    token.cancel()
    with pytest.raises(FrozenSourceError, match="cancelled"):
        prepare_temporal_replay(original.query_service(), "original", source_store_root=original.root,
                                artifact_store=export, cancellation=token)
    with pytest.raises(FrozenSourceError, match="deadline"):
        prepare_temporal_replay(original.query_service(), "original", source_store_root=original.root,
                                artifact_store=export, deadline=0)
    assert not list(export.root_dir.rglob("manifest.json"))


def test_shared_resolver_rejects_unknown_provider_without_fallback():
    with pytest.raises((LookupError, ValueError), match="unknown|registered|Unknown"):
        resolve_temporal_processor(provider_id="unknown", execution_definition={}, compiled_plan_digest="",
                                   provider_registry=build_default_temporal_provider_registry(), scope="offline_range",
                                   params={}, gap_policy="reset", direction="forward")


def test_prepare_mid_copy_cancellation_has_no_published_manifest(tmp_path, monkeypatch):
    _source, original, _export, _artifact = _run(tmp_path)
    export = ArtifactStore(tmp_path / "mid-cancel-export")
    token = TemporalCancellationToken()
    write = export.write_bytes

    def write_then_cancel(ref, raw, **kwargs):
        result = write(ref, raw, **kwargs)
        token.cancel()
        return result

    monkeypatch.setattr(export, "write_bytes", write_then_cancel)
    with pytest.raises(FrozenSourceError, match="cancelled"):
        prepare_temporal_replay(original.query_service(), "original", source_store_root=original.root,
                                artifact_store=export, cancellation=token)
    assert not list(export.root_dir.rglob("manifest.json"))


def test_catalog_is_immutable_and_missing_catalog_cannot_be_reconstructed(tmp_path):
    source, snapshot = _inputs(tmp_path)
    catalog = freeze_source_catalog(snapshot, (source,), ArtifactStore(tmp_path / "source-store"))
    spec = TemporalRunSpec("run", "provider", snapshot, source_catalog=catalog)
    with pytest.raises(TypeError):
        spec.source_catalog["assets"][0]["kind"] = "video_file"
    # An old run is still a valid regular temporal run, but never gains replay authority.
    old = replace(spec, source_catalog={})
    assert not old.source_catalog
    from screen_selector.cv.temporal.replay import _restore_run_spec
    from screen_selector.cv.temporal.execution_recipe import build_temporal_execution_recipe
    from screen_selector.cv.temporal.service import _input_snapshot_payload, stable_input_snapshot_hash
    recipe = build_temporal_execution_recipe(old, input_snapshot_hash=stable_input_snapshot_hash(old),
                                              execution_provenance={})
    with pytest.raises(ValueError, match="source_catalog_missing"):
        _restore_run_spec(_input_snapshot_payload(old), recipe, "old")


def test_service_rejects_unbound_reader_for_declared_catalog(tmp_path):
    source, snapshot = _inputs(tmp_path)
    store = TemporalRunStoreService(tmp_path / "run-store")
    catalog = freeze_source_catalog(snapshot, (source,), ArtifactStore(store.root))
    from screen_selector.capture.application.temporal_reader import ImageSequenceTemporalFrameReader
    from screen_selector.capture.application.frozen_source_catalog import FrozenSourceFrameResolver
    reader = ImageSequenceTemporalFrameReader(FrozenSourceFrameResolver(catalog, ArtifactStore(store.root)))
    processor = build_default_temporal_provider_registry().create("screph.opencv.activity_event.v1")
    with pytest.raises(ValueError, match="reader_catalog_mismatch"):
        TemporalRunService(store).execute(
            run_spec=TemporalRunSpec("unbound", processor.processor_id, snapshot, source_catalog=catalog),
            reader=reader, read_spec=TemporalReadSpec(snapshot, reader.implementation_id), processor=processor,
        )
    assert not store.query_service().list_runs()


def test_replay_rejects_changed_processor_provenance_before_run(tmp_path, monkeypatch):
    _source, _original, _export, artifact = _run(tmp_path)
    import screen_selector.cv.temporal.replay as replay
    resolve = replay.resolve_temporal_processor

    def changed(**kwargs):
        resolved = resolve(**kwargs)
        resolved.processor.execution_provenance = {**resolved.processor.execution_provenance,
                                                   "implementation_version": "changed"}
        return resolved

    monkeypatch.setattr(replay, "resolve_temporal_processor", changed)
    with pytest.raises(ValueError, match="implementation_provenance_mismatch"):
        replay_temporal_artifact(artifact.manifest_path, result_store=tmp_path / "no-run")
    assert not (tmp_path / "no-run").exists()


def test_gui_owner_freezes_before_original_execution_and_applies_order_once(tmp_path, qtbot, monkeypatch):
    from types import SimpleNamespace
    from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
    from screen_selector.cv.panel.video_workspace import VideoCvWorkspaceController
    source, _effective = _inputs(tmp_path)
    entries = []
    for index in range(9):
        ref = SourceFrameRef("asset", "revision", index, pts_ns=index * 1_000_000)
        entries.append(TemporalInputEntry(index, ref, TimelinePlacement("timeline", 1, "clip", index, ref)))
    authored = TemporalInputSnapshot("authored", tuple(entries), "timeline", 1)
    capture = CaptureTemporalSourceService(SimpleNamespace(get_timeline_media_source_specs=lambda: (source,)))
    freeze = capture.freeze_replay_sources

    def freeze_then_replace_original(*args, **kwargs):
        catalog = freeze(*args, **kwargs)
        Path(source.resolved_frame_paths[8]).write_bytes(b"changed before CV starts")
        return catalog

    monkeypatch.setattr(capture, "freeze_replay_sources", freeze_then_replace_original)
    store = TemporalRunStoreService(tmp_path / "gui-run-store")
    controller = VideoCvWorkspaceController(capture, TemporalRunService(store),
                                           build_default_temporal_provider_registry())
    outcome = controller.execute_request({
        "run_id": "gui-original", "provider_id": "screph.opencv.activity_event.v1",
        "input_snapshot": authored, "scope": "offline_range", "gap_policy": "reset",
        "params": {"minimum_frames": 1}, "stride": 2, "direction": "backward",
    })
    assert outcome.status.value == "completed"
    snapshot = store.query_service().get_run_input_snapshot("gui-original")
    assert tuple(row["source_frame_ref"]["source_frame_ordinal"] for row in snapshot["entries"]) == (8, 6, 4, 2, 0)
    assert snapshot["source_catalog"]["input_order"] == "effective"
    assert snapshot["snapshot_id"] == "authored_stride_2_backward"
    assert store.query_service().get_run("gui-original").coverage.visited_count == 5
    controller.shutdown()
