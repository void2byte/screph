import json
import hashlib
from types import SimpleNamespace

import pytest
from PIL import Image

from automation_runtime.manager_gui.gui_automation import projects
from automation_runtime.manager_gui.gui_automation.window_binding import ProjectWindowBinding
from screph_capture.window_capture_session import WindowCaptureSession
from screph_capture.window_target import WindowHint


WINDOW_HINT = {"provider": "win32", "title": "Target", "class_name": "TargetWindow"}


def _project_payload(*, target, raw_size=None, bounding_box=None):
    return {
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "capture_context": {
            "raw_size_px": raw_size or {"w": 1920, "h": 1080},
            "capture_target": target,
        },
        "gui_elements": [
            {
                "id": "button",
                "display_id": "1",
                "bounding_box": bounding_box
                or {"x1": 100, "y1": 50, "width": 200, "height": 100},
                "image_series": [],
            }
        ],
    }


def test_project_bbox_is_projected_to_current_monitor_geometry(monkeypatch):
    monkeypatch.setattr(
        projects,
        "_resolve_monitor_target",
        lambda _target: {"x": -2560, "y": 120, "w": 2560, "h": 1440},
    )
    payload = _project_payload(
        target={
            "kind": "monitor",
            "coordinate_space": "screen_physical_px",
            "monitor_device_name": r"\\.\DISPLAY2",
        },
        raw_size={"w": 1280, "h": 720},
    )

    context = projects._project_coordinate_context(payload)
    projected = projects._project_bounding_box(
        payload["gui_elements"][0]["bounding_box"],
        context,
    )

    assert projected == {
        "x1": -2360,
        "y1": 220,
        "width": 400,
        "height": 200,
    }


def test_project_bbox_is_projected_to_current_window_geometry(monkeypatch):
    monkeypatch.setattr(
        projects,
        "_resolve_window_target",
        lambda _target: {"x": 2100, "y": 80, "w": 900, "h": 600},
    )
    payload = _project_payload(
        target={
            "kind": "window",
            "coordinate_space": "screen_physical_px",
            "window_hint": WINDOW_HINT,
        },
        raw_size={"w": 900, "h": 600},
    )

    context = projects._project_coordinate_context(payload)
    projected = projects._project_bounding_box(
        payload["gui_elements"][0]["bounding_box"],
        context,
    )

    assert projected == {
        "x1": 2200,
        "y1": 130,
        "width": 200,
        "height": 100,
    }


def test_project_coordinates_reject_missing_capture_target():
    payload = _project_payload(target={})
    payload["capture_context"].pop("capture_target")

    with pytest.raises(
        projects.ProjectCoordinateError,
        match="capture_target",
    ):
        projects._project_coordinate_context(payload)


@pytest.mark.parametrize("target_size", [1, 3, 37, 100])
def test_downscaled_edge_boxes_remain_inside_target(target_size):
    payload = _project_payload(
        target={
            "kind": "region",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": -100, "y": 40, "w": target_size, "h": target_size},
        },
        raw_size={"w": 100, "h": 100},
        bounding_box={"x1": 99, "y1": 99, "width": 1, "height": 1},
    )
    projected = projects._project_bounding_box(
        payload["gui_elements"][0]["bounding_box"],
        projects._project_coordinate_context(payload),
    )

    assert projected == {
        "x1": -100 + target_size - 1,
        "y1": 40 + target_size - 1,
        "width": 1,
        "height": 1,
    }


def test_project_coordinates_reject_bbox_outside_source_image():
    payload = _project_payload(
        target={
            "kind": "region",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": 10, "y": 20, "w": 100, "h": 100},
        },
        raw_size={"w": 100, "h": 100},
        bounding_box={"x1": 90, "y1": 10, "width": 20, "height": 20},
    )
    context = projects._project_coordinate_context(payload)

    with pytest.raises(projects.ProjectCoordinateError, match="за границы"):
        projects._project_bounding_box(
            payload["gui_elements"][0]["bounding_box"],
            context,
        )


def test_load_project_exposes_only_global_area(monkeypatch, tmp_path):
    payload = _project_payload(
        target={
            "kind": "region",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": -300, "y": 40, "w": 1920, "h": 1080},
        }
    )
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    class _Recognizer:
        def add_template(self, *_args):
            raise AssertionError("No template expected")

    class _Controller:
        def __init__(self, template_config):
            self.template_config = template_config
            self._template_recognizer = _Recognizer()

    def reject_global_default(_controller):
        raise AssertionError("project materialization must not replace legacy default")

    monkeypatch.setattr(projects, "GuiBotController", _Controller)
    monkeypatch.setattr(
        "automation_runtime.manager_gui.gui_automation.core.set_default_controller",
        reject_global_default,
    )

    _controller, elements = projects.load_project(path)

    assert elements[0].area == (-200, 90, 200, 100)
    assert elements[0].source_bounding_box == {
        "x1": 100,
        "y1": 50,
        "width": 200,
        "height": 100,
    }
    assert elements[0].source_coordinate_space == "screenshot_raw_px"


def test_saved_native_identity_is_rejected_even_with_a_valid_hint():
    payload = _project_payload(target={
        "kind": "window", "coordinate_space": "screen_physical_px",
        "window_hint": WINDOW_HINT, "window_hwnd": 123,
    })
    with pytest.raises(projects.ProjectCoordinateError, match="устаревшую"):
        projects._project_coordinate_context(payload)


@pytest.mark.parametrize("visible_rect, expected_area", [
    ((99, 100, 402, 339), (109, 120, 100, 50)),
    ((200, 300, 402, 339), (210, 320, 100, 50)),
    ((200, 300, 804, 678), (220, 340, 200, 100)),
])
def test_wgc_project_boxes_use_current_visible_bounds_without_invisible_borders(
    monkeypatch, tmp_path, visible_rect, expected_area,
):
    from screph_capture.contracts import PhysicalRect

    left, top, width, height = visible_rect
    binding = ProjectWindowBinding(
        WindowHint.from_dict(WINDOW_HINT),
        session=WindowCaptureSession(provider_factory=lambda: None),
    )
    monkeypatch.setattr(binding, "current_window", lambda: SimpleNamespace(
        rect=PhysicalRect(left, top, width, height),
    ))
    source_box = {"x1": 10, "y1": 20, "width": 100, "height": 50}
    payload = _project_payload(
        target={
            "kind": "window", "coordinate_space": "screen_physical_px",
            "window_hint": WINDOW_HINT,
            "rect": {"x": 99, "y": 100, "w": 402, "h": 339},
        },
        raw_size={"w": 402, "h": 339}, bounding_box=source_box,
    )
    path = tmp_path / "wgc-project.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    elements = projects.load_project_elements(path, window_binding=binding)

    assert elements[0].area == expected_area
    assert elements[0].source_bounding_box == source_box
    assert elements[0].source_coordinate_space == "screenshot_raw_px"


def test_project_validation_selects_primary_template_and_exposes_digest(
    tmp_path,
):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    first_path = project_dir / "button-idle.png"
    primary_path = project_dir / "button-active.png"
    Image.new("RGB", (12, 8), "gray").save(first_path)
    Image.new("RGB", (14, 9), "green").save(primary_path)
    primary_digest = hashlib.sha256(primary_path.read_bytes()).hexdigest()

    payload = _project_payload(
        target={
            "kind": "region",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": 10, "y": 20, "w": 1920, "h": 1080},
        }
    )
    payload["gui_elements"][0]["image_series"] = [
        {"image_path": first_path.name},
        {
            "image_path": primary_path.name,
            "is_primary": True,
            "sha256": f"sha256:{primary_digest}",
            "size_px": {"w": 14, "h": 9},
            "mime": "image/png",
        },
    ]
    project_path = project_dir / "project.json"
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    elements = projects.load_project_elements(project_path)

    assert elements[0].image_path == primary_path.name
    assert elements[0].selected_template_sha256 == primary_digest
    assert len(elements[0].template_assets) == 2
    assert [asset.selected for asset in elements[0].template_assets] == [
        False,
        True,
    ]


def test_project_validation_rejects_template_path_escape(tmp_path):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    outside_path = tmp_path / "outside.png"
    Image.new("RGB", (4, 4), "red").save(outside_path)
    payload = _project_payload(
        target={
            "kind": "region",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": 0, "y": 0, "w": 1920, "h": 1080},
        }
    )
    payload["gui_elements"][0]["image_series"] = [{"image_path": "../outside.png"}]
    project_path = project_dir / "project.json"
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    valid, errors = projects.validate_project(project_path)

    assert not valid
    assert any("escapes project root" in error for error in errors)


def test_project_validation_rejects_foreign_document_role(tmp_path):
    payload = _project_payload(
        target={
            "kind": "region",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": 0, "y": 0, "w": 1920, "h": 1080},
        }
    )
    payload.update(
        {
            "$schema": (
                "https://screph.local/schemas/" "screph-project-0.2.0.schema.json"
            ),
            "json_role": "for_ai_agent",
            "schema_version": "0.2.0",
        }
    )
    project_path = tmp_path / "foreign.json"
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    valid, errors = projects.validate_project(project_path)

    assert not valid
    assert any("canonical_project" in error for error in errors)


@pytest.mark.parametrize(
    ("target", "resolver_name"),
    [
        (
            {"kind": "monitor", "coordinate_space": "screen_physical_px",
             "monitor_device_name": "disconnected-monitor"},
            "_resolve_monitor_target",
        ),
        (
            {"kind": "window", "coordinate_space": "screen_physical_px",
             "window_hint": WINDOW_HINT},
            "_resolve_window_target",
        ),
    ],
)
def test_project_validation_is_offline_but_execution_still_requires_target(
    tmp_path, monkeypatch, target, resolver_name,
):
    """Save/generation must not require the original desktop or live window."""
    calls = []

    def unavailable(_target):
        calls.append(_target)
        raise projects.ProjectCoordinateError("live target unavailable")

    monkeypatch.setattr(projects, resolver_name, unavailable)
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(_project_payload(target=target)), encoding="utf-8")

    assert projects.validate_project(project_path) == (True, [])
    assert calls == []
    with pytest.raises(projects.ProjectCoordinateError, match="live target unavailable"):
        projects.load_project_elements(project_path)
    assert calls == [None if target["kind"] == "window" else target]


def test_offline_project_validation_still_rejects_bbox_outside_saved_frame(tmp_path, monkeypatch):
    def forbidden_live_resolution(_data):
        pytest.fail("offline validation attempted live coordinate resolution")

    monkeypatch.setattr(projects, "_project_coordinate_context", forbidden_live_resolution)
    payload = _project_payload(
        target={"kind": "window", "coordinate_space": "screen_physical_px",
                "window_hint": WINDOW_HINT},
        raw_size={"w": 640, "h": 480},
        bounding_box={"x1": 600, "y1": 100, "width": 100, "height": 20},
    )
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    valid, errors = projects.validate_project(project_path)

    assert valid is False
    assert any("640x480" in error for error in errors)


def test_offline_project_validation_still_requires_source_frame_size(tmp_path):
    payload = _project_payload(target={"kind": "window"})
    del payload["capture_context"]["raw_size_px"]
    project_path = tmp_path / "project.json"
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    valid, errors = projects.validate_project(project_path)

    assert valid is False
    assert any("raw_size_px" in error for error in errors)


def test_gui_script_delivery_requires_gui_targets_without_gating_existing_read(tmp_path):
    payload = _project_payload(target={
        "kind": "window", "coordinate_space": "screen_physical_px", "window_hint": WINDOW_HINT,
    })
    payload["gui_elements"] = []
    path = tmp_path / "feature_project.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert projects.validate_project(path) == (True, [])
    ok, errors = projects.validate_project(path, require_gui_targets=True)
    assert not ok and "GUI region target" in errors[0]
