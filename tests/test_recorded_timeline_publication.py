"""Captured generations remain atomic under real Windows reader contention."""
from pathlib import Path
import os

import pytest

from project_core.safe_fs import PinnedDirectory
from screen_selector.capture.domain import recorded_timeline_persistence as persistence
from screen_selector.capture.domain.project_timeline_state import ProjectTimelineStateError


def _payload(tmp_path):
    source = tmp_path / "captured.bin"
    source.write_bytes(b"captured frame bytes")
    project = tmp_path / "project" / "main.json"
    project.parent.mkdir()
    payload = {"frames": [{"path": str(source), "series_root": str(tmp_path)}]}
    return payload, project


@pytest.mark.skipif(os.name != "nt", reason="Real Windows deny-delete directory handle")
def test_publication_waits_for_real_windows_reader_and_keeps_same_generation(tmp_path, monkeypatch):
    payload, project = _payload(tmp_path)
    real_rename = Path.rename
    reader, attempts, denials = [], [], []

    def rename(staging, destination):
        attempts.append((staging, destination))
        if not reader:
            pinned = PinnedDirectory(staging)
            pinned.__enter__()
            reader.append(pinned)
        try:
            return real_rename(staging, destination)
        except PermissionError as exc:
            denials.append(exc.winerror)
            assert not destination.exists()
            assert (staging / "series_0000/captured.bin").read_bytes() == b"captured frame bytes"
            raise

    def release(_seconds):
        reader[0].close()

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr(persistence.time, "sleep", release)
    try:
        prepared = persistence.prepare_recorded_payload(payload, None, project, project.parent)
    finally:
        if reader:
            reader[0].close()
    assert denials and set(denials) <= {5, 32}
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    persistence.verify_recorded_files(prepared)
    assert Path(prepared["frames"][0]["path"]).read_bytes() == b"captured frame bytes"
    assert len(list((project.parent / "main.timeline-assets").iterdir())) == 1


@pytest.mark.parametrize("winerror,expected_attempts", [(5, 11), (32, 11), (None, 1), (87, 1)])
@pytest.mark.skipif(os.name != "nt", reason="Windows-specific permission codes")
def test_denied_publication_fails_and_cleans_only_owned_staging(tmp_path, monkeypatch, winerror, expected_attempts):
    payload, project = _payload(tmp_path)
    assets = project.parent / "main.timeline-assets"
    old = assets / "previous"
    old.mkdir(parents=True)
    (old / "retained.bin").write_bytes(b"previous generation")
    error = PermissionError("denied")
    if winerror is not None:
        error.winerror = winerror
    attempts = []

    def deny(staging, destination):
        attempts.append((staging, destination))
        raise error

    monkeypatch.setattr(Path, "rename", deny)
    monkeypatch.setattr(persistence.time, "sleep", lambda _seconds: None)
    with pytest.raises(PermissionError) as failure:
        persistence.prepare_recorded_payload(payload, None, project, project.parent)
    assert failure.value is error
    assert len(attempts) == expected_attempts
    assert len(set(attempts)) == 1
    assert list(assets.iterdir()) == [old]
    assert (old / "retained.bin").read_bytes() == b"previous generation"


@pytest.mark.skipif(os.name != "nt", reason="Windows retry boundary")
def test_retry_rejects_replaced_staging_directory(tmp_path, monkeypatch):
    payload, project = _payload(tmp_path)
    attempted = []
    real_rename = Path.rename

    def deny(staging, destination):
        attempted.append(staging)
        error = PermissionError("busy")
        error.winerror = 5
        raise error

    def replace_staging(_seconds):
        staging = attempted[0]
        real_rename(staging, staging.with_name("original-generation"))
        staging.mkdir()
        (staging / "foreign.txt").write_bytes(b"not owned by this publication")

    monkeypatch.setattr(Path, "rename", deny)
    monkeypatch.setattr(persistence.time, "sleep", replace_staging)
    with pytest.raises(ProjectTimelineStateError, match="changed before publication"):
        persistence.prepare_recorded_payload(payload, None, project, project.parent)
    assert len(attempted) == 1
    assert (attempted[0] / "foreign.txt").read_bytes() == b"not owned by this publication"
    assert (project.parent / "main.timeline-assets/original-generation/series_0000/captured.bin").read_bytes() == b"captured frame bytes"


@pytest.mark.parametrize("corrupt", [False, True])
def test_competing_generation_is_verified_before_reuse(tmp_path, monkeypatch, corrupt):
    payload, project = _payload(tmp_path)
    real_publish = persistence._publish_generation

    def publish_competitor(staging, destination):
        destination.mkdir()
        folder = destination / "series_0000"
        folder.mkdir()
        (folder / "captured.bin").write_bytes(b"corrupted frame" if corrupt else b"captured frame bytes")
        return real_publish(staging, destination)

    monkeypatch.setattr(persistence, "_publish_generation", publish_competitor)
    if corrupt:
        with pytest.raises(ProjectTimelineStateError, match="changed or is missing"):
            persistence.prepare_recorded_payload(payload, None, project, project.parent)
    else:
        prepared = persistence.prepare_recorded_payload(payload, None, project, project.parent)
        persistence.verify_recorded_files(prepared)
    generations = list((project.parent / "main.timeline-assets").iterdir())
    assert len(generations) == 1 and not generations[0].name.startswith(".pending-")
