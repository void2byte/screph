from __future__ import annotations

import ast
from pathlib import Path

_PANEL_ROOT = Path("screen_selector/cv/panel")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    result: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            result.add(node.module)
    return result


def test_industrial_plan_diff_is_qt_free() -> None:
    imports = _imports(_PANEL_ROOT / "industrial_plan_diff.py")

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector") for name in imports)


def test_industrial_stored_run_loader_is_qt_and_panel_free() -> None:
    imports = _imports(Path("screen_selector/cv/industrial/stored_run_loader.py"))

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_industrial_promotion_audit_service_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/industrial/promotion_audit_service.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_industrial_promotion_audit_builder_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/industrial/promotion_audit_builder.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector") for name in imports)


def test_industrial_workspace_diagnostics_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/industrial/workspace_diagnostics.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_industrial_workspace_snapshot_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/industrial/workspace_snapshot.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_industrial_canonical_evidence_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/industrial/canonical_evidence.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_industrial_review_draft_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/industrial/review_draft.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_industrial_run_service_is_qt_and_panel_free() -> None:
    imports = _imports(Path("screen_selector/cv/industrial/run_service.py"))

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)
    assert not any(name.startswith("screen_selector.cv.temporal") for name in imports)
    assert not any(name.startswith("screen_selector.cv.result_store") for name in imports)


def test_industrial_canonical_apply_service_is_qt_and_panel_free() -> None:
    imports = _imports(
        Path("screen_selector/cv/industrial/canonical_apply_service.py")
    )

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)
    assert not any(name.startswith("screen_selector.cv.temporal") for name in imports)
    assert not any(name.startswith("screen_selector.cv.result_store") for name in imports)


def test_industrial_store_artifacts_stays_inside_mode_boundary() -> None:
    imports = _imports(Path("screen_selector/cv/industrial/store_artifacts.py"))

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)
    assert not any(name.startswith("screen_selector.cv.temporal") for name in imports)
    assert not any(name.startswith("screen_selector.cv.result_store") for name in imports)


def test_industrial_store_repositories_stay_mode_local() -> None:
    root = Path("screen_selector/cv/industrial")
    repositories = (
        "store.py", "store_contracts.py", "store_context.py",
        "store_helpers.py", "run_repository.py", "review_repository.py",
        "export_repository.py",
    )

    for name in repositories:
        path = root / name
        imports = _imports(path)
        assert not any(item.startswith("PySide6") for item in imports)
        assert not any(item.startswith("screen_selector.cv.panel") for item in imports)
        assert not any(item.startswith("screen_selector.cv.temporal") for item in imports)
        assert not any(
            item.startswith("screen_selector.cv.result_store") for item in imports
        )


def test_industrial_workspace_job_controller_has_no_protected_core_dependency() -> None:
    imports = _imports(_PANEL_ROOT / "industrial_workspace_jobs.py")

    assert not any(name.startswith("screen_selector.capture") for name in imports)
    assert not any(name.startswith("screen_selector.cv.temporal") for name in imports)
    assert not any(name.startswith("screen_selector.cv.result_store") for name in imports)
    assert not any(name.startswith("screen_selector.cv.methods.core") for name in imports)


def test_ground_robotics_store_artifacts_stays_inside_mode_boundary() -> None:
    imports = _imports(
        Path("screen_selector/cv/ground_robotics/store_artifacts.py")
    )

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)
    assert not any(name.startswith("screen_selector.cv.temporal") for name in imports)
    assert not any(name.startswith("screen_selector.cv.result_store") for name in imports)


def test_industrial_agent_workspace_context_is_pure_projection_code() -> None:
    path = Path("screen_selector/cv/industrial/agent_workspace_context.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector") for name in imports)


def test_industrial_evidence_artifacts_has_no_widget_or_panel_dependency() -> None:
    path = Path("screen_selector/cv/industrial/evidence_artifacts.py")
    imports = _imports(path)

    assert "PySide6.QtWidgets" not in imports
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_industrial_apply_presenter_has_no_store_or_mutation_dependency() -> None:
    imports = _imports(_PANEL_ROOT / "industrial_candidate_apply_presenter.py")

    forbidden = {
        "screen_selector.cv.candidate_to_markup",
        "screen_selector.cv.industrial.store",
        "screen_selector.selector.ui.canvas.controller",
    }
    assert imports.isdisjoint(forbidden)
    assert "PySide6.QtWidgets" not in imports


def test_industrial_workspace_presenter_has_no_store_or_mutation_dependency() -> None:
    path = Path("screen_selector/cv/panel/industrial_workspace_presenter.py")
    imports = _imports(path)

    assert "screen_selector.cv.industrial.store" not in imports
    assert "screen_selector.cv.candidate_to_markup" not in imports
    assert "screen_selector.cv.panel.industrial_workspace" not in imports
    assert "PySide6.QtWidgets" not in imports


def test_industrial_evidence_widgets_do_not_reach_back_into_workspace() -> None:
    imports = _imports(_PANEL_ROOT / "industrial_evidence_widgets.py")

    assert "screen_selector.cv.panel.industrial_workspace" not in imports
    assert "screen_selector.cv.industrial.store" not in imports
    assert "screen_selector.cv.candidate_to_markup" not in imports


def test_industrial_workspace_widgets_have_no_store_or_apply_dependency() -> None:
    imports = _imports(_PANEL_ROOT / "industrial_workspace_widgets.py")

    assert "screen_selector.cv.industrial.store" not in imports
    assert "screen_selector.cv.candidate_to_markup" not in imports
    assert "screen_selector.cv.panel.industrial_workspace" not in imports


def test_ground_robotics_artifact_facade_and_modules_stay_bounded() -> None:
    root = Path("screen_selector/cv/ground_robotics")
    limits = {
        "store_artifacts.py": 150,
        "artifact_io.py": 150,
        "trajectory_codecs.py": 200,
        "map_pointcloud_codecs.py": 150,
        "metrics_report.py": 250,
        "export_projection.py": 500,
    }

    for name, maximum in limits.items():
        line_count = len((root / name).read_text(encoding="utf-8").splitlines())
        assert line_count <= maximum, f"{name} grew to {line_count} lines"


def test_ground_robotics_store_repositories_stay_mode_local_and_bounded() -> None:
    root = Path("screen_selector/cv/ground_robotics")
    limits = {
        "store.py": 450,
        "store_contracts.py": 80,
        "store_helpers.py": 300,
        "persistence_repository.py": 350,
        "export_repository.py": 600,
        "review_repository.py": 200,
    }

    for name, maximum in limits.items():
        path = root / name
        imports = _imports(path)
        assert not any(item.startswith("PySide6") for item in imports)
        assert not any(item.startswith("screen_selector.cv.panel") for item in imports)
        assert not any(item.startswith("screen_selector.cv.temporal") for item in imports)
        assert not any(
            item.startswith("screen_selector.cv.result_store") for item in imports
        )
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= maximum, f"{name} grew to {line_count} lines"


def test_uav_workspace_presenter_has_no_store_or_mutation_dependency() -> None:
    path = Path("screen_selector/cv/panel/uav_workspace_presenter.py")
    imports = _imports(path)

    assert "screen_selector.cv.uav.store" not in imports
    assert "screen_selector.cv.candidate_to_markup" not in imports
    assert "screen_selector.cv.panel.uav_workspace" not in imports
    assert "PySide6.QtWidgets" not in imports


def test_uav_stored_run_loader_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/uav/stored_run_loader.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_uav_canonical_evidence_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/uav/canonical_evidence.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_ground_robotics_workspace_presenter_has_no_store_dependency() -> None:
    path = Path("screen_selector/cv/panel/ground_robotics_workspace_presenter.py")
    imports = _imports(path)

    assert "screen_selector.cv.ground_robotics.store" not in imports
    assert "screen_selector.cv.candidate_to_markup" not in imports
    assert "screen_selector.cv.panel.ground_robotics_workspace" not in imports
    assert "PySide6.QtWidgets" not in imports


def test_ground_robotics_workspace_snapshot_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/ground_robotics/workspace_snapshot.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)


def test_gui_automation_workspace_presenter_has_no_store_dependency() -> None:
    path = Path("screen_selector/cv/panel/gui_automation_workspace_presenter.py")
    imports = _imports(path)

    assert "screen_selector.cv.mode_markup_store" not in imports
    assert "screen_selector.cv.candidate_to_markup" not in imports
    assert "screen_selector.cv.panel.gui_automation_workspace" not in imports
    assert "PySide6.QtWidgets" not in imports


def test_gui_automation_workspace_snapshot_is_qt_and_panel_free() -> None:
    path = Path("screen_selector/cv/gui_automation_workspace_snapshot.py")
    imports = _imports(path)

    assert not any(name.startswith("PySide6") for name in imports)
    assert not any(name.startswith("screen_selector.cv.panel") for name in imports)
