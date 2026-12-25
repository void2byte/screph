"""The project-performance journey loads only self-contained working copies."""

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.project_performance import _copy_timeline_sources


FIXTURE = Path(__file__).resolve().parents[1] / "application_test_lab/fixtures/canvas_project/project"
SOURCES = ("original.png", "shifted.png", "absent.png")


def _source_project(root, *, with_images):
    """The Test Lab fixture keeps its frames in ../test-images."""
    project_dir = root / "source" / "SCREPH_SOURCE_PROJECT"
    project_dir.mkdir(parents=True)
    sidecar = project_dir / "demo.timeline-state.json"
    shutil.copy2(FIXTURE / "SCREPH_SOURCE_PROJECT/canvas_tutorial.timeline-state.json", sidecar)
    if with_images:
        shutil.copytree(FIXTURE / "test-images", root / "source" / "test-images")
    return sidecar


def _working_copy(root, sidecar):
    output = root / "output"
    destination = output / "input"
    destination.mkdir(parents=True)
    project = destination / "demo.json"
    project.write_text("{}", encoding="utf-8")
    shutil.copy2(sidecar, destination / sidecar.name)
    return SimpleNamespace(output=output, final_evidence={}), destination, project


def test_relative_timeline_sources_are_copied_beside_the_working_project(tmp_path):
    sidecar = _source_project(tmp_path, with_images=True)
    ex, destination, project = _working_copy(tmp_path, sidecar)

    _copy_timeline_sources(ex, sidecar, destination, project)

    for name in SOURCES:
        assert ((ex.output / "test-images" / name).read_bytes()
                == (FIXTURE / "test-images" / name).read_bytes())
    assert ex.final_evidence["timeline_sources_copied"] == [
        "../test-images/" + name for name in SOURCES]


def test_unavailable_timeline_source_blocks_before_project_load(tmp_path):
    sidecar = _source_project(tmp_path, with_images=False)
    ex, destination, project = _working_copy(tmp_path, sidecar)

    with pytest.raises(PrerequisiteUnavailable):
        _copy_timeline_sources(ex, sidecar, destination, project)


def test_autosave_check_compares_new_issues_with_the_input_report():
    from application_test_lab.journeys.project_performance import _validation_issues

    mismatch = {"kind": "feature_source_frame_mismatch", "owner": "image_features[a].source"}
    baseline = {"status": "partial", "asset_state_errors": [mismatch],
                "missing_artifacts": ["input_artifacts/context/a.png"]}
    saved = {"status": "partial", "asset_state_errors": [mismatch],
             "missing_artifacts": ["autosave_artifacts/context/a.png"]}
    assert _validation_issues(saved) - _validation_issues(baseline) == set()

    saved["schema_errors"] = [{"kind": "schema", "owner": "gui_elements[0]"}]
    assert _validation_issues(saved) - _validation_issues(baseline) == {
        ("schema_errors", "schema", "gui_elements[0]")}
