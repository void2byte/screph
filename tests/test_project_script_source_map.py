from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from screen_selector.selector.application import project_script_service
from screen_selector.selector.domain.models import ScreenElement


def _handler():
    elements = [ScreenElement(10, 20, 40, 60, id="button", name="Save"),
                ScreenElement(2, 4, 6, 8, id="emoji-😀", name="Launch")]
    return SimpleNamespace(main_window_ref=SimpleNamespace(
        selection_manager=SimpleNamespace(get_all_elements_flat=lambda: elements)))


def test_generated_main_has_digest_bound_exact_element_source_map(tmp_path):
    project_id = "00000000-0000-0000-0000-000000000001"
    handler = _handler()
    elements = handler.main_window_ref.selection_manager.get_all_elements_flat()
    identities = {str(element.id): str(element.uuid_val) for element in elements}
    (tmp_path / "demo.json").write_text(json.dumps({"project_info": {"project_id": project_id},
        "gui_elements": [{"id": key, "uuid_val": value} for key, value in identities.items()]}), encoding="utf-8")
    generated = project_script_service.generate_project_main_py(handler, str(tmp_path), "demo", "en_US")
    assert generated == str(tmp_path / "main.py")
    main = (tmp_path / "main.py").read_bytes()
    source_map = json.loads((tmp_path / ".screph" / "source_maps" / "main.py.json").read_bytes())
    assert source_map["json_role"] == "screph_generated_main_source_map"
    assert source_map["project_id"] == project_id
    assert source_map["document"] == {"path": "main.py", "sha256": hashlib.sha256(main).hexdigest()}
    anchors = source_map["anchors"]
    assert {(item["entity_ref"], item["role"]) for item in anchors} == {
        ("gui_elements:button", "definition"), ("gui_elements:button", "read"),
        ("gui_elements:emoji-😀", "definition"), ("gui_elements:emoji-😀", "read"),
    }
    lines = main.decode("utf-8").splitlines()
    for anchor in anchors:
        assert anchor["element_uuid"] == identities[anchor["entity_ref"].removeprefix("gui_elements:")]
        source_range = anchor["range"]
        assert set(source_range) == {"start", "end"}
        line = lines[source_range["start"]["line"] - 1]
        assert source_range["start"]["column"] == 1
        assert source_range["end"]["line"] == source_range["start"]["line"]
        assert source_range["end"]["column"] == len(line.encode("utf-16-le")) // 2 + 1
        if anchor["role"] == "definition":
            assert anchor["entity_ref"].removeprefix("gui_elements:") in line
        else:
            assert "elements.get(target_id)" in line
