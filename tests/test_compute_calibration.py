from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from vision import compute_benchmark, compute_calibration, compute_inventory, opencl_runtime, template_compute

IGPU = "opencl:Integrated"
DGPU = "opencl:Discrete"


@pytest.fixture
def machine(monkeypatch):
    facts = {"cpu": {"name": "test"}, "fingerprint": "a", "opencv": {"threads": 1},
             "opencl_devices": [{"key": IGPU, "kind": "gpu", "unified_memory": True},
                                {"key": DGPU, "kind": "gpu", "unified_memory": False},
                                {"key": "opencl:Processor", "kind": "cpu"}]}
    monkeypatch.setattr(compute_inventory, "inventory", lambda: facts)
    return facts


@pytest.fixture
def runs(monkeypatch, machine):
    calls = []

    def measure(cases, *, devices, repeats, set_description):
        calls.append(devices)
        assert repeats >= 3 and all(c.frame.dtype == c.template.dtype == np.uint8 for c in cases)
        return {"fingerprint": machine["fingerprint"], "set": set_description,
                "selected": None, "executors": {key: {} for key in devices}}

    monkeypatch.setattr(compute_benchmark, "run", measure)
    return calls


def test_new_machine_reuses_results_and_remeasures_on_change(tmp_path, machine, runs):
    path = tmp_path / "compute.json"
    first = compute_calibration.prepare(path)
    assert template_compute.read_profile(path) == first == compute_calibration.prepare(path)
    machine["fingerprint"] = "driver-update"
    compute_calibration.prepare(path)
    machine["opencv"]["threads"] += 1
    compute_calibration.prepare(path)
    machine["opencl_devices"].pop(0)
    machine["fingerprint"] = "removed"
    compute_calibration.prepare(path)
    assert runs == [[IGPU, DGPU]] * 3 + [[DGPU]]


def test_explicit_and_cpu_only_machines_do_not_benchmark(tmp_path, machine, runs):
    path = tmp_path / "compute.json"
    machine["opencl_devices"] = machine["opencl_devices"][-1:]
    assert compute_calibration.prepare(path)["benchmark"] is None and not path.exists()
    for policy in ("cpu", DGPU):
        template_compute.write_profile(path, {"policy": policy})
        assert compute_calibration.prepare(path)["policy"] == policy
    assert not runs


def test_recalibration_keeps_a_manual_device_restriction(tmp_path, machine, runs):
    path = tmp_path / "compute.json"
    manual = {"fingerprint": "a", "machine": machine, "set": {"kind": "project"},
              "executors": {"cpu": {}, IGPU: {}}}
    template_compute.write_profile(path, {"policy": "auto", "benchmark": manual})
    assert compute_calibration.prepare(path)["benchmark"] == manual and not runs
    for new in ("b", "c"):
        machine["fingerprint"] = new
        compute_calibration.prepare(path)
    assert runs == [[IGPU], [IGPU]]


class Device:
    def __init__(self, key):
        self.device = SimpleNamespace(key=key)
        self.closed = False
        self.fail = False

    def accepts(self, *_):
        return True

    def correlate(self, frame, template):
        if self.fail:
            raise RuntimeError("driver error")
        return cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)

    def close(self):
        self.closed = True


@pytest.fixture
def devices(monkeypatch):
    pool = {key: Device(key) for key in (IGPU, DGPU)}
    monkeypatch.setattr(opencl_runtime, "device", lambda key: key)
    monkeypatch.setattr(template_compute, "open_correlator", pool.__getitem__)
    return pool


def _profile():
    def model(base, rate):
        return {"verified": True, "faster_cells": 1,
                "model": template_compute.CostModel(base, rate, 0).to_dict()}

    return {"policy": "auto", "benchmark": {"fingerprint": "a", "selected": IGPU,
            "executors": {"cpu": model(0, 100), IGPU: model(1, 25), DGPU: model(6, 5)}}}


def test_per_request_routing_and_independent_failure(machine, devices):
    compute = template_compute.resolve(_profile(), facts=machine)
    compute.share_device(2)
    case = next(compute_calibration.cases())
    assert compute.scores(case.frame[:32, :40], case.template) is None
    assert compute.scores(case.frame[:200, :300], case.template) is not None
    assert compute.scores(case.frame, case.template) is not None
    assert compute.status()["maps_by_device"] == {IGPU: 1, DGPU: 1}
    devices[DGPU].fail = True
    assert compute.scores(case.frame, case.template) is not None
    assert compute.status()["devices"] == [IGPU] and compute.status()["processor_maps"] == 1
    assert compute.status()["maps_by_device"][IGPU] == 2 and devices[DGPU].closed
    compute.close()
    assert devices[IGPU].closed


@pytest.mark.parametrize("failure", ["driver", "nan", "shape"])
def test_failed_measurement_never_qualifies_and_other_gpu_still_works(monkeypatch, machine, devices, failure):
    def invalid(*_):
        if failure == "driver":
            raise RuntimeError("device unavailable")
        return np.full((29, 33) if failure == "nan" else (1, 2), np.nan, np.float32)

    monkeypatch.setattr(compute_benchmark, "_load_percent", lambda: None)
    devices[IGPU].correlate = invalid
    frame = next(compute_calibration.cases()).frame[:32, :40]
    case = compute_benchmark.TemplateCase("tiny", frame, frame[:4, :8].copy(), 0.9)
    result = compute_benchmark.run([case], repeats=1)
    assert result["executors"][DGPU]["verified"] and not result["executors"][IGPU]["verified"]
    assert IGPU not in result["cells"][0]["ms"]
    assert all(device.closed for device in devices.values())


def test_unqualified_primary_cannot_displace_a_verified_gpu(machine, devices):
    profile = _profile()
    profile["benchmark"]["executors"][IGPU]["verified"] = False
    compute = template_compute.resolve(profile, facts=machine)
    assert compute.status()["devices"] == [DGPU]
    compute.close()


def test_direct_timings_override_a_poor_fit_only_for_that_size(machine, devices):
    profile = _profile()
    profile["benchmark"]["cells"] = [
        {"area": [300, 200], "template": [8, 4], "ms": {"cpu": 12, IGPU: 9, DGPU: ms}}
        for ms in (3, 5, 40)]
    compute = template_compute.resolve(profile, facts=machine)
    case = next(compute_calibration.cases())
    assert compute.scores(case.frame[:200, :300], case.template) is not None
    assert compute.status()["maps_by_device"] == {IGPU: 0, DGPU: 1}
    assert compute.scores(case.frame[:200, :301], case.template) is not None
    assert compute.status()["maps_by_device"] == {IGPU: 1, DGPU: 1}
    compute.close()
