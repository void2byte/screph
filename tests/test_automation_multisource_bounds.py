from copy import deepcopy
import json

import pytest

from automation_runtime.manager_gui.gui_automation import projects
from tests.test_automation_project_coordinates import _project_payload


@pytest.mark.parametrize("invalid", [None, "own_bounds", "missing_source_size"])
def test_offline_validation_uses_each_elements_authored_source_size(tmp_path, invalid):
    payload = _project_payload(target={}, raw_size={"w": 1920, "h": 1032},
        bounding_box={"x1": 931, "y1": 1047, "width": 56, "height": 14})
    large = payload["gui_elements"][0]
    large["geometry"] = {
        "schema_version": "screph.geometry.v1", "type": "rect",
        "space": "screenshot_raw_px", "units": "px", "origin": "top_left",
        "bbox": {"x": 931, "y": 1047, "w": 56, "h": 14},
        "closed": True, "geometry_revision": 0,
        "source": {"revision": "a" * 64, "size_px": {"w": 1920, "h": 1080}},
    }
    small = deepcopy(large)
    small.update(id="small", display_id="2",
                 bounding_box={"x1": 10, "y1": 5, "width": 20, "height": 15})
    small["geometry"]["bbox"] = {"x": 10, "y": 5, "w": 20, "h": 15}
    small["geometry"]["source"] = {"revision": "b" * 64, "size_px": {"w": 50, "h": 42}}
    payload["gui_elements"].append(small)
    if invalid == "own_bounds":
        small["bounding_box"]["width"] = 45
        small["geometry"]["bbox"]["w"] = 45
    elif invalid == "missing_source_size":
        small["geometry"]["source"].pop("size_px")
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    ok, errors = projects.validate_project(path)
    if invalid is None:
        assert ok, errors
    else:
        assert not ok
        assert len(errors) == 1
        assert "small" in errors[0]
        if invalid == "own_bounds":
            assert "50x42" in errors[0]
