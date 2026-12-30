"""Hardware commands of the recognition server: the test set taken from a published
project, the stored benchmark and policy, and the command line around them.

The measurements themselves are covered by test_template_compute; here the run is a
processor-only one or a prepared result.
"""
import json

import cv2
import numpy as np
import pytest

from automation_runtime import recognition_hardware
from tests.test_recognition_lan import _frame, _project, _template
from vision import compute_benchmark, compute_inventory, opencl_runtime, template_compute

FACTS = {"fingerprint": "a" * 24, "cpu": {"name": "test"},
         "opencl_devices": [{"key": "opencl:Integrated", "unified_memory": True}]}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The server's data directory of this test, with no project published."""
    monkeypatch.setattr(recognition_hardware, "profile_path", lambda: tmp_path / "data" / "compute_profile.json")
    monkeypatch.setattr(recognition_hardware, "set_directory", lambda: tmp_path / "data" / "benchmark_set")
    monkeypatch.setattr(recognition_hardware, "published_projects", lambda: {})
    return tmp_path


def _publish(tmp_path, monkeypatch, *, frame=True):
    """The one-template project of the LAN tests with the frame its element was authored on."""
    project = _project(tmp_path)
    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["gui_elements"][0]["properties"]["geometry_source_frame_ref"] = "frame-a@r1"
    project.write_text(json.dumps(payload), encoding="utf-8")
    picture = project.parent / "frames" / "a.png"
    picture.parent.mkdir()
    if frame:
        assert cv2.imwrite(str(picture), _frame())
    source = {"kind": "image_file", "path": "frames/a.png", "asset_id": "frame-a", "asset_revision_id": "r1",
              "clip_id": "clip-a", "segment_frame_count": 1}
    clip = {"clip_id": "clip-a", "asset_id": "frame-a", "asset_revision_id": "r1", "source_index": 0,
            "source_kind": "image_file", "source_path": "frames/a.png", "start_frame": 0, "end_frame": 0,
            "frame_count": 1, "label": "a.png", "source_start_frame": 0, "source_end_frame": 0}
    project.with_name("markup.timeline-state.json").write_text(json.dumps({
        "json_role": "capture_timeline_state", "schema_version": 4, "frame_count": 1, "current_frame": 0,
        "timeline_id": "timeline-a", "timeline_revision": 1, "sources": [source], "clips": [clip],
        "kind": "media", "recorded": None, "clip_groups": []}), encoding="utf-8")
    monkeypatch.setattr(recognition_hardware, "published_projects", lambda: {"demo": project})
    return project


def _measured(selected="opencl:Integrated"):
    model = {"base_ms": 1.0, "megapixel_ms": 5.0, "gigawork_ms": 70.0}
    return {"created": "2026-12-17T00:00:00+00:00", "fingerprint": FACTS["fingerprint"], "selected": selected,
            "selected_reason": "saves the most time on this set", "set": {"kind": "builtin", "cases": 1},
            "repeats": 1, "machine": FACTS, "cells": [],
            "executors": {"cpu": {"verified": True, "model": dict(model, megapixel_ms=150.0)},
                          "opencl:Integrated": {"verified": True, "model": model, "faster_cells": 3,
                                                "saved_ms": 12.5, "checks": {"cells": 4, "flips": 0,
                                                                             "borderline_flips": 0,
                                                                             "max_difference": 0.001}}}}


def test_collect_takes_a_template_with_the_frame_it_was_authored_on(home, monkeypatch):
    project = _publish(home, monkeypatch)
    summary = recognition_hardware.collect()
    assert summary["kind"] == "project" and summary["project"] == "demo" and summary["cases"] == 1
    assert summary["templates"] == [[16, 12]] and summary["frames"] == 1
    assert str(project.parent) not in json.dumps(summary)  # no path of a published project in the output
    cases, manifest = compute_benchmark.load_cases(recognition_hardware.set_directory())
    assert manifest["source"]["project_sha256"] == summary["project_sha256"]
    assert cases[0].name == "undock.button" and cases[0].threshold == 0.95
    assert np.array_equal(cases[0].template, _template()) and np.array_equal(cases[0].frame, _frame())
    # A new collection replaces the stored set.
    (recognition_hardware.set_directory() / "frames" / "stale.png").write_bytes(b"old")
    recognition_hardware.collect("demo", templates=3)
    assert not (recognition_hardware.set_directory() / "frames" / "stale.png").exists()


def test_collect_names_what_is_missing(home, monkeypatch):
    with pytest.raises(SystemExit, match="No markup project is published"):
        recognition_hardware.collect()
    _publish(home, monkeypatch, frame=False)  # the element's frame cannot be read
    with pytest.raises(SystemExit, match="not published"):
        recognition_hardware.collect("other")
    with pytest.raises(SystemExit, match="no plain template binding"):
        recognition_hardware.collect()
    assert not recognition_hardware.set_directory().exists()


def test_benchmark_collects_its_set_when_none_is_stored_and_changes_nothing(home, monkeypatch):
    _publish(home, monkeypatch)
    result = recognition_hardware.benchmark(devices=[], repeats=1)
    assert result["set"]["kind"] == "project" and result["selected"] is None
    assert [cell["area"] for cell in result["cells"]] == [[200, 120], [128, 96]]
    assert set(result["executors"]) == {"cpu"}
    assert (recognition_hardware.set_directory() / "set.json").is_file()
    assert not recognition_hardware.profile_path().exists()
    # The stored set is used as it is, also after the project is gone.
    monkeypatch.setattr(recognition_hardware, "published_projects", lambda: {})
    assert recognition_hardware.benchmark(devices=[], repeats=1)["set"]["kind"] == "project"


def test_a_computer_without_own_images_measures_the_generated_set(home, monkeypatch, capsys):
    image = _frame()
    small = (compute_benchmark.TemplateCase("generated", image, _template(), 0.95),)
    monkeypatch.setattr(compute_benchmark, "builtin_cases", lambda: small)
    assert recognition_hardware.benchmark(devices=[], repeats=1)["set"] == {"kind": "builtin", "cases": 1}
    assert not recognition_hardware.set_directory().exists()
    # A published project without a usable pair is the same case for the automatic choice only.
    _publish(home, monkeypatch, frame=False)
    assert recognition_hardware.benchmark(devices=[], repeats=1)["set"]["kind"] == "builtin"
    assert "the generated set is used" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        recognition_hardware.benchmark("project", devices=[], repeats=1)


def test_tune_stores_the_measurement_and_keeps_the_policy(home, monkeypatch):
    monkeypatch.setattr(compute_inventory, "inventory", lambda: FACTS)
    monkeypatch.setattr(opencl_runtime, "device", lambda key: key)
    monkeypatch.setattr(compute_benchmark, "run", lambda cases, **options: _measured())
    assert recognition_hardware.status()["reason"] == "automatic calibration at server start"
    recognition_hardware.select("cpu")
    stored = recognition_hardware.tune("builtin")
    assert stored["policy"] == "cpu" and stored["benchmark"]["selected"] == "opencl:Integrated"
    assert template_compute.read_profile(recognition_hardware.profile_path())["benchmark"] == _measured()
    assert recognition_hardware.status()["uses"] == "cpu"
    chosen = recognition_hardware.select("auto")
    assert chosen["uses"] == "opencl:Integrated" and chosen["reason"] == "selected by the hardware benchmark"
    assert chosen["benchmark"] == {"created": "2026-12-17T00:00:00+00:00", "selected": "opencl:Integrated",
                                   "set": {"kind": "builtin", "cases": 1}, "current": True,
                                   "executors": {"cpu": {"verified": True},
                                                 "opencl:Integrated": {"verified": True, "faster_cells": 3,
                                                                       "saved_ms": 12.5}}}
    assert recognition_hardware.select("opencl:Integrated")["reason"] == "the device is selected by name"


def test_status_reads_the_stored_benchmark_against_the_current_setup(home, monkeypatch):
    monkeypatch.setattr(compute_inventory, "inventory", lambda: FACTS)
    path = recognition_hardware.profile_path()
    template_compute.write_profile(path, {"policy": "auto", "benchmark": _measured(selected=None)})
    assert recognition_hardware.status()["reason"] == "no verified device was faster than the processor"
    template_compute.write_profile(path, {"policy": "auto", "benchmark": dict(_measured(), fingerprint="b" * 24)})
    report = recognition_hardware.status()
    assert report["uses"] == "cpu" and report["benchmark"]["current"] is False and "automatic" in report["reason"]
    template_compute.write_profile(path, {"policy": "opencl:Gone", "benchmark": None})
    report = recognition_hardware.status()
    assert report["uses"] is None and "will not start" in report["reason"]


def test_a_profile_that_cannot_be_read_is_replaced_by_the_next_tune(home, monkeypatch, capsys):
    monkeypatch.setattr(compute_inventory, "inventory", lambda: FACTS)
    monkeypatch.setattr(compute_benchmark, "run", lambda cases, **options: _measured())
    path = recognition_hardware.profile_path()
    path.parent.mkdir(parents=True)
    path.write_text("{", encoding="utf-8")
    assert recognition_hardware.main(["status"]) == 1 and "not valid" in capsys.readouterr().err
    assert recognition_hardware.tune("builtin")["policy"] == "auto"
    assert "it is replaced" in capsys.readouterr().err
    assert recognition_hardware.status()["uses"] == "opencl:Integrated"


def test_command_line_prints_one_json_document_and_refuses_unknown_devices(home, capsys):
    assert recognition_hardware.main(["detect"]) == 0
    facts = json.loads(capsys.readouterr().out)
    assert facts["fingerprint"] and "opencl_devices" in facts
    assert recognition_hardware.main(["select", "opencl:No Such Device"]) == 1
    captured = capsys.readouterr()
    assert not captured.out and "not available on this computer" in captured.err
    assert recognition_hardware.main(["select", "fast"]) == 1
    assert not recognition_hardware.profile_path().exists()
    assert recognition_hardware.main(["select", "cpu"]) == 0
    assert json.loads(capsys.readouterr().out)["policy"] == "cpu"
    with pytest.raises(SystemExit):
        recognition_hardware.main(["collect", "--templates", "0"])


def test_command_line_runs_a_measurement_and_prints_the_table_apart(home, monkeypatch, capsys):
    small = (compute_benchmark.TemplateCase("generated", _frame(), _template(), 0.95),)
    monkeypatch.setattr(compute_benchmark, "builtin_cases", lambda: small)
    assert recognition_hardware.main(["benchmark", "--set", "builtin", "--repeats", "1",
                                      "--device", "opencl:No Such Device"]) == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result["selected"] is None and not result["executors"]["opencl:No Such Device"]["verified"]
    assert "selected: the processor" in captured.err and "200x120 / 16x12: cpu=" in captured.err
    assert not recognition_hardware.profile_path().exists()
    assert recognition_hardware.main(["tune", "--set", "builtin", "--repeats", "1", "--device",
                                      "opencl:No Such Device"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["policy"] == "auto" and "applies at the next server start" in captured.err
    assert recognition_hardware.status()["uses"] == "cpu"
