"""Saved-run preview must not resolve a reused source_ref to current pixels."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.cv.industrial.domain.inputs import (
    IndustrialFrameInput,
    IndustrialInputBundle,
)
from screen_selector.cv.panel import industrial_candidate_preview as preview_module


@pytest.fixture
def saved_source(tmp_path):
    # Boundary fixture: real PNG and input DTO, not a GUI or runner scenario.
    old = IndustrialFrameInput("frame", np.full((4, 5), 11, dtype=np.uint8))
    current = np.full((4, 5), 203, dtype=np.uint8)
    run_ref = "runs/saved/run.json"
    artifact_ref = "artifacts/source.png"
    path = (tmp_path / run_ref).parent / artifact_ref
    path.parent.mkdir(parents=True)
    ok, encoded = cv2.imencode(".png", old.image)
    assert ok
    path.write_bytes(encoded.tobytes())
    panel = SimpleNamespace(
        industrial_cv_input_frames={"frame": current},
        industrial_cv_store_root=tmp_path,
        industrial_cv_stored_run={"run_ref": run_ref},
    )
    run = {"run_id": "saved", "inputs": [{**old.provenance(), "artifact_ref": artifact_ref}]}
    return panel, run, path, old


def _summary(panel, run):
    return preview_module.industrial_candidate_source_preview_summary(
        panel,
        plan={"actions": [{"action_id": "inspect", "source_ref": "frame"}]},
        run=run,
        candidates={"candidates": [{
            "markup_candidate_id": "candidate", "action_id": "inspect",
            "frame_id": "frame", "type_id": "PART",
            "geometry": {"bbox": {"x": 0, "y": 0, "width": 2, "height": 2}},
        }]},
        selected_candidate_id="candidate",
    )


def _forbid_memory_conversion(monkeypatch):
    def unexpected_conversion(*args, **kwargs):
        pytest.fail("A saved or missing source was replaced by current memory pixels.")
    monkeypatch.setattr(preview_module, "_numpy_image_to_qimage", unexpected_conversion)


@pytest.mark.parametrize("input_kind", ["raw", "bundle"])
def test_saved_source_descriptor_wins_without_changing_active_input(saved_source, input_kind):
    panel, run, path, old = saved_source
    if input_kind == "bundle":
        panel.industrial_cv_input_bundle = IndustrialInputBundle.from_frames(
            panel.industrial_cv_input_frames
        )
    before = deepcopy(run)
    current = preview_module._industrial_candidate_frames(panel)["frame"]
    assert current.shape == old.image.shape
    assert not np.array_equal(current, old.image)

    summary = _summary(panel, run)

    assert summary["source_kind"] == "persisted_artifact"
    assert summary["source_artifact_ref"] == run["inputs"][0]["artifact_ref"]
    assert summary["source_shape"] == list(old.image.shape)
    assert summary["state"] == "ready"
    assert summary["blockers"] == []
    assert preview_module._industrial_candidate_frames(panel)["frame"] is current
    assert np.all(current == 203)
    assert run == before
    np.testing.assert_array_equal(cv2.imread(str(path), cv2.IMREAD_UNCHANGED), old.image)


@pytest.mark.parametrize("missing", ["file", "store-root", "run-binding"])
def test_unavailable_saved_source_blocks_memory_fallback(saved_source, monkeypatch, missing):
    panel, run, path, _ = saved_source
    if missing == "file":
        path.unlink()
    elif missing == "store-root":
        del panel.industrial_cv_store_root
    else:
        panel.industrial_cv_stored_run = {}
    _forbid_memory_conversion(monkeypatch)

    summary = _summary(panel, run)

    assert summary["available"] is False
    assert summary["state"] == "blocked"
    assert "source_frame_missing" in summary["blockers"]
    assert preview_module.industrial_candidate_source_preview_pixmap(panel, summary) is None


class _SourceSelected(RuntimeError):
    """Stop at the graphics boundary; never fabricate a successful pixmap."""


def test_pixmap_consumer_honors_saved_reference_not_a_new_memory_frame(saved_source, monkeypatch):
    panel, run, path, _ = saved_source
    # The producer's contract is tested separately; exercise its real consumer.
    summary = {"source_ref": "frame", "source_kind": "persisted_artifact",
               "source_artifact_ref": run["inputs"][0]["artifact_ref"]}
    panel.industrial_cv_input_frames["frame"] = np.full((7, 8), 99, dtype=np.uint8)
    _forbid_memory_conversion(monkeypatch)
    received = []

    def stop_at_pixmap(filename):
        received.append(Path(filename))
        raise _SourceSelected("saved-file")

    monkeypatch.setattr(preview_module, "QPixmap", stop_at_pixmap)
    with pytest.raises(_SourceSelected, match="saved-file"):
        preview_module.industrial_candidate_source_preview_pixmap(panel, summary)
    assert received == [path.resolve()]


def test_file_disappearing_after_summary_is_not_replaced_by_memory(saved_source, monkeypatch):
    panel, run, path, _ = saved_source
    summary = _summary(panel, run)
    path.unlink()
    _forbid_memory_conversion(monkeypatch)
    assert preview_module.industrial_candidate_source_preview_pixmap(panel, summary) is None


@pytest.mark.parametrize("run", [None, {"inputs": [{"source_ref": "frame"}]}])
def test_unsaved_preview_still_uses_current_memory(saved_source, monkeypatch, run):
    panel, _, _, _ = saved_source
    current = panel.industrial_cv_input_frames["frame"]
    summary = _summary(panel, run)
    assert summary["source_kind"] == "memory_frame"
    assert summary["source_artifact_ref"] == ""
    assert summary["state"] == "ready"

    def stop_at_conversion(image):
        assert image is current
        raise _SourceSelected("memory-frame")

    monkeypatch.setattr(preview_module, "_numpy_image_to_qimage", stop_at_conversion)
    with pytest.raises(_SourceSelected, match="memory-frame"):
        preview_module.industrial_candidate_source_preview_pixmap(panel, summary)
