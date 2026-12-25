from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    MediaSourceSpec,
    normalize_media_source_specs,
    serialize_media_source_specs,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.project_timeline_state import (
    ProjectTimelineStateError,
    build_project_timeline_state,
    normalize_project_timeline_state,
    read_project_timeline_state,
    write_project_timeline_state,
)
from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelineMappingService,
    new_timeline_clip_id,
)
from utils import file_publication


def _state(path: str):
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_VIDEO_FILE, path=path, frame_count=8,
        source_start_frame=2, segment_frame_count=3,
    )
    state = build_project_timeline_state(
        sources=[spec], frame_count=3, current_frame=1,
        clips=[{
            "clip_id": spec.clip_id,
            "asset_id": spec.asset_id,
            "asset_revision_id": spec.asset_revision_id,
            "source_path": spec.path,
            "frame_count": 3,
            "source_index": 0,
        }],
    )
    assert state is not None
    return state


def test_normalization_preserves_every_placement_and_rejects_identity_conflicts():
    first = _state("source.mp4").sources[0]
    second = replace(first, clip_id=new_timeline_clip_id())
    restored = normalize_media_source_specs(serialize_media_source_specs([first, second]))
    assert restored == [first, second]
    assert normalize_media_source_specs([first, first.to_dict()]) == [first]
    for conflict in (
        replace(first, source_start_frame=3),
        replace(first, asset_id="different_asset"),
        replace(first, resolved_frame_paths=("different.png",)),
    ):
        with pytest.raises(ValueError, match="clip_id"):
            normalize_media_source_specs([first, conflict])


def test_duplicate_placements_survive_real_frame_splits_and_timeline_roundtrip(tmp_path, qapp):
    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    paths = []
    for index in range(3):
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(QColor(index * 30, 10, 20))
        path = frames_dir / f"{index}.png"
        assert image.save(str(path))
        paths.append(str(path))
    first = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER, path=str(frames_dir),
        frame_count=3, resolved_frame_paths=tuple(paths),
    )
    second = replace(first, clip_id=new_timeline_clip_id())
    manager = FrameManager()
    try:
        assert manager.set_external_media_sources([first, second], 32, True, 0.8)
        assert manager.get_frame_count() == 6
        initial_clips = manager.get_timeline_media_clips()
        mapping = TimelineMappingService(
            timeline_id=manager.timeline_id, timeline_revision=manager.timeline_revision,
            clips=initial_clips,
        )
        placements = mapping.project_source_ref(SourceFrameRef(
            asset_id=first.asset_id, asset_revision_id=first.asset_revision_id,
            source_frame_ordinal=1,
        ))
        assert [item.timeline_frame_index for item in placements] == [1, 4]
        assert [item.clip_id for item in placements] == [first.clip_id, second.clip_id]
        assert manager.delete_frame_ranges([(1, 1)]) == 1
        clips = manager.get_timeline_media_clips()
        assert [clip["source_index"] for clip in clips] == [0, 0, 1]
        state = build_project_timeline_state(
            sources=manager.get_timeline_media_source_specs(), clips=clips,
            frame_count=manager.get_frame_count(), current_frame=2,
            timeline_id=manager.timeline_id, timeline_revision=manager.timeline_revision,
        )
        project = tmp_path / "project.json"
        write_project_timeline_state(project, state)
        restored = read_project_timeline_state(project)
        assert restored is not None
        assert restored.frame_count == 5
        assert restored.clips == tuple(clips)
        assert restored.sources == state.sources
        assert manager.set_external_media_sources(restored.sources, 32, True, 0.8)
        assert manager.get_frame_count() == 5
        assert [clip["clip_id"] for clip in manager.get_timeline_media_clips()] == [
            clip["clip_id"] for clip in clips
        ]
    finally:
        manager.clear_external_source()


@pytest.mark.parametrize("key,value", [
    ("frame_count", 3.5), ("frame_count", True),
    ("start_frame", 1), ("end_frame", 8),
    ("source_start_frame", 3), ("source_end_frame", 6),
    ("source_index", -1), ("source_index", 0.5),
])
def test_timeline_rejects_inconsistent_clip_bounds(key, value):
    payload = _state("source.mp4").to_dict()
    payload["clips"][0][key] = value
    with pytest.raises(ProjectTimelineStateError):
        normalize_project_timeline_state(payload)


@pytest.mark.parametrize("key,value", [
    ("frame_count", 3.5), ("frame_count", True),
    ("current_frame", 1.5), ("timeline_revision", True),
    ("timeline_revision", -1),
])
def test_timeline_rejects_nonintegral_metadata(key, value):
    payload = _state("source.mp4").to_dict()
    payload[key] = value
    with pytest.raises(ProjectTimelineStateError):
        normalize_project_timeline_state(payload)


@pytest.mark.parametrize("key", ["frame_count", "segment_frame_count"])
def test_timeline_rejects_clips_exceeding_source_bounds(key):
    payload = _state("source.mp4").to_dict()
    payload["sources"][0][key] = 2
    with pytest.raises(ProjectTimelineStateError, match="exceeds"):
        normalize_project_timeline_state(payload)


@pytest.mark.parametrize("key", ["sources", "clips"])
def test_timeline_reader_does_not_silently_drop_malformed_entries(tmp_path, key):
    project = tmp_path / "project.json"
    path = write_project_timeline_state(project, _state(str(tmp_path / "source.mp4")))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload[key].append(False)
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ProjectTimelineStateError, match="list of objects"):
        read_project_timeline_state(project)


def test_timeline_revalidates_mutable_clip_dict_before_publication(tmp_path):
    project = tmp_path / "project.json"
    state = _state(str(tmp_path / "source.mp4"))
    path = write_project_timeline_state(project, state)
    before = path.read_bytes()
    state.clips[0]["start_frame"] = 10
    with pytest.raises(ProjectTimelineStateError):
        write_project_timeline_state(project, state)
    assert path.read_bytes() == before


def test_timeline_snapshot_owns_nested_clip_metadata():
    original = _state("source.mp4").to_dict()
    original["clips"][0]["notes"] = {"labels": ["original"]}
    state = normalize_project_timeline_state(original)
    exported = state.to_dict()
    original["clips"][0]["notes"]["labels"].append("input changed")
    exported["clips"][0]["notes"]["labels"].append("output changed")
    assert state.clips[0]["notes"] == {"labels": ["original"]}


def test_relative_external_media_path_is_stored_unambiguously(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "project" / "project.json"
    source = Path("external") / "source.mp4"
    path = write_project_timeline_state(project, _state(str(source)))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["sources"][0]["path"] == str(source.resolve())
    assert payload["clips"][0]["source_path"] == str(source.resolve())
    restored = read_project_timeline_state(project)
    assert restored.sources[0].path == str(source.resolve())


def test_timeline_writer_uses_declared_resource_root_for_sibling_media(tmp_path):
    container = tmp_path / "result"
    project_dir = container / "SCREPH_SOURCE_PROJECT"
    project_dir.mkdir(parents=True)
    media = container / "test-images" / "source.mp4"
    media.parent.mkdir()
    media.write_bytes(b"media")
    project = project_dir / "project.json"

    sidecar = write_project_timeline_state(
        project, _state(str(media)), resource_root=container,
    )
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["sources"][0]["path"] == "../test-images/source.mp4"
    assert payload["clips"][0]["source_path"] == "../test-images/source.mp4"
    assert read_project_timeline_state(project).sources[0].path == str(media.resolve())


def test_timeline_writer_keeps_true_external_dependency_absolute(tmp_path):
    container = tmp_path / "result"
    project_dir = container / "SCREPH_SOURCE_PROJECT"
    project_dir.mkdir(parents=True)
    external = tmp_path / "external.mp4"
    external.write_bytes(b"media")

    sidecar = write_project_timeline_state(
        project_dir / "project.json", _state(str(external)), resource_root=container,
    )
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["sources"][0]["path"] == str(external.resolve())
    assert payload["clips"][0]["source_path"] == str(external.resolve())


def test_timeline_writer_rejects_root_that_excludes_sidecar(tmp_path):
    project = tmp_path / "project" / "project.json"
    with pytest.raises(ProjectTimelineStateError, match="resource_root"):
        write_project_timeline_state(
            project, _state(str(tmp_path / "external.mp4")),
            resource_root=tmp_path / "other",
        )


def test_timeline_writer_rejects_link_escape_from_resource_root(tmp_path):
    container = tmp_path / "result"
    project_dir = container / "SCREPH_SOURCE_PROJECT"
    project_dir.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "source.mp4").write_bytes(b"media")
    link = container / "test-images"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"directory link unavailable: {exc}")

    with pytest.raises(ProjectTimelineStateError, match="link|escapes"):
        write_project_timeline_state(
            project_dir / "project.json", _state(str(link / "source.mp4")),
            resource_root=container,
        )


@pytest.mark.parametrize("failure", ["replace", "fsync"])
def test_timeline_publication_failure_preserves_old_file_and_foreign_staging(
    tmp_path, monkeypatch, failure,
):
    project = tmp_path / "project.json"
    state = _state(str(tmp_path / "source.mp4"))
    path = write_project_timeline_state(project, state)
    before = path.read_bytes()
    foreign = path.with_name(path.name + ".tmp")
    foreign.write_bytes(b"another writer")
    before_names = {item.name for item in tmp_path.iterdir()}

    def fail(*args):
        raise OSError("simulated publication failure")

    monkeypatch.setattr(file_publication.os, failure, fail)
    with pytest.raises(ProjectTimelineStateError, match="simulated"):
        write_project_timeline_state(project, replace(state, current_frame=2))
    assert path.read_bytes() == before
    assert foreign.read_bytes() == b"another writer"
    assert {item.name for item in tmp_path.iterdir()} == before_names
