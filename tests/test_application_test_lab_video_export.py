from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QProcess

from application_test_lab.video_export import VideoExportQueue, completed_export_path, movie_roots_from_report


def _movie(root: Path, *, status="passed") -> Path:
    root.mkdir()
    path = root / "movie.json"
    path.write_text(json.dumps({
        "format": "screph.tour-movie.v1",
        "writer_status": status,
        "viewport": [32, 24],
        "frames": [],
    }), encoding="utf-8")
    (root / "tour-report.json").write_text(json.dumps({"status": "passed"}), encoding="utf-8")
    return path


def test_video_export_uses_only_successful_movie_manifests_referenced_by_demo_results(tmp_path):
    guided_root = tmp_path / "guided"
    agent_root = tmp_path / "agent"
    ignored_root = tmp_path / "ignored"
    failed_root = tmp_path / "failed"
    _movie(guided_root)
    agent_movie = _movie(agent_root)
    _movie(ignored_root)
    _movie(failed_root, status="failed")

    report = {"results": [
        {"scenario_id": "demo.guided-tour", "evidence": {"tour_report": str(guided_root / "tour-report.json")}},
        {"scenario_id": "agent.annotation-demo.external", "evidence": {"movie_manifest": str(agent_movie)}},
        {"scenario_id": "canvas.resize", "evidence": {"movie_manifest": str(ignored_root / "movie.json")}},
        {"scenario_id": "demo.datasets", "evidence": {"tour_report": str(failed_root / "tour-report.json")}},
        {"scenario_id": "demo.cv-methods", "evidence": {"tour_report": str(guided_root / "tour-report.json")}},
    ]}

    assert movie_roots_from_report(report) == (guided_root.resolve(), agent_root.resolve())


def test_video_export_recognizes_only_a_complete_existing_output(tmp_path):
    root = tmp_path / "movie"
    _movie(root)
    (root / "tour.mp4").write_bytes(b"video")
    (root / "encoding-report.json").write_text(json.dumps({"status": "passed", "output": "tour.mp4"}), encoding="utf-8")
    assert completed_export_path(root) == (root / "tour.mp4").resolve()

    (root / "encoding-report.json").write_text(json.dumps({"status": "passed", "output": "../outside.mp4"}), encoding="utf-8")
    assert completed_export_path(root) is None


def test_video_export_only_advances_queue_when_encoder_fails_to_start(tmp_path, monkeypatch):
    queue = VideoExportQueue(project_root=tmp_path)
    active, next_root = tmp_path / "active", tmp_path / "next"
    queue._active = active
    queue._queued = [next_root]
    started = []
    monkeypatch.setattr(queue, "_start_next", lambda: started.append(True))

    queue._process_error(QProcess.ProcessError.Crashed)
    assert queue._active == active
    assert started == []

    queue._process_error(QProcess.ProcessError.FailedToStart)
    assert queue._active is None
    assert started == [True]
