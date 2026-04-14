from __future__ import annotations

from pathlib import Path
from typing import Optional

from settings_modules.settings_manager import SettingsManager

from .script_prep import prepare_clickermann_script_for_launch
from .session import parse_clickermann_log_path, resolve_clickermann_executable
from .validator import build_clickermann_validation_suggestions, validate_clickermann_script


def run_clickermann_preflight(
    script_path: Path,
    *,
    settings_manager: Optional[SettingsManager] = None,
) -> dict[str, object]:
    script = Path(script_path)
    errors: list[str] = []
    warnings: list[str] = []

    executable = resolve_clickermann_executable(settings_manager=settings_manager)
    raw_text = ""

    if executable is None:
        errors.append("Clickermann.exe not found")

    if not script.exists() or not script.is_file():
        errors.append(f"Script file not found: {script}")
    else:
        try:
            raw_text = script.read_text(encoding="utf-8")
        except Exception:
            raw_text = ""
        prep = prepare_clickermann_script_for_launch(script)
        if bool(prep.get("changed")):
            warnings.append(
                "Loop execution disabled before launch: "
                + ", ".join(str(item) for item in list(prep.get("changes") or []))
            )
        errors.extend(validate_clickermann_script(script))

    log_path = parse_clickermann_log_path(script) if script.exists() else None
    if log_path is None:
        warnings.append("Log file is not configured via #logfile")
    suggestions = build_clickermann_validation_suggestions(raw_text)

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "suggestions": suggestions,
        "script_path": script,
        "log_path": log_path,
        "executable_path": executable,
        "script_preview": raw_text[:4000],
    }
