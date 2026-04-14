from __future__ import annotations

from pathlib import Path

from .guide_config import BASE_GUIDE_NAME, is_clickermann_guide_path, resolve_selected_guide_paths
from .project_preprocessor import ensure_clickermann_project_prepared, is_clickermann_project
from .runner import ClickermannCodegenRunner


def create_code_interaction_backend(mode: str, settings_manager=None):
    # Clickermann поддерживается как runtime/codegen target, а не как selectable editor backend.
    return None


def get_code_mode_entries():
    return []


def get_additional_context_guide_paths(
    *,
    mode: str = "",
    settings_manager=None,
    preferred_guide_path=None,
    project_json_path=None,
    workspace=None,
):
    if preferred_guide_path is None:
        return []
    return resolve_selected_guide_paths(
        settings_manager=settings_manager,
        preferred_guide_path=Path(preferred_guide_path),
    )


def create_codegen_file_runner(
    parent=None,
    append_runtime_log=None,
    set_status=None,
    set_summary=None,
):
    return ClickermannCodegenRunner(
        parent,
        append_runtime_log=append_runtime_log,
        set_status=set_status,
        set_summary=set_summary,
    )


def get_codegen_target_profile(
    *,
    settings_manager=None,
    project_json_path=None,
    output_dir=None,
    project_dir=None,
    current_file=None,
    guide_paths=None,
):
    current = Path(current_file) if current_file is not None else None
    if current is not None and current.suffix.lower() == ".cms":
        return {
            "mode": "clickermann",
            "display_name": "Clickermann",
            "primary_filename": "main.cms",
            "preferred_suffix": ".cms",
            "code_fence": "clickermann",
        }

    for raw in list(guide_paths or []):
        try:
            if is_clickermann_guide_path(Path(raw)):
                return {
                    "mode": "clickermann",
                    "display_name": "Clickermann",
                    "primary_filename": "main.cms",
                    "preferred_suffix": ".cms",
                    "code_fence": "clickermann",
                }
        except Exception:
            continue

    for base in (project_dir, output_dir, (Path(project_json_path).parent if project_json_path else None)):
        if base is None:
            continue
        candidate = Path(base)
        if (candidate / "main.cms").exists():
            return {
                "mode": "clickermann",
                "display_name": "Clickermann",
                "primary_filename": "main.cms",
                "preferred_suffix": ".cms",
                "code_fence": "clickermann",
            }
        if (candidate / BASE_GUIDE_NAME).exists():
            return {
                "mode": "clickermann",
                "display_name": "Clickermann",
                "primary_filename": "main.cms",
                "preferred_suffix": ".cms",
                "code_fence": "clickermann",
            }
    return None


def prepare_codegen_project_context(
    *,
    settings_manager=None,
    project_json_path=None,
    output_dir=None,
    workspace=None,
    guide_path=None,
    mode="codegen",
):
    if project_json_path is None:
        return {}
    project_json = Path(project_json_path)
    root = Path(workspace) if workspace is not None else (Path(output_dir) if output_dir is not None else project_json.parent)
    guide = Path(guide_path) if guide_path is not None else None
    if not is_clickermann_project(
        project_json_path=project_json,
        workspace=root,
        guide_path=guide,
    ):
        return {}
    report = ensure_clickermann_project_prepared(
        project_json_path=project_json,
        workspace=root,
        guide_path=guide,
    )
    return {
        "project_json_path": report.get("project_json_path") or project_json,
        "output_dir": root,
        "report": report,
    }
