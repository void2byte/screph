from __future__ import annotations

from ui_common import notifications

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtGui import QTextCursor
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QWidget

from .dialogs import show_preflight_error_dialog


@dataclass(frozen=True)
class RuntimeExecutionView:
    runtime_log: Any = None
    run_button: Any = None
    stop_button: Any = None
    restart_button: Any = None
    open_log_button: Any = None
    open_directory_button: Any = None
    fix_button: Any = None
    history_button: Any = None
    export_button: Any = None
    diagnostics_button: Any = None
    directory_action: Any = None
    history_action: Any = None


@dataclass(frozen=True)
class RuntimeExecutionPorts:
    get_current_file: Callable[[], Path | None]
    set_current_file: Callable[[Path], None]
    get_explorer_file: Callable[[], Path | None]
    persist_editor: Callable[[Path, Callable[[bool], None]], None]
    cancel_preparation: Callable[[], None]
    set_current_file_display: Callable[..., None]
    set_status: Callable[..., None]
    set_chat_input: Callable[..., None]
    show_builder: Callable[[], None]
    append_chat: Callable[[str, str], None]
    send_chat: Callable[[], None]
    set_summary: Callable[[dict[str, object]], None]
    show_execution: Callable[[], None]
    has_runtime_summary: Callable[[], bool]
    external_execution_active: Callable[[], bool] = lambda: False


class CodegenRuntimeExecutionController:
    """Runs the active Monaco document through the canonical FileRunnerManager."""

    def __init__(
        self,
        *,
        parent: QWidget,
        manager: Any,
        translate: Callable[[str], str],
        view: RuntimeExecutionView,
        ports: RuntimeExecutionPorts,
    ) -> None:
        self._parent = parent
        self._manager = manager
        self._translate = translate
        self._view = view
        self._ports = ports
        self._preparing = False
        self._run_generation = 0

    @staticmethod
    def compose_preflight_fix_message(report: dict) -> str:
        errors = [
            str(item)
            for item in list(report.get("errors") or [])
            if str(item).strip()
        ]
        warnings = [
            str(item)
            for item in list(report.get("warnings") or [])
            if str(item).strip()
        ]
        suggestions = [
            str(item)
            for item in list(report.get("suggestions") or [])
            if str(item).strip()
        ]
        preview = str(report.get("script_preview") or "").strip()
        script_path = str(report.get("script_path") or "").strip()
        lines = [
            QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Исправь текущий скрипт по результатам проверки перед запуском.",
            ),
            QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Нужно устранить замечания проверки и вернуть полный рабочий код без "
                "пояснений.",
            ),
        ]
        if script_path:
            lines.append(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Файл: {script_path}",
            ).format(script_path=script_path))
        if errors:
            lines.extend(["", QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Ошибки перед запуском:",
            )])
            lines.extend(f"- {item}" for item in errors)
        if warnings:
            lines.extend(["", QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Предупреждения перед запуском:",
            )])
            lines.extend(f"- {item}" for item in warnings)
        if suggestions:
            lines.extend(["", QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Что нужно исправить:",
            )])
            lines.extend(f"- {item}" for item in suggestions)
        if preview:
            lines.extend(["", QCoreApplication.translate("CodeIntegrationMessages", "Текущий код:"), "```text", preview, "```"])
        return "\n".join(lines).strip()

    def start_preflight_fix(self, report: dict) -> None:
        self._ports.set_chat_input(self.compose_preflight_fix_message(report))
        self._ports.show_builder()
        self._ports.append_chat(
            "runtime",
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Отправляю замечания перед запуском в Screph Code")),
        )
        self._ports.send_chat()

    @property
    def preparing(self) -> bool:
        return self._preparing

    def run(self) -> None:
        if self._ports.external_execution_active():
            return
        candidate = self._resolve_candidate()
        if candidate is None:
            notifications.warning(
                self._parent,
                self._translate("Ошибка"),
                self._translate(
                    QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "Файл не выбран.\n\n"
                        "Сначала сохраните код или откройте существующий файл.",
                    )
                ),
            )
            return

        self._prepare_candidate(candidate, lambda: self._launch_candidate(candidate))

    def _prepare_candidate(self, candidate, launch):
        if self._preparing:
            return
        self._preparing = True
        self._run_generation += 1
        generation = self._run_generation
        def prepared(success):
            if generation != self._run_generation or not self._preparing:
                return
            self._preparing = False
            if success:
                launch()
            self.refresh_controls()
        try:
            self._ports.persist_editor(candidate, prepared)
        except Exception as exc:
            self._preparing = False
            self._ports.set_status(str(exc), color="red")
        self.refresh_controls()

    def _launch_candidate(self, candidate):
        if self._ports.external_execution_active():
            return
        self._ports.set_current_file(candidate)
        self._ports.set_current_file_display(str(candidate))
        try:
            self._ports.set_status(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "▶️ Запуск: {candidate}",
            ).format(candidate=candidate), color="#4caf50")
            self._clear_log()
            launched = self._manager.launch(candidate)
            if not launched:
                raise RuntimeError(QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "Нет runner-а для файла: {suffix}",
                ).format(suffix=candidate.suffix))
            self._ports.set_status(
                QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "⏳ Запуск принят: {name}",
                ).format(name=candidate.name), color="#f0ad4e"
            )
        except Exception as exc:
            self._ports.set_status(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "❌ Ошибка запуска: {exc}",
            ).format(exc=exc), color="red")
            report = getattr(exc, "report", None)
            if isinstance(report, dict) and report:
                action = show_preflight_error_dialog(self._parent, report)
                if action == 2:
                    self.start_preflight_fix(report)
            else:
                notifications.warning(
                    self._parent,
                    self._translate("Ошибка"),
                    self._translate(QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "Не удалось запустить файл:\n{error}",
                    )).format(
                        error=exc
                    ),
                )
        finally:
            self.refresh_controls()

    def _resolve_candidate(self) -> Optional[Path]:
        current = self._ports.get_current_file()
        if current is not None:
            return current
        selected = self._ports.get_explorer_file()
        return selected if selected is not None and selected.is_file() else None

    def stop(self) -> None:
        if self._preparing:
            self._run_generation += 1
            self._preparing = False
            self._ports.cancel_preparation()
            self.refresh_controls()
            if not bool(self._manager.active_status().get("can_stop")):
                return
        try:
            if not bool(self._manager.active_status().get("can_stop")):
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Нет активного запуска для остановки")),
                    color="gray",
                )
                return
            if self._manager.stop_active():
                self.append_log("[Execution stopped by user]")
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "⏹ Остановка выполнения…")), color="orange"
                )
            else:
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Нет активного запуска для остановки")),
                    color="gray",
                )
        except Exception as exc:
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "❌ Ошибка остановки: {error}",
                )).format(error=exc),
                color="red",
            )
            notifications.warning(
                self._parent,
                self._translate("Ошибка"),
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "Не удалось остановить выполнение:\n{error}",
                )).format(
                    error=exc
                ),
            )
        finally:
            self.refresh_controls()

    def restart(self) -> None:
        if self._ports.external_execution_active():
            return
        status = self._manager.active_status()
        if not status.get("can_restart") or not status.get("path"):
            self._ports.set_status(self._translate(QT_TRANSLATE_NOOP(
                "CodegenWidget",
                "Нет активного запуска для перезапуска",
            )), color="gray")
            return
        path = Path(status["path"])
        def prepared():
            current = self._manager.active_status()
            if (current.get("path") != status.get("path")
                    or current.get("runner_id") != status.get("runner_id")):
                self._ports.set_status(self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget", "Цель запуска изменилась. Повторите перезапуск.")), color="orange")
                return
            self._restart_prepared()
        self._prepare_candidate(path, prepared)

    def _restart_prepared(self) -> None:
        try:
            if not bool(self._manager.active_status().get("can_restart")):
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "Нет активного запуска для перезапуска")),
                    color="gray",
                )
                return
            self._clear_log()
            if not self._manager.restart_active():
                raise RuntimeError(QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "Runner не поддерживает перезапуск",
                ))
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "↻ Перезапуск запрошен")), color="#f0ad4e"
            )
            self._ports.show_execution()
        except Exception as exc:
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "❌ Ошибка перезапуска: {error}",
                )).format(error=exc),
                color="red",
            )
            notifications.warning(
                self._parent,
                self._translate("Ошибка"),
                self._translate(
                    QT_TRANSLATE_NOOP("CodegenWidget", "Не удалось перезапустить выполнение:\n{error}")
                ).format(error=exc),
            )
        finally:
            self.refresh_controls()

    def append_log(self, text: str) -> None:
        if not text or self._view.runtime_log is None:
            return
        try:
            self._view.runtime_log.moveCursor(QTextCursor.MoveOperation.End)
            self._view.runtime_log.insertPlainText(text)
            if not text.endswith("\n"):
                self._view.runtime_log.insertPlainText("\n")
            self._view.runtime_log.moveCursor(QTextCursor.MoveOperation.End)
        except Exception:
            pass

    def set_runtime_status(self, text: str, color: str) -> None:
        self._ports.set_status(text, color=color)
        self.refresh_controls()

    def open_log_file(self) -> None:
        try:
            log_path = self._manager.active_status().get("log_path")
            if not log_path:
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "⚠️ Лог запуска недоступен")), color="orange"
                )
                return
            target = Path(log_path)
            if not target.exists():
                self._ports.set_status(
                    self._translate("⚠️ Файл лога запуска не найден"),
                    color="orange",
                )
                return
            subprocess.run(["explorer", "/select,", str(target)], check=False)
            self._ports.set_status(
                self._translate("✅ Открыт лог запуска"), color="green"
            )
        except Exception as exc:
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "❌ Не удалось открыть лог запуска: {error}",
                )).format(
                    error=exc
                ),
                color="red",
            )
        finally:
            self.refresh_controls()

    def open_workdir(self) -> None:
        try:
            path = self._manager.active_status().get("path")
            if not path:
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "⚠️ Папка запуска недоступна",
                    )), color="orange"
                )
                return
            target = Path(path)
            folder = target if target.is_dir() else target.parent
            if not folder.exists():
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP(
                        "CodegenWidget",
                        "⚠️ Папка запуска не найдена",
                    )), color="orange"
                )
                return
            subprocess.run(["explorer", str(folder)], check=False)
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", "✅ Открыта папка запуска")), color="green"
            )
        except Exception as exc:
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP(
                    "CodegenWidget",
                    "❌ Не удалось открыть папку запуска: {error}",
                )).format(
                    error=exc
                ),
                color="red",
            )
        finally:
            self.refresh_controls()

    def refresh_controls(self) -> None:
        try:
            status = self._manager.active_status()
        except Exception:
            status = {}
        is_running = bool(status.get("is_running"))
        can_stop = bool(status.get("can_stop"))
        can_restart = bool(status.get("can_restart"))
        has_path = bool(status.get("path"))
        has_log = bool(status.get("log_path"))
        can_fix = bool(
            has_path
            and (has_log or self._ports.has_runtime_summary())
            and self._manager.should_use_runtime_fix_context()
        )
        has_history = bool(self._manager.collect_recent_history_text(limit=5).strip())
        has_diagnostics = bool(
            self._manager.collect_recent_diagnostics_entries(limit=5)
        )
        external = self._ports.external_execution_active()
        self._set_enabled(self._view.run_button, not self._preparing and not external)
        self._set_enabled(self._view.stop_button, external or self._preparing or (can_stop and is_running))
        self._set_enabled(self._view.restart_button, not self._preparing and not external and can_restart)
        self._set_enabled(self._view.open_log_button, has_log)
        self._set_enabled(self._view.open_directory_button, has_path)
        self._set_enabled(self._view.directory_action, has_path)
        self._set_enabled(self._view.fix_button, can_fix)
        if self._view.fix_button is not None:
            self._view.fix_button.setVisible(can_fix)
        self._set_enabled(self._view.history_button, has_history)
        self._set_enabled(self._view.history_action, has_history)
        self._set_enabled(self._view.export_button, has_path)
        self._set_enabled(self._view.diagnostics_button, has_diagnostics)

    def _clear_log(self) -> None:
        if self._view.runtime_log is not None:
            self._view.runtime_log.clear()

    @staticmethod
    def _set_enabled(control: Any, enabled: bool) -> None:
        if control is not None:
            control.setEnabled(enabled)


__all__ = [
    "CodegenRuntimeExecutionController",
    "RuntimeExecutionPorts",
    "RuntimeExecutionView",
]
