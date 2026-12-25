"""Publication gates and finite discovery without launching Screph."""
import json
import subprocess
import sys

import pytest

from screph_character.demos.run_showcase import find_movie_manifest, finish_session


def make_session(tmp_path):
    session = tmp_path / "session"
    movie = session / "workspace" / "journeys" / "one" / "movie.json"
    movie.parent.mkdir(parents=True)
    movie.write_text("{}", encoding="utf-8")
    (session / "report.json").write_text(json.dumps({"status": "passed",
        "process_exit_code": 0, "shutdown_status": "passed"}), encoding="utf-8")
    return session, movie


def test_help_does_not_create_application_or_import_bootstrap():
    command = [sys.executable, "-c", "import sys; from screph_character.demos.run_showcase "
        "import parse_arguments; from PySide6.QtWidgets import QApplication; "
        "assert QApplication.instance() is None; "
        "assert 'screph_character.demos.bootstrap' not in sys.modules; parse_arguments(['--help'])"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 0
    assert "--no-video" in result.stdout


def test_ambiguous_movie_is_rejected(tmp_path):
    session, movie = make_session(tmp_path)
    other = movie.parent.parent / "two" / "movie.json"
    other.parent.mkdir()
    other.write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="found 2"):
        find_movie_manifest(session / "workspace")


@pytest.mark.parametrize("batch_code,export_status", [(2, "passed"), (0, "failed")])
def test_failed_run_or_export_preserves_reusable_output(tmp_path, batch_code, export_status):
    session, movie = make_session(tmp_path)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    reusable = artifacts / "screph-coins-showcase.mp4"
    reusable.write_bytes(b"previous")
    latest = artifacts / "latest-showcase.json"
    latest.write_text("previous", encoding="utf-8")
    calls = []
    def encode(root):
        calls.append(root)
        return {"status": export_status}
    result = finish_session(session, exit_code=batch_code, no_video=False,
                            encoder=encode, artifacts_root=artifacts)
    assert result != 0
    assert len(calls) == (0 if batch_code else 1)
    assert reusable.read_bytes() == b"previous"
    assert latest.read_text(encoding="utf-8") == "previous"


def test_success_exports_actual_journey_movie(tmp_path):
    session, movie = make_session(tmp_path)
    video = movie.parent / "tour.mp4"
    video.write_bytes(b"new-video")
    artifacts = tmp_path / "artifacts"
    result = finish_session(session, exit_code=0, no_video=False,
        encoder=lambda root: {"status": "passed", "output": "tour.mp4"}, artifacts_root=artifacts)
    assert result == 0
    receipt = json.loads((artifacts / "latest-showcase.json").read_text(encoding="utf-8"))
    assert receipt["movie"] == str(movie.resolve())
    assert receipt["video"] == str(video.resolve())
    assert (artifacts / "screph-coins-showcase.mp4").read_bytes() == b"new-video"


def test_no_video_does_not_call_encoder(tmp_path):
    session, movie = make_session(tmp_path)
    movie.unlink()
    def unexpected(root):
        pytest.fail("No-video smoke must not export")
    assert finish_session(session, exit_code=0, no_video=True, encoder=unexpected,
                          artifacts_root=tmp_path / "artifacts") == 0
