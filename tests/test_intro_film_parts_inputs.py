"""Path-list trust and batch provenance regressions for the opt-in film route."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from application_test_lab.intro_film.inputs import load_inputs
from application_test_lab.intro_film.batch import run_batch


@pytest.fixture
def inputs(tmp_path):
    from PySide6.QtGui import QImage
    rows, paths = [], []
    for index, count in enumerate((6, 6, 5), 1):
        path = tmp_path / f"parts-{index:02}.png"
        image = QImage(30, 20, QImage.Format.Format_RGBA8888)
        image.fill(index)
        assert image.save(str(path))
        rows.append(dict(file=path.name, sha256=sha256(path.read_bytes()).hexdigest(),
                         width=30, height=20, expectedRoundParts=count))
        paths.append(str(path))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"images": rows}), encoding="utf-8")
    receipt = tmp_path / "paths.json"
    receipt.write_text(json.dumps({"paths": paths}), encoding="utf-8")
    return receipt, manifest, paths


def test_input_paths_preserve_actual_order_and_hashes(inputs):
    receipt, manifest, paths = inputs
    values, evidence = load_inputs(receipt, manifest_path=manifest)
    assert [str(value.path) for value in values] == paths
    assert [value.expected_count for value in values] == [6, 6, 5]
    assert evidence["paths_file_sha256"] == sha256(receipt.read_bytes()).hexdigest()


@pytest.mark.parametrize("failure", ["reordered", "duplicate", "relative", "changed", "receipt_hash"])
def test_input_paths_reject_false_identity(inputs, failure):
    receipt, manifest, paths = inputs
    payload = {"paths": paths.copy()}
    if failure == "reordered":
        payload["paths"].reverse()
    elif failure == "duplicate":
        payload["paths"][1] = paths[0]
    elif failure == "relative":
        payload["paths"][0] = "parts-01.png"
    elif failure == "changed":
        Path(paths[0]).write_bytes(b"changed bytes")
    else:
        payload["sha256"] = ["0" * 64] * 3
    receipt.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        load_inputs(receipt, manifest_path=manifest)


def test_batch_uses_public_api_on_each_ordered_file(inputs, monkeypatch):
    import automation_runtime
    from screen_selector.selector.persistence import project_location
    _, _, paths = inputs
    calls = []
    monkeypatch.setattr(project_location, "read_project_document", lambda _: ({}, "project-digest"))
    def evaluate(project, subject, frame):
        calls.append((project, subject, frame))
        return SimpleNamespace(to_dict=lambda: dict(project_sha256="project-digest", binding_sha256="binding-digest",
            subject_id="region", method="Contours", status="ok", metrics={"contours_count": 6}))
    monkeypatch.setattr(automation_runtime, "evaluate_project_cv", evaluate)
    result = run_batch("project.json", "project-digest", "region",
        [{"path": value, "sha256": sha256(Path(value).read_bytes()).hexdigest()} for value in paths], "binding-digest")
    assert [str(frame) for _, _, frame in calls] == paths
    assert len(result["observations"]) == 3
    assert result["program_origin"] == "model-free route fixture"


def test_batch_rejects_wrong_saved_revision_without_running_cv(monkeypatch):
    import automation_runtime
    from screen_selector.selector.persistence import project_location
    calls = []
    monkeypatch.setattr(project_location, "read_project_document", lambda _: ({}, "new-digest"))
    monkeypatch.setattr(automation_runtime, "evaluate_project_cv", lambda *args: calls.append(args))
    with pytest.raises(ValueError, match="changed before"):
        run_batch("project.json", "old-digest", "region", [], "binding-digest")
    assert calls == []


@pytest.mark.parametrize("field,value", [("binding_sha256", "wrong"), ("subject_id", "other"),
                                         ("method", "Edges"), ("status", "error")])
def test_batch_rejects_observation_from_other_recipe(inputs, monkeypatch, field, value):
    import automation_runtime
    from screen_selector.selector.persistence import project_location
    _, _, paths = inputs
    monkeypatch.setattr(project_location, "read_project_document", lambda _: ({}, "project-digest"))
    observation = dict(project_sha256="project-digest", binding_sha256="binding-digest",
                       subject_id="region", method="Contours", status="ok", metrics={"contours_count": 6})
    observation[field] = value
    monkeypatch.setattr(automation_runtime, "evaluate_project_cv",
        lambda *args: SimpleNamespace(to_dict=lambda: observation))
    with pytest.raises(ValueError, match="exact saved recipe"):
        run_batch("project.json", "project-digest", "region", [{"path": paths[0],
            "sha256": sha256(Path(paths[0]).read_bytes()).hexdigest()}], "binding-digest")
