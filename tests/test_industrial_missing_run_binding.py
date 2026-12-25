"""A missing run binding must not resolve a saved source inside the store root."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.cv.panel import industrial_candidate_preview as preview_module


class _GraphicsBoundary(RuntimeError):
    """Observe a selected path without returning a fabricated QPixmap."""


def _write_png(path: Path, value: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", np.full((4, 5), value, dtype=np.uint8))
    assert ok
    path.write_bytes(encoded.tobytes())


@pytest.fixture
def saved_source(tmp_path):
    run_ref = "runs/saved/run.json"
    artifact_ref = "artifacts/source.png"
    source_path = (tmp_path / run_ref).parent / artifact_ref
    decoy_path = tmp_path / artifact_ref
    _write_png(source_path, 11)
    _write_png(decoy_path, 203)
    panel = SimpleNamespace(
        industrial_cv_store_root=tmp_path,
        industrial_cv_stored_run={"run_ref": run_ref},
    )
    run = {"run_id": "saved", "inputs": [{
        "source_ref": "frame", "shape": [4, 5], "dtype": "uint8",
        "artifact_ref": artifact_ref,
    }]}
    return panel, run, source_path.resolve(), decoy_path.resolve()


def _missing_binding(kind):
    return {} if kind == "missing" else {"run_ref": None if kind == "null" else ""}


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


def _capture_graphics(monkeypatch):
    selected = []

    def capture(filename):
        selected.append(Path(filename).resolve())
        raise _GraphicsBoundary(f"graphics would read {filename}")

    monkeypatch.setattr(preview_module, "QPixmap", capture)
    return selected


@pytest.mark.parametrize("kind", ["missing", "null", "empty"])
def test_absent_run_ref_cannot_select_store_root_decoy(saved_source, monkeypatch, kind):
    panel, run, _, decoy = saved_source
    panel.industrial_cv_stored_run = _missing_binding(kind)
    before = deepcopy(vars(panel))
    assert np.all(cv2.imread(str(decoy), cv2.IMREAD_UNCHANGED) == 203)
    selected = _capture_graphics(monkeypatch)

    assert preview_module._persisted_source_artifact_path(
        panel, run["inputs"][0]["artifact_ref"],
    ) is None
    summary = _summary(panel, run)
    assert summary["available"] is False
    assert summary["state"] == "blocked"
    assert "source_frame_missing" in summary["blockers"]
    assert preview_module.industrial_candidate_source_preview_pixmap(panel, summary) is None
    assert selected == []
    assert vars(panel) == before


@pytest.mark.parametrize("kind", ["missing", "null", "empty"])
def test_missing_primary_ref_uses_existing_run_ref_fallback(saved_source, monkeypatch, kind):
    panel, run, source_path, decoy_path = saved_source
    panel.industrial_cv_stored_run = _missing_binding(kind)
    panel.industrial_cv_run_ref = "runs/saved/run.json"
    before = deepcopy(vars(panel))
    selected = _capture_graphics(monkeypatch)

    assert preview_module._persisted_source_artifact_path(
        panel, run["inputs"][0]["artifact_ref"],
    ) == source_path
    summary = _summary(panel, run)
    assert summary["source_kind"] == "persisted_artifact"
    assert summary["state"] == "ready"
    with pytest.raises(_GraphicsBoundary):
        preview_module.industrial_candidate_source_preview_pixmap(panel, summary)
    assert selected == [source_path]
    assert decoy_path not in selected
    assert vars(panel) == before


@pytest.mark.parametrize("kind", ["missing", "null"])
def test_cleared_binding_does_not_reinterpret_prepared_preview(saved_source, monkeypatch, kind):
    panel, run, source_path, decoy_path = saved_source
    summary = _summary(panel, run)
    assert summary["state"] == "ready"
    before = deepcopy(summary)
    # Match the existing clear/load boundary; no QApplication/event loop is used.
    panel.industrial_cv_stored_run = _missing_binding(kind)
    selected = _capture_graphics(monkeypatch)

    assert preview_module.industrial_candidate_source_preview_pixmap(panel, summary) is None

    assert selected == []
    assert summary == before
    assert np.all(cv2.imread(str(source_path), cv2.IMREAD_UNCHANGED) == 11)
    assert np.all(cv2.imread(str(decoy_path), cv2.IMREAD_UNCHANGED) == 203)


def test_explicit_primary_binding_still_wins_over_fallback(saved_source, monkeypatch):
    panel, run, source_path, _ = saved_source
    panel.industrial_cv_run_ref = "runs/other/run.json"
    _write_png(panel.industrial_cv_store_root / "runs/other/artifacts/source.png", 99)
    selected = _capture_graphics(monkeypatch)

    with pytest.raises(_GraphicsBoundary):
        preview_module.industrial_candidate_source_preview_pixmap(panel, _summary(panel, run))

    assert selected == [source_path]
