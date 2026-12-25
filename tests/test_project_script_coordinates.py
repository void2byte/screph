from ui_common import notifications

import ast
import json
import re
from types import SimpleNamespace

import pytest
from screen_selector.selector.domain.models import ScreenElement

from screen_selector.selector.application import project_script_service


def _handler():
    element = ScreenElement(10, 20, 40, 60, id="button", name="Save")
    selection_manager = SimpleNamespace(
        get_all_elements_flat=lambda: [element],
    )
    return SimpleNamespace(
        main_window_ref=SimpleNamespace(selection_manager=selection_manager)
    )


def _write_project(project_dir, project_name):
    payload = {
        "project_info": {"project_id": "00000000-0000-0000-0000-000000000001"},
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "capture_context": {
            "raw_size_px": {"w": 100, "h": 100},
            "capture_target": {
                "kind": "region",
                "coordinate_space": "screen_physical_px",
                "rect": {"x": -200, "y": 50, "w": 200, "h": 200},
            },
        },
        "gui_elements": [
            {
                "id": "button",
                "display_id": "1",
                "description_human": "Save",
                "bounding_box": {
                    "x1": 10,
                    "y1": 20,
                    "width": 30,
                    "height": 40,
                },
                "image_series": [],
            }
        ],
    }
    (project_dir / f"{project_name}.json").write_text(
        json.dumps(payload),
        encoding="utf-8",
    )


def test_generated_python_scripts_project_coordinates_at_runtime(tmp_path):
    project_name = "demo"
    _write_project(tmp_path, project_name)

    pyautogui_path = project_script_service.generate_pyautogui_main_py(
        _handler(),
        str(tmp_path),
        project_name,
        "en_US",
    )
    pyautogui_text = (tmp_path / "main.py").read_text(encoding="utf-8")

    assert pyautogui_path
    assert "load_project_elements(PROJECT_PATH, window_binding=window_binding)" in pyautogui_text
    assert "with open_project_window_binding(PROJECT_PATH) as window_binding:" in pyautogui_text
    assert "click_in_area(*element.area)" in pyautogui_text
    assert "click_in_area(10, 20, 30, 40)" not in pyautogui_text

    runtime_path = project_script_service.generate_project_main_py(
        _handler(),
        str(tmp_path),
        project_name,
        "en_US",
    )
    runtime_text = (tmp_path / "main.py").read_text(encoding="utf-8")

    assert runtime_path
    assert "load_project_elements(PROJECT_PATH, window_binding=window_binding)" in runtime_text
    assert "with open_project_window_binding(PROJECT_PATH) as window_binding:" in runtime_text
    assert "click_in_area(element.area)" in runtime_text
    assert "click_in_area((10, 20, 30, 40))" not in runtime_text


@pytest.mark.parametrize("target", ["screph_automate", "pyautogui"])
def test_general_consumer_publishes_real_gui_script_and_guide(tmp_path, target):
    from dataclasses import replace
    from screen_selector.selector.application.save_profile_service import (
        get_default_save_profile, get_save_strategy_for_profile,
    )
    from screen_selector.selector.persistence.save_strategies import SaveContext
    from utils.agent_instructions import resolve_agent_instructions_path

    _write_project(tmp_path, "demo")
    handler = _handler()
    handler._copy_guide = project_script_service.copy_guide
    handler._generate_project_main_py = lambda *args: project_script_service.generate_project_main_py(handler, *args)
    handler._generate_pyautogui_main_py = lambda *args: project_script_service.generate_pyautogui_main_py(handler, *args)
    profile = get_default_save_profile()
    profile = replace(profile, project_target_by_mode={**profile.project_target_by_mode, "general": target})
    strategy = get_save_strategy_for_profile(profile, program_mode="general")
    guide = resolve_agent_instructions_path("general", "ru_RU", project_target=target)
    assert strategy.prepare_project(SaveContext(
        project_dir=str(tmp_path), project_name="demo", json_path=str(tmp_path / "demo.json"),
        elements=handler.main_window_ref.selection_manager.get_all_elements_flat(),
        agent_guide_path=str(guide), language_code="ru_RU",
    ), handler)
    assert (tmp_path / "AGENT_INSTRUCTIONS.md").read_bytes() == guide.read_bytes()
    script = (tmp_path / "main.py").read_text("utf-8")
    ast.parse(script)
    assert "with open_project_window_binding(PROJECT_PATH)" in script
    if target == "pyautogui":
        assert "pyautogui.click" in script
    else:
        assert "from automation_runtime import click_in_area" in script
        assert "click_in_area(element.area)" in script


@pytest.mark.parametrize(
    ("language_code", "expected_text"),
    (
        ("ru_RU", "Запуск автоматизации..."),
        ("en_US", "Starting automation..."),
        ("zh_CN", "开始自动化..."),
    ),
)
def test_generated_main_scripts_use_the_selected_language(
    tmp_path,
    language_code,
    expected_text,
):
    project_name = "demo"
    _write_project(tmp_path, project_name)

    for generator in (
        project_script_service.generate_pyautogui_main_py,
        project_script_service.generate_project_main_py,
    ):
        generated_path = generator(
            _handler(),
            str(tmp_path),
            project_name,
            language_code,
        )
        text = (tmp_path / "main.py").read_text(encoding="utf-8")

        assert generated_path
        assert expected_text in text
        ast.parse(text)
        if language_code != "ru_RU":
            assert re.search(r"[А-Яа-яЁё]", text) is None


def test_copy_agent_guide_uses_stable_name_and_preserves_unowned_guides(
    tmp_path,
):
    source = tmp_path / "AGENT_INSTRUCTIONS.general.en_US.md"
    source.write_text("# General guide\n", encoding="utf-8")
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    legacy = project_dir / "LLM_PYAUTOGUI_GUIDE.md"
    legacy.write_text("old", encoding="utf-8")

    project_script_service.copy_guide(
        str(project_dir),
        str(source),
        "AGENT_INSTRUCTIONS.md",
    )

    assert (project_dir / "AGENT_INSTRUCTIONS.md").read_text(
        encoding="utf-8"
    ) == "# General guide\n"
    # A historical filename does not establish generated-file ownership.
    assert legacy.read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize(
    ("language_code", "expected_text"),
    (
        ("ru_RU", "Автоматизация успешно завершена."),
        ("en_US", "Automation completed successfully."),
        ("zh_CN", "自动化已成功完成。"),
    ),
)
def test_standalone_export_loads_projected_project_coordinates(
    monkeypatch,
    tmp_path,
    language_code,
    expected_text,
):
    project_name = "demo"
    _write_project(tmp_path, project_name)
    project_path = tmp_path / f"{project_name}.json"
    export_path = tmp_path / "exported.py"
    handler = _handler()
    handler.last_exported_script_path = None
    handler.main_window_ref.canvas_controller = SimpleNamespace(
        current_project_file_path=str(project_path),
    )
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile

    handler.main_window_ref.canvas_controller.data_manager = SimpleNamespace(
        current_project_id="00000000-0000-0000-0000-000000000001",
        cv_delivery_state=SimpleNamespace(profile=CVDeliveryProfile()),
    )
    handler.main_window_ref.translation_manager = SimpleNamespace(
        get_current_language=lambda: language_code,
    )
    handler.main_window_ref.update_status_bar = lambda _message: None
    monkeypatch.setattr(
        project_script_service.QFileDialog,
        "getSaveFileName",
        lambda *_args, **_kwargs: (str(export_path), "Python Files (*.py)"),
    )
    monkeypatch.setattr(
        notifications,
        "information",
        lambda *_args, **_kwargs: None,
    )

    project_script_service.export_to_script(handler, str(tmp_path))
    text = export_path.read_text(encoding="utf-8")

    assert "load_project_elements(PROJECT_PATH, window_binding=window_binding)" in text
    assert "with open_project_window_binding(PROJECT_PATH) as window_binding:" in text
    assert "click_in_area(element.area)" in text
    assert "click_in_area((10, 20, 30, 40))" not in text
    assert expected_text in text
    ast.parse(text)
    if language_code != "ru_RU":
        assert re.search(r"[А-Яа-яЁё]", text) is None
