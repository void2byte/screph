"""Bounded, asynchronous transition from Screph Code to a Codex Desktop draft."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Signal

from ide_interaction.codex_desktop import check_desktop_admission, send_desktop_task
from project_core.locking import AdvisoryFileLock
from runtime.agent_hosts.codex import desktop
from runtime.agent_hosts.codex.settings import selected_source
from runtime.qt_jobs import JobResult, QtJobController



class DesktopSwitchBlocked(RuntimeError):
    """The editor state cannot be safely represented in a Desktop draft."""


@dataclass(frozen=True)
class DesktopDraftRequest:
    workspace: Path
    draft: str
    project_json_path: Path | None = None
    local_worker_busy: bool = False
    dirty_editor_paths: tuple[Path, ...] = ()
    attachments: tuple[object, ...] = ()
    task_context: object | None = None
    delivery_resources: tuple[object, ...] = ()


@dataclass(frozen=True)
class DesktopDraftLaunchAccepted:
    workspace: str
    prompt_path: str = ""
    # Shell acceptance cannot establish that Desktop displayed or sent the draft.
    turn_submitted: bool = False
    composer_verified: bool = False


class CodexDesktopController(QObject):
    """Launch a new Desktop draft without taking over a local coding session.

    The caller snapshots the current composer and editor state on the GUI thread.
    This controller owns the background job and emits results on the GUI thread.
    The caller retains its draft and attachments regardless of the result.
    """

    launch_accepted = Signal(object)
    failed = Signal(str)
    running_changed = Signal(bool)

    def __init__(self, *, settings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._jobs = QtJobController(self)
        self._jobs.finished.connect(self._finished)
        self._jobs.idle.connect(lambda _request: self.running_changed.emit(False))

    @property
    def is_running(self) -> bool:
        return self._jobs.is_running

    def open_new_draft(self, request: DesktopDraftRequest) -> None:
        """Queue one immutable snapshot. Raises before dispatch for local conflicts."""
        if self.is_running:
            raise DesktopSwitchBlocked(QCoreApplication.translate('CodegenCodexDesktopController', "Открытие Codex Desktop уже выполняется."))
        if request.local_worker_busy:
            raise DesktopSwitchBlocked(QCoreApplication.translate('CodegenCodexDesktopController', "Дождитесь завершения локальной кодовой задачи."))
        if request.dirty_editor_paths:
            raise DesktopSwitchBlocked(QCoreApplication.translate('CodegenCodexDesktopController', "Сохраните изменённые файлы редактора перед открытием Codex Desktop."))
        if request.attachments:
            raise DesktopSwitchBlocked(
                QCoreApplication.translate('CodegenCodexDesktopController',
                    "Вложения чата не передаются в Codex Desktop. Сохраните их в рабочей папке "
                    "и укажите пути в сообщении перед повторной попыткой."
                )
            )
        if not isinstance(request.draft, str) or "\x00" in request.draft:
            raise DesktopSwitchBlocked(QCoreApplication.translate('CodegenCodexDesktopController', "Текст черновика содержит недопустимые данные."))
        if request.workspace is None:
            raise DesktopSwitchBlocked(QCoreApplication.translate('CodegenCodexDesktopController', "Выберите рабочую папку кода."))
        snapshot = DesktopDraftRequest(
            workspace=Path(request.workspace),
            draft=request.draft,
            project_json_path=(Path(request.project_json_path) if request.project_json_path else None),
            task_context=deepcopy(request.task_context),
            delivery_resources=deepcopy(tuple(request.delivery_resources)),
        )
        if self._settings is None:
            raise DesktopSwitchBlocked(QCoreApplication.translate('CodegenCodexDesktopController', "Настройки Codex недоступны."))
        source_at_dispatch = selected_source(self._settings)
        if source_at_dispatch != "chatgpt":
            raise DesktopSwitchBlocked(
                QCoreApplication.translate('CodegenCodexDesktopController', "Codex Desktop использует собственное подключение ChatGPT. Измените подключение Codex в настройках.")
            )

        def execute(_job, token):
            token.checkpoint()
            workspace = snapshot.workspace.resolve(strict=True)
            if not workspace.is_dir():
                raise ValueError(QCoreApplication.translate('CodegenCodexDesktopController', "Выберите существующую рабочую папку кода."))
            if selected_source(self._settings) != source_at_dispatch:
                raise DesktopSwitchBlocked(QCoreApplication.translate('CodegenCodexDesktopController', "Подключение Codex изменилось. Повторите открытие черновика."))
            if snapshot.project_json_path is None or not snapshot.draft.strip():
                # Workspace-only editors have no canonical project for Handoff.
                # A blank draft opens the workspace without publishing a task.
                check_desktop_admission(self._settings)
                with AdvisoryFileLock(workspace / ".screph-codex-session.lock", timeout_seconds=0):
                    token.checkpoint()
                    desktop.open_workspace(
                        workspace, prompt=snapshot.draft if snapshot.draft.strip() else ""
                    )
                return DesktopDraftLaunchAccepted(workspace=str(workspace))
            project_path = snapshot.project_json_path.resolve(strict=True)
            if not project_path.is_file():
                raise ValueError(QCoreApplication.translate('CodegenCodexDesktopController', "Сохранённый проект не найден."))
            prompt_path = send_desktop_task(
                settings=self._settings,
                workspace=workspace,
                project_json_path=project_path,
                objective=snapshot.draft,
                task_context=snapshot.task_context,
                delivery_resources=snapshot.delivery_resources,
                checkpoint=token.checkpoint,
            )
            return DesktopDraftLaunchAccepted(workspace=str(workspace), prompt_path=str(prompt_path))

        self._jobs.start("codex_desktop_new_draft", execute)
        self.running_changed.emit(True)

    def shutdown(self) -> None:
        self._jobs.shutdown()

    def _finished(self, result: JobResult) -> None:
        if result.ok:
            self.launch_accepted.emit(result.value)
        else:
            self.failed.emit(result.error.message if result.error else QCoreApplication.translate('CodegenCodexDesktopController', "Не удалось открыть Codex Desktop."))
