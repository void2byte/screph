from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP

from ui_common import notifications
from ui_common.palette import make_secondary

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtWidgets import QLabel, QWidget

from ..agent_core import (
    build_diagnostics_bundle_context,
    build_runtime_debug_context,
)
from .dialogs import show_runtime_diagnostics_dialog, show_runtime_history_dialog


@dataclass
class RuntimeDiagnosticsState:
    pending_runtime_debug: Any = None
    pending_diagnostics_bundle: Any = None
    last_summary: dict[str, object] | None = None
    last_result_material_key: str = ""
    last_diagnostics_key: str = ""
    last_diagnostics_path: Path | None = None

    def __post_init__(self) -> None:
        if self.last_summary is None:
            self.last_summary = {}


@dataclass(frozen=True)
class RuntimeDiagnosticsPorts:
    set_chat_input: Callable[..., None]
    show_builder: Callable[[], None]
    add_material: Callable[..., str]
    material_title: Callable[[str], str]
    append_chat: Callable[[str, str], None]
    send_chat: Callable[[], None]
    add_attachments: Callable[[list[Path] | list[str]], object]
    attachment_path_key: Callable[[Path], str]
    set_status: Callable[..., None]


class CodegenRuntimeDiagnosticsController:
    """Owns run diagnostics state and its handoff into an OpenHands turn."""

    runtime_fix_intent_message = (
        "Исправь текущий код по результатам запуска. "
        "Предложи правки, которые устранят проблему, сохранив исходный сценарий автоматизации."
    )
    diagnostics_bundle_intent_message = (
        "Проанализируй приложенную диагностику запуска и предложи причину проблемы или правки кода."
    )

    def __init__(
        self,
        *,
        parent: QWidget,
        manager: Any,
        summary_label: QLabel,
        translate: Callable[[str], str],
        ports: RuntimeDiagnosticsPorts,
    ) -> None:
        self._parent = parent
        self._manager = manager
        self._summary_label = summary_label
        self._translate = translate
        self._ports = ports
        self.state = RuntimeDiagnosticsState()

    def compose_fix_message(self) -> str:
        if not self._manager.should_use_runtime_fix_context():
            return ""
        return self.runtime_fix_intent_message

    def stage_runtime_context(self) -> bool:
        self.state.pending_runtime_debug = build_runtime_debug_context(
            manager=self._manager,
            summary=self.state.last_summary or {},
            max_log_chars=5000,
        )
        self.state.pending_diagnostics_bundle = build_diagnostics_bundle_context(
            manager=self._manager,
            bundle_path=self.state.last_diagnostics_path,
            max_summary_chars=5000,
        )
        return (
            self.state.pending_runtime_debug is not None
            or self.state.pending_diagnostics_bundle is not None
        )

    def stage_bundle(self, bundle_dir: Path) -> bool:
        self.state.pending_diagnostics_bundle = build_diagnostics_bundle_context(
            manager=self._manager,
            bundle_path=bundle_dir,
            max_summary_chars=5000,
        )
        if self.state.pending_diagnostics_bundle is None:
            return False
        if self.state.pending_runtime_debug is None:
            self.state.pending_runtime_debug = build_runtime_debug_context(
                manager=self._manager,
                summary=self.state.last_summary or {},
                max_log_chars=5000,
            )
        return True

    def consume_request_context(self) -> tuple[Any, Any]:
        result = (
            self.state.pending_runtime_debug,
            self.state.pending_diagnostics_bundle,
        )
        self.state.pending_runtime_debug = None
        self.state.pending_diagnostics_bundle = None
        return result

    def request_context(self) -> tuple[Any, Any]:
        return (
            self.state.pending_runtime_debug,
            self.state.pending_diagnostics_bundle,
        )

    def start_fix_preview(self) -> None:
        edit_message = self.compose_fix_message()
        if not edit_message or not self.stage_runtime_context():
            policy = str(self._manager.runtime_fix_policy() or "").strip()
            notifications.warning(
                self._parent,
                self._translate("Ошибка"),
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Автоконтекст запуска для Screph Code недоступен.'))
                + (
                    "\n\n"
                    + self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Текущая политика: {policy}')).format(
                        policy=policy
                    )
                    if policy
                    else ""
                ),
            )
            return
        paths = self.collect_fix_attachment_paths()
        if paths:
            self._ports.add_attachments(paths)
        self._ports.set_chat_input(edit_message)
        try:
            material_id = self._ports.add_material(
                title=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Контекст запуска')),
                kind="runtime_debug",
                text=edit_message,
                op="runtime_fix",
            )
            self._ports.append_chat(
                "runtime",
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Сохранён контекст запуска: '))
                + self._ports.material_title(material_id),
            )
        except Exception:
            pass
        self._ports.append_chat(
            "runtime",
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Отправляю диагностику запуска в Screph Code')),
        )
        self._ports.send_chat()

    def collect_fix_attachment_paths(self) -> list[Path]:
        if not self._manager.should_attach_runtime_fix_files():
            return []
        items: list[Path] = []
        seen: set[str] = set()

        def add(path_like: object) -> None:
            if not path_like:
                return
            try:
                path = Path(path_like)
                if not path.exists() or not path.is_file():
                    return
            except Exception:
                return
            key = self._ports.attachment_path_key(path)
            if key in seen:
                return
            seen.add(key)
            items.append(path)

        try:
            debug = self._manager.collect_active_debug_context(max_log_chars=5000)
        except Exception:
            debug = {}
        add(debug.get("path"))
        add(debug.get("log_path"))

        if self.state.last_diagnostics_path:
            try:
                payload = self._manager.load_diagnostics_bundle(
                    self.state.last_diagnostics_path
                )
            except Exception:
                payload = {}
            for file_path in list(payload.get("file_paths") or []):
                add(file_path)
        return items[:8]

    def set_summary(self, summary: dict[str, object]) -> None:
        self.state.last_summary = dict(summary or {})
        self._capture_result_material(self.state.last_summary)
        self._auto_export(self.state.last_summary)
        try:
            state = str(summary.get("state") or "").strip()
            current_step = str(summary.get("current_step") or "").strip()
            last_warning = str(summary.get("last_warning") or "").strip()
            last_error = str(summary.get("last_error") or "").strip()
            error_count = int(summary.get("error_count") or 0)
            duration_s = float(summary.get("duration_s") or 0.0)
            metrics = summary.get("metrics") or {}
            metrics_text = ""
            if isinstance(metrics, dict) and metrics:
                metrics_text = ", ".join(
                    f"{key}={value}" for key, value in list(metrics.items())[:4]
                )
            chunks = [
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Состояние: {state}')).format(
                    state=state or self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'ожидание'))
                ),
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Длительность: {seconds:.1f} с')).format(
                    seconds=duration_s
                ),
            ]
            if current_step:
                chunks.append(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Шаг: {step}')).format(step=current_step)
                )
            if error_count:
                chunks.append(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Ошибки: {count}')).format(count=error_count)
                )
            if last_warning:
                chunks.append(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Предупреждение: {warning}')).format(
                        warning=last_warning
                    )
                )
            if last_error:
                chunks.append(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Последняя ошибка: {error}')).format(
                        error=last_error
                    )
                )
            if metrics_text:
                chunks.append(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Метрики: {metrics}')).format(
                        metrics=metrics_text
                    )
                )
            color = "gray"
            if state in {"running", "loop", "started"}:
                color = "#4caf50"
            elif state in {"error", "failed"}:
                color = "#d9534f"
            elif state == "stopped":
                color = "#f0ad4e"
            self._summary_label.setText(" | ".join(chunks))
            self._summary_label.setStyleSheet(f"color: {color};")
        except Exception:
            self._summary_label.setText(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Консоль запуска: сводка недоступна'))
            )
            make_secondary(self._summary_label)

    def _capture_result_material(self, summary: dict[str, object]) -> None:
        state = str(summary.get("state") or "").strip().lower()
        if state not in {"error", "finished", "stopped"}:
            return
        current_step = str(summary.get("current_step") or "").strip()
        last_error = str(summary.get("last_error") or "").strip()
        key = "|".join(
            [state, current_step, last_error, str(summary.get("duration_s") or "")]
        )
        if not key or key == self.state.last_result_material_key:
            return
        self.state.last_result_material_key = key
        try:
            debug = self._manager.collect_active_debug_context(max_log_chars=4000)
        except Exception:
            debug = {}
        parts = [
            f"state={state}",
            f"current_step={current_step}",
            f"last_error={last_error}",
            f"error_count={int(summary.get('error_count') or 0)}",
            f"duration_s={summary.get('duration_s') or 0}",
        ]
        log_tail = str(debug.get("log_tail") or "").strip()
        if log_tail:
            parts.extend(["", "log_tail:", log_tail])
        titles = {
            "error": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Ошибка запуска')),
            "finished": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Запуск завершён')),
            "stopped": self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Запуск остановлен')),
        }
        self._ports.add_material(
            title=titles[state],
            kind="run_result",
            text="\n".join(parts).strip(),
            op="run_result",
        )

    def _register_bundle_material(
        self,
        bundle_path: Path,
        *,
        announce: bool = True,
        open_folder: bool = False,
    ) -> None:
        target = Path(bundle_path)
        lines = [
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Папка диагностики: {path}')).format(path=target),
            "",
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Содержимое:')),
        ]
        try:
            lines.extend(
                item.name
                for item in sorted(target.iterdir(), key=lambda path: path.name.lower())
            )
        except Exception:
            pass
        material_id = self._ports.add_material(
            title=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Диагностика запуска')),
            kind="run_diagnostics",
            text="\n".join(lines),
            op="run_diagnostics",
        )
        if announce:
            self._ports.append_chat(
                "runtime",
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Сохранена диагностика запуска: '))
                + self._ports.material_title(material_id),
            )
        if open_folder:
            subprocess.run(["explorer", str(target)], check=False)

    def _auto_export(self, summary: dict[str, object]) -> None:
        if not self._manager.should_auto_export_diagnostics(summary):
            return
        state = str(summary.get("state") or "").strip().lower()
        current_step = str(summary.get("current_step") or "").strip()
        last_error = str(summary.get("last_error") or "").strip()
        key = "|".join(
            [state, current_step, last_error, str(summary.get("duration_s") or "")]
        )
        if not key or key == self.state.last_diagnostics_key:
            return
        try:
            bundle_dir = self._manager.export_active_diagnostics_bundle()
        except Exception:
            return
        if bundle_dir is None:
            return
        self.state.last_diagnostics_key = key
        self.state.last_diagnostics_path = Path(bundle_dir)
        try:
            self._register_bundle_material(Path(bundle_dir))
        except Exception:
            pass

    def _open_path(
        self,
        target_path: Path,
        *,
        select_file: bool,
        success_text: str,
        missing_text: str,
        error_prefix: str,
    ) -> bool:
        try:
            target = Path(target_path)
            if not target.exists():
                self._ports.set_status(missing_text, color="orange")
                return False
            if select_file:
                subprocess.run(["explorer", "/select,", str(target)], check=False)
            else:
                folder = target if target.is_dir() else target.parent
                if not folder.exists():
                    self._ports.set_status(missing_text, color="orange")
                    return False
                subprocess.run(["explorer", str(folder)], check=False)
            self._ports.set_status(success_text, color="green")
            return True
        except Exception as exc:
            self._ports.set_status(f"{error_prefix}: {exc}", color="red")
            return False

    def open_history_script(self, target_path: Path) -> None:
        self._open_path(
            target_path,
            select_file=True,
            success_text=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '✅ Открыт файл запуска')),
            missing_text=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '⚠️ Файл запуска не найден')),
            error_prefix=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '❌ Не удалось открыть файл запуска')),
        )

    def open_history_log(self, target_path: Path) -> None:
        self._open_path(
            target_path,
            select_file=True,
            success_text=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '✅ Открыт лог запуска')),
            missing_text=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '⚠️ Файл лога запуска не найден')),
            error_prefix=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '❌ Не удалось открыть лог запуска')),
        )

    def open_bundle(self, bundle_dir: Path) -> None:
        self._open_path(
            bundle_dir,
            select_file=False,
            success_text=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '✅ Открыта папка диагностики')),
            missing_text=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '⚠️ Папка диагностики не найдена')),
            error_prefix=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '❌ Не удалось открыть папку диагностики')),
        )

    def open_diagnostics_file(self, target_path: Path) -> None:
        self._open_path(
            target_path,
            select_file=True,
            success_text=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '✅ Открыт файл диагностики')),
            missing_text=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '⚠️ Файл диагностики не найден')),
            error_prefix=self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '❌ Не удалось открыть файл диагностики')),
        )

    def send_bundle_to_builder(self, bundle_dir: Path) -> None:
        try:
            target = Path(bundle_dir)
            if not target.exists():
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '⚠️ Папка диагностики не найдена')),
                    color="orange",
                )
                return
            payload = self._manager.load_diagnostics_bundle(target)
            file_paths: list[str] = []
            for raw in list(payload.get("file_paths") or []):
                candidate = Path(str(raw))
                if candidate.exists() and candidate.is_file():
                    file_paths.append(str(candidate))
            if file_paths:
                self._ports.add_attachments(file_paths)
            self.stage_bundle(target)
            self._ports.set_chat_input(
                self.diagnostics_bundle_intent_message,
                only_if_empty=True,
            )
            self._ports.show_builder()
            self.state.last_diagnostics_path = target
            self._ports.append_chat(
                "runtime",
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Диагностика добавлена в Screph Code: ')) + target.name,
            )
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '✅ Диагностика добавлена в Screph Code')),
                color="green",
            )
        except Exception as exc:
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '❌ Не удалось добавить диагностику в Screph Code: {error}')).format(error=exc),
                color="red",
            )

    def show_history(self) -> None:
        try:
            entries = self._manager.collect_recent_history_entries(limit=120)
            if not entries:
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '⚠️ История запусков пуста')),
                    color="orange",
                )
                return
            show_runtime_history_dialog(
                self._parent,
                entries,
                open_script=self.open_history_script,
                open_log=self.open_history_log,
            )
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '✅ Открыта история запусков')), color="green"
            )
        except Exception as exc:
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '❌ Ошибка истории запусков: {error}')).format(
                    error=exc
                ),
                color="red",
            )

    def export_bundle(self) -> None:
        try:
            bundle_dir = self._manager.export_active_diagnostics_bundle()
            if bundle_dir is None:
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '⚠️ Нет активной диагностики запуска для сохранения')),
                    color="orange",
                )
                return
            bundle_path = Path(bundle_dir)
            self.state.last_diagnostics_path = bundle_path
            self._register_bundle_material(
                bundle_path,
                announce=True,
                open_folder=True,
            )
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '✅ Диагностика сохранена')), color="green"
            )
        except Exception as exc:
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '❌ Не удалось сохранить диагностику: {error}')).format(error=exc),
                color="red",
            )

    def show_diagnostics(self) -> None:
        try:
            entries = self._manager.collect_recent_diagnostics_entries(limit=50)
            if not entries:
                self._ports.set_status(
                    self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '⚠️ Диагностика пока отсутствует')),
                    color="orange",
                )
                return
            show_runtime_diagnostics_dialog(
                self._parent,
                entries,
                load_bundle=self._manager.load_diagnostics_bundle,
                open_bundle=self.open_bundle,
                open_log_tail=self.open_diagnostics_file,
                send_to_builder=self.send_bundle_to_builder,
            )
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '✅ Открыта панель диагностики')), color="green"
            )
        except Exception as exc:
            self._ports.set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", '❌ Ошибка панели диагностики: {error}')).format(
                    error=exc
                ),
                color="red",
            )


__all__ = [
    "CodegenRuntimeDiagnosticsController",
    "RuntimeDiagnosticsPorts",
    "RuntimeDiagnosticsState",
]
