"""Incremental diagnostics must stay bounded and keep an honest cursor."""
import json

import pytest

from application_test_lab import verification_log as diagnostics


def test_partial_channel_lines_are_ingested_once_and_noise_is_omitted(tmp_path):
    log = diagnostics.VerificationLog(tmp_path)
    log.ingest("stdout", 'noise\n[demo-timing] {"event":"audio_verification","passed":')
    log.ingest("stderr", '2026 - ERROR - failed worker\n')
    first = log.read()
    assert [row["event"] for row in first["events"]] == ["application_error"]
    log.ingest("stdout", 'false}\n[demo-check] invalid\n', scenario="demo.test")
    new = log.read(first["next_sequence"])
    assert [row["event"] for row in new["events"]] == ["audio_verification", "invalid_verification_event"]
    assert new["events"][0]["scenario"] == "demo.test"
    assert log.read(new["next_sequence"])["events"] == []
    log.ingest("stderr", '2026 - ERROR - final unterminated line')
    log.finish_output()
    assert log.read(new["next_sequence"])["events"][0]["message"].endswith("final unterminated line")
    log.close()


def test_rotation_counts_utf8_bytes_and_reports_a_missing_cursor_range(monkeypatch, tmp_path):
    monkeypatch.setattr(diagnostics, "MAX_STREAM_BYTES", 2048)
    log = diagnostics.VerificationLog(tmp_path)
    for index in range(80):
        log.append("check", detail="🙂" * 80, index=index)
    files = list(tmp_path.glob("verification.jsonl*"))
    assert len(files) == 3 and all(path.stat().st_size <= 2048 for path in files)
    result = log.read(limit=2)
    assert result["gap"] and result["first_available_sequence"] > 1 and result["has_more"]
    sequences = [row["sequence"] for row in result["events"]]
    while result["has_more"]:
        result = log.read(result["next_sequence"], limit=2)
        sequences.extend(row["sequence"] for row in result["events"])
    assert sequences == list(range(sequences[0], 81))
    log.close()
    resumed = diagnostics.VerificationLog(tmp_path)
    resumed.append("resumed")
    assert resumed.read(80)["events"][0]["sequence"] == 81
    resumed.close()


def test_oversized_identity_and_evidence_remain_valid_bounded_json():
    row = json.loads(encoded := diagnostics.bounded_json({
        "event": "check", "sequence": 1, "scenario": "\x00🙂" * 10000,
        "evidence": ["large"] * 10000}))
    assert row["truncated"] and row["event"] == "check" and row["sequence"] == 1
    assert len(encoded.encode("utf-8")) <= diagnostics.MAX_RECORD_BYTES


def test_cursor_cannot_silently_skip_a_different_session(tmp_path):
    log = diagnostics.VerificationLog(tmp_path)
    for cursor in (-1, True, 1, "0"):
        with pytest.raises(ValueError, match="cursor"):
            log.read(cursor)
    log.close()


def test_project_diagnostics_default_to_dot_tmp_and_keep_explicit_external_paths(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    result = diagnostics.diagnostic_root(project / "old-reports", project)
    assert result.is_relative_to(project / ".tmp" / "application-test-lab")
    explicit = project / ".tmp" / "audit"
    assert diagnostics.diagnostic_root(explicit, project) == explicit
    external = tmp_path / "external"
    assert diagnostics.diagnostic_root(external, project) == external
