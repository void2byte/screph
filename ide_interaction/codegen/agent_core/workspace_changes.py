from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from ..editor_documents.write_guards import editor_write_guard
from ..editor_documents.file_io import atomic_write_editor_file
from screph_process.messages import translate


@dataclass(frozen=True)
class WorkspaceApplyResult:
    success: bool
    message: str
    file_path: Path | None = None
    applied_text: str = ""
    conflict: bool = False
    details: str = ""


def _read_text_for_compare(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="cp1251")


def apply_workspace_change_preview(
    *,
    target_file: Path | str | None,
    before_text: str,
    after_text: str,
) -> WorkspaceApplyResult:
    if target_file is None:
        return WorkspaceApplyResult(False, translate(
            "CodeIntegrationMessages",
            "Не указан целевой файл для применения preview.",
        ))
    try:
        with editor_write_guard(target_file) as dirty:
            if dirty:
                return WorkspaceApplyResult(False, translate(
                    "CodeIntegrationMessages",
                    "Сохраните или закройте изменённый документ перед применением правки.",
                ),
                                            file_path=Path(target_file), conflict=True)
            return _apply_workspace_change_preview(target_file=target_file, before_text=before_text, after_text=after_text)
    except Exception as exc:
        return WorkspaceApplyResult(False, str(exc), file_path=Path(target_file), conflict=True, details=str(exc))


def _apply_workspace_change_preview(
    *, target_file: Path | str, before_text: str, after_text: str,
) -> WorkspaceApplyResult:
    target = Path(target_file)
    before = str(before_text or "")
    after = str(after_text or "")
    if not after.strip():
        return WorkspaceApplyResult(
            success=False,
            message=translate(
                "CodeIntegrationMessages",
                "Preview результат пустой; файл не изменен.",
            ),
            file_path=target,
        )

    try:
        current = _read_text_for_compare(target) if target.exists() else ""
    except Exception as exc:
        return WorkspaceApplyResult(
            success=False,
            message=translate(
                "CodeIntegrationMessages",
                "Не удалось прочитать целевой файл: {exc}",
            ).format(exc=exc),
            file_path=target,
            details=str(exc),
        )

    if current != before:
        return WorkspaceApplyResult(
            success=False,
            message=translate(
                "CodeIntegrationMessages",
                "Файл изменился на диске; preview правки не применены.",
            ),
            file_path=target,
            conflict=True,
            details=(
                translate(
                    "CodeIntegrationMessages",
                    "Текущее содержимое целевого файла не совпадает с текстом, по которому "
                    "строился preview.",
                )
            ),
        )

    try:
        atomic_write_editor_file(target, after)
    except Exception as exc:
        return WorkspaceApplyResult(
            success=False,
            message=translate(
                "CodeIntegrationMessages",
                "Не удалось применить preview правки: {exc}",
            ).format(exc=exc),
            file_path=target,
            details=str(exc),
        )

    return WorkspaceApplyResult(
        success=True,
        message=translate("CodeIntegrationMessages", "Preview правки применены."),
        file_path=target,
        applied_text=after,
    )
