from pathlib import Path
import ast
import inspect
import re

import pytest

from utils import agent_instructions as instructions

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ("general", "gui_automation", "industrial", "uav",
            "ground_robotics", "screph_automate", "pyautogui")


def test_packaged_instruction_resolution_uses_only_resource_root(monkeypatch, tmp_path):
    monkeypatch.setattr(instructions, "get_resource_file", lambda *parts: tmp_path.joinpath("install", *parts))
    instructions.clear_agent_instructions_cache()
    try:
        expected = tmp_path / "install/assets/agent_instructions"
        assert instructions.get_agent_instructions_root() == expected
        assert instructions.resolve_agent_instructions_path("general", "en_US", project_target="screph_cv") == (
            expected / "AGENT_INSTRUCTIONS.general.en_US.md")
        # No source-checkout/old-prompt fallback when the packaged asset is missing.
        assert not instructions.resolve_agent_instructions_path("general", "en_US").exists()
    finally:
        instructions.clear_agent_instructions_cache()


@pytest.mark.build_tooling
@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("locale", instructions.AGENT_INSTRUCTIONS_LANGUAGES)
def test_selected_instructions_are_complete_bounded_and_packaged(profile, locale):
    from scripts.audit_build_artifacts import REQUIRED_MAIN_RUNTIME_PATHS
    mode = "gui_automation" if profile in {"screph_automate", "pyautogui"} else profile
    target = profile if profile in {"screph_automate", "pyautogui"} else "internal"
    path = instructions.resolve_agent_instructions_path(mode, locale, project_target=target)
    assert path.name == f"AGENT_INSTRUCTIONS.{profile}.{locale}.md"
    assert path.relative_to(ROOT).as_posix() in REQUIRED_MAIN_RUNTIME_PATHS
    data = path.read_bytes()
    assert 0 < len(data) <= 8 * 1024  # Bound the initial agent reading cost in every language.
    text = data.decode("utf-8").replace("\r\n", "\n")
    for contract in ("source_project_ref", "agent_document_projection", "description_human",
                     "cv_code_delivery_index", "cv_run_id", "screph.image-view.v1",
                     "ml_model_deployment_index", "python_environment_contract", "write_policy", "verification"):
        assert contract in text
    assert "ScrephData/automation_runtime/project" not in text
    assert "FAILSAFE = False" not in text
    if profile in {"screph_automate", "pyautogui"}:
        import automation_runtime
        examples = re.findall(r"```python\n(.*?)```", text, flags=re.S)
        assert examples
        for example in examples:
            tree = ast.parse(example)
            imports = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "automation_runtime":
                    assert {name.name for name in node.names} <= set(automation_runtime.__all__)
                    for name in node.names:
                        imports[name.asname or name.name] = getattr(automation_runtime, name.name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in imports:
                    inspect.signature(imports[node.func.id]).bind(
                        *node.args, **{kw.arg: kw.value for kw in node.keywords}
                    )
        assert "load_project_elements" in text and "GuiElement.area" in text
    if profile == "screph_automate":
        assert "threshold=threshold" in text and "get_am_parameters()" in text
    elif profile == "pyautogui":
        assert "pyautogui.FAILSAFE = True" in text and "script.runtime" in text


def test_resolution_rejects_unknown_language_and_cross_mode_target():
    with pytest.raises(ValueError, match="language"):
        instructions.agent_instructions_asset_name("general", "de_DE")
    with pytest.raises(ValueError, match="project_target"):
        instructions.agent_instructions_asset_name("uav", "en_US", project_target="pyautogui")


@pytest.mark.parametrize("locale", instructions.AGENT_INSTRUCTIONS_LANGUAGES)
@pytest.mark.parametrize("target", ["screph_automate", "pyautogui"])
def test_general_resolves_gui_consumer_guide(locale, target):
    assert instructions.agent_instructions_asset_name(
        "general", locale, project_target=target,
    ) == f"AGENT_INSTRUCTIONS.{target}.{locale}.md"
