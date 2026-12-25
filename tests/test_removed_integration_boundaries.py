from __future__ import annotations

from pathlib import Path

import pytest


def test_removed_automation_integrations_have_no_runtime_registry():
    removed_names = (
        "autohotkey",
        "clicker" + "mann",
        "robotframework_visual",
        "sikulix",
        "tagui",
        "uipath_cv",
    )
    extensions_root = Path("ide_interaction/extensions")
    assert not any(
        path.is_file() and path.suffix not in {".pyc", ".pyo"}
        for path in extensions_root.rglob("*")
    )
    assert not any(
        any(name in path.as_posix().casefold() for name in removed_names)
        for root in (Path("assets/agent_instructions"),)
        for path in root.rglob("*")
        if path.is_file()
    )
    assert not Path("ide_interaction/codegen/prompts").exists()


@pytest.mark.build_tooling
def test_removed_automation_integration_has_no_runtime_or_packaging_surface():
    removed_names = (
        "autohotkey_integration",
        "clicker" + "mann",
        "robotframework_visual_integration",
        "sikulix_integration",
        "tagui_integration",
        "uipath_cv_integration",
        "ide_interaction.extensions",
    )
    roots = (
        Path("assets"),
        Path("gui"),
        Path("ide_interaction"),
        Path("screen_selector"),
        Path("settings_modules"),
        Path("utils"),
        Path("i18n"),
    )
    textual_suffixes = {
        ".py",
        ".json",
        ".toml",
        ".md",
        ".txt",
        ".ts",
        ".yaml",
        ".yml",
    }
    for root in roots:
        for path in root.rglob("*"):
            if "__pycache__" in path.parts:
                continue
            if not path.is_file():
                continue
            assert not any(
                name in path.as_posix().casefold() for name in removed_names
            )
            if path.is_file() and path.suffix.casefold() in textual_suffixes:
                text = path.read_text(encoding="utf-8", errors="ignore").casefold()
                assert not any(name in text for name in removed_names)

    for path in (
        Path("pyproject.toml"),
        Path("scripts/hybrid_component_manifest.json"),
        Path("scripts/nuitka_build_manifest.json"),
        Path("nuitka-crash-report.xml"),
    ):
        text = path.read_text(encoding="utf-8", errors="ignore").casefold()
        assert not any(name in text for name in removed_names)
