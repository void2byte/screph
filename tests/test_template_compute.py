"""Template search on a selected compute device: the selection, the hand-over rule, the
benchmark verdict and, on a computer with an OpenCL device, the kernel against OpenCV.

The device tests run on every OpenCL device of the computer and are skipped without one;
everything else is deterministic and uses a stand-in device.
"""
import json

import cv2
import numpy as np
import pytest

from vision import compute_benchmark, compute_inventory, opencl_runtime, template_compute
from vision.cv_algorithms import gui_features, template_opencl
from vision.template_compute import CostModel, TemplateCompute, TemplateComputeError

DEVICES = opencl_runtime.devices()
on_device = pytest.mark.parametrize("device", DEVICES or [None], ids=lambda each: each.name if each else "none")
FACTS = {"fingerprint": "f" * 24, "cpu": {"name": "test"},
         "opencl_devices": [{"key": "opencl:Integrated", "kind": "gpu", "unified_memory": True},
                            {"key": "opencl:Discrete", "kind": "gpu", "unified_memory": False}]}


def _scene(height=180, width=320, seed=3):
    rng = np.random.default_rng(seed)
    image = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
    image[40:90, 60:200] = (30, 30, 30)  # a flat area: scores without evidence
    image[100:118, 150:190] = rng.integers(0, 256, (18, 40, 3), dtype=np.uint8)
    return image


class _Device:
    key = "opencl:Integrated"


class _Stand:
    """A correlator that answers with OpenCV's own map and counts its calls."""
    device = _Device()

    def __init__(self, fail=None):
        self.calls, self.closed, self.fail = 0, False, fail

    def accepts(self, search_shape, template_shape):
        return len(search_shape) == 3 and search_shape[2] == 3 and template_opencl.template_fits(template_shape)

    def correlate(self, search, template):
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        return cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)

    def close(self):
        self.closed = True


@pytest.fixture
def selection():
    yield
    template_compute.configure(None)


# --- the kernel on real devices ------------------------------------------------------------

@on_device
@pytest.mark.parametrize("template_size", [(1, 1), (1, 7), (5, 1), (2, 2), (16, 16), (15, 59), (21, 89), (120, 120)])
def test_device_scores_equal_opencv(device, template_size):
    if device is None:
        pytest.skip("no OpenCL device on this computer")
    image = _scene()
    th, tw = template_size
    template = image[100:100 + th, 150:150 + tw].copy()
    if th * tw < 4:
        template = image[20:20 + th, 20:20 + tw].copy()
    correlator = template_opencl.OpenCLTemplateCorrelator(device)
    try:
        for area in (image, image[3:171, 5:300], image[::1, 7:]):  # whole, an inner view, a row-strided view
            if area.shape[0] < th or area.shape[1] < tw:
                continue
            expected = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
            actual = correlator.correlate(area, template)
            assert actual.shape == expected.shape and actual.dtype == np.float32
            assert np.isfinite(actual).all()
            if th * tw >= 4:
                # OpenCV's own float transform is the less exact side: 0.001 on measured screen frames.
                assert float(np.max(np.abs(actual - expected))) < 0.005
                assert float(expected.max()) - float(expected.flat[int(np.argmax(actual))]) < 0.002
    finally:
        correlator.close()


@on_device
def test_flat_template_and_flat_window_have_no_score(device):
    if device is None:
        pytest.skip("no OpenCL device on this computer")
    image = _scene()
    correlator = template_opencl.OpenCLTemplateCorrelator(device)
    try:
        flat = np.full((9, 13, 3), 30, dtype=np.uint8)
        assert not correlator.correlate(image, flat).any()  # as OpenCV: a template without contrast matches nothing
        template = image[100:112, 150:170].copy()
        scores = correlator.correlate(image, template)
        assert not scores[45:70, 70:170].any()  # windows wholly inside the flat area
        black = np.zeros((64, 64, 3), dtype=np.uint8)
        assert not correlator.correlate(black, template).any()
    finally:
        correlator.close()


@on_device
def test_device_refuses_what_its_sums_cannot_hold(device):
    if device is None:
        pytest.skip("no OpenCL device on this computer")
    correlator = template_opencl.OpenCLTemplateCorrelator(device)
    try:
        assert correlator.accepts((300, 300, 3), (100, 200, 3))
        assert not correlator.accepts((300, 300, 3), (150, 150, 3))  # 150 * 153 cells
        assert not correlator.accepts((300, 300), (10, 10, 3))
        assert not correlator.accepts((8, 8, 3), (10, 10, 3))
        with pytest.raises(ValueError):
            correlator.correlate(np.zeros((300, 300, 3), np.uint8), np.zeros((150, 150, 3), np.uint8))
        with pytest.raises(ValueError):
            correlator.correlate(np.zeros((30, 30, 3), np.float32), np.zeros((5, 5, 3), np.uint8))
    finally:
        correlator.close()
    with pytest.raises(RuntimeError):
        correlator.correlate(np.zeros((30, 30, 3), np.uint8), np.ones((5, 5, 3), np.uint8))


@on_device
def test_started_device_passes_the_probe_and_serves_template_match(device, selection):
    if device is None:
        pytest.skip("no OpenCL device on this computer")
    image = _scene()
    template = image[100:118, 150:190].copy()
    expected, _mask, plain = gui_features.template_match(image, template, threshold=0.9)
    template_compute.configure(TemplateCompute(device.key, correlator=template_compute.open_correlator(device)))
    found, _mask, metrics = gui_features.template_match(image, template, threshold=0.9)
    assert [item["bbox"] for item in found] == [item["bbox"] for item in expected] == [[150, 100, 190, 118]]
    assert metrics["compute_device"] == device.key and "compute_device" not in plain
    assert template_compute.active().status()["device_maps"] == 1


def test_a_device_name_that_is_absent_is_an_error_not_another_device():
    with pytest.raises(opencl_runtime.OpenCLUnavailable, match="not available"):
        opencl_runtime.device("opencl:No Such Device")


# --- the selection of a process ------------------------------------------------------------

def test_only_plain_colour_correlation_goes_to_the_device(selection):
    image, stand = _scene(), _Stand()
    template = image[100:118, 150:190].copy()
    template_compute.configure(TemplateCompute("opencl:Integrated", correlator=stand))
    found, _mask, metrics = gui_features.template_match(image, template, threshold=0.9)
    assert stand.calls == 1 and metrics["compute_device"] == "opencl:Integrated" and len(found) == 1
    for options in ({"method": "ccorr_normed"}, {"method": "sqdiff_normed"}, {"use_edges": True}):
        _found, _mask, metrics = gui_features.template_match(image, template, threshold=0.9, **options)
        assert "compute_device" not in metrics
    assert stand.calls == 1
    # The tile search hands every tile to the same selection.
    _found, _mask, metrics = gui_features.template_match(image, template, threshold=0.9, search_point=(170, 109))
    assert stand.calls == 2 and metrics["compute_device"] == "opencl:Integrated"


def test_cost_models_leave_small_areas_and_large_templates_to_the_processor(selection):
    processor = CostModel(0.0, 150.0, 2.0)
    device = CostModel(1.5, 6.0, 75.0)
    stand = _Stand()
    compute = TemplateCompute("auto", correlator=stand, processor_model=processor, device_model=device)
    frame = np.zeros((1032, 1920, 3), np.uint8)
    small = np.ones((16, 16, 3), np.uint8)
    assert compute.scores(frame, small) is not None  # 300 ms against 45 ms
    assert compute.scores(frame[:96, :128], small) is None  # 1.8 ms against 1.8 ms: no gain
    assert compute.scores(frame, np.ones((120, 120, 3), np.uint8)) is None  # the device would take seconds
    assert compute.scores(frame[:, :, 0], small) is None  # not a colour search
    assert compute.status() == {"policy": "auto", "device": "opencl:Integrated", "note": "",
                                "devices": ["opencl:Integrated"], "maps_by_device": {"opencl:Integrated": 1},
                                "device_maps": 1, "processor_maps": 3}


def test_hand_over_needs_a_gain_of_a_millisecond_and_fifteen_percent():
    assert template_compute.device_is_worth(10.0, 8.4)
    assert not template_compute.device_is_worth(10.0, 8.6)  # 14 %
    assert not template_compute.device_is_worth(2.0, 1.2)  # under a millisecond


def test_auto_switches_a_failing_device_off_and_names_the_reason():
    stand = _Stand(fail=opencl_runtime.OpenCLError("clEnqueueNDRangeKernel", -5))
    compute = TemplateCompute("auto", correlator=stand)
    pixels = np.zeros((64, 64, 3), np.uint8)
    assert compute.scores(pixels, np.ones((8, 8, 3), np.uint8)) is None
    assert stand.closed and compute.device_key == "cpu"
    assert "CL_OUT_OF_RESOURCES" in compute.note and "until the process restarts" in compute.note
    assert compute.scores(pixels, np.ones((8, 8, 3), np.uint8)) is None and stand.calls == 1


def test_a_named_device_that_fails_is_an_error():
    compute = TemplateCompute("opencl:Integrated", correlator=_Stand(fail=OSError("access violation")))
    with pytest.raises(TemplateComputeError, match="opencl:Integrated failed"):
        compute.scores(np.zeros((64, 64, 3), np.uint8), np.ones((8, 8, 3), np.uint8))
    assert compute.device_key == "opencl:Integrated"


def _benchmark(selected="opencl:Integrated", fingerprint=FACTS["fingerprint"]):
    model = {"base_ms": 1.0, "megapixel_ms": 5.0, "gigawork_ms": 70.0}
    return {"fingerprint": fingerprint, "selected": selected,
            "executors": {"cpu": {"model": {"base_ms": 0.0, "megapixel_ms": 150.0, "gigawork_ms": 2.0}},
                          "opencl:Integrated": {"model": model, "verified": True, "faster_cells": 1}}}


def test_resolution_of_each_policy(monkeypatch):
    opened = []
    monkeypatch.setattr(opencl_runtime, "device", lambda key: key)
    monkeypatch.setattr(template_compute, "open_correlator", lambda key: opened.append(key) or _Stand())

    def resolve(policy, benchmark):
        return template_compute.resolve({"policy": policy, "benchmark": benchmark}, facts=FACTS)

    assert resolve("cpu", _benchmark()).device_key == "cpu" and not opened
    waiting = resolve("auto", None)
    assert waiting.device_key == "cpu" and "no hardware benchmark" in waiting.note
    stale = resolve("auto", _benchmark(fingerprint="other"))
    assert stale.device_key == "cpu" and "another setup" in stale.note
    slower = resolve("auto", _benchmark(selected=None))
    assert slower.device_key == "cpu" and "no device faster" in slower.note and not opened
    chosen = resolve("auto", _benchmark())
    assert chosen.status()["devices"] == ["opencl:Integrated"]
    named = resolve("opencl:Integrated", _benchmark())
    assert "cost models" in named.note
    unmeasured = resolve("opencl:Integrated", _benchmark(fingerprint="other"))
    assert "every map" in unmeasured.note


def test_a_device_that_does_not_start_is_the_processor_for_auto_and_an_error_by_name(monkeypatch):
    def absent(key):
        raise opencl_runtime.OpenCLUnavailable(f"{key} is not available")

    monkeypatch.setattr(opencl_runtime, "device", absent)
    auto = template_compute.resolve({"policy": "auto", "benchmark": _benchmark()}, facts=FACTS)
    assert auto.device_key == "cpu" and "did not start" in auto.note
    with pytest.raises(TemplateComputeError, match="did not start"):
        template_compute.resolve({"policy": "opencl:Integrated", "benchmark": _benchmark()}, facts=FACTS)


def test_profile_round_trip_and_refusals(tmp_path):
    path = tmp_path / "recognition_server" / "compute_profile.json"
    assert template_compute.read_profile(path) == {"schema": 1, "policy": "auto", "benchmark": None}
    template_compute.write_profile(path, {"policy": "opencl:Integrated", "benchmark": _benchmark()})
    assert template_compute.read_profile(path) == {"schema": 1, "policy": "opencl:Integrated",
                                                   "benchmark": _benchmark()}
    assert not list(path.parent.glob("*.tmp"))
    with pytest.raises(TemplateComputeError):
        template_compute.write_profile(path, {"policy": "gpu", "benchmark": None})
    for broken in ("{", json.dumps({"schema": 2, "policy": "auto"}), json.dumps({"schema": 1, "policy": "fast"}),
                   json.dumps({"schema": 1, "policy": "auto", "benchmark": []})):
        path.write_text(broken, encoding="utf-8")
        with pytest.raises(TemplateComputeError, match="not valid"):
            template_compute.read_profile(path)


# --- the benchmark -----------------------------------------------------------------------

def test_cost_model_fit_recovers_terms_and_never_goes_negative():
    truth = CostModel(1.5, 6.0, 75.0)
    sizes = [(w * h, (w - tw + 1) * (h - th + 1), tw * th)
             for w, h in ((1920, 1080), (640, 360), (320, 180), (128, 96)) for tw, th in ((16, 16), (60, 15), (90, 21))]
    fitted = compute_benchmark.fit_cost_model([(*each, truth.predict(*each)) for each in sizes])
    assert fitted.base_ms == pytest.approx(1.5, rel=1e-6) and fitted.gigawork_ms == pytest.approx(75.0, rel=1e-6)
    falling = compute_benchmark.fit_cost_model([(*each, 5.0 - index * 0.1) for index, each in enumerate(sizes)])
    assert min(falling.base_ms, falling.megapixel_ms, falling.gigawork_ms) >= 0


def _cell(processor, integrated=None, discrete=None, checks=None, area=(640, 360), template=(16, 16)):
    times = {"cpu": processor}
    clean = {"max_difference": 0.001, "flips": 0, "borderline_flips": 0, "best_moved": 0}
    seen = {}
    for key, value in (("opencl:Integrated", integrated), ("opencl:Discrete", discrete)):
        if value is not None:
            times[key] = value
            seen[key] = dict(clean, **(checks or {}).get(key, {}))
    return {"case": "c", "template": list(template), "area": list(area), "threshold": 0.9, "above": 1,
            "ms": times, "checks": seen}


def _summary(cells, executors=None):
    executors = executors or {"cpu": {"verified": True}, "opencl:Integrated": {"verified": True},
                              "opencl:Discrete": {"verified": True}}
    return compute_benchmark.summarize(cells, executors, facts=FACTS, repeats=3, set_description={"kind": "test"})


def test_the_verified_device_that_saves_the_most_is_selected():
    cells = [_cell(300.0, 60.0, 200.0, area=(1920, 1032)), _cell(40.0, 9.0, 30.0), _cell(1.4, 1.9, 2.5, area=(128, 96))]
    result = _summary(cells)
    assert result["selected"] == "opencl:Integrated" and result["fingerprint"] == FACTS["fingerprint"]
    integrated = result["executors"]["opencl:Integrated"]
    assert integrated["verified"] and integrated["faster_cells"] == 2 and integrated["saved_ms"] == 271.0
    assert result["rule"]["cells"] == 3
    assert "selected: opencl:Integrated" in compute_benchmark.text_report(result)


def test_a_device_with_other_decisions_is_never_selected():
    wrong = {"opencl:Integrated": {"flips": 3}}
    result = _summary([_cell(300.0, 60.0, 200.0, checks=wrong, area=(1920, 1032)), _cell(40.0, 9.0, 30.0)])
    assert not result["executors"]["opencl:Integrated"]["verified"]
    assert result["selected"] == "opencl:Discrete"
    moved = {"opencl:Integrated": {"best_moved": 1}, "opencl:Discrete": {"max_difference": 0.2}}
    result = _summary([_cell(300.0, 60.0, 200.0, checks=moved)])
    assert result["selected"] is None and "no verified device" in result["selected_reason"]


def test_positions_at_the_threshold_do_not_fail_a_device():
    reference = np.array([[0.9005, 0.95, 0.5, 0.2]], dtype=np.float32)
    actual = np.array([[0.8995, 0.95, 0.5, 0.2]], dtype=np.float32)
    seen = compute_benchmark._decisions(reference, actual, 0.9)
    assert seen["flips"] == 0 and seen["borderline_flips"] == 1 and seen["best_moved"] == 0
    actual = np.array([[0.9005, 0.5, 0.96, 0.2]], dtype=np.float32)
    seen = compute_benchmark._decisions(reference, actual, 0.9)
    assert seen["flips"] == 2 and seen["best_moved"] == 1


def test_a_shared_memory_device_close_to_the_best_is_preferred_to_a_discrete_card():
    close = _summary([_cell(300.0, 80.0, 60.0, area=(1920, 1032))])  # saves 220 against 240
    assert close["selected"] == "opencl:Integrated" and "preferred on ties" in close["selected_reason"]
    assert close["rule"]["counts"] == {"opencl:Discrete": 1}
    far = _summary([_cell(300.0, 200.0, 60.0, area=(1920, 1032))])  # saves 100 against 240
    assert far["selected"] == "opencl:Discrete"


def test_no_device_faster_means_the_processor():
    result = _summary([_cell(10.0, 12.0, 15.0), _cell(1.0, 2.0, 3.0, area=(128, 96))])
    assert result["selected"] is None and "rule" not in result


def test_builtin_set_is_reproducible_and_every_template_is_found():
    first, second = compute_benchmark.builtin_cases(), compute_benchmark.builtin_cases()
    assert len(first) == 6 and all(np.array_equal(a.template, b.template) for a, b in zip(first, second))
    for case in first:
        assert template_opencl.template_fits(case.template.shape)
        assert cv2.matchTemplate(case.frame, case.template, cv2.TM_CCOEFF_NORMED).max() >= case.threshold


def test_stored_set_reads_back_the_same_pixels(tmp_path):
    cases = compute_benchmark.builtin_cases()[:3]
    manifest = compute_benchmark.save_cases(tmp_path / "set", cases, {"kind": "test", "cases": 3})
    assert len(list((tmp_path / "set" / "frames").iterdir())) == 1  # one frame shared by three cases
    loaded, read = compute_benchmark.load_cases(tmp_path / "set")
    assert read["source"] == manifest["source"] == {"kind": "test", "cases": 3}
    assert loaded[0].frame is loaded[2].frame
    for before, after in zip(cases, loaded):
        assert before.name == after.name and before.threshold == after.threshold
        assert np.array_equal(before.frame, after.frame) and np.array_equal(before.template, after.template)
    (tmp_path / "set" / "set.json").write_text(json.dumps({"schema": 1, "cases": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="collect it again"):
        compute_benchmark.load_cases(tmp_path / "set")


def test_run_measures_a_device_beside_the_processor_and_checks_its_decisions(monkeypatch):
    monkeypatch.setattr(compute_inventory, "inventory", lambda: FACTS)
    monkeypatch.setattr(opencl_runtime, "device", lambda key: key)
    stands = {}

    def opened(key):
        if key == "opencl:Discrete":
            raise opencl_runtime.OpenCLError("clBuildProgram", -11, "no compiler")
        stands[key] = _Stand()
        return stands[key]

    monkeypatch.setattr(template_compute, "open_correlator", opened)
    image = _scene(height=240, width=400)
    cases = [compute_benchmark.TemplateCase("sign", image, image[100:118, 150:190].copy(), 0.9)]
    seen = []
    result = compute_benchmark.run(cases, devices=["opencl:Integrated", "opencl:Discrete"], repeats=2,
                                   progress=seen.append, set_description={"kind": "test"})
    areas = [cell["area"] for cell in result["cells"]]
    assert areas == [[400, 240], [320, 180], [128, 96]] and len(seen) == 3  # 640x360 does not fit this frame
    assert stands["opencl:Integrated"].calls == 9 and stands["opencl:Integrated"].closed  # 3 areas x (warm-up + 2)
    integrated = result["executors"]["opencl:Integrated"]
    assert integrated["verified"] and integrated["checks"]["cells"] == 3 and integrated["checks"]["flips"] == 0
    discrete = result["executors"]["opencl:Discrete"]
    assert not discrete["verified"] and "CL_BUILD_PROGRAM_FAILURE" in discrete["error"]
    assert all(set(cell["ms"]) == {"cpu", "opencl:Integrated"} for cell in result["cells"])
    json.dumps(result)  # the result is plain data
    with pytest.raises(ValueError):
        compute_benchmark.run([], devices=[])


def test_inventory_names_the_setup_and_its_fingerprint_follows_drivers():
    facts = compute_inventory.inventory()
    assert facts["cpu"]["name"] and facts["cpu"]["logical_cores"] >= 1 and facts["opencv"]["version"]
    assert facts["fingerprint"] == compute_inventory.fingerprint(facts)
    assert [each["key"] for each in facts["opencl_devices"]] == [each.key for each in DEVICES]
    changed = json.loads(json.dumps(facts))
    changed["opencl_devices"].append({"key": "opencl:New", "driver": "1", "version": "OpenCL 3.0"})
    assert compute_inventory.fingerprint(changed) != facts["fingerprint"]
    changed = json.loads(json.dumps(facts))
    changed["memory_bytes"] = 1
    assert compute_inventory.fingerprint(changed) == facts["fingerprint"]


def test_no_counter_lock_when_service_diagnostics_are_off():
    stand = _Stand()
    compute = TemplateCompute("auto", correlator=stand)
    compute.count_maps = False
    image = _scene()
    template = image[100:118, 150:190].copy()
    compute._switch = None  # Neither normal path should touch the switch lock.
    assert compute.scores(image, template) is not None
    assert compute.scores(image[:, :, 0], template[:, :, 0]) is None
    assert stand.calls == 1
    assert compute.processor_maps == compute.device_maps == 0
