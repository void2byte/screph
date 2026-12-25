"""Cross-process memory of validated canonical project digests."""
from __future__ import annotations

import pytest

from automation_runtime import project_cv
from test_automation_project_cv import _project


@pytest.fixture
def cache(tmp_path, monkeypatch):
    path = tmp_path / "data" / "automation_runtime" / "cache" / "validated-project-digests.txt"
    monkeypatch.setattr(project_cv, "_validated_file", lambda: path)
    monkeypatch.setattr(project_cv, "_VALIDATED_DIGESTS", set())
    return path


def _forbid_validation(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("validated again")
    monkeypatch.setattr("schemas.project_validation.validate_canonical_project_schema", fail)


def test_cache_lives_in_the_runtime_data_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    assert project_cv._validated_file() == (
        tmp_path.resolve() / "automation_runtime" / "cache" / "validated-project-digests.txt")


def test_a_new_process_trusts_a_digest_validated_by_the_same_validator(tmp_path, monkeypatch, cache):
    path = _project(tmp_path)
    _, _, digest = project_cv._canonical_project(path)
    assert cache.read_text(encoding="utf-8").split() == [project_cv._validation_fingerprint(), digest]

    monkeypatch.setattr(project_cv, "_VALIDATED_DIGESTS", set())  # the next process
    _forbid_validation(monkeypatch)
    assert project_cv._canonical_project(path)[2] == digest


def test_a_changed_document_or_validator_is_validated_in_full(tmp_path, monkeypatch, cache):
    path = _project(tmp_path)
    project_cv._canonical_project(path)
    monkeypatch.setattr(project_cv, "_VALIDATED_DIGESTS", set())
    _forbid_validation(monkeypatch)

    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(AssertionError, match="validated again"):
        project_cv._canonical_project(path)

    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    monkeypatch.setattr(project_cv, "_VALIDATION_FINGERPRINT", "f" * 32)
    with pytest.raises(AssertionError, match="validated again"):
        project_cv._canonical_project(path)


def test_without_a_validator_fingerprint_nothing_is_stored_or_trusted(monkeypatch, cache):
    project_cv._remember_validated("a" * 64)
    assert project_cv._validated_on_disk("a" * 64)
    monkeypatch.setattr(project_cv, "_validation_fingerprint", lambda: None)
    assert not project_cv._validated_on_disk("a" * 64)
    project_cv._remember_validated("b" * 64)
    assert "b" * 64 not in cache.read_text(encoding="utf-8")


def test_the_file_keeps_only_the_newest_entries_of_the_current_validator(monkeypatch, cache):
    monkeypatch.setattr(project_cv, "_VALIDATED_KEEP", 4)
    monkeypatch.setattr(project_cv, "_VALIDATION_FINGERPRINT", "0" * 32)
    project_cv._remember_validated("old-validator")
    monkeypatch.setattr(project_cv, "_VALIDATION_FINGERPRINT", "1" * 32)
    for index in range(12):
        project_cv._remember_validated(f"digest-{index}")
    lines = cache.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 8 and lines[-1] == "1" * 32 + " digest-11"
    assert not any(line.endswith("old-validator") for line in lines)
    assert project_cv._validated_on_disk("digest-11") and not project_cv._validated_on_disk("digest-0")
    assert not list(cache.parent.glob("*.tmp"))


def test_an_unwritable_cache_never_fails_validation(tmp_path, monkeypatch):
    blocked = tmp_path / "file-not-directory"
    blocked.write_text("x", encoding="utf-8")
    monkeypatch.setattr(project_cv, "_validated_file", lambda: blocked / "cache.txt")
    monkeypatch.setattr(project_cv, "_VALIDATED_DIGESTS", set())
    path = _project(tmp_path)
    assert project_cv._canonical_project(path)[0] == path
    assert not project_cv._validated_on_disk("a" * 64)
