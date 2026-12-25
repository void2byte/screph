"""Offline dialect choice binds proposals and never grants controller access."""
import copy
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import pytest

from cnc_runtime.batch_export import HEADER, validate_program
from cnc_runtime.multi import Batch, profile, render
from cnc_runtime.target_platform import CUSTOM_BLOCKER, target, validate_target
from cnc_runtime.vision import Parameters, detect, revision


@pytest.fixture(scope="module")
def scene():
    p = profile()
    p.nesting.update(mode="per_stock", source=1, arc=0, circle=0, cross=0)
    frame, _ = render()
    observation = detect(frame, p, Parameters(**p.params), sequence=1)
    return p, observation


def confirmed(scene, platform_id="linuxcnc"):
    p, observation = copy.deepcopy(scene)
    observation.revision = revision(p, Parameters(**p.params))
    b = Batch(target(platform_id))
    b.anchor = copy.deepcopy(observation.candidates)
    b.last = observation
    b.count = 4
    return b, p


def test_both_dialects_preserve_exact_accepted_geometry(scene):
    linux, p = confirmed(scene)
    nc, other_profile = confirmed(scene, "ncstudio")
    a, b = linux.prepare(p), nc.prepare(other_profile)
    assert a["manifest"]["schema"] == b["manifest"]["schema"] == 3
    assert a["manifest"]["target"] == target()
    assert b["manifest"]["target"] == target("ncstudio")
    assert "G54 G91.1\n" in a["program"]
    assert "G54\n" in b["program"] and "G91.1" not in b["program"]
    assert a["sha256"] != b["sha256"] and a["revision"] != b["revision"]
    assert a["manifest"]["settings"] != b["manifest"]["settings"]
    np.testing.assert_array_equal(a["points"], b["points"])
    first = validate_program(a["program"], target())
    second = validate_program(b["program"], target("ncstudio"))
    assert any(segment["kind"] in (2, 3) for segment in first.segments)
    assert first.segments == second.segments
    assert linux.validate(a, p, require_fresh=False)
    assert nc.validate(b, other_profile, require_fresh=False)
    with pytest.raises(ValueError, match="prefix"):
        validate_program(b["program"], target())
    with pytest.raises(ValueError, match="prefix"):
        validate_program(a["program"], target("ncstudio"))


def test_changed_target_revokes_existing_proposal_and_custom_blocks(scene):
    batch, p = confirmed(scene)
    frozen = batch.prepare(p)
    epoch = batch.epoch
    detached = batch.target
    detached["platform_id"] = "custom"
    assert batch.target == target()
    assert not batch.set_target(target())
    assert batch.prepared is frozen and batch.epoch == epoch
    assert batch.set_target(target("ncstudio"))
    assert batch.prepared is None and batch.count == 0 and batch.epoch == epoch+1
    with pytest.raises(ValueError, match="отозвана"):
        batch.validate(frozen, p, require_fresh=False)
    batch.set_target(target("custom", "My controller"))
    with pytest.raises(ValueError, match="адаптер Code"):
        batch.prepare(p)
    assert batch.prepared is None


@pytest.mark.parametrize("value", [
    {"platform_id": "unknown", "custom_name": ""},
    {"platform_id": "linuxcnc", "custom_name": "My controller"},
    {"platform_id": "custom", "custom_name": "bad\nname"},
    {"platform_id": "ncstudio"}, None,
])
def test_unknown_or_malformed_target_fails_closed(value):
    with pytest.raises(ValueError):
        validate_target(value)


def request(platform_id, mode, folder):
    setup = "G54 G91.1" if platform_id == "linuxcnc" else "G54"
    program = (HEADER + "\nG21 G90 G17 G94\n" + setup +
               "\nG0 Z10.000000\nG0 X0.000000 Y0.000000 Z10.000000\n"
               "G1 Z-1 F100\nG1 X1 Y0\nG0 Z10\nM5\nM9\nM2\n")
    result = dict(schema=2, target=target(platform_id), revision="a"*64,
                  program=program, sha256=hashlib.sha256(program.encode()).hexdigest(),
                  mode=mode, axes=[0, 0, 0], synthetic=True,
                  valid_until_monotonic=time.monotonic()+.8)
    if mode == "folder":
        result["output_directory"] = str(folder)
    return result


@pytest.mark.parametrize("platform_id", ["linuxcnc", "ncstudio"])
@pytest.mark.parametrize("mode", ["teaching", "folder"])
def test_offline_receipts_bind_target_without_controller(monkeypatch, tmp_path, platform_id, mode):
    from cnc_runtime import apply_bridge
    def unexpected_controller():
        pytest.fail("Offline export must not construct a device controller")
    monkeypatch.setattr(apply_bridge, "LinuxCNC", unexpected_controller)
    monkeypatch.setenv("CNCVISION_PREPARED_DIRECTORY", str(tmp_path))
    receipt = apply_bridge.receive(request(platform_id, mode, tmp_path))
    assert receipt["target"] == target(platform_id)
    assert receipt["status"] == ("file_prepared" if mode == "folder" else "teaching_accepted")
    assert not receipt["loaded"] and not receipt["program_started"]
    file = Path(receipt["file"])
    assert file.suffix == (".ngc" if platform_id == "linuxcnc" else ".nc")
    claim = json.loads((tmp_path/("a"*64+".claim.json")).read_text())
    assert claim["target"] == target(platform_id)


@pytest.mark.parametrize("platform_id", ["ncstudio", "custom"])
@pytest.mark.parametrize("mode", ["sim", "local"])
def test_other_targets_cannot_enter_linuxcnc_receiver(tmp_path, platform_id, mode):
    from cnc_runtime.apply_bridge import receive
    with pytest.raises(ValueError):
        receive(request(platform_id, mode, tmp_path))
    with pytest.raises(ValueError):
        receive(request(platform_id, mode, tmp_path), prepared_data=b"already staged")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("value", [target("ncstudio"), target("custom", "My controller")])
def test_workflow_roundtrip_target_and_no_false_ready(qt_application, monkeypatch, tmp_path, value):
    from cnc_runtime import workflow
    from cnc_runtime.multi_ui import Window
    saved = tmp_path/"workflow.json"
    monkeypatch.setattr(workflow, "location", lambda: saved)
    window = Window()
    try:
        window.timer.stop()
        window.source_kind = "batch_demo"
        window.set_target(value)
        workflow.save(window)
        document = json.loads(saved.read_text(encoding="utf-8"))
        assert document["target"] == value and document["schema"] == 2
        window.set_target(target())
        loaded = []
        monkeypatch.setattr(window, "set_input", lambda *args: loaded.append(args))
        assert workflow.restore(window)
        assert window.batch.target == value and window.state()["target"] == value
        assert window.target_platform.currentData() == value["platform_id"]
        assert window.target_name.text() == value["custom_name"]
        assert not window.state()["ready"] and not window.worker.isRunning()
        if value["platform_id"] == "custom":
            assert window.target_note.text() == CUSTOM_BLOCKER
            window.tick()
            assert window.status.text() == CUSTOM_BLOCKER and not window.apply.isEnabled()
        document["target"]["platform_id"] = "unknown"
        saved.write_text(json.dumps(document), encoding="utf-8")
        with pytest.raises(ValueError):
            workflow.restore(window)
        assert window.batch.target == value and len(loaded) == 1
    finally:
        window.close()
        qt_application.processEvents()


def test_explicit_launch_target_overrides_saved_workflow(qt_application, monkeypatch):
    from cnc_runtime import workflow
    from cnc_runtime.multi_ui import Window
    monkeypatch.setattr(workflow, "restore", lambda window: window.set_target(target("ncstudio")))
    window = Window(target_platform=target("custom", "Launch controller"))
    try:
        assert window.batch.target == target("custom", "Launch controller")
        assert not window.apply.isEnabled() and not window.worker.isRunning()
    finally:
        window.close()
        qt_application.processEvents()
