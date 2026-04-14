from __future__ import annotations

from pathlib import Path
from typing import Optional

from settings_modules.settings_manager import SettingsManager

from .loader import iter_extension_entries


def iter_code_mode_entries() -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    seen: set[str] = set()
    for entry in iter_extension_entries():
        factory = getattr(entry, "get_code_mode_entries", None)
        if factory is None:
            continue
        try:
            values = factory()
        except Exception:
            continue
        for value in values or []:
            try:
                label, mode = value
            except Exception:
                continue
            key = str(mode or "").strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            items.append((str(label or key), key))
    return items


def collect_additional_context_guide_paths(
    *,
    mode: str = "",
    settings_manager: Optional[SettingsManager] = None,
    preferred_guide_path: Optional[Path] = None,
    project_json_path: Optional[Path] = None,
    workspace: Optional[Path] = None,
) -> list[Path]:
    items: list[Path] = []
    seen: set[str] = set()
    sm = settings_manager or SettingsManager.instance()
    for entry in iter_extension_entries():
        factory = getattr(entry, "get_additional_context_guide_paths", None)
        if factory is None:
            continue
        try:
            values = factory(
                mode=mode,
                settings_manager=sm,
                preferred_guide_path=preferred_guide_path,
                project_json_path=project_json_path,
                workspace=workspace,
            )
        except TypeError:
            try:
                values = factory(mode=mode, preferred_guide_path=preferred_guide_path)
            except Exception:
                continue
        except Exception:
            continue
        for raw in values or []:
            try:
                path = Path(raw)
            except Exception:
                continue
            key = str(path).lower()
            if key in seen:
                continue
            seen.add(key)
            items.append(path)
    return items


def resolve_codegen_target_profile(
    *,
    settings_manager: Optional[SettingsManager] = None,
    project_json_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    project_dir: Optional[Path] = None,
    current_file: Optional[Path] = None,
    guide_paths: Optional[list[Path]] = None,
) -> dict[str, object]:
    sm = settings_manager or SettingsManager.instance()
    for entry in iter_extension_entries():
        factory = getattr(entry, "get_codegen_target_profile", None)
        if factory is None:
            continue
        try:
            value = factory(
                settings_manager=sm,
                project_json_path=project_json_path,
                output_dir=output_dir,
                project_dir=project_dir,
                current_file=current_file,
                guide_paths=list(guide_paths or []),
            )
        except TypeError:
            try:
                value = factory(
                    project_json_path=project_json_path,
                    project_dir=project_dir,
                    current_file=current_file,
                )
            except Exception:
                continue
        except Exception:
            continue
        if isinstance(value, dict) and str(value.get("primary_filename") or "").strip():
            return value
    return {}


def prepare_codegen_project_context(
    *,
    settings_manager: Optional[SettingsManager] = None,
    project_json_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    workspace: Optional[Path] = None,
    guide_path: Optional[Path] = None,
    mode: str = "codegen",
) -> dict[str, object]:
    sm = settings_manager or SettingsManager.instance()
    for entry in iter_extension_entries():
        factory = getattr(entry, "prepare_codegen_project_context", None)
        if factory is None:
            continue
        try:
            value = factory(
                settings_manager=sm,
                project_json_path=project_json_path,
                output_dir=output_dir,
                workspace=workspace,
                guide_path=guide_path,
                mode=mode,
            )
        except TypeError:
            try:
                value = factory(project_json_path=project_json_path, workspace=workspace)
            except Exception:
                continue
        except Exception:
            continue
        if isinstance(value, dict) and value:
            return value
    return {}
