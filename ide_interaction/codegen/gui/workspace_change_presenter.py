from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP

from collections.abc import Callable
from pathlib import Path


class CodegenWorkspaceChangePresenter:
    """Records OpenHands workspace writes in the IDE Changes and History surfaces."""

    def __init__(
        self,
        *,
        translate: Callable[[str], str],
        add_change_entry: Callable[..., object],
        record_edit: Callable[..., object],
        save_state: Callable[[], None],
        append_chat: Callable[..., None],
    ) -> None:
        self._translate = translate
        self._add_change_entry = add_change_entry
        self._record_edit = record_edit
        self._save_state = save_state
        self._append_chat = append_chat

    def present(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        changes = payload.get("workspace_changes")
        if not isinstance(changes, list) or not changes:
            return

        applied_count = 0
        recovery_issue_count = 0
        history_conflict_count = 0
        request_id = str(payload.get("request_id") or "")
        for raw_change in changes:
            if not isinstance(raw_change, dict):
                continue
            path_text = str(raw_change.get("path") or "").strip()
            status = str(raw_change.get("change_status") or "applied").strip()
            kind = str(raw_change.get("change_kind") or "updated").strip()
            before_text = str(raw_change.get("before_text") or "")
            after_text = str(raw_change.get("after_text") or "")
            before_exists = bool(raw_change.get("before_exists", True))
            after_exists = bool(raw_change.get("after_exists", True))
            recovery_error = str(raw_change.get("recovery_error") or "")
            title_path = Path(path_text).name if path_text else self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "файл",
            ))
            self._add_change_entry(
                title=self._translate("Screph Code: {kind} — {path}").format(
                    kind=kind,
                    path=title_path,
                ),
                before_text=before_text,
                after_text=after_text,
                file_path=path_text or None,
                change_status=status,
                change_source="builder_agent",
                before_exists=before_exists,
                after_exists=after_exists,
                request_id=request_id,
                recovery_error=recovery_error,
                recovery_reason=str(raw_change.get("recovery_reason") or ""),
                reveal=status in {"history_conflict", "rollback_conflict", "rollback_failed"},
            )
            if status == "applied":
                applied_count += 1
                self._record_edit(
                    edit_message=self._translate(QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "Изменение Screph Code: {path}",
                    )).format(
                        path=title_path
                    ),
                    before_code=before_text,
                    after_code=after_text,
                    file_path=path_text or None,
                    before_exists=before_exists,
                    after_exists=after_exists,
                    request_id=request_id,
                    source="builder_agent",
                )
            elif status == "history_conflict":
                history_conflict_count += 1
            elif status in {"rollback_conflict", "rollback_failed"}:
                recovery_issue_count += 1

        self._save_state()
        if applied_count:
            self._append_chat(
                "Changes",
                self._translate(
                    QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "Изменения Screph Code сохранены в разделах «Изменения» и «История»: {count}.",
                    )
                ).format(count=applied_count),
            )
        if history_conflict_count:
            self._append_chat(
                "Error",
                self._translate(
                    QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "История {count} файлов содержит внешние изменения; "
                        "автоматический откат заблокирован. Подробности сохранены в Changes.",
                    )
                ).format(count=history_conflict_count),
            )
        if recovery_issue_count:
            self._append_chat(
                "Error",
                self._translate(
                    QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "Безопасный откат не завершён для {count} файлов; "
                        "подробности сохранены в Changes.",
                    )
                ).format(count=recovery_issue_count),
            )
