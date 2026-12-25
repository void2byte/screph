"""GUI-side admission and acknowledged editor snapshot for opening Codex."""
from pathlib import Path

from PySide6.QtCore import QObject

from .codex_desktop_controller import CodexDesktopController, DesktopDraftRequest


class CodegenDesktopTransition(QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.busy = False
        self._closed = False
        self._checkpoint = None
        self._disabled = []
        self.controller = CodexDesktopController(settings=host.settings_manager, parent=self)
        self.controller.launch_accepted.connect(self._accepted)
        self.controller.failed.connect(self._failed)
        self.controller.running_changed.connect(self._running_changed)

    def _local_work_running(self):
        return (self.host._tasks.any_running()
                or bool(getattr(self.host, 'debug_controller', None) and self.host.debug_controller.active)
                or bool(self.host._file_runner_manager.active_status().get("is_running"))
                or self.host.editor_session_controller.document_operation_busy)

    def open(self):
        if self.busy or self._closed:
            return
        host = self.host
        if self._local_work_running():
            self._failed(self.tr("Сначала остановите выполняющуюся задачу или дождитесь её завершения."))
            return
        workspace = host._output_dir
        if workspace is None:
            self._failed(self.tr("Выберите рабочую папку кода."))
            return
        draft = host.chat_input.toPlainText()
        attachments = host.chat_attachment_controller.pending_paths
        project = host._project_json
        if attachments:
            self._failed(self.tr("Перенесите вложения в рабочую папку и укажите пути в сообщении для Codex."))
            return
        self.busy = True
        callback_seen = False
        callback_handle = None

        def captured(checkpoint, error):
            nonlocal callback_seen, callback_handle
            callback_seen, callback_handle = True, checkpoint
            if self._closed or not self.busy:
                if checkpoint is not None:
                    checkpoint.release()
                return
            self._checkpoint = checkpoint
            if error:
                self._failed(str(error))
                self._release()
                return
            try:
                if workspace != host._output_dir or project != host._project_json:
                    raise RuntimeError(self.tr("Проект изменился. Повторите переход в Codex."))
                if checkpoint is not None:
                    checkpoint.assert_current()
                snapshots = checkpoint.snapshots if checkpoint is not None else ()
                if self._local_work_running():
                    raise RuntimeError(self.tr("Сначала остановите выполняющуюся задачу или дождитесь её завершения."))
                dirty_paths = tuple(Path(item.file_path or item.document_id)
                                    for item in snapshots if item.dirty)
                if dirty_paths:
                    raise RuntimeError(self.tr("Сохраните изменённые файлы редактора перед открытием Codex Desktop."))
                self.controller.open_new_draft(DesktopDraftRequest(
                    workspace=Path(workspace), draft=draft, project_json_path=project,
                    local_worker_busy=False, attachments=attachments,
                    dirty_editor_paths=dirty_paths,
                ))
            except Exception as exc:
                self._failed(str(exc))
                self._release()

        try:
            for name in ("open_codex_desktop_btn", "chat_composer_card", "code_panel", "project_panel",
                         "save_file_btn", "save_as_btn", "reload_file_btn", "open_file_btn", "run_btn",
                         "restart_run_btn", "select_output_btn", "select_json_btn"):
                control = getattr(host, name, None)
                if control is None:
                    continue
                self._disabled.append((control, control.isEnabled()))
                control.setEnabled(False)
            host._set_status_message(self.tr(
                "Подготовка перехода в Codex… Модель выбирайте и сообщения отправляйте вручную в Codex. "
                "Ответ и статус выполнения автоматически в Screph не возвращаются; "
                "при необходимости скопируйте итог вручную."), color="gray")
            ids = [item.document_id for item in host._ensure_document_store().snapshots()]
            if not ids:
                captured(None, "")
                return
            handle = host._ensure_editor_host().checkpoints.capture(ids, captured, owner=self)
            # capture() may invoke captured() before returning its handle.
            if callback_seen:
                if handle is not callback_handle:
                    handle.release()
            elif self.busy and not self._closed:
                self._checkpoint = handle
            else:
                handle.release()
        except Exception as exc:
            self._failed(str(exc))
            self._release()

    def _accepted(self, _result):
        if not self._closed:
            self.host._set_status_message(
                self.tr("Запрошено открытие Codex. Выберите модель и отправьте сообщение вручную в Codex. "
                        "Ответ и статус выполнения автоматически в Screph не возвращаются; "
                        "при необходимости скопируйте итог вручную. "
                        "История и вложения этого чата остаются в Screph."), color="gray")

    def _failed(self, message):
        if not self._closed:
            self.host._set_status_message(str(message), color="red")

    def _running_changed(self, running):
        if not running:
            self._release()

    def _release(self):
        if self._checkpoint is not None:
            self._checkpoint.release()
            self._checkpoint = None
        self.busy = False
        if self._closed:
            self._disabled.clear()
            return
        for control, enabled in self._disabled:
            control.setEnabled(enabled)
        self._disabled.clear()
        self.host._update_generate_button()
        self.host._refresh_runtime_controls()

    def shutdown(self):
        self._closed = True
        self.controller.shutdown()
        self._release()
