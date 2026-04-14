from __future__ import annotations

from pathlib import Path

from .script_prep import collect_clickermann_picture_refs


def build_clickermann_validation_suggestions(raw: str) -> list[str]:
    suggestions: list[str] = []
    lowered = str(raw or "").lower()
    if "#autorun" not in lowered:
        suggestions.append('Добавьте директиву `#autorun`, если сценарий должен запускаться автоматически.')
    if "start:" not in lowered:
        suggestions.append('Добавьте метку `start:` и начинайте основной сценарий после неё.')
    if "#logfile" not in lowered:
        suggestions.append('Добавьте `#logfile \"log.txt\"`, чтобы видеть ход выполнения во вкладке логов.')
    if "if_picture_in" in lowered or "scanpicture" in lowered:
        suggestions.append(
            "Для `if_picture_in` и `scanpicture` используйте BMP-изображения; PNG/JPG нужно предварительно конвертировать."
        )
        suggestions.append(
            "В путях к изображениям используйте только относительные пути внутри проекта и разделитель `/`."
        )
    return suggestions


def validate_clickermann_script_text(raw: str) -> list[str]:
    errors: list[str] = []
    text = str(raw or "").strip()
    if not text:
        errors.append("Script is empty")
        return errors

    lowered = text.lower()
    if "#autorun" not in lowered:
        errors.append("Missing #autorun")
    if "start:" not in lowered:
        errors.append("Missing start: label")
    if "lclick(" not in lowered and "waitms(" not in lowered:
        errors.append("No executable actions detected")
    return errors


def validate_clickermann_picture_refs(script_path: Path, raw: str) -> list[str]:
    errors: list[str] = []
    for item in collect_clickermann_picture_refs(script_path, raw):
        raw_path = str(item.get("raw_path") or "").strip()
        resolved = Path(item.get("resolved_path")) if item.get("resolved_path") is not None else None
        exists = bool(item.get("exists"))
        suffix = str(item.get("suffix") or "").strip().lower()
        line_no = int(item.get("line_no") or 0)
        prefix = f"Line {line_no}: " if line_no > 0 else ""
        if "\\" in raw_path:
            errors.append(
                prefix + f"Use '/' instead of '\\' in Clickermann image path: {raw_path}"
            )
        if not exists:
            errors.append(
                prefix + f"Image file not found for Clickermann command: {raw_path}"
            )
            continue
        if suffix and suffix != ".bmp":
            errors.append(
                prefix + f"Clickermann image search expects BMP, but script references {raw_path}"
            )
    return errors


def validate_clickermann_script(script_path: Path) -> list[str]:
    path = Path(script_path)
    if not path.exists() or not path.is_file():
        return [f"Script file not found: {path}"]

    try:
        raw = path.read_text(encoding="utf-8")
    except Exception as exc:
        return [f"Failed to read script: {exc}"]

    errors = validate_clickermann_script_text(raw)
    errors.extend(validate_clickermann_picture_refs(path, raw))
    return errors
