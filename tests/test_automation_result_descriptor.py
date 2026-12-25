"""The automation library opens a saved result through the descriptor in its root."""

from __future__ import annotations

import json
from pathlib import Path
import runpy
import shutil
import sys
from types import SimpleNamespace

import pytest

from automation_runtime import (
    load_project_elements, open_project_window_binding, read_gui_project_document, validate_project,
)
from automation_runtime.manager_gui.gui_automation.project_validation import (
    GuiProjectValidationError, script_project_files,
)

FIXTURE = Path(__file__).resolve().parents[1] / "application_test_lab/fixtures/canvas_project/project"


@pytest.fixture
def result(tmp_path):
    root = tmp_path / "result"
    shutil.copytree(FIXTURE, root)
    return SimpleNamespace(root=root, descriptor=root / "canvas_tutorial.json",
                           canonical=root / "SCREPH_SOURCE_PROJECT" / "canvas_tutorial.json")


def _screen_region(path):
    """Give the project a region target: it needs neither a live window nor a monitor."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    size = payload["capture_context"]["raw_size_px"]
    payload["capture_context"]["capture_target"] = {
        "kind": "region", "coordinate_space": "screen_physical_px",
        "rect": {"x": -300, "y": 40, "w": size["w"], "h": size["h"]},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_descriptor_reads_and_validates_as_its_canonical_project(result):
    document = read_gui_project_document(result.descriptor)
    assert document.path == result.canonical.resolve()
    assert document.sha256 == read_gui_project_document(result.canonical).sha256
    assert validate_project(str(result.descriptor)) == (True, [])


def test_elements_and_templates_come_from_the_source_folder(result):
    _screen_region(result.canonical)
    with open_project_window_binding(result.descriptor) as binding:
        loaded = load_project_elements(result.descriptor, window_binding=binding)
    direct = load_project_elements(result.canonical)
    assert loaded and [item.area for item in loaded] == [item.area for item in direct]
    for element in loaded:
        for asset in element.template_assets:
            assert result.canonical.parent.resolve() in asset.resolved_path.parents


def test_project_cv_accepts_the_descriptor(result):
    from automation_runtime.project_cv import _canonical_project

    path, payload, digest = _canonical_project(result.descriptor)
    assert path == result.canonical.resolve() and payload["json_role"] == "canonical_project"
    assert digest == read_gui_project_document(result.canonical).sha256


@pytest.mark.parametrize("change,message", [
    ({"source_project_ref": "../outside.json"}, "source_project_ref"),
    ({"source_project_ref": "SCREPH_SOURCE_PROJECT/missing.json"}, "missing.json"),
    ({"schema_version": "9.0.0"}, "descriptor"),
])
def test_unusable_descriptor_is_reported_as_a_project_error(result, change, message):
    payload = json.loads(result.descriptor.read_text(encoding="utf-8"))
    payload.update(change)
    result.descriptor.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(GuiProjectValidationError, match=message):
        read_gui_project_document(result.descriptor)
    ok, errors = validate_project(str(result.descriptor))
    assert not ok and message in errors[0]


def test_generated_root_script_runs_from_the_result_folder(result, monkeypatch):
    """The generated program itself, with only the click replaced."""
    import automation_runtime
    from screen_selector.selector.application import project_script_service

    _screen_region(result.canonical)
    rows = json.loads(result.canonical.read_text(encoding="utf-8"))["gui_elements"]
    elements = [SimpleNamespace(id=str(row["id"]), name=str(row["display_id"]), geometry_v1=object())
                for row in rows]
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(
        selection_manager=SimpleNamespace(get_all_elements_flat=lambda: elements)))
    monkeypatch.setattr(project_script_service, "_include_cv_functions", lambda *_a, **_k: {})
    assert project_script_service.generate_project_main_py(
        handler, str(result.canonical.parent), "canvas_tutorial", "en_US")
    script = shutil.copy2(result.canonical.parent / "main.py", result.root / "main.py")
    clicked = []
    monkeypatch.setattr(automation_runtime, "click_in_area", clicked.append, raising=False)
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    monkeypatch.setattr(sys, "argv", [str(script)])
    runpy.run_path(str(script), run_name="__main__")
    assert clicked == [item.area for item in load_project_elements(result.canonical)]


def test_script_project_is_chosen_by_its_role_not_by_file_order(result):
    script = result.root / "main.py"
    script.write_text("", encoding="utf-8")
    assert script_project_files(script) == (result.descriptor,)  # not .screph-result.json, cv_delivery.json
    inner = result.canonical.parent / "main.py"
    inner.write_text("", encoding="utf-8")
    assert script_project_files(inner) == (result.canonical,)
    (result.root / "broken.json").write_text("{", encoding="utf-8")
    assert script_project_files(script) == (result.descriptor,)
    assert script_project_files(result.descriptor) == (result.descriptor,)
    assert script_project_files(result.root / "cv_methods" / "main.py") == ()


def test_manager_button_validates_the_project_of_the_script(result, monkeypatch):
    from automation_runtime.manager_gui.automation_manager import window as module

    script = result.root / "main.py"
    script.write_text("", encoding="utf-8")
    lines, shown = [], []
    monkeypatch.setattr(module, "notifications", SimpleNamespace(
        information=lambda *args: shown.append(("ok", args[-1])),
        warning=lambda *args: shown.append(("errors", args[-1]))))
    manager = SimpleNamespace(
        script_path_edit=SimpleNamespace(text=lambda: str(script)),
        log_panel=SimpleNamespace(log=lines.append), tr=lambda text: text)
    module.AutomationManagerWindow._on_validate_clicked(manager)
    assert [kind for kind, _text in shown] == ["ok"], lines
    assert any("canvas_tutorial.json" in line for line in lines)
