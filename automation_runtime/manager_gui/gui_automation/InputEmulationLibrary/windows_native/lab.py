#!/usr/bin/env python
"""Standalone Windows native-input laboratory with guarded test actions."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

if "--offscreen-smoke" in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt, QT_TRANSLATE_NOOP, QThreadPool, QTimer, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from utils.app_paths import get_runtime_file

from screph_input.windows_native.backends import (
    BACKEND_FAKER_INPUT,
    BACKEND_PS2_FILTER,
    BACKEND_SEND_INPUT,
    BACKEND_VHF,
    BackendProbe,
    NativeInputBackend,
    Win32InputApi,
    create_windows_input_backends,
    probe_i8042_environment,
)
from .diagnostic_common import ActionWorker, InputTarget, JsonlSessionLog
from screph_input.input_devices.emergency import input_safety_coordinator


def default_log_path() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return get_runtime_file(
        "automation_runtime",
        "manager_gui",
        "gui_automation",
        "InputEmulationLibrary",
        "test_logs",
        f"windows-native-input-{stamp}.jsonl",
    )


class WindowsNativeInputLabWindow(QMainWindow):
    ACTION_LABELS = {
        "probe": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Диагностика backend"),
        "probe_all": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Диагностика окружения"),
        "connect": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Подключение"),
        "disconnect": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Отключение"),
        "release_all": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Аварийное отпускание"),
        "move": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Перемещение мыши"),
        "click": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Одиночный клик"),
        "double_click": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Двойной клик"),
        "scroll": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Прокрутка"),
        "type_text": QT_TRANSLATE_NOOP("WindowsNativeInputLabWindow", "Ввод текста"),
    }

    def __init__(
        self,
        log_path: Path | None = None,
        *,
        backends: dict[str, NativeInputBackend] | None = None,
    ) -> None:
        super().__init__()
        self.backends = backends or create_windows_input_backends()
        self.session_log = JsonlSessionLog(log_path or default_log_path())
        self.event_counts: Counter[str] = Counter()
        self.thread_pool = QThreadPool(self)
        self.thread_pool.setMaxThreadCount(2)
        self._workers: dict[str, ActionWorker] = {}
        self._cancel_input = threading.Event()
        self._closing = False
        self._connected_backend: str | None = None
        self._safety = input_safety_coordinator()
        self._safety.register(self)

        self.setWindowTitle(self.tr("Screph — лаборатория нативного ввода Windows"))
        self.resize(1080, 760)
        self.setMinimumSize(850, 640)
        self._setup_ui()
        self._connect_signals()
        self._select_default_backend()
        self._record(
            "INFO",
            "session_started",
            log_path=str(self.session_log.path),
            available_backends=sorted(self.backends),
        )

    def _setup_ui(self) -> None:
        root = QWidget(self)
        layout = QVBoxLayout(root)
        title = QLabel(self.tr("Лаборатория нативного ввода Windows"))
        title.setStyleSheet("font-size: 21px; font-weight: 700;")
        layout.addWidget(title)
        intro = QLabel(
            self.tr("Автономная проверка Win32, подписанного FakerInput Virtual HID и "
            "экспериментальных VHF/PS/2 путей. При первом подключении FakerInput "
            "Windows покажет один стандартный UAC-запрос.")
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        backend_box = QGroupBox(self.tr("Бэкенд"))
        backend_layout = QGridLayout(backend_box)
        backend_layout.addWidget(QLabel(self.tr("Режим:")), 0, 0)
        self.backend_combo = QComboBox()
        self.backend_combo.addItem(self.tr("Win32 SendInput (готов)"), BACKEND_SEND_INPUT)
        self.backend_combo.addItem(
            self.tr("Стандартные HID-клавиатура и мышь / FakerInput"),
            BACKEND_FAKER_INPUT,
        )
        self.backend_combo.addItem(self.tr("Screph VHF (не подписан)"), BACKEND_VHF)
        self.backend_combo.addItem(
            self.tr("PS/2 filter / i8042prt (экспериментально)"), BACKEND_PS2_FILTER
        )
        backend_layout.addWidget(self.backend_combo, 0, 1)
        self.probe_button = QPushButton(self.tr("Проверить"))
        self.connect_button = QPushButton(self.tr("Подключить"))
        self.disconnect_button = QPushButton(self.tr("Отключить"))
        backend_layout.addWidget(self.probe_button, 0, 2)
        backend_layout.addWidget(self.connect_button, 0, 3)
        backend_layout.addWidget(self.disconnect_button, 0, 4)
        self.backend_detail = QLabel()
        self.backend_detail.setWordWrap(True)
        self.backend_detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        backend_layout.addWidget(self.backend_detail, 1, 0, 1, 4)
        self.status_label = QLabel(self.tr("Не подключено"))
        self.status_label.setObjectName("nativeStatus")
        backend_layout.addWidget(self.status_label, 1, 4)
        layout.addWidget(backend_box)

        diagnostic_box = QGroupBox(self.tr("Окружение Windows"))
        diagnostic_layout = QHBoxLayout(diagnostic_box)
        self.environment_label = QLabel(self.tr("Диагностика ещё не выполнялась"))
        self.environment_label.setWordWrap(True)
        self.environment_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.probe_all_button = QPushButton(self.tr("Обновить диагностику"))
        diagnostic_layout.addWidget(self.environment_label, 1)
        diagnostic_layout.addWidget(self.probe_all_button)
        layout.addWidget(diagnostic_box)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        controls = QWidget()
        controls_layout = QVBoxLayout(controls)

        safety_box = QGroupBox(self.tr("Безопасность"))
        safety_layout = QVBoxLayout(safety_box)
        self.arm_checkbox = QCheckBox(self.tr("Разрешить генерацию ввода"))
        self.release_button = QPushButton(self.tr("ОТПУСТИТЬ ВСЕ КЛАВИШИ И КНОПКИ"))
        self.release_button.setObjectName("nativeReleaseButton")
        safety_layout.addWidget(self.arm_checkbox)
        safety_layout.addWidget(self.release_button)
        controls_layout.addWidget(safety_box)

        tests_box = QGroupBox(self.tr("Тесты"))
        tests_layout = QGridLayout(tests_box)
        self.move_button = QPushButton(self.tr("1. Навести на цель"))
        self.click_button = QPushButton(self.tr("2. Клик"))
        self.double_click_button = QPushButton(self.tr("3. Двойной клик"))
        self.scroll_button = QPushButton(self.tr("4. Колесо вниз"))
        tests_layout.addWidget(self.move_button, 0, 0)
        tests_layout.addWidget(self.click_button, 0, 1)
        tests_layout.addWidget(self.double_click_button, 1, 0)
        tests_layout.addWidget(self.scroll_button, 1, 1)
        self.test_text = QLineEdit("Screph native input test 123")
        self.test_text.setMaxLength(120)
        self.type_button = QPushButton(self.tr("5. Напечатать в поле"))
        tests_layout.addWidget(self.test_text, 2, 0, 1, 2)
        tests_layout.addWidget(self.type_button, 3, 0, 1, 2)
        controls_layout.addWidget(tests_box)
        controls_layout.addStretch(1)

        self.target = InputTarget()
        splitter.addWidget(controls)
        splitter.addWidget(self.target)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)

        log_box = QGroupBox(self.tr("Журнал сеанса"))
        log_layout = QVBoxLayout(log_box)
        self.log_path_label = QLabel(str(self.session_log.path))
        self.log_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.document().setMaximumBlockCount(1000)
        log_buttons = QHBoxLayout()
        self.copy_report_button = QPushButton(self.tr("Скопировать отчёт"))
        self.open_log_button = QPushButton(self.tr("Открыть папку"))
        self.clear_log_button = QPushButton(self.tr("Очистить экран"))
        log_buttons.addWidget(self.copy_report_button)
        log_buttons.addWidget(self.open_log_button)
        log_buttons.addWidget(self.clear_log_button)
        log_buttons.addStretch(1)
        log_layout.addWidget(self.log_path_label)
        log_layout.addWidget(self.log_view, 1)
        log_layout.addLayout(log_buttons)
        layout.addWidget(log_box, 1)

        root.setStyleSheet("""
            QFrame#nativeMousePad {
                background: palette(base);
                border: 2px dashed palette(highlight);
                border-radius: 8px;
                color: palette(text);
            }
            QPushButton#nativeReleaseButton {
                background: #b42318;
                color: white;
                font-weight: 700;
                padding: 7px;
            }
            QLabel#nativeStatus { font-weight: 700; }
            """)
        self.setCentralWidget(root)

    def _connect_signals(self) -> None:
        self.backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        self.probe_button.clicked.connect(self._probe_selected)
        self.probe_all_button.clicked.connect(self._probe_environment)
        self.connect_button.clicked.connect(self._connect_backend)
        self.disconnect_button.clicked.connect(self._disconnect_backend)
        self.release_button.clicked.connect(self._release_all)
        self.arm_checkbox.toggled.connect(self._update_buttons)
        self.move_button.clicked.connect(self._move_test)
        self.click_button.clicked.connect(lambda: self._click_test(1))
        self.double_click_button.clicked.connect(lambda: self._click_test(2))
        self.scroll_button.clicked.connect(self._scroll_test)
        self.type_button.clicked.connect(self._type_test)
        self.target.event_captured.connect(self._on_target_event)
        self.copy_report_button.clicked.connect(self._copy_report)
        self.open_log_button.clicked.connect(self._open_log_folder)
        self.clear_log_button.clicked.connect(self.log_view.clear)

    def _select_default_backend(self) -> None:
        index = self.backend_combo.findData(BACKEND_SEND_INPUT)
        self.backend_combo.setCurrentIndex(max(index, 0))
        self._refresh_backend_detail()
        self._update_buttons()

    def current_backend_id(self) -> str:
        return str(self.backend_combo.currentData())

    def current_backend(self) -> NativeInputBackend:
        return self.backends[self.current_backend_id()]

    def _on_backend_changed(self) -> None:
        self._connected_backend = None
        self.status_label.setText(self.tr("Не подключено"))
        self.arm_checkbox.setChecked(False)
        self._refresh_backend_detail()
        self._record("INFO", "backend_changed", backend=self.current_backend_id())

    def _refresh_backend_detail(self) -> None:
        backend_id = self.current_backend_id()
        if backend_id == BACKEND_SEND_INPUT:
            detail = (
                QCoreApplication.translate(
                    "AutomationMessages",
                    "User32.SendInput; работает без драйвера. Low-level hooks получают "
                    "признак injected, поэтому это контрольный, а не device-like режим.",
                )
            )
        elif backend_id == BACKEND_FAKER_INPUT:
            detail = (
                QCoreApplication.translate(
                    "AutomationMessages",
                    "FakerInput 0.1.1: подписанный UMDF Virtual HID. Официальный MSI "
                    "встроен в приложение и устанавливается с одним UAC-запросом; WDK и "
                    "дополнительные runtime-компоненты не нужны.",
                )
            )
        elif backend_id == BACKEND_VHF:
            detail = (
                QCoreApplication.translate(
                    "AutomationMessages",
                    "Ожидается подписанный KMDF/VHF драйвер и control device "
                    "\\\\.\\ScrephVhfInput. Установка из лаборатории не выполняется.",
                )
            )
        else:
            detail = (
                QCoreApplication.translate(
                    "AutomationMessages",
                    "Ожидаются два подписанных фильтра стека i8042prt: "
                    "\\\\.\\ScrephPs2Keyboard и \\\\.\\ScrephPs2Mouse. Использовать только "
                    "на тестовой машине.",
                )
            )
        self.backend_detail.setText(detail)

    def _probe_selected(self) -> None:
        backend = self.current_backend()
        self._run_action("probe", lambda: backend.probe())

    def _probe_environment(self) -> None:
        def operation() -> dict[str, Any]:
            environment = probe_i8042_environment()
            try:
                environment["is_admin"] = Win32InputApi().is_admin()
            except Exception as exc:
                environment["admin_probe_error"] = str(exc)
            environment["backends"] = {
                backend_id: vars(backend.probe())
                for backend_id, backend in self.backends.items()
            }
            return environment

        self._run_action("probe_all", operation)

    def _connect_backend(self) -> None:
        backend_id = self.current_backend_id()
        backend = self.current_backend()

        def operation() -> dict[str, Any]:
            if not backend.initialize():
                raise RuntimeError("Backend returned a failed handshake")
            return {"backend": backend_id, "connected": True}

        self._run_action("connect", operation)

    def _disconnect_backend(self) -> None:
        backend_id = self.current_backend_id()
        backend = self.current_backend()

        def operation() -> dict[str, Any]:
            backend.cleanup()
            return {"backend": backend_id, "connected": False}

        self._run_action("disconnect", operation)

    def _release_all(self) -> None:
        self._cancel_input.set()

        def operation() -> dict[str, Any]:
            results = {}
            for backend_id, backend in self.backends.items():
                try:
                    results[backend_id] = bool(backend.stop_input())
                except Exception as exc:
                    results[backend_id] = f"error: {exc}"
            return results

        self._run_action("release_all", operation, allow_parallel=True)

    def _move_test(self) -> None:
        backend = self.current_backend()
        x, y = self.target.mouse_target_center()

        def operation() -> dict[str, Any]:
            backend.move_to(x, y)
            return {"target": [x, y], "actual": list(backend.get_cursor_position())}

        self._run_action("move", operation)

    def _click_test(self, clicks: int) -> None:
        backend = self.current_backend()
        x, y = self.target.mouse_target_center()
        action = "double_click" if clicks == 2 else "click"

        def operation() -> dict[str, Any]:
            backend.move_to(x, y)
            completed = 0
            for index in range(clicks):
                if self._cancel_input.is_set():
                    return {"clicks": completed, "cancelled": True}
                backend.mouse_press("left")
                try:
                    time.sleep(0.04)
                finally:
                    backend.mouse_release("left")
                completed += 1
                if index + 1 < clicks:
                    time.sleep(0.14)
            return {"clicks": completed, "position": [x, y]}

        self._run_action(action, operation)

    def _scroll_test(self) -> None:
        backend = self.current_backend()
        x, y = self.target.mouse_target_center()

        def operation() -> dict[str, Any]:
            backend.move_to(x, y)
            completed = 0
            for _ in range(3):
                if self._cancel_input.is_set():
                    return {"steps": -completed, "cancelled": True}
                backend.scroll(-1, 0)
                completed += 1
                time.sleep(0.03)
            return {"steps": -completed, "position": [x, y]}

        self._run_action("scroll", operation)

    def _type_test(self) -> None:
        backend = self.current_backend()
        text = self.test_text.text()
        if not text:
            self._record("WARNING", "type_text_skipped", reason="empty text")
            return
        self.target.keyboard_target.clear()
        self.target.keyboard_target.setFocus(Qt.FocusReason.OtherFocusReason)
        self.raise_()
        self.activateWindow()

        def operation() -> dict[str, Any]:
            backend.validate_text(text)
            backend.initialize()
            for index, character in enumerate(text):
                if self._cancel_input.is_set():
                    return {"characters": index, "cancelled": True}
                backend.key_press_with_delay(character, 45)
                time.sleep(0.012)
            return {"characters": len(text)}

        QTimer.singleShot(120, lambda: self._run_action("type_text", operation))

    def _run_action(
        self,
        action: str,
        operation: Callable[[], Any],
        *,
        allow_parallel: bool = False,
    ) -> None:
        if self._closing:
            return
        if not allow_parallel and self._workers:
            self._record("WARNING", "action_skipped", action=action, reason="busy")
            return
        if action not in {
            "probe",
            "probe_all",
            "connect",
            "disconnect",
            "release_all",
        }:
            if not self.arm_checkbox.isChecked():
                self._record(
                    "WARNING", "action_blocked", action=action, reason="not armed"
                )
                return
            self._cancel_input.clear()

        if action not in {"probe", "probe_all", "disconnect", "release_all"}:
            try:
                ticket = self._safety.reserve_ticket(receiver=self)
            except Exception as exc:
                self._record("WARNING", "action_blocked", action=action, reason=str(exc))
                return
            original_operation = operation
            def operation():
                self._safety.ensure_ready()
                self._safety.wait_until_armed(ticket, cancel_event=self._cancel_input)
                with self._safety.command_scope(ticket):
                    return original_operation()

        worker_id = uuid.uuid4().hex
        worker = ActionWorker(action, operation)
        worker.signals.result.connect(self._on_action_result)
        worker.signals.failed.connect(self._on_action_failed)
        worker.signals.finished.connect(
            lambda _action, wid=worker_id: self._on_action_finished(wid)
        )
        self._workers[worker_id] = worker
        self.status_label.setText(self.tr('Выполняется: {0}').format(self.tr(self.ACTION_LABELS[action])))
        self._record(
            "INFO",
            "action_started",
            action=action,
            backend=self.current_backend_id(),
        )
        self._update_buttons()
        self.thread_pool.start(worker)

    @property
    def input_receiving(self):
        return not self._closing and bool(self._workers)

    def release_for_emergency(self):
        self._cancel_input.set()
        receipts = []
        for backend_id, backend in self.backends.items():
            try:
                confirmed = backend.stop_input()
                receipts.append({"backend": backend_id, "status": "confirmed" if confirmed else "unknown"})
            except Exception as exc:
                receipts.append({"backend": backend_id, "status": "unknown", "detail": str(exc)[:300]})
        return {"status": "confirmed" if all(row["status"] == "confirmed" for row in receipts) else "unknown",
                "backends": receipts}

    def _on_action_result(self, action: str, result: object) -> None:
        if action == "connect":
            self._connected_backend = self.current_backend_id()
        elif action == "disconnect":
            self._connected_backend = None
        elif action == "probe" and isinstance(result, BackendProbe):
            self.backend_detail.setText(
                self.tr('{0}: {1}').format(
                    self.tr('Доступен') if result.available else self.tr('Недоступен'),
                    result.detail,
                )
            )
        elif action == "probe_all" and isinstance(result, dict):
            ids = ", ".join(result.get("ps2_pnp_ids", [])) or self.tr("не найдены")
            driver_states = ", ".join(
                self.tr("{key}={state}").format(
                    key=key,
                    state=self.tr("да") if value.get("available") else self.tr("нет"),
                )
                for key, value in result.get("backends", {}).items()
            )
            self.environment_label.setText(
                self.tr('Администратор: {0} · i8042prt: {1} · PS/2 PnP: {2} · {3}').format(
                    self.tr('да') if result.get('is_admin') else self.tr('нет'),
                    self.tr('да') if result.get('i8042_service') else self.tr('нет'),
                    ids,
                    driver_states,
                )
            )
        connected = self._connected_backend == self.current_backend_id()
        self.status_label.setText(self.tr("Подключено") if connected else self.tr("Готово"))
        if (
            action == "probe"
            and isinstance(result, BackendProbe)
            and not result.available
        ):
            self.status_label.setText(self.tr("Backend недоступен"))
        self._record("INFO", "action_succeeded", action=action, result=result)

    def _on_action_failed(self, action: str, error: str, trace: str) -> None:
        if action == "connect":
            self._connected_backend = None
        self.status_label.setText(self.tr('Ошибка: {0}').format(self.tr(self.ACTION_LABELS[action])))
        self._record(
            "ERROR", "action_failed", action=action, error=error, traceback=trace
        )

    def _on_action_finished(self, worker_id: str) -> None:
        self._workers.pop(worker_id, None)
        self._update_buttons()

    def _update_buttons(self) -> None:
        idle = not self._workers
        armed = self.arm_checkbox.isChecked() and idle
        for button in (
            self.move_button,
            self.click_button,
            self.double_click_button,
            self.scroll_button,
            self.type_button,
        ):
            button.setEnabled(armed)
        for button in (
            self.probe_button,
            self.probe_all_button,
            self.connect_button,
            self.disconnect_button,
        ):
            button.setEnabled(idle)
        self.backend_combo.setEnabled(idle)
        self.release_button.setEnabled(True)

    def _on_target_event(self, event: str, payload: object) -> None:
        self.event_counts[event] += 1
        self._record("EVENT", event, **dict(payload))

    def _record(self, level: str, event: str, **details: Any) -> None:
        record = self.session_log.write(level, event, **details)
        time_text = str(record["time"])[11:23]
        detail_text = json.dumps(details, ensure_ascii=False, default=str)
        self.log_view.appendPlainText(
            f"{time_text} [{record['level']:<7}] {event} {detail_text}"
        )

    def _copy_report(self) -> None:
        report = json.dumps(
            {
                "session_id": self.session_log.session_id,
                "log_path": str(self.session_log.path),
                "backend": self.current_backend_id(),
                "backend_detail": self.backend_detail.text(),
                "environment": self.environment_label.text(),
                "event_counts": dict(sorted(self.event_counts.items())),
                "recent_log": self.log_view.toPlainText().splitlines()[-100:],
            },
            ensure_ascii=False,
            indent=2,
        )
        QApplication.clipboard().setText(report)
        self._record("INFO", "diagnostic_report_copied", characters=len(report))

    def _open_log_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.session_log.path.parent)))
        self._record(
            "INFO", "log_folder_opened", path=str(self.session_log.path.parent)
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        self._cancel_input.set()
        self._safety.stop_receiving(self)
        self._record(
            "INFO",
            "session_stopping",
            workers=len(self._workers),
            event_counts=dict(sorted(self.event_counts.items())),
        )
        for backend_id, backend in self.backends.items():
            try:
                backend.stop_input()
            except Exception as exc:
                self._record(
                    "ERROR",
                    "release_on_close_failed",
                    backend=backend_id,
                    error=str(exc),
                )
        self.thread_pool.waitForDone(2500)
        for backend_id, backend in self.backends.items():
            try:
                backend.cleanup()
            except Exception as exc:
                self._record(
                    "ERROR", "cleanup_failed", backend=backend_id, error=str(exc)
                )
        self.session_log.close()
        super().closeEvent(event)


def run(log_path: Path | None = None, auto_close_ms: int = 0) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    window = WindowsNativeInputLabWindow(log_path)
    if auto_close_ms > 0:
        QTimer.singleShot(auto_close_ms, window.close)
    window.show()
    window.raise_()
    window.activateWindow()
    print(f"WINDOWS_NATIVE_INPUT_LAB_READY {window.session_log.path}", flush=True)
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-path", type=Path)
    parser.add_argument("--auto-close-ms", type=int, default=0)
    parser.add_argument("--offscreen-smoke", action="store_true")
    args = parser.parse_args(argv)
    auto_close_ms = args.auto_close_ms
    if args.offscreen_smoke and auto_close_ms <= 0:
        auto_close_ms = 750
    return run(args.log_path, auto_close_ms)


if __name__ == "__main__":
    raise SystemExit(main())
