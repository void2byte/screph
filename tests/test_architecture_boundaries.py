from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys

import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.image_mode_policy import image_method_modes
from screen_selector.cv.methods.composition import build_general_method_registry
from screen_selector.cv.methods.core.base import BaseCVMethod
from screen_selector.cv.methods.core.registry import (
    MethodRegistrationError,
    MethodRegistry,
)

ROOT = Path(__file__).resolve().parents[1]


def _python_files(relative: str) -> list[Path]:
    return sorted((ROOT / relative).rglob("*.py"))


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    result: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            result.add(node.module)
    return result


def test_lazy_internal_exports_have_static_nuitka_import_edges() -> None:
    expected_imports = {
        "automation_runtime/__init__.py": {
            "automation_runtime.manager_gui.gui_automation.utils",
        },
        "automation_runtime/manager_gui/gui_automation/__init__.py": {
            "automation_runtime.manager_gui.gui_automation.utils",
        },
        "automation_runtime/manager_gui/automation_manager/main.py": {
            "automation_runtime.manager_gui.automation_manager.config",
            "automation_runtime.manager_gui.automation_manager.window",
        },
        "ide_interaction/codegen/gui_entry.py": {
            "gui.theme",
        },
        "voice_control/utils/__init__.py": {
            "voice_control.utils.config_helper",
            "voice_control.utils.openai_speech",
        },
    }

    for relative_path, required_modules in expected_imports.items():
        imports = _imports(ROOT / relative_path)
        assert required_modules <= imports, relative_path


def test_ui_common_is_a_feature_neutral_qt_leaf() -> None:
    forbidden = {
        "ai_agent",
        "gui",
        "llm",
        "screen_selector",
        "settings_modules",
        "voice_control",
    }
    violations: list[str] = []
    for path in _python_files("ui_common"):
        for imported in _imports(path):
            if imported.split(".", 1)[0] in forbidden:
                violations.append(f"{path.relative_to(ROOT)} -> {imported}")
    assert not violations, "ui_common must stay feature-neutral:\n" + "\n".join(
        violations
    )


def test_llm_core_has_no_qt_or_desktop_feature_imports() -> None:
    forbidden_roots = {"PySide6", "gui", "screen_selector"}
    violations: list[str] = []
    for path in _python_files("llm/core"):
        for imported in _imports(path):
            if imported.split(".", 1)[0] in forbidden_roots:
                violations.append(f"{path.relative_to(ROOT)} -> {imported}")
    assert not violations, "llm/core boundary violations:\n" + "\n".join(violations)


def test_method_graph_headless_import_defers_qt_widget_editor_surface() -> None:
    script = """
import sys
import screen_selector.cv.pipeline.method_graph_ui.compiler
import screen_selector.cv.pipeline.method_graph_ui as package

assert "PySide6.QtWidgets" not in sys.modules
ui_module_prefixes = (
    "screen_selector.cv.pipeline.method_graph_ui.comment_frame_dialog",
    "screen_selector.cv.pipeline.method_graph_ui.edge_items",
    "screen_selector.cv.pipeline.method_graph_ui.host_widget",
    "screen_selector.cv.pipeline.method_graph_ui.method_graph_view",
    "screen_selector.cv.pipeline.method_graph_ui.navigation_view",
    "screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog",
    "screen_selector.cv.pipeline.method_graph_ui.payload_browser",
    "screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog",
    "screen_selector.cv.pipeline.method_graph_ui.snippet_dialog",
    "screen_selector.cv.pipeline.method_graph_ui.workspace",
)
assert not [
    name for name in sys.modules
    if name.startswith(ui_module_prefixes)
]
assert len(package._LAZY_QT_WIDGET_EXPORTS) == 10
assert set(package._LAZY_QT_WIDGET_EXPORTS) <= set(package.__all__)

try:
    getattr(package, "MissingMethodGraphExport")
except AttributeError:
    pass
else:
    raise AssertionError("unknown package attributes must raise AttributeError")

from screen_selector.cv.pipeline.method_graph_ui import (
    AdvancedCVMethodFlowHost,
    AdvancedGraphEditorHost,
    AdvancedPipelineWorkspace,
    CVMethodFlowWorkspace,
)
from screen_selector.cv.pipeline.method_graph_ui.host_widget import (
    AdvancedCVMethodFlowHost as DirectHost,
)
from screen_selector.cv.pipeline.method_graph_ui.workspace import (
    CVMethodFlowWorkspace as DirectWorkspace,
)

assert AdvancedCVMethodFlowHost is DirectHost
assert AdvancedGraphEditorHost is DirectHost
assert AdvancedPipelineWorkspace is DirectWorkspace
assert CVMethodFlowWorkspace is DirectWorkspace
assert package.AdvancedCVMethodFlowHost is DirectHost
for export_name in package._LAZY_QT_WIDGET_EXPORTS:
    assert getattr(package, export_name) is getattr(package, export_name)
assert "screen_selector.cv.pipeline.method_graph_ui.host_widget" in sys.modules
assert "screen_selector.cv.pipeline.method_graph_ui.method_graph_view" in sys.modules
assert "screen_selector.cv.pipeline.method_graph_ui.workspace" in sys.modules
assert "PySide6.QtWidgets" in sys.modules
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr


def test_selector_does_not_import_assistant_ui_implementation() -> None:
    violations: list[str] = []
    for path in _python_files("screen_selector"):
        for imported in _imports(path):
            if imported == "ai_agent.ui" or imported.startswith("ai_agent.ui."):
                violations.append(f"{path.relative_to(ROOT)} -> {imported}")
    assert not violations, "Selector must use AgentUiHooks:\n" + "\n".join(
        violations
    )


def test_every_process_that_opens_the_selector_composes_agent_surfaces() -> None:
    """The window installs its agent indicator through hooks, with no fallback."""
    for relative in (
        "gui/app.py",
        "screen_selector/selector/app.py",
        "screen_selector/tray/app.py",
        "scripts/test_load_project.py",
        "scripts/test_magnifier_updates.py",
    ):
        tree = ast.parse((ROOT / relative).read_text(encoding="utf-8-sig"))
        calls = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert "configure_builtin_agent_ui" in calls, relative


def test_cv_registry_core_does_not_compose_method_packs() -> None:
    imports = _imports(ROOT / "screen_selector/cv/methods/core/registry.py")
    forbidden_fragments = (".industrial", ".uav", ".methods.composition")
    assert not [
        imported
        for imported in imports
        if any(fragment in imported for fragment in forbidden_fragments)
    ]


def test_cv_draft_relationship_stays_domain_workflow_neutral() -> None:
    path = (
        ROOT
        / "screen_selector/cv/pipeline/method_graph_ui/relationship.py"
    )
    imports = _imports(path)
    forbidden_import_fragments = (
        ".industrial",
        ".uav",
        ".ground_robotics",
        ".mode_packs",
    )
    assert not [
        imported
        for imported in imports
        if any(
            fragment in imported
            for fragment in forbidden_import_fragments
        )
    ]
    source = path.read_text(encoding="utf-8").lower()
    forbidden_workflow_terms = (
        "mission",
        "live_control",
        "world_map",
        "mes_contract",
        "ros_bridge",
    )
    assert not [
        term for term in forbidden_workflow_terms if term in source
    ]


def test_common_pipeline_editor_does_not_select_mode_pack_defaults() -> None:
    source = (
        ROOT / "screen_selector/cv/pipeline/ui/editor_widget.py"
    ).read_text(encoding="utf-8").lower()

    assert "industrial" not in source
    assert "threshold_mask" not in source
    assert "find_contours" not in source


def test_common_linear_compiler_stays_domain_and_graph_neutral() -> None:
    path = ROOT / "screen_selector/cv/pipeline/compiler.py"
    imports = _imports(path)

    assert not [
        imported
        for imported in imports
        if any(
            fragment in imported
            for fragment in (
                ".industrial",
                ".uav",
                ".ground_robotics",
                ".method_graph_ui",
            )
        )
    ]
    source = path.read_text(encoding="utf-8").lower()
    assert "measure_contour" not in source
    assert "check_tolerance" not in source
    assert "flight" not in source
    assert "mission" not in source
    assert "ros_" not in source


def test_common_result_binding_stays_domain_and_ui_neutral() -> None:
    path = ROOT / "screen_selector/cv/pipeline/result_binding.py"
    imports = _imports(path)

    assert not [
        imported
        for imported in imports
        if any(
            fragment in imported
            for fragment in (
                ".industrial",
                ".uav",
                ".ground_robotics",
                ".method_graph_ui",
                ".panel",
                ".result_store",
            )
        )
    ]
    source = path.read_text(encoding="utf-8").lower()
    assert "mission" not in source
    assert "live_control" not in source
    assert "mes_" not in source
    assert "ros_" not in source


def test_named_pipeline_repository_stays_narrow_and_domain_neutral() -> None:
    path = ROOT / "screen_selector/cv/pipeline/artifact_repository.py"
    imports = _imports(path)

    assert not [
        imported
        for imported in imports
        if any(
            fragment in imported
            for fragment in (
                ".industrial",
                ".uav",
                ".ground_robotics",
                ".method_graph_ui",
            )
        )
    ]
    source = path.read_text(encoding="utf-8").lower()
    assert "artifact_ref" not in source
    assert "execution_family" not in source


def test_general_registry_shares_image_operations_but_no_domain_methods() -> None:
    registry = build_general_method_registry()
    general_names = {method.name for method in registry.get_all_methods()}
    assert "Edges" in general_names
    for mode in (AppMode.INDUSTRIAL, AppMode.UAV):
        projected = registry.get_all_methods(cv_mode=mode.value)
        # Exactly the operations that the image mode policy shares, plus Depth:
        # a physical scene operation whose modes its own registration declares.
        assert {method.name for method in projected} == {"Depth"} | {
            name for name in general_names if mode in image_method_modes(name)
        }
        assert "Edges" in {method.name for method in projected}
        assert not [
            type(method).__module__
            for method in projected
            if {"industrial", "uav"}.intersection(type(method).__module__.split("."))
        ]


def test_cv_registry_helper_consumers_declare_catalog_mode() -> None:
    helper_names = {
        "get_method",
        "get_method_by_step_type",
        "get_all_methods",
        "get_all_descriptors",
    }
    violations: list[str] = []
    roots = (
        ROOT / "screen_selector" / "cv",
        ROOT / "ai_agent" / "adapters",
    )
    registry_path = (
        ROOT / "screen_selector" / "cv" / "methods" / "core" / "registry.py"
    )
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            if path == registry_path:
                continue
            tree = ast.parse(
                path.read_text(encoding="utf-8-sig"),
                filename=str(path),
            )
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if not isinstance(node.func, ast.Name):
                    continue
                if node.func.id not in helper_names:
                    continue
                if any(keyword.arg == "cv_mode" for keyword in node.keywords):
                    continue
                violations.append(
                    f"{path.relative_to(ROOT)}:{node.lineno} {node.func.id}"
                )

    assert not violations, (
        "CV registry helper calls must declare cv_mode explicitly:\n"
        + "\n".join(violations)
    )


class _ValidMethod(BaseCVMethod):
    name = "Architecture-Test"
    display_name = "Architecture Test"

    def process(
        self, image, params, *, context=None
    ):  # pragma: no cover - contract stub
        return image


class _BrokenSchemaMethod(_ValidMethod):
    name = "Architecture-Broken-Schema"
    step_type = "architecture_broken"

    def get_step_definition(self):
        raise ValueError("broken schema")


def test_registry_rejects_duplicate_methods_explicitly() -> None:
    registry = MethodRegistry()
    registry.register(_ValidMethod())
    with pytest.raises(MethodRegistrationError, match="Duplicate CV method name"):
        registry.register(_ValidMethod())


def test_registry_failed_multi_mode_registration_is_atomic() -> None:
    registry = MethodRegistry()
    registry.register(_ValidMethod(), modes=("industrial",))
    general_token_before = registry.cache_token(cv_mode="general")

    with pytest.raises(MethodRegistrationError, match="Duplicate CV method name"):
        registry.register(
            _ValidMethod(),
            modes=("general", "industrial"),
        )

    assert registry.get_method(
        "Architecture-Test",
        cv_mode="general",
    ) is None
    assert registry.cache_token(cv_mode="general") == general_token_before


def test_registry_rejects_broken_schema_explicitly() -> None:
    registry = MethodRegistry()
    with pytest.raises(MethodRegistrationError, match="broken schema"):
        registry.register(_BrokenSchemaMethod())


def test_deprecated_shared_ui_modules_are_only_reexport_shims() -> None:
    assets = (ROOT / "gui/assets.py").read_text(encoding="utf-8")
    scroll = (ROOT / "screen_selector/shared/scroll_area.py").read_text(
        encoding="utf-8"
    )
    assert "from ui_common.assets import" in assets
    assert "from ui_common.scroll_area import" in scroll
    assert not list((ROOT / "llm/core").glob("*settings_tab.py"))
    assert not (ROOT / "llm/core/llm_test_window.py").exists()


def test_corrupt_root_and_duplicate_library_artifacts_are_absent() -> None:
    forbidden = (
        ROOT / "main_window_setup_head.py",
        ROOT / "old_main_window_setup.py",
        ROOT / "old_magnifier.py",
        ROOT
        / "automation_runtime/manager_gui/gui_automation/InputEmulationLibrary_qt_dll_backup",
    )

    assert not [str(path.relative_to(ROOT)) for path in forbidden if path.exists()]
