"""A refused manual/background save must retain its actionable first cause."""
from copy import deepcopy
import logging

import pytest

from screen_selector.selector.persistence.data_manager import DataManager
from tests.test_selector_source_publication import _Canvas


def test_refused_save_logs_cause_and_clears_previous_report(tmp_path, monkeypatch, caplog):
    canvas = _Canvas()
    manager = canvas.manager
    manager.current_save_diagnostics = {"error": "obsolete failure"}

    def refuse(*args, **kwargs):
        assert manager.current_save_diagnostics == {}
        manager.current_save_diagnostics = {
            "status": "failed", "canonical_written": False,
            "issue_code": "project_import_material_preservation_failed",
            "error": "Imported material hash mismatch: source.png",
        }
        return False

    monkeypatch.setattr(manager, "_save_annotations_direct", refuse)
    with caplog.at_level(logging.ERROR):
        assert not manager.save_annotations(str(tmp_path / "project.json"))
    assert "project_import_material_preservation_failed" in caplog.text
    assert "Imported material hash mismatch: source.png" in caplog.text
    assert "obsolete failure" not in caplog.text


@pytest.mark.parametrize("superseded", [False, True])
def test_snapshot_failure_report_reaches_current_owner_only(tmp_path, monkeypatch, caplog, superseded):
    canvas = _Canvas()
    manager = canvas.manager
    snapshot = manager.capture_auto_save_snapshot()
    generation = manager._autosave_generation
    current_report = {"status": "ok", "current": True}
    manager.current_save_diagnostics = deepcopy(current_report)
    failure = {"status": "failed", "issue_code": "source_publication_invalid",
               "error": "Frame source bytes changed"}

    def refuse(snapshot_manager, *args, **kwargs):
        assert snapshot_manager is not manager
        snapshot_manager.current_save_diagnostics = deepcopy(failure)
        if superseded:
            manager._autosave_generation += 1
        return False

    monkeypatch.setattr(DataManager, "_save_annotations_direct", refuse)
    with caplog.at_level(logging.ERROR):
        assert not manager.save_annotations_from_snapshot(
            snapshot, str(tmp_path / "project.json"),
            expected_autosave_generation=generation)
    assert "Frame source bytes changed" in caplog.text
    assert manager.current_save_diagnostics == (current_report if superseded else failure)
