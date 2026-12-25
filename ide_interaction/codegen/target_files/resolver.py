from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional
from screph_process.messages import translate


@dataclass(frozen=True)
class CodegenTargetProfile:
    mode: str = "python"
    display_name: str = "Python"
    primary_filename: str = "main.py"
    preferred_suffix: str = ".py"
    code_fence: str = "python"
    write_allow_patterns: tuple[str, ...] = (
        "main.py",
        "src/**",
        "tests/**",
        "docs/**",
        "assets/**",
        "scripts/**",
        "README*",
        ".gitignore",
        "pyproject.toml",
        "requirements*.txt",
    )


DEFAULT_TARGET_PROFILE = CodegenTargetProfile()
COMMON_TARGET_FILENAMES = ("main.py", "code.py")
def resolve_codegen_project_dir(
    *,
    project_json_path: Optional[Path],
    output_dir: Optional[Path],
    project_name: str = "",
) -> Optional[Path]:
    if project_json_path is None or output_dir is None:
        return None

    try:
        write_root_resolved = output_dir.resolve()
    except Exception:
        write_root_resolved = output_dir

    try:
        project_json_resolved = project_json_path.resolve()
    except Exception:
        project_json_resolved = project_json_path

    default_name = str(project_json_path.stem or "project").strip() or "project"
    target_name = str(project_name or "").strip() or default_name

    try:
        same_dir = (write_root_resolved / project_json_path.name).resolve() == project_json_resolved
    except Exception:
        same_dir = False

    if same_dir:
        return write_root_resolved
    return (write_root_resolved / target_name).resolve()


def resolve_codegen_target_profile(
    *,
    settings_manager: Optional[Any] = None,
    project_json_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    project_dir: Optional[Path] = None,
    current_file: Optional[Path] = None,
    guide_paths: Optional[Iterable[Path]] = None,
) -> CodegenTargetProfile:
    if project_json_path is not None and output_dir is not None:
        from ros_integration.code_target import saved_ros_code_target
        from screen_selector.selector.persistence.project_location import resolve_project_location
        canonical = resolve_project_location(project_json_path).canonical_path
        target = saved_ros_code_target(canonical, output_dir)
        if target is not None:
            return CodegenTargetProfile(
                mode="ros2", display_name="ROS 2", primary_filename=target["primary_file"],
                write_allow_patterns=("src/**", "tests/**", "docs/**", "scripts/**", "README*", ".gitignore"),
            )
    if project_json_path is not None and Path(project_json_path).is_file():
        import json
        from ide_interaction.agent_handoff_v2.adapters.bundle_io import _read_bounded_regular
        from screen_selector.selector.persistence.project_location import resolve_project_location
        canonical = resolve_project_location(project_json_path).canonical_path
        payload = json.loads(_read_bounded_regular(canonical, limit=64 * 1024 * 1024, label="Code target source"))
        selected = payload.get("save_profile", {}).get("target_id")
        if selected == "ros2":
            transport_path = canonical.parent / "transport.json"
            if output_dir is not None and transport_path.is_file():
                from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
                transport, task, _paths = load_and_validate_delivery_bundle(
                    transport_path=transport_path, workspace=Path(output_dir))
                from ide_interaction.agent_handoff_v2.project_files import resolve_transport_project_ref
                if (resolve_transport_project_ref(transport_path, transport, transport["documents"]["canonical_ref"]) != canonical.resolve()
                        or task.target["target_id"] != "ros2"):
                    raise ValueError("ROS target snapshot does not belong to this handoff")
                return CodegenTargetProfile(mode="ros2", display_name="ROS 2", primary_filename=task.target["primary_file"])
            raise ValueError("ROS target has no verified saved output or authoring intent; save before handoff")
        if selected == "internal":
            return CodegenTargetProfile(mode="generic", display_name=translate(
                "CodeIntegrationMessages",
                "Общий проект",
            ), code_fence="auto")
    _ = (
        settings_manager,
        project_json_path,
        output_dir,
        project_dir,
        current_file,
        guide_paths,
    )
    return DEFAULT_TARGET_PROFILE


def resolve_codegen_primary_target_path(
    *,
    settings_manager: Optional[Any] = None,
    project_json_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    project_dir: Optional[Path] = None,
    current_file: Optional[Path] = None,
    guide_paths: Optional[Iterable[Path]] = None,
    project_name: str = "",
) -> Optional[Path]:
    resolved_project_dir = project_dir or resolve_codegen_project_dir(
        project_json_path=project_json_path,
        output_dir=output_dir,
        project_name=project_name,
    )
    if resolved_project_dir is None:
        return None

    profile = resolve_codegen_target_profile(
        settings_manager=settings_manager,
        project_json_path=project_json_path,
        output_dir=output_dir,
        project_dir=resolved_project_dir,
        current_file=current_file,
        guide_paths=guide_paths,
    )
    return resolved_project_dir / profile.primary_filename


def iter_codegen_target_candidates(
    *,
    settings_manager: Optional[Any] = None,
    project_json_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    project_dir: Optional[Path] = None,
    current_file: Optional[Path] = None,
    guide_paths: Optional[Iterable[Path]] = None,
    project_name: str = "",
) -> list[Path]:
    resolved_project_dir = project_dir or resolve_codegen_project_dir(
        project_json_path=project_json_path,
        output_dir=output_dir,
        project_name=project_name,
    )
    if resolved_project_dir is None:
        return []

    profile = resolve_codegen_target_profile(
        settings_manager=settings_manager,
        project_json_path=project_json_path,
        output_dir=output_dir,
        project_dir=resolved_project_dir,
        current_file=current_file,
        guide_paths=guide_paths,
    )

    names: list[str] = [profile.primary_filename]
    for item in COMMON_TARGET_FILENAMES:
        if item not in names:
            names.append(item)
    return [resolved_project_dir / name for name in names]
