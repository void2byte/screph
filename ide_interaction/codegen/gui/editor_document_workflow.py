"""One user workflow for acknowledged Save, Reload and Close operations."""

from dataclasses import replace
from pathlib import Path

import shiboken6
from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox

from ..editor_documents.save_operations import (
    DocumentReadPlan,
    DocumentSavePlan,
    document_file_identity,
)
from .editor_io_worker import editor_io_dispatcher


class EditorDocumentWorkflow(QObject):
    busy_changed = Signal(bool)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.busy = False
        self.checkpoint = None
        self.io_request = None
        self.cancelled = False
        self.done = None
        self.mode = ""
        self.target = None
        self.closed_ids = []
        self.reload_result = None
        self.close_expected = {}
        self.finish_bindings = {}
        self._deciding = False
        self.file_writes_applied = False

    def start(self, document_ids, *, mode, target=None, done=None, validate_snapshot=None,
              authorize=None, authorize_worker=None):
        if self.busy:
            self.controller.set_status(
                self.tr("Дождитесь текущей операции с документами."), color="orange"
            )
            if done is not None:
                done(False)
            return
        self.busy, self.cancelled = True, False
        self.file_writes_applied = False
        self.mode, self.target, self.done = mode, target, done
        self.validate_snapshot = validate_snapshot
        self.authorize = authorize
        self.authorize_worker = authorize_worker
        (
            self.closed_ids,
            self.reload_result,
            self.close_expected,
            self.finish_bindings,
        ) = ([], None, {}, {})
        self.busy_changed.emit(True)
        self.controller.set_status(
            self.tr("Получение актуального текста из редактора…"), color="gray"
        )
        try:
            self.checkpoint = self.controller.host.checkpoints.capture(
                document_ids, self._captured, owner=self
            )
        except Exception as exc:
            self._end(False, str(exc))

    def cancel(self):
        if not self.busy:
            return
        if self.checkpoint is not None and self.checkpoint.phase == "finishing":
            # Reload has already been handed to Monaco after explicit discard.
            # Finish its acknowledgement; a close still has no destructive step.
            if self.mode != "reload":
                self.cancelled = True
            return
        self.cancelled = True
        if self._deciding:
            # Native dialogs run a nested event loop. Do not reuse this
            # workflow for another request until the current dialog returns.
            return
        if self.io_request is not None:
            self.io_request.cancel()
        else:
            self._end(False)

    def _choose_target(self, snapshot):
        initial = snapshot.file_path or str(self.controller.default_projects_dir)
        path, _ = QFileDialog.getSaveFileName(
            self.controller.parent,
            self.tr("Сохранить как"),
            initial,
            self.tr("Все файлы (*.*)"),
        )
        return Path(path).resolve() if path else None

    def _ask_changes(self, text: str, *, saving: bool):
        dialog = QMessageBox(
            QMessageBox.Icon.Warning,
            self.tr("Несохранённые изменения"),
            text,
            QMessageBox.StandardButton.NoButton,
            self.controller.parent,
        )
        dialog.setObjectName("codegenDocumentDecision")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        # Custom captions keep their translation when Qt refreshes standard
        # button labels on LanguageChange, even without a qtbase catalog.
        controls = {}
        if saving:
            controls[QMessageBox.StandardButton.Save] = dialog.addButton(
                self.tr("Сохранить"), QMessageBox.ButtonRole.AcceptRole
            )
        controls[QMessageBox.StandardButton.Discard] = dialog.addButton(
            self.tr("Не сохранять") if saving else self.tr("Перезагрузить"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        controls[QMessageBox.StandardButton.Cancel] = dialog.addButton(
            self.tr("Отмена"), QMessageBox.ButtonRole.RejectRole
        )
        dialog.setDefaultButton(
            controls[QMessageBox.StandardButton.Save]
            if saving
            else controls[QMessageBox.StandardButton.Cancel]
        )
        dialog.setEscapeButton(controls[QMessageBox.StandardButton.Cancel])
        for button_id, control in controls.items():
            control.setObjectName("codegenDocument" + button_id.name)
        try:
            dialog.exec()
            if shiboken6.isValid(dialog):
                for button_id, control in controls.items():
                    if dialog.clickedButton() is control:
                        return button_id
            return QMessageBox.StandardButton.Cancel
        finally:
            if shiboken6.isValid(dialog):
                dialog.deleteLater()

    def _captured(self, checkpoint, error):
        if not self.busy:
            if checkpoint is not None:
                checkpoint.release()
            return
        if checkpoint is None:
            self._end(False, error)
            return
        self.checkpoint = checkpoint
        self.controller.refresh_tabs()
        plans = []
        self._deciding = True
        try:
            for snapshot in checkpoint.snapshots:
                if self.validate_snapshot is not None:
                    self.validate_snapshot(snapshot)
                if not self.busy or self.cancelled:
                    self._end(False)
                    return
                target = self.target
                if self.mode in {"close", "close_all"}:
                    self.closed_ids.append(snapshot.document_id)
                    self.close_expected[snapshot.document_id] = (
                        snapshot.file_path,
                        snapshot.current_text,
                    )
                    if not snapshot.dirty:
                        continue
                    name = (
                        Path(snapshot.file_path).name
                        if snapshot.file_path
                        else self.tr("Без имени")
                    )
                    choice = self._ask_changes(
                        self.tr(
                            "Сохранить изменения в «{name}» перед закрытием?"
                        ).format(name=name),
                        saving=True,
                    )
                    if choice not in {
                        QMessageBox.StandardButton.Save,
                        QMessageBox.StandardButton.Discard,
                    }:
                        self._end(False)
                        return
                    if choice == QMessageBox.StandardButton.Discard:
                        continue
                elif self.mode == "reload":
                    if not snapshot.file_path:
                        raise RuntimeError("The document has no file to reload.")
                    if (
                        snapshot.dirty
                        and self._ask_changes(
                            self.tr("Перезагрузка отбросит изменения документа."),
                            saving=False,
                        )
                        != QMessageBox.StandardButton.Discard
                    ):
                        self._end(False)
                        return
                    plans.append(DocumentReadPlan(snapshot, Path(snapshot.file_path)))
                    continue
                if target is None:
                    target = (
                        self._choose_target(snapshot)
                        if self.mode == "save_as" or not snapshot.file_path
                        else Path(snapshot.file_path)
                    )
                if target is None:
                    self._end(False)
                    return
                target = Path(target).resolve()
                conflict = self.controller.document_store.find_by_file_path(target)
                if (
                    conflict is not None
                    and conflict.document_id != snapshot.document_id
                ):
                    raise RuntimeError(
                        "The destination is already open in another tab."
                    )
                if any(plan.target == target for plan in plans):
                    raise RuntimeError(
                        "Two documents cannot be saved to the same destination."
                    )
                plans.append(
                    DocumentSavePlan(snapshot, target, document_file_identity(target))
                )
            checkpoint.assert_current()
            if self.cancelled or not self.busy:
                self._end(False)
                return
            if plans:
                if self.authorize is not None:
                    self.authorize()
                self.controller.set_status(
                    self.tr("Обработка файлов документов…"), color="gray"
                )
                self.io_request = editor_io_dispatcher().submit(
                    plans, self._io_completed, owner=self, authorize_worker=self.authorize_worker
                )
            else:
                self._finish_editor([], "")
        except Exception as exc:
            self._end(False, str(exc))
        finally:
            self._deciding = False

    def _io_completed(self, results, error):
        self.io_request = None
        if not self.busy or self.checkpoint.phase == "released":
            return
        if any(result.cleanup_error for result in results):
            error = self.tr(
                "Файл сохранён, но очистка временного файла не завершена: {error}"
            ).format(error=error)
        actions = []
        try:
            for result in results:
                previous = result.plan.snapshot
                if isinstance(result.plan, DocumentReadPlan):
                    if self.cancelled:
                        continue
                    self.checkpoint.assert_current()
                    replacement = replace(
                        previous,
                        current_text=result.text,
                        saved_text=result.text,
                        dirty=False,
                    )
                    action = self.controller.host.saved_document_action(
                        previous, replacement
                    )
                    action["action"] = "reload"
                    self.reload_result = result
                else:
                    self.file_writes_applied = True
                    saved = self.controller.document_store.mark_document_saved(
                        previous.document_id,
                        file_path=result.plan.target,
                        text=result.text,
                    )
                    action = self.controller.host.saved_document_action(previous, saved)
                    self.closed_ids = [
                        saved.document_id if key == previous.document_id else key
                        for key in self.closed_ids
                    ]
                    if previous.document_id in self.close_expected:
                        self.close_expected.pop(previous.document_id)
                        self.close_expected[saved.document_id] = (
                            saved.file_path,
                            result.text,
                        )
                actions.append(action)
            self._finish_editor(actions, error)
        except Exception as exc:
            self._end(False, str(exc))

    def _finish_editor(self, actions, io_error):
        should_close = (
            self.mode in {"close", "close_all"} and not io_error and not self.cancelled
        )
        if should_close and not self._close_targets_current():
            should_close = False
            io_error = "The documents changed while closing. Review the current editor buffers."
        if should_close:
            by_old = {item["previousDocumentId"]: item for item in actions}
            for snapshot in self.checkpoint.snapshots:
                if snapshot.document_id in by_old:
                    by_old[snapshot.document_id]["close"] = True
                else:
                    actions.append(
                        {"action": "close", "previousDocumentId": snapshot.document_id}
                    )
        for action in actions:
            key = action.get("document", {}).get(
                "documentId", action["previousDocumentId"]
            )
            binding = self.controller.host.bridge.document_binding(key)
            if action.get("action") == "reload":
                current = self.controller.document_store.document_snapshot(key)
                if (
                    binding is None
                    or current is None
                    or binding["documentVersion"] != current.version
                ):
                    raise RuntimeError("The document changed before reload publication.")
                # Monaco will send one snapshot for the chosen disk text. Bind
                # to that exact expected version, then reject any later edit.
                binding = {
                    **binding,
                    "documentVersion": current.version + (
                        current.current_text != action["document"]["text"]
                    ),
                }
            self.finish_bindings[key] = binding

        def completed(ok, error):
            if ok and any(
                self.controller.host.bridge.document_binding(key) != binding
                for key, binding in self.finish_bindings.items()
            ):
                ok, error = (
                    False,
                    "The documents changed before the editor acknowledged the operation.",
                )
            if ok and self.reload_result is not None:
                result = self.reload_result
                self.controller.document_store.mark_document_saved(
                    result.plan.snapshot.document_id,
                    file_path=result.plan.target,
                    text=result.text,
                )
            if ok and should_close and not self._close_targets_current():
                ok, error = (
                    False,
                    "The documents changed while closing. Review the current editor buffers.",
                )
            if ok and should_close and not self.cancelled:
                for key in self.closed_ids:
                    self.controller.host.close_document(key, discard_dirty=True)
            self._end(ok and not io_error and not self.cancelled, error or io_error)

        self.checkpoint.finish(actions, completed)

    def _close_targets_current(self):
        if self.mode == "close_all" and set(self.close_expected) != {
            item.document_id for item in self.controller.document_store.snapshots()
        }:
            return False
        for key, expected in self.close_expected.items():
            snapshot = self.controller.document_store.document_snapshot(key)
            if (
                snapshot is None
                or (snapshot.file_path, snapshot.current_text) != expected
            ):
                return False
        return True

    def _end(self, success, error=""):
        if not shiboken6.isValid(self) or not self.busy:
            return
        if self.checkpoint is not None:
            self.checkpoint.release()
        done, self.done = self.done, None
        self.checkpoint = None
        self.busy = False
        self.busy_changed.emit(False)
        self.controller.refresh_tabs()
        snapshot = self.controller.active_snapshot()
        if snapshot is not None:
            # Reuse a live browser model; if a close acknowledgement was lost,
            # restore the host-retained document instead of accepting the exit.
            self.controller.host.activate_document(snapshot.document_id)
            self.controller._publish_active(snapshot)
        if error:
            self.controller._show_error(
                self.tr("Операция с документами не завершена:\n{error}").format(
                    error=error
                )
            )
        else:
            self.controller.set_status(
                (
                    self.tr("Операция с документами завершена.")
                    if success
                    else self.tr("Операция с документами отменена.")
                ),
                color="green" if success else "gray",
            )
        if done is not None:
            done(success)
