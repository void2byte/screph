from __future__ import annotations

import ast
from pathlib import Path


_STEPS_ROOT = Path("screen_selector/cv/uav/steps")
_EXPORT_MODULES = (
    "export_base.py",
    "export_datasets.py",
    "export_geospatial.py",
    "export_payloads.py",
    "export_reports.py",
)


def _tree(name: str) -> ast.Module:
    path = _STEPS_ROOT / name
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _imports(name: str) -> set[str]:
    result: set[str] = set()
    for node in ast.walk(_tree(name)):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            result.add(node.module)
    return result


def test_uav_runtime_methods_do_not_own_export_steps() -> None:
    class_names = {
        node.name
        for node in _tree("methods.py").body
        if isinstance(node, ast.ClassDef)
    }

    assert not any(name.startswith("UavExport") for name in class_names)
    assert "UavEmitResultStep" not in class_names


def test_uav_export_modules_stay_inside_mode_and_headless_core_boundaries() -> None:
    forbidden_prefixes = (
        "screen_selector.capture",
        "screen_selector.cv.panel",
        "screen_selector.cv.result_store",
        "screen_selector.cv.temporal",
    )

    for module_name in _EXPORT_MODULES:
        imports = _imports(module_name)
        assert not any(
            imported.startswith(prefix)
            for imported in imports
            for prefix in forbidden_prefixes
        ), module_name
        assert not any(imported.startswith("PySide6") for imported in imports), module_name


def test_uav_export_facade_contains_no_implementation_classes() -> None:
    assert not any(
        isinstance(node, ast.ClassDef) for node in _tree("exports.py").body
    )


def test_uav_methods_facade_contains_no_implementation_classes() -> None:
    assert not any(
        isinstance(node, ast.ClassDef) for node in _tree("methods.py").body
    )


def test_uav_plan_preview_is_panel_and_temporal_infrastructure_free() -> None:
    path = Path("screen_selector/cv/uav/plan_preview.py")
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)
    assert not any(name.startswith("screen_selector.cv.temporal") for name in imports)
    assert not any(name.startswith("screen_selector.cv.result_store") for name in imports)
    assert not any(name.startswith("screen_selector.capture") for name in imports)
