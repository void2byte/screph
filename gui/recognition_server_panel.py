"""Control panel of this computer's recognition service.

One window per program, opened from the recognition server tab, the Runtime
window or the tray. It shows what the service files say (state, addresses,
devices, priority, load by route) and runs the service's own actions: start,
stop, restart, hardware detection, benchmark and device selection. The panel
owns no server state: facts come from ``recognition_server_control`` and every
action is the service script in a child process. Pixels and keys never pass here.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
from pathlib import Path

from PySide6.QtCore import QEvent, QProcess, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QFrame,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from automation_runtime import recognition_server_control as control

REFRESH_MS = 3000
# Actions after which clients wait for the server to come back.
INTERRUPTING = ("stop", "restart", "tune", "select")
POLICY_AUTO, POLICY_CPU = "auto", "cpu"


def _documents(text: str) -> list:
    """JSON documents printed one after another by the hardware commands."""
    decoder, found, position = json.JSONDecoder(), [], 0
    while True:
        start = text.find("{", position)
        if start < 0:
            return found
        try:
            value, position = decoder.raw_decode(text, start)
        except ValueError:
            position = start + 1
            continue
        found.append(value)


class RecognitionServerPanel(QWidget):
    """State and actions of the recognition service; see the module text."""

    def __init__(self, parent=None, *, read_facts=control.read_facts, confirm=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("recognitionServerPanel")
        self._read_facts = read_facts
        self._confirm = confirm or self._ask
        self._facts = control.ServerFacts("not_installed")
        self._process = None
        self._action = ""
        self._captured = ""
        self._hardware = {}  # the last "status" document of the hardware commands
        self._devices: list[str] = []
        self._note = ""

        outer = QVBoxLayout(self)
        # The facts are taller than a small screen: they scroll, the output keeps its place below.
        self.facts_scroll = QScrollArea(self)
        self.facts_scroll.setObjectName("recognitionPanelFacts")
        self.facts_scroll.setWidgetResizable(True)
        self.facts_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.facts_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(self.facts_scroll)
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        self.facts_scroll.setWidget(content)
        outer.addWidget(self.facts_scroll, 3)

        self.monitor_group = QGroupBox(self)
        monitor = QVBoxLayout(self.monitor_group)
        tools = QHBoxLayout()
        self.snapshot_button = QPushButton(self.monitor_group)
        self.snapshot_button.setObjectName("recognitionPanelSnapshot")
        self.auto_refresh = QCheckBox(self.monitor_group)
        self.auto_refresh.setObjectName("recognitionPanelAutoRefresh")
        tools.addWidget(self.snapshot_button)
        tools.addWidget(self.auto_refresh)
        tools.addStretch(1)
        monitor.addLayout(tools)
        self.utilization = QLabel(self.monitor_group)
        self.utilization.setWordWrap(True)
        self.utilization.setTextFormat(Qt.TextFormat.PlainText)
        monitor.addWidget(self.utilization)
        self.worker_table = QTableWidget(0, 5, self.monitor_group)
        self.worker_table.setObjectName("recognitionPanelWorkers")
        self.worker_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.worker_table.verticalHeader().hide()
        header = self.worker_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.worker_table.setFixedHeight(header.sizeHint().height() + 4 *
                                         self.worker_table.verticalHeader().defaultSectionSize() + 8)
        monitor.addWidget(self.worker_table)
        self.stalls = QLabel(self.monitor_group)
        self.stalls.setWordWrap(True)
        self.stalls.setTextFormat(Qt.TextFormat.PlainText)
        self.stalls.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        monitor.addWidget(self.stalls)
        root.addWidget(self.monitor_group)

        self.service_group = QGroupBox(self)
        service_layout = QVBoxLayout(self.service_group)
        form = QFormLayout()
        service_layout.addLayout(form)
        self._rows = {}
        for name in ("state", "address", "clients", "projects", "text", "template", "priority", "release",
                     "started", "served"):
            caption, value = QLabel(self.service_group), QLabel(self.service_group)
            value.setObjectName("recognitionPanel_" + name)
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(caption, value)
            self._rows[name] = (caption, value)
        buttons = QHBoxLayout()
        self.start_button = QPushButton(self.service_group)
        self.start_button.setObjectName("recognitionPanelStart")
        self.stop_button = QPushButton(self.service_group)
        self.stop_button.setObjectName("recognitionPanelStop")
        self.restart_button = QPushButton(self.service_group)
        self.restart_button.setObjectName("recognitionPanelRestart")
        self.log_button = QPushButton(self.service_group)
        self.log_button.setObjectName("recognitionPanelOpenLog")
        for button in (self.start_button, self.stop_button, self.restart_button, self.log_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        service_layout.addLayout(buttons)
        root.addWidget(self.service_group)

        self.load_group = QGroupBox(self)
        load_layout = QVBoxLayout(self.load_group)
        self.load_table = QTableWidget(0, 5, self.load_group)
        self.load_table.setObjectName("recognitionPanelLoad")
        self.load_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.load_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.load_table.verticalHeader().setVisible(False)
        self.load_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # A server has a handful of routes: the table keeps the height of a few rows.
        self.load_table.setFixedHeight(self.load_table.horizontalHeader().sizeHint().height()
                                       + 4 * self.load_table.verticalHeader().defaultSectionSize() + 4)
        self.load_clients_label = QLabel(self.load_group)
        self.load_clients_label.setObjectName("recognitionPanelClients")
        self.load_clients_label.setTextFormat(Qt.TextFormat.PlainText)
        self.load_clients_label.setWordWrap(True)
        load_layout.addWidget(self.load_table)
        load_layout.addWidget(self.load_clients_label)
        root.addWidget(self.load_group)

        self.hardware_group = QGroupBox(self)
        hardware_layout = QVBoxLayout(self.hardware_group)
        self.selection_label = QLabel(self.hardware_group)
        self.selection_label.setObjectName("recognitionPanelSelection")
        self.selection_label.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_label.setWordWrap(True)
        hardware_layout.addWidget(self.selection_label)
        policy_row = QHBoxLayout()
        self.policy_label = QLabel(self.hardware_group)
        self.policy_combo = QComboBox(self.hardware_group)
        self.policy_combo.setObjectName("recognitionPanelPolicy")
        self.apply_policy_button = QPushButton(self.hardware_group)
        self.apply_policy_button.setObjectName("recognitionPanelApplyPolicy")
        policy_row.addWidget(self.policy_label)
        policy_row.addWidget(self.policy_combo, 1)
        policy_row.addWidget(self.apply_policy_button)
        hardware_layout.addLayout(policy_row)
        measure_row = QHBoxLayout()
        self.device_label = QLabel(self.hardware_group)
        self.device_combo = QComboBox(self.hardware_group)
        self.device_combo.setObjectName("recognitionPanelMeasureDevice")
        measure_row.addWidget(self.device_label)
        measure_row.addWidget(self.device_combo, 1)
        hardware_layout.addLayout(measure_row)
        hardware_buttons = QHBoxLayout()
        self.detect_button = QPushButton(self.hardware_group)
        self.detect_button.setObjectName("recognitionPanelDetect")
        self.benchmark_button = QPushButton(self.hardware_group)
        self.benchmark_button.setObjectName("recognitionPanelBenchmark")
        self.tune_button = QPushButton(self.hardware_group)
        self.tune_button.setObjectName("recognitionPanelTune")
        for button in (self.detect_button, self.benchmark_button, self.tune_button):
            hardware_buttons.addWidget(button)
        hardware_buttons.addStretch(1)
        hardware_layout.addLayout(hardware_buttons)
        root.addWidget(self.hardware_group)
        root.addStretch(1)

        self.output_label = QLabel(self)
        self.output_label.setObjectName("recognitionPanelActivity")
        self.output_label.setTextFormat(Qt.TextFormat.PlainText)
        self.output_label.setWordWrap(True)
        outer.addWidget(self.output_label)
        self.output = QPlainTextEdit(self)
        self.output.setObjectName("recognitionPanelOutput")
        self.output.textChanged.connect(lambda: self.output.setVisible(not self.output.document().isEmpty()))
        self.output.hide()
        self.output.setReadOnly(True)
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.output.setMaximumBlockCount(2000)
        self.output.setMinimumHeight(90)
        outer.addWidget(self.output, 1)

        self.start_button.clicked.connect(lambda: self.run_action("start"))
        self.stop_button.clicked.connect(lambda: self.run_action("stop"))
        self.restart_button.clicked.connect(lambda: self.run_action("restart"))
        self.log_button.clicked.connect(self._open_log_folder)
        self.detect_button.clicked.connect(lambda: self.run_action("hardware"))
        self.benchmark_button.clicked.connect(lambda: self.run_action("benchmark"))
        self.tune_button.clicked.connect(lambda: self.run_action("tune"))
        self.apply_policy_button.clicked.connect(lambda: self.run_action("select"))
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.take_snapshot)
        self._readback = QTimer(self)
        self._readback.setSingleShot(True)
        self._readback.setInterval(250)
        self._readback.timeout.connect(self.refresh)
        self.snapshot_button.clicked.connect(self.take_snapshot)
        self.auto_refresh.toggled.connect(self._monitor_changed)
        self.resize(800, 900)
        self.retranslate_ui()
        self.refresh()

    # --- lifecycle --------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._monitor_changed()

    def hideEvent(self, event):
        self._timer.stop()
        self._readback.stop()
        if not self.isMinimized():
            self.auto_refresh.setChecked(False)
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.WindowStateChange:
            self._monitor_changed()

    def _monitor_changed(self):
        if self.auto_refresh.isChecked() and self.isVisible() and not self.isMinimized():
            if not self._timer.isActive():
                self._timer.start()
                self.take_snapshot()
        else:
            self._timer.stop()
            self._readback.stop()

    def take_snapshot(self):
        if not self.isVisible() or self.isMinimized() or self._readback.isActive():
            return
        if self._facts.state == "ready" and self._facts.pid and control.request_snapshot(self._facts.pid):
            # The service writes its sample asynchronously. Never wait for its log on the GUI thread.
            self._readback.start()
        else:
            self.refresh()

    def refresh(self):
        self._facts = self._read_facts()
        self._render()

    # --- actions ----------------------------------------------------------
    def busy(self) -> bool:
        return self._process is not None

    def _ask(self, text: str) -> bool:
        return QMessageBox.question(self, self.windowTitle(), text) == QMessageBox.StandardButton.Yes

    def action_command(self, action: str) -> list[str]:
        options = {}
        if action in ("benchmark", "tune"):
            options["device"] = str(self.device_combo.currentData() or "")
        if action == "select":
            options["policy"] = str(self.policy_combo.currentData() or POLICY_AUTO)
        return control.service_command(action, **options)

    def run_action(self, action: str) -> bool:
        """Start one service action; False when another one runs, the user declined or it cannot start."""
        if self._process is not None:
            return False
        try:
            command = self.action_command(action)
        except (FileNotFoundError, ValueError) as error:
            self._note = str(error)
            self._render()
            return False
        running = self._facts.state in ("ready", "starting")
        if action in INTERRUPTING and running and not self._confirm(self.tr(
                "Сервер будет остановлен или перезапущен. Его клиенты не получат ответов около "
                "15 секунд, при остановке — до следующего запуска. Продолжить?")):
            return False
        self._action, self._captured, self._note = action, "", ""
        self.output.appendPlainText("> " + " ".join(command[6:]))
        self._process = self._spawn(command)
        self._render()
        return True

    def _spawn(self, command: list[str]):
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(self._on_output)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        process.start(command[0], command[1:])
        return process

    def _on_output(self):
        if self._process is not None:
            self.feed_output(bytes(self._process.readAllStandardOutput()).decode("utf-8", "replace"))

    def feed_output(self, text: str) -> None:
        self._captured += text
        for line in text.replace("\r\n", "\n").rstrip("\n").split("\n"):
            if line.strip():
                self.output.appendPlainText(line)

    def _on_error(self, _error):
        if self._process is not None and self._process.state() == QProcess.ProcessState.NotRunning:
            self.finish_action(-1)

    def _on_finished(self, exit_code, _status):
        self.finish_action(int(exit_code))

    def finish_action(self, exit_code: int) -> None:
        process, self._process = self._process, None
        if process is not None and isinstance(process, QProcess):
            process.deleteLater()
        action, self._action = self._action, ""
        if exit_code != 0:
            self._note = self.tr("Действие «{action}» завершилось с ошибкой (код {code}). Подробности — ниже.").format(
                action=action, code=exit_code)
        else:
            self._read_hardware(action)
        self.refresh()

    def _read_hardware(self, action: str) -> None:
        documents = [each for each in _documents(self._captured) if type(each) is dict]
        for document in documents:
            if "opencl_devices" in document:
                self._devices = [str(each.get("key")) for each in document["opencl_devices"] if each.get("key")]
            if "policy" in document and "uses" in document:
                self._hardware = document
                self._devices = list(dict.fromkeys(self._devices + list(document.get("devices") or ())))
        if action in ("tune", "select") and not any("uses" in each for each in documents):
            self._hardware = {}  # stored anew: read it again at the next opening
        self._fill_devices()

    def _fill_devices(self):
        policy = str(self._hardware.get("policy") or self.policy_combo.currentData() or POLICY_AUTO)
        measured = str(self.device_combo.currentData() or "")
        for combo in (self.policy_combo, self.device_combo):
            combo.blockSignals(True)
            combo.clear()
        self.policy_combo.addItem(self.tr("Автоматически, по замеру"), POLICY_AUTO)
        self.policy_combo.addItem(self.tr("Только процессор"), POLICY_CPU)
        self.device_combo.addItem(self.tr("Все устройства"), "")
        for key in self._devices:
            self.policy_combo.addItem(key, key)
            self.device_combo.addItem(key, key)
        if policy not in (POLICY_AUTO, POLICY_CPU) and policy not in self._devices:
            self.policy_combo.addItem(policy, policy)
        self.policy_combo.setCurrentIndex(max(0, self.policy_combo.findData(policy)))
        self.device_combo.setCurrentIndex(max(0, self.device_combo.findData(measured)))
        for combo in (self.policy_combo, self.device_combo):
            combo.blockSignals(False)

    def _open_log_folder(self):
        if self._facts.log_file:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._facts.log_file).parent)))

    # --- presentation -----------------------------------------------------
    def _priority_title(self, name: str) -> str:
        return {"idle": self.tr("низкий"), "below_normal": self.tr("ниже обычного"),
                "normal": self.tr("обычный"), "above_normal": self.tr("выше обычного"),
                "high": self.tr("высокий"), "realtime": self.tr("реального времени")}.get(name, name or "—")

    def _render_monitor(self):
        facts = self._facts
        enabled = facts.state != "not_installed" and facts.ready.get("diagnostics") is not False
        if not enabled:
            self.auto_refresh.setChecked(False)
        self.snapshot_button.setEnabled(enabled)
        self.auto_refresh.setEnabled(enabled)
        state = facts.snapshot
        lines = []
        if state:
            compute = state["template_compute"]
            lines.append(self.tr("{time}  ·  PID службы {pid}  ·  Занято потоков {busy}/{total}  ·  "
                                 "В очереди пакетов {packets}, заданий {jobs}").format(
                time=self._local_time(state), pid=state["server_pid"], busy=len(state["busy"]),
                total=state["workers"], packets=state["pending_requests"], jobs=state["pending_jobs"]))
            lines.append(self.tr("{device}  ·  Расчёты с запуска  ·  OpenCL {gpu}  /  CPU {cpu}").format(
                device=compute["device"], gpu=compute["device_maps"], cpu=compute["processor_maps"]))
        elif facts.state == "ready":
            if not enabled:
                lines.append(self.tr("Диагностика отключена. Для включения перезапустите службу с ключом -Diagnostics."))
            elif facts.ready.get("cv_workers"):
                lines.append(self.tr("Нажмите «Обновить сейчас», чтобы увидеть занятые потоки."))
            else:
                lines.append(self.tr("Запущенная версия службы поддерживает только сводку из журнала."))
        self.utilization.setText("\n".join(lines))
        rows = []
        for active in (True, False):
            for job in state.get("busy" if active else "waiting_clients", ()):
                rows.append((str(job["thread"]) if active else self.tr("Ждёт"),
                             self._client_name(job), job["request_id"], str(job["subject"]),
                             str(round(job["elapsed_ms"]))))
        self.worker_table.setVisible(bool(rows))
        self.worker_table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, value in enumerate(row):
                self.worker_table.setItem(index, column, QTableWidgetItem(value))
        warnings = []
        for stall in facts.stalls:
            owners = Counter((self._client_name(job), job["request_id"][:8]) for job in stall["busy"])
            slots = ", ".join(f"{name} · {key} × {count}" for (name, key), count in owners.items())
            waiting = stall["waiting"]
            warnings.append(self.tr("{time}  ·  Ожидание {ms} мс  ·  {client}  ·  Запрос {request}  ·  "
                                    "Занятые потоки {owners}").format(
                time=self._local_time(stall), ms=round(stall["waiting_ms"]),
                client=self._client_name(waiting), request=waiting["request_id"][:8], owners=slots or "—"))
        self.stalls.setText("\n".join(warnings) if warnings else
                            self.tr("В последних записях журнала нет ожиданий дольше 250 мс."))

    @staticmethod
    def _local_time(record):
        return datetime.fromisoformat(record["at"]).astimezone().strftime("%H:%M:%S")

    @staticmethod
    def _client_name(job):
        return f'{job["client"]} · {job["client_pid"] or job["session"][:8]}'

    def _render(self):
        self._render_monitor()
        facts = self._facts
        ready = facts.ready
        state = {
            "not_installed": self.tr("Служба не установлена на этом компьютере."),
            "stopped": self.tr("Служба остановлена."),
            "starting": self.tr("Сервер запускается и загружает модель…"),
            "ready": self.tr("Работает."),
            "failed": self.tr("Сервер не запустился: {error}").format(error=facts.error or "?"),
        }[facts.state]
        addresses = ", ".join([str(ready.get("bind") or "")] + [str(each) for each in ready.get("also") or ()])
        template = str(ready.get("template_device") or "")
        if template and ready.get("template_note"):
            template += " — " + str(ready["template_note"])
        started = ""
        if facts.started_at:
            try:
                started = datetime.fromisoformat(facts.started_at).astimezone().strftime("%d.%m.%Y %H:%M:%S")
            except ValueError:
                started = facts.started_at
        values = {
            "state": state,
            "address": self.tr("{addresses}, порт {port}").format(addresses=addresses, port=ready.get("port"))
            if ready else "—",
            "clients": ", ".join(str(each) for each in ready.get("clients") or ()) or "—",
            "projects": ", ".join(str(each) for each in ready.get("projects") or ()) or "—",
            "text": self.tr("{device}, потоков: {threads}").format(
                device=ready.get("device") or "?", threads=ready.get("threads", "?")) if ready else "—",
            # A server older than the device selection does not announce it.
            "template": template or (self.tr("процессор (сервер этой версии устройство не выбирает)") if ready else "—"),
            "priority": self._priority_title(facts.priority) if facts.pid else "—",
            # The revision is named apart only when it is a branch or tag, not the same commit.
            "release": " · ".join(part for part in (
                facts.release, "" if facts.release and facts.revision.startswith(facts.release) else facts.revision)
                if part) or "—",
            "started": started or "—",
            "served": str(facts.served) if facts.pid and ready.get("diagnostics") is not False else "—",
        }
        for name, (_caption, value) in self._rows.items():
            value.setText(values[name])

        self.load_group.setVisible(ready.get("diagnostics") is not False)
        self.load_group.setTitle(self.tr("Нагрузка за последние {seconds} с").format(seconds=facts.window_s)
                                 if facts.load else self.tr("Нагрузка: за последние минуты запросов не было"))
        self.load_table.setRowCount(len(facts.load))
        for row, load in enumerate(facts.load):
            cells = (load.route, str(load.requests), f"{load.median_ms:.0f}", f"{load.p95_ms:.0f}", f"{load.max_ms:.0f}")
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.load_table.setItem(row, column, item)
        self.load_clients_label.setText(
            self.tr("Клиенты: {clients}").format(clients=", ".join(f"{name} — {count}" for name, count in facts.clients))
            if facts.clients else "")

        hardware = self._hardware
        if hardware:
            stored = hardware.get("benchmark") or {}
            measured = (self.tr("Замер от {created}: набор «{kind}», выбрано {selected}.").format(
                created=str(stored.get("created") or "?")[:16].replace("T", " "),
                kind=(stored.get("set") or {}).get("kind", "?"),
                selected=stored.get("selected") or self.tr("процессор"))
                if stored else self.tr("Замера на этом компьютере ещё нет."))
            if stored and not stored.get("current"):
                measured += " " + self.tr("Он сделан на другой установке (драйвер, процессор или OpenCV): повторите замер.")
            reason = {
                "processor": self.tr("выбран процессор"), "named": self.tr("устройство выбрано по имени"),
                "named_absent": self.tr("выбранного устройства нет на этом компьютере — сервер не запустится"),
                "no_benchmark": self.tr("замера ещё нет"), "stale": self.tr("замер устарел"),
                "none_faster": self.tr("ни одно проверенное устройство не быстрее процессора"),
                "selected": self.tr("выбрано по замеру"),
            }.get(str(hardware.get("code") or ""), str(hardware.get("reason") or ""))
            uses = hardware.get("uses")
            self.selection_label.setText(self.tr("По сохранённому выбору поиск по шаблону считает: {uses} ({reason}). ").format(
                uses=self.tr("процессор") if uses == "cpu" else (uses or "—"), reason=reason) + measured)
        else:
            self.selection_label.setText(self.tr(
                "Нажмите «Определить железо», чтобы увидеть устройства этого компьютера и сохранённый выбор."))

        installed = facts.state != "not_installed"
        scripted = control.service_script() is not None
        running = facts.state in ("ready", "starting")
        idle = self._process is None
        self.start_button.setEnabled(idle and scripted and installed and not running)
        self.stop_button.setEnabled(idle and scripted and installed and running)
        self.restart_button.setEnabled(idle and scripted and installed and running)
        self.log_button.setEnabled(bool(facts.log_file))
        for control_widget in (self.detect_button, self.benchmark_button, self.tune_button,
                               self.apply_policy_button, self.policy_combo, self.device_combo):
            control_widget.setEnabled(idle and scripted and installed)
        if not idle:
            activity = self.tr("Выполняется: {action}…").format(action=self._action)
        elif self._note:
            activity = self._note
        elif not scripted:
            activity = self.tr("Действия службы доступны при запуске из рабочей копии исходников.")
        elif not installed:
            activity = self.tr("Служба устанавливается командой scripts\\dev\\recognition_server_service.ps1 -Action install.")
        else:
            activity = ""
        self.output_label.setText(activity)

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Сервер распознавания — панель управления"))
        self.monitor_group.setTitle(self.tr("Распределение работы"))
        self.snapshot_button.setText(self.tr("Обновить сейчас"))
        self.auto_refresh.setText(self.tr("Обновлять каждые {seconds} с").format(seconds=REFRESH_MS // 1000))
        self.auto_refresh.setToolTip(self.tr("Обновление приостанавливается при сворачивании окна."))
        self.worker_table.setHorizontalHeaderLabels([
            self.tr("Поток"), self.tr("Клиент и PID"), self.tr("Запрос"), self.tr("Элемент"), self.tr("Время, мс")])
        self.service_group.setTitle(self.tr("Служба на этом компьютере"))
        captions = {
            "state": self.tr("Состояние:"), "address": self.tr("Адреса:"), "clients": self.tr("Клиенты:"),
            "projects": self.tr("Проекты разметки:"), "text": self.tr("Текстовая модель:"),
            "template": self.tr("Поиск по шаблону:"), "priority": self.tr("Приоритет процесса:"),
            "release": self.tr("Выгрузка кода:"), "started": self.tr("Запущен:"),
            "served": self.tr("Обработано запросов:"),
        }
        for name, (caption, _value) in self._rows.items():
            caption.setText(captions[name])
        self.start_button.setText(self.tr("Запустить"))
        self.stop_button.setText(self.tr("Остановить"))
        self.restart_button.setText(self.tr("Перезапустить"))
        self.log_button.setText(self.tr("Папка журналов"))
        self.log_button.setToolTip(self.tr("Открыть папку с журналами сервера"))
        self.load_table.setHorizontalHeaderLabels([
            self.tr("Маршрут"), self.tr("Запросов"), self.tr("Медиана, мс"), self.tr("95 %, мс"), self.tr("Макс., мс")])
        self.hardware_group.setTitle(self.tr("Железо и поиск по шаблону"))
        self.policy_label.setText(self.tr("Политика:"))
        self.policy_combo.setAccessibleName(self.tr("Политика выбора устройства поиска по шаблону"))
        self.apply_policy_button.setText(self.tr("Применить"))
        self.apply_policy_button.setToolTip(self.tr("Сохранить политику и перезапустить сервер"))
        self.device_label.setText(self.tr("Замерять:"))
        self.device_combo.setAccessibleName(self.tr("Устройства для замера"))
        self.device_combo.setToolTip(self.tr(
            "Ограничьте замер одним устройством, если другое занято текстовой моделью, игрой или виртуальной машиной."))
        self.detect_button.setText(self.tr("Определить железо"))
        self.detect_button.setToolTip(self.tr("Процессор, устройства OpenCL и сохранённый выбор"))
        self.benchmark_button.setText(self.tr("Замер"))
        self.benchmark_button.setToolTip(self.tr(
            "Измерить поиск по шаблону на процессоре и устройствах на тестовом наборе. Ничего не меняет; "
            "на время замера ответы сервера могут замедлиться."))
        self.tune_button.setText(self.tr("Замер и применить"))
        self.tune_button.setToolTip(self.tr("Сохранить замер и перезапустить сервер с выбранным устройством"))
        self.output.setAccessibleName(self.tr("Вывод действий службы"))
        self._fill_devices()
        self._render()
        # The facts scroll only vertically: their own minimum width stays the window's.
        self.facts_scroll.setMinimumWidth(self.facts_scroll.widget().minimumSizeHint().width()
                                          + self.facts_scroll.verticalScrollBar().sizeHint().width())


_panel = None


def open_recognition_server_panel() -> RecognitionServerPanel:
    """Show the program's single control panel and bring it to the front."""
    global _panel
    if _panel is None or not isValid(_panel):
        _panel = RecognitionServerPanel()
    _panel.show()
    _panel.raise_()
    _panel.activateWindow()
    return _panel
