from __future__ import annotations

import re
from pathlib import Path

from PIL import Image

from .runtime_assets import RUNTIME_ASSET_PREFIX, runtime_asset_reference


PICTURE_COMMAND_PATTERN = re.compile(
    r'(?i)\b(if_picture_in|scanpicture)\s*\((?P<args>.*)\)'
)
QUOTED_PATH_PATTERN = re.compile(r'"([^"]+)"')


def _read_clickermann_script(path: Path) -> tuple[str, str]:
    return path.read_text(encoding="utf-8"), "utf-8"


def _normalize_source_path(raw_path: str) -> str:
    return str(raw_path or "").strip().replace("\\", "/")


def _resolve_image_path(script_path: Path, raw_path: str) -> Path:
    normalized = _normalize_source_path(raw_path)
    candidate = Path(normalized)
    if candidate.is_absolute():
        return candidate
    direct = script_path.parent / candidate
    if direct.exists():
        return direct

    # The model may accidentally prefix runtime assets with artifact folders.
    # For staged Clickermann assets we trust the basename next to the script.
    name = candidate.name
    if name.lower().startswith(RUNTIME_ASSET_PREFIX) and name.lower().endswith(".bmp"):
        staged = script_path.parent / name
        if staged.exists():
            return staged
    return direct


def collect_clickermann_picture_refs(script_path: Path, raw_text: str) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    script = Path(script_path)
    for line_no, line in enumerate(str(raw_text or "").splitlines(), start=1):
        match = PICTURE_COMMAND_PATTERN.search(str(line or ""))
        if match is None:
            continue
        for token in QUOTED_PATH_PATTERN.finditer(line):
            raw_path = str(token.group(1) or "").strip()
            if not raw_path:
                continue
            resolved = _resolve_image_path(script, raw_path)
            items.append(
                {
                    "line_no": line_no,
                    "raw_path": raw_path,
                    "resolved_path": resolved,
                    "exists": bool(resolved.exists()),
                    "suffix": resolved.suffix.lower(),
                }
            )
    return items


def _ensure_clickermann_bmp(image_path: Path) -> Path | None:
    source = Path(image_path)
    if not source.exists() or not source.is_file():
        return None
    suffix = source.suffix.lower()
    if suffix == ".bmp":
        return source

    target = source.with_suffix(".clickermann.bmp")
    source_mtime = 0.0
    try:
        source_mtime = float(source.stat().st_mtime)
    except Exception:
        source_mtime = 0.0

    if target.exists():
        try:
            if float(target.stat().st_mtime) >= source_mtime:
                return target
        except Exception:
            pass

    with Image.open(source) as img:
        rgb = img.convert("RGB")
        rgb.save(target, format="BMP")
    return target


def _normalize_clickermann_runtime_path(script_path: Path, image_path: Path) -> str:
    return runtime_asset_reference(script_path.parent, image_path, absolute=False)


def _rewrite_picture_paths(script_path: Path, lines: list[str]) -> tuple[list[str], list[str]]:
    updated: list[str] = []
    changes: list[str] = []
    for line in lines:
        match = PICTURE_COMMAND_PATTERN.search(str(line or ""))
        if match is None:
            updated.append(line)
            continue
        quoted = list(QUOTED_PATH_PATTERN.finditer(line))
        if not quoted:
            updated.append(line)
            continue
        replaced_line = line
        line_changed = False
        for token in quoted:
            raw_path = str(token.group(1) or "").strip()
            if not raw_path:
                continue
            resolved = _resolve_image_path(script_path, raw_path)
            converted = _ensure_clickermann_bmp(resolved)
            if converted is None:
                continue
            normalized = _normalize_clickermann_runtime_path(script_path, converted)
            source_normalized = _normalize_source_path(raw_path)
            if normalized == source_normalized:
                continue
            replaced_line = replaced_line.replace(f'"{raw_path}"', f'"{normalized}"', 1)
            line_changed = True
            if converted.suffix.lower() == ".bmp" and converted != resolved:
                change_key = f"converted_image_to_bmp:{normalized}"
            else:
                change_key = f"normalized_image_path:{normalized}"
            if change_key not in changes:
                changes.append(change_key)
        updated.append(replaced_line if line_changed else line)
    return updated, changes


def prepare_clickermann_script_for_launch(script_path: Path) -> dict[str, object]:
    path = Path(script_path)
    if not path.exists() or not path.is_file():
        return {"changed": False, "changes": [], "script_path": path}

    try:
        raw, encoding = _read_clickermann_script(path)
    except Exception as exc:
        return {
            "changed": False,
            "changes": [f"read_failed:{exc}"],
            "script_path": path,
        }

    lines = raw.splitlines()
    changes: list[str] = []
    updated, picture_changes = _rewrite_picture_paths(path, lines)
    changes.extend(picture_changes)
    normalized_lines = updated
    updated = []
    finished_state_found = False
    finished_step_found = False

    for line in normalized_lines:
        stripped = line.strip().lower().replace(" ", "")
        if stripped in {'print("state:loop")', "print('state:loop')"}:
            updated.append('print("STATE: finished")')
            changes.append("state_loop_to_finished")
            finished_state_found = True
            continue
        if stripped in {'print("step:cyclecomplete")', "print('step:cyclecomplete')"}:
            updated.append('print("STEP: script complete")')
            changes.append("step_cycle_to_complete")
            finished_step_found = True
            continue
        if stripped == "goto(start)":
            updated.append("; disabled by Screph before launch: goto(start)")
            changes.append("disabled_goto_start")
            continue
        if "state:finished" in stripped:
            finished_state_found = True
        if "step:scriptcomplete" in stripped or "step:complete" in stripped:
            finished_step_found = True
        updated.append(line)

    if "disabled_goto_start" in changes:
        if not finished_state_found:
            updated.append('print("STATE: finished")')
            changes.append("appended_finished_state")
        if not finished_step_found:
            updated.append('print("STEP: script complete")')
            changes.append("appended_finished_step")

    if not changes:
        return {"changed": False, "changes": [], "script_path": path}

    text = "\n".join(updated).rstrip() + "\n"
    path.write_text(text, encoding=encoding)
    return {
        "changed": True,
        "changes": changes,
        "script_path": path,
    }
