"""Shipped ROS knowledge and source adapters work without a ROS installation."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from runtime.agent_skills import SkillError, SkillLibrary
from runtime.agent_skills import packages

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "runtime/agent_skills/builtin/ros2-codegen"


@pytest.fixture
def adapter(tmp_path):
    # Exercise the exact delivered bytes under their final filename, outside
    # the source tree. No Screph import is needed by the copied module.
    target = tmp_path / "ros_image.py"
    target.write_bytes((SKILL / "assets/ros_image.py.txt").read_bytes())
    spec = importlib.util.spec_from_file_location("fixture_ros_image", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def header():
    return SimpleNamespace(stamp=SimpleNamespace(sec=1234567890, nanosec=987654321),
                           frame_id="camera_optical")


def image(*, encoding="bgr8", padding=0):
    channels = 1 if encoding == "mono8" else 3
    pixels = np.arange(2 * 2 * channels, dtype=np.uint8).reshape(2, 2 * channels)
    data = b"".join(row.tobytes() + b"\xa5" * padding for row in pixels)
    return SimpleNamespace(height=2, width=2, step=2 * channels + padding,
                           is_bigendian=0, encoding=encoding,
                           data=bytearray(data), header=header())


@pytest.mark.parametrize("encoding", ["mono8", "rgb8", "bgr8"])
@pytest.mark.parametrize("padding", [0, 2])
@pytest.mark.parametrize("endian", [0, 1])
def test_decode_padding_color_and_ownership(adapter, encoding, padding, endian):
    message = image(encoding=encoding, padding=padding)
    message.is_bigendian = endian
    result = adapter.decode_image(message)
    if encoding == "mono8":
        expected = np.repeat(np.arange(4, dtype=np.uint8).reshape(2, 2, 1), 3, axis=2)
    else:
        expected = np.arange(12, dtype=np.uint8).reshape(2, 2, 3)
        if encoding == "rgb8":
            expected = expected[:, :, ::-1]
    np.testing.assert_array_equal(result, expected)
    assert result.flags.c_contiguous and result.flags.owndata
    message.data[:] = bytes(len(message.data))
    np.testing.assert_array_equal(result, expected)


@pytest.mark.parametrize("field,value", [
    ("height", 0), ("width", -1), ("width", True), ("step", 5),
    ("step", 6.0), ("is_bigendian", 2), ("data", b"short"),
    ("data", bytes(13)), ("data", list(range(12))),
    ("data", np.zeros(6, dtype=np.uint16)),
    ("data", np.zeros(24, dtype=np.uint8)[::2]),
    ("encoding", "16UC1"), ("encoding", "32FC1"), ("encoding", "rgba8"),
    ("encoding", "8UC3"), ("encoding", "bayer_rggb8"),
])
def test_decode_rejects_malformed_or_unsupported_image(adapter, field, value):
    message = image()
    setattr(message, field, value)
    with pytest.raises(ValueError):
        adapter.decode_image(message)


def test_decode_mono_is_explicit_and_limits_apply_after_expansion(adapter):
    message = image(encoding="mono8", padding=2)
    np.testing.assert_array_equal(adapter.decode_image(message, output_encoding="mono8"),
                                  np.arange(4, dtype=np.uint8).reshape(2, 2))
    with pytest.raises(ValueError, match="max_bytes"):
        adapter.decode_image(message, max_bytes=8)  # Input fits; BGR output does not.
    with pytest.raises(ValueError, match="Color-to-mono"):
        adapter.decode_image(image(), output_encoding="mono8")
    with pytest.raises(ValueError, match="Supported encodings"):
        adapter.decode_image(message, output_encoding="gray")
    with pytest.raises(ValueError, match="max_bytes"):
        adapter.decode_image(image(padding=8), max_bytes=12)


@pytest.mark.parametrize("encoding,shape", [("bgr8", (2, 3, 3)), ("rgb8", (2, 3, 3)), ("mono8", (2, 3))])
def test_encode_noncontiguous_roundtrip_and_independent_header(adapter, encoding, shape):
    pixels = np.arange(np.prod(shape), dtype=np.uint8).reshape(shape)[:, ::-1]
    original = pixels.copy()
    source_header = header()
    message = adapter.encode_image(pixels, encoding=encoding, header=source_header,
                                   image_type=SimpleNamespace)
    assert message.step == shape[1] * (3 if len(shape) == 3 else 1)
    assert message.header == source_header and message.header is not source_header
    assert message.header.stamp is not source_header.stamp
    source_header.stamp.sec = 0
    source_header.frame_id = "changed"
    pixels[:] = 0
    assert message.header == header()
    np.testing.assert_array_equal(adapter.decode_image(message, output_encoding=encoding), original)


@pytest.mark.parametrize("pixels,encoding", [
    (np.zeros((2, 2), dtype=np.float32), "mono8"),
    (np.zeros((2, 2), dtype=np.uint8), "bgr8"),
    (np.zeros((2, 2, 3), dtype=np.uint8), "mono8"),
    (np.zeros((0, 2), dtype=np.uint8), "mono8"),
    (np.zeros((2, 2, 4), dtype=np.uint8), "rgba8"),
])
def test_encode_rejects_implicit_cast_or_shape_change(adapter, pixels, encoding):
    with pytest.raises(ValueError):
        adapter.encode_image(pixels, encoding=encoding, header=header(), image_type=SimpleNamespace)


def test_header_exact_integer_time_and_zero_not_replaced(adapter):
    message = image()
    for sec, nanosec in [(-1, 900000000), (0, 0)]:
        message.header.stamp.sec, message.header.stamp.nanosec = sec, nanosec
        message.header.frame_id = ""
        pixels = adapter.decode_image(message)
        result = adapter.encode_image(pixels, encoding="bgr8", header=message.header,
                                      image_type=SimpleNamespace)
        assert result.header == message.header
    for field, bad in [("sec", 1.5), ("sec", 2**31), ("nanosec", -1), ("nanosec", 1000000000)]:
        message.header = header()
        setattr(message.header.stamp, field, bad)
        with pytest.raises(ValueError):
            adapter.decode_image(message)
        with pytest.raises(ValueError):
            adapter.encode_image(np.zeros((2, 2), dtype=np.uint8), encoding="mono8",
                                 header=message.header, image_type=SimpleNamespace)


def test_mask_roi_placement_and_bounds(adapter):
    mask = np.array([[0, 255], [128, 1]], dtype=np.uint8)
    result = adapter.place_mask_in_source(mask, source_size=(5, 4), roi_xywh=(3, 2, 2, 2))
    expected = np.zeros((4, 5), dtype=np.uint8)
    expected[2:4, 3:5] = mask
    np.testing.assert_array_equal(result, expected)
    mask[:] = 0
    np.testing.assert_array_equal(result, expected)
    for roi in [(4, 2, 2, 2), (-1, 0, 2, 2), (0, 0, 3, 2), (0.0, 0, 2, 2)]:
        with pytest.raises(ValueError):
            adapter.place_mask_in_source(mask, source_size=(5, 4), roi_xywh=roi)
    with pytest.raises(ValueError, match="max_bytes"):
        adapter.place_mask_in_source(mask, source_size=(5, 4), roi_xywh=(0, 0, 2, 2), max_bytes=19)
    with pytest.raises(ValueError, match="uint8"):
        adapter.place_mask_in_source(mask.astype(float), source_size=(5, 4), roi_xywh=(0, 0, 2, 2))


def test_encode_limit_precedes_message_construction(adapter):
    def forbidden():
        pytest.fail("Construction should follow validation")
    with pytest.raises(ValueError, match="max_bytes"):
        adapter.encode_image(np.zeros((2, 2), dtype=np.uint8), encoding="mono8",
                             header=header(), image_type=forbidden, max_bytes=3)


class Preferences:
    def __init__(self, mode, agent_policy="specialized"):
        self.values = {"cv.app_mode": mode, "selector.app_mode": mode,
                       "agent_skills.sources": ["builtin"], "agent_skills.agent_policy": agent_policy}

    def get_setting(self, key, default=None):
        return deepcopy(self.values.get(key, default))


@pytest.mark.parametrize("mode,agent,available", [
    ("general", "code", True), ("gui_automation", "code", False),
    ("industrial", "code", True), ("uav", "code", True), ("ground_robotics", "code", True),
    ("general", "assistant", False),
])
def test_actual_skill_delivery_and_revocation(tmp_path, monkeypatch, mode, agent, available):
    profile = SimpleNamespace(home=tmp_path / "account", inherit_user_config=False)
    profile.home.mkdir()
    monkeypatch.setattr(SkillLibrary, "_profile", lambda _: profile)
    monkeypatch.setattr(SkillLibrary, "_connect", lambda *args: pytest.fail("Discovery started a model runtime"))
    preferences = Preferences(mode)
    library = SkillLibrary(preferences, str(tmp_path), backend="custom", agent=agent)
    turn = library.prepare_turn("$ros2-codegen" if available else "inspect")
    try:
        entries = turn.call({"command": "list"})["skills"]
        selected = next((row for row in entries if row["name"] == "ros2-codegen"), None)
        assert (selected is not None) is available
        if not available:
            with pytest.raises(SkillError, match="disabled"):
                library.prepare_turn("$ros2-codegen")
            return
        assert len(turn.native_inputs()) == 1
        assert turn.native_inputs()[0]["path"] == str((SKILL / "SKILL.md").resolve())
        manifest = json.loads((SKILL / packages.MANIFEST).read_text(encoding="utf-8"))
        for relative, digest in manifest["files"].items():
            delivered = turn.call({"command": "read", "skill_ref": selected["skill_ref"],
                                   "relative_path": relative})["text"]
            raw = (SKILL / relative).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == digest
            assert delivered == raw.decode("utf-8-sig")
        preferences.values["agent_skills.rules"] = {"screph.ros2.codegen": {"enabled": False}}
        with pytest.raises(SkillError) as error:
            turn.call({"command": "read", "skill_ref": selected["skill_ref"],
                       "relative_path": "assets/ros_image.py.txt"})
        assert error.value.code == "changed_skill_scope"
    finally:
        turn.close()


def test_assets_selected_by_wheel_data_patterns_and_license_preserved():
    import tomllib
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"]["package-data"]["runtime.agent_skills"]
    selected = {p.resolve() for pattern in patterns for p in (ROOT / "runtime/agent_skills").glob(pattern)}
    assert all(p.resolve() in selected for p in SKILL.rglob("*") if p.is_file())
    copies = [path.read_bytes().replace(b"\r\n", b"\n") for path in (SKILL / "assets/COPYING.txt", ROOT / "LICENSE")]
    assert copies[0] == copies[1]


def test_portable_export_and_ros_conversion_compose_outside_checkout(tmp_path):
    from screen_selector.cv.code_export import capture_subject, generate_bundle

    source = {"source_ref": "fixture.png", "source_revision": 1, "context_revision": 1,
              "shape": [12, 16, 3], "dtype": "uint8", "color_order": "BGR", "roi": [3, 2, 9, 8]}
    subject = capture_subject("region:ros-fixture", {
        "run_kind": "single_method", "method_key": "AdaptiveThreshold",
        "single_method_params": {"block_size": 3, "c_value": -2},
    }, source_binding=source)
    bundle = generate_bundle(subject)
    assert bundle.ready, bundle.issues
    target = tmp_path / "delivered_cv"
    for name, data in bundle.files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (tmp_path / "ros_image.py").write_bytes((SKILL / "assets/ros_image.py.txt").read_bytes())
    runner = tmp_path / "verify_wrapper.py"
    runner.write_text('''from types import SimpleNamespace as NS
import sys
import numpy as np
from delivered_cv.pipeline import run
from ros_image import decode_image, encode_image, place_mask_in_source

pixels = np.arange(12 * 16 * 3, dtype=np.uint8).reshape(12, 16, 3)
header = NS(stamp=NS(sec=17, nanosec=321), frame_id="camera_optical")
rgb = pixels[:, :, ::-1]
wire = b"".join(row.tobytes() + b"PAD" for row in rgb)
message = NS(height=12, width=16, step=51, encoding="rgb8", is_bigendian=0, data=wire, header=header)
direct = run(pixels)
wrapped = run(decode_image(message))
expected_port = direct["ports"]["result:mask"]
port = wrapped["ports"]["result:mask"]
assert port["kind"] == "mask" and port["state"] == expected_port["state"]
np.testing.assert_array_equal(port["value"], expected_port["value"])
assert port["roi_offset"] == [3, 2]
full = place_mask_in_source(port["value"], source_size=(16, 12), roi_xywh=wrapped["source"]["roi"])
output = encode_image(full, encoding="mono8", header=message.header, image_type=NS)
actual = decode_image(output, output_encoding="mono8")
np.testing.assert_array_equal(actual[2:10, 3:12], expected_port["value"])
assert np.count_nonzero(actual[:2]) == 0 and np.count_nonzero(actual[:, :3]) == 0
assert output.header == header and output.step == 16
assert not any(k == "screen_selector" or k.startswith("screen_selector.") or k == "rclpy" for k in sys.modules)
print("portable CV + ROS image adapter: passed")
''', encoding="utf-8")
    result = subprocess.run([sys.executable, str(runner)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "portable CV + ROS image adapter: passed" in result.stdout
