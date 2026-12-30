"""Recognition server tab: use another PC's recognition, or serve it to listed PCs.

The widget edits the non-secret preferences (`cv.ocr.remote.*`,
`cv.ocr.server.*`; the page persists them), keeps the shared key in secure
storage only, starts and stops this computer's server through the
application's process owner, and checks the connection to a remote server.
Pixels never pass through this widget.
"""
import json
import secrets

from PySide6.QtCore import QSignalBlocker, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QAbstractSocket, QNetworkInterface
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from gui.recognition_server_process import helper_process, shared_recognition_server
from screph_client.contracts import (DEFAULT_PORT, MAX_PORT, MIN_PORT, RecognitionConfigurationError,
                                     allowed_clients, key_bytes, lan_address, server_host)
from vision.ocr_lan_contracts import FALLBACKS, SECRET_NAME, parse_projects, secrets_store
from vision.recognition_options import REUSE_DEFAULTS, REUSE_RANGES

CLIENT_MODULE = "vision.ocr_lan_client"
CLIENT_ENTRY = "--internal-ocr-lan-client-probe"
CHECK_TIMEOUT_MS = 15_000


def local_lan_addresses():
    """IPv4 addresses of this computer, private ranges first."""
    found = []
    for address in QNetworkInterface.allAddresses():
        if address.protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol or address.isLoopback():
            continue
        text = address.toString()
        if text.startswith("169.254."):
            continue
        found.append(text)
    private = [a for a in found if a.startswith(("192.168.", "10.")) or a.split(".")[0] == "172"]
    return list(dict.fromkeys(private + found))


class OCRServerSettings(QWidget):
    """Client and server roles of the LAN recognition server."""

    changed = Signal()

    def __init__(self, parent=None, *, store_factory=secrets_store, server=None):
        super().__init__(parent)
        self._store_factory = store_factory
        # The process belongs to the application: it outlives this tab.
        self._server = server if server is not None else shared_recognition_server()
        self._server.changed.connect(self._on_server_changed)
        # A start this tab refused before the process existed: ("invalid" | "no_key", {}).
        self._server_note = None
        self._check = None
        self._check_state = ("idle", {})
        self._check_timeout = QTimer(self)
        self._check_timeout.setSingleShot(True)
        self._check_timeout.setInterval(CHECK_TIMEOUT_MS)
        self._check_timeout.timeout.connect(self._on_check_timeout)
        self._stored = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.remote_group = QGroupBox(self)
        remote_form = QFormLayout()
        self.remote_group.setLayout(remote_form)
        self.remote_enabled_chk = QCheckBox(self.remote_group)
        self.remote_enabled_chk.setObjectName("ocrRemoteEnabled")
        remote_form.addRow(self.remote_enabled_chk)
        self.remote_host_label = QLabel(self.remote_group)
        address_row = QHBoxLayout()
        self.remote_host_edit = QLineEdit(self.remote_group)
        self.remote_host_edit.setObjectName("ocrRemoteHost")
        self.remote_host_edit.setPlaceholderText("192.168.1.10")
        self.remote_port_spin = QSpinBox(self.remote_group)
        self.remote_port_spin.setObjectName("ocrRemotePort")
        self.remote_port_spin.setRange(MIN_PORT, MAX_PORT)
        self.remote_port_spin.setValue(DEFAULT_PORT)
        self.remote_port_spin.setKeyboardTracking(False)
        address_row.addWidget(self.remote_host_edit, 1)
        address_row.addWidget(self.remote_port_spin)
        remote_form.addRow(self.remote_host_label, address_row)
        self.remote_fallback_label = QLabel(self.remote_group)
        self.remote_fallback_combo = QComboBox(self.remote_group)
        self.remote_fallback_combo.setObjectName("ocrRemoteFallback")
        for policy in FALLBACKS:
            self.remote_fallback_combo.addItem("", policy)
        remote_form.addRow(self.remote_fallback_label, self.remote_fallback_combo)
        check_row = QHBoxLayout()
        self.remote_check_button = QPushButton(self.remote_group)
        self.remote_check_button.setObjectName("ocrRemoteCheck")
        self.remote_status_label = QLabel(self.remote_group)
        self.remote_status_label.setObjectName("ocrRemoteStatus")
        self.remote_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.remote_status_label.setWordWrap(True)
        check_row.addWidget(self.remote_check_button)
        check_row.addWidget(self.remote_status_label, 1)
        remote_form.addRow("", check_row)
        root.addWidget(self.remote_group)

        self.server_group = QGroupBox(self)
        server_form = QFormLayout()
        self.server_group.setLayout(server_form)
        self.server_bind_label = QLabel(self.server_group)
        bind_row = QHBoxLayout()
        self.server_bind_edit = QLineEdit(self.server_group)
        self.server_bind_edit.setObjectName("ocrServerBind")
        self.server_port_spin = QSpinBox(self.server_group)
        self.server_port_spin.setObjectName("ocrServerPort")
        self.server_port_spin.setRange(MIN_PORT, MAX_PORT)
        self.server_port_spin.setValue(DEFAULT_PORT)
        self.server_port_spin.setKeyboardTracking(False)
        self.server_detect_button = QPushButton(self.server_group)
        self.server_detect_button.setObjectName("ocrServerDetect")
        bind_row.addWidget(self.server_bind_edit, 1)
        bind_row.addWidget(self.server_port_spin)
        bind_row.addWidget(self.server_detect_button)
        server_form.addRow(self.server_bind_label, bind_row)
        self.server_clients_label = QLabel(self.server_group)
        self.server_clients_edit = QLineEdit(self.server_group)
        self.server_clients_edit.setObjectName("ocrServerClients")
        self.server_clients_edit.setPlaceholderText("192.168.1.20")
        server_form.addRow(self.server_clients_label, self.server_clients_edit)
        self.server_projects_label = QLabel(self.server_group)
        self.server_projects_edit = QLineEdit(self.server_group)
        self.server_projects_edit.setObjectName("ocrServerProjects")
        self.server_projects_edit.setPlaceholderText("my-project=C:\\markup\\project.json")
        server_form.addRow(self.server_projects_label, self.server_projects_edit)
        self.server_autostart_chk = QCheckBox(self.server_group)
        self.server_autostart_chk.setObjectName("ocrServerAutostart")
        server_form.addRow(self.server_autostart_chk)
        run_row = QHBoxLayout()
        self.server_toggle_button = QPushButton(self.server_group)
        self.server_toggle_button.setObjectName("ocrServerToggle")
        self.server_status_label = QLabel(self.server_group)
        self.server_status_label.setObjectName("ocrServerStatus")
        self.server_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.server_status_label.setWordWrap(True)
        run_row.addWidget(self.server_toggle_button)
        run_row.addWidget(self.server_status_label, 1)
        server_form.addRow("", run_row)
        panel_row = QHBoxLayout()
        self.server_panel_button = QPushButton(self.server_group)
        self.server_panel_button.setObjectName("ocrServerOpenPanel")
        panel_row.addWidget(self.server_panel_button)
        panel_row.addStretch(1)
        server_form.addRow("", panel_row)
        self.firewall_label = QLabel(self.server_group)
        self.firewall_label.setObjectName("ocrServerFirewallHint")
        self.firewall_label.setTextFormat(Qt.TextFormat.PlainText)
        self.firewall_label.setWordWrap(True)
        self.firewall_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        server_form.addRow(self.firewall_label)
        root.addWidget(self.server_group)

        self.reuse_group = QGroupBox(self)
        reuse_form = QFormLayout(self.reuse_group)
        reuse_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        reuse_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.reuse_controls = {}
        self.reuse_labels = {}
        for name, default in REUSE_DEFAULTS.items():
            if name in REUSE_RANGES:
                editor = QSpinBox(self.reuse_group)
                editor.setRange(*REUSE_RANGES[name])
                editor.setValue(default)
                editor.setKeyboardTracking(False)
                editor.editingFinished.connect(self._on_edited)
                label = QLabel(self.reuse_group)
                label.setBuddy(editor)
                self.reuse_labels[name] = label
                reuse_form.addRow(label, editor)
            else:
                editor = QCheckBox(self.reuse_group)
                editor.setChecked(default)
                editor.toggled.connect(self._on_edited)
                reuse_form.addRow(editor)
                reuse_form.setAlignment(editor, Qt.AlignmentFlag.AlignLeft)
            editor.setObjectName("ocrServer" + "".join(part.title() for part in name.split("_")))
            self.reuse_controls[name] = editor
        self.reuse_hint = QLabel(self.reuse_group)
        self.reuse_hint.setWordWrap(True)
        reuse_form.addRow(self.reuse_hint)
        root.addWidget(self.reuse_group)

        self.key_group = QGroupBox(self)
        key_layout = QVBoxLayout(self.key_group)
        self.key_status_label = QLabel(self.key_group)
        self.key_status_label.setObjectName("ocrSharedKeyStatus")
        self.key_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.key_status_label.setWordWrap(True)
        key_layout.addWidget(self.key_status_label)
        key_row = QHBoxLayout()
        self.key_generate_button = QPushButton(self.key_group)
        self.key_generate_button.setObjectName("ocrSharedKeyGenerate")
        self.key_copy_button = QPushButton(self.key_group)
        self.key_copy_button.setObjectName("ocrSharedKeyCopy")
        self.key_paste_button = QPushButton(self.key_group)
        self.key_paste_button.setObjectName("ocrSharedKeyPaste")
        for button in (self.key_generate_button, self.key_copy_button, self.key_paste_button):
            key_row.addWidget(button)
        key_row.addStretch(1)
        key_layout.addLayout(key_row)
        root.addWidget(self.key_group)

        self.hint_label = QLabel(self)
        self.hint_label.setObjectName("ocrServerHint")
        self.hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hint_label.setWordWrap(True)
        root.addWidget(self.hint_label)

        # One user action is one settings commit.
        self.remote_enabled_chk.toggled.connect(self._on_edited)
        self.remote_host_edit.editingFinished.connect(self._on_edited)
        self.remote_port_spin.editingFinished.connect(self._on_edited)
        self.remote_fallback_combo.activated.connect(self._on_edited)
        self.server_bind_edit.editingFinished.connect(self._on_edited)
        self.server_port_spin.editingFinished.connect(self._on_edited)
        self.server_clients_edit.editingFinished.connect(self._on_edited)
        self.server_projects_edit.editingFinished.connect(self._on_edited)
        self.server_autostart_chk.toggled.connect(self._on_edited)
        self.server_detect_button.clicked.connect(self._on_detect)
        self.remote_check_button.clicked.connect(self.check_remote)
        self.server_toggle_button.clicked.connect(self.toggle_server)
        self.server_panel_button.clicked.connect(self._open_panel)
        self.key_generate_button.clicked.connect(self._on_generate_key)
        self.key_copy_button.clicked.connect(self._on_copy_key)
        self.key_paste_button.clicked.connect(self._on_paste_key)
        self.retranslate_ui()

    # --- values -----------------------------------------------------------
    def values(self) -> dict:
        """Values the page may store: an unfinished address keeps its stored value."""
        current = {
            "remote_enabled": self.remote_enabled_chk.isChecked(),
            "remote_host": self.remote_host_edit.text().strip(),
            "remote_port": int(self.remote_port_spin.value()),
            "remote_fallback": str(self.remote_fallback_combo.currentData() or FALLBACKS[0]),
            "server_bind_address": self.server_bind_edit.text().strip(),
            "server_port": int(self.server_port_spin.value()),
            "server_allowed_clients": ", ".join(self._clients() or ()),
            "server_projects": self.server_projects_edit.text().strip(),
            "server_autostart": self.server_autostart_chk.isChecked(),
            **{
                f"server_{name}": editor.value() if name in REUSE_RANGES else editor.isChecked()
                for name, editor in self.reuse_controls.items()
            },
        }
        for name in self.invalid_fields():
            current[name] = self._stored.get(name, "")
        return current

    def set_values(self, *, remote_enabled, remote_host, remote_port, remote_fallback,
                   server_bind_address, server_port, server_allowed_clients,
                   server_projects, server_autostart, **reuse) -> None:
        for checkbox, value in ((self.remote_enabled_chk, remote_enabled),
                                (self.server_autostart_chk, server_autostart)):
            with QSignalBlocker(checkbox):
                checkbox.setChecked(bool(value))
        for name, editor in self.reuse_controls.items():
            value = reuse[f"server_{name}"]
            with QSignalBlocker(editor):
                if name in REUSE_RANGES:
                    editor.setValue(value)
                else:
                    editor.setChecked(value)
        self.remote_host_edit.setText(str(remote_host or ""))
        self.remote_port_spin.setValue(int(remote_port))
        self.remote_fallback_combo.setCurrentIndex(max(0, self.remote_fallback_combo.findData(remote_fallback)))
        self.server_bind_edit.setText(str(server_bind_address or ""))
        self.server_port_spin.setValue(int(server_port))
        self.server_clients_edit.setText(str(server_allowed_clients or ""))
        self.server_projects_edit.setText(str(server_projects or ""))
        self._stored = self.values()
        self._render()

    def invalid_fields(self) -> list[str]:
        """Names of fields whose text cannot be stored; the page skips the commit."""
        problems = []
        for name, text, check in (("remote_host", self.remote_host_edit.text().strip(), server_host),
                                  ("server_bind_address", self.server_bind_edit.text().strip(), lan_address)):
            if text:
                try:
                    check(text)
                except RecognitionConfigurationError:
                    problems.append(name)
        if self._clients() is None:
            problems.append("server_allowed_clients")
        try:
            parse_projects(self.server_projects_edit.text())
        except ValueError:
            problems.append("server_projects")
        return problems

    def _clients(self):
        try:
            return allowed_clients(self.server_clients_edit.text())
        except RecognitionConfigurationError:
            return None

    def _on_edited(self, *_):
        self._render()
        if not self.invalid_fields():
            self._stored = self.values()
            self.changed.emit()

    def _on_detect(self):
        addresses = local_lan_addresses()
        if addresses:
            self.server_bind_edit.setText(addresses[0])
            self._on_edited()

    # --- shared key -------------------------------------------------------
    def _read_key(self):
        try:
            return key_bytes(self._store_factory().get_secret(SECRET_NAME)).decode("ascii")
        except Exception:
            return None

    def _store_key(self, text) -> bool:
        try:
            key_bytes(text)
            if not self._store_factory().set_secret(SECRET_NAME, text.strip()):
                raise RecognitionConfigurationError("store refused")
        except Exception:
            self._key_note = "failed"
            self._render()
            return False
        self._key_note = "saved"
        self._render()
        return True

    def _on_generate_key(self):
        self._store_key(secrets.token_urlsafe(48))

    def _on_copy_key(self):
        key = self._read_key()
        if key:
            QGuiApplication.clipboard().setText(key)
            self._key_note = "copied"
            self._render()

    def _on_paste_key(self):
        self._store_key(QGuiApplication.clipboard().text() or "")

    # --- helper processes -------------------------------------------------
    def check_remote(self):
        """Ask the configured server for its status from a helper process."""
        if self._check is not None:
            return
        host = self.remote_host_edit.text().strip()
        try:
            server_host(host)
        except RecognitionConfigurationError:
            self._check_state = ("invalid", {})
            self._render()
            return
        process = helper_process(
            self, CLIENT_MODULE, CLIENT_ENTRY, [host, str(self.remote_port_spin.value())]
        )
        process.finished.connect(self._on_check_finished)
        process.errorOccurred.connect(self._on_check_error)
        self._check = process
        self._check_state = ("running", {})
        self.remote_check_button.setEnabled(False)
        self._check_timeout.start()
        self._render()
        process.start()

    def _finish_check(self, state, details=None):
        self._check_timeout.stop()
        process, self._check = self._check, None
        self.remote_check_button.setEnabled(True)
        if process is not None:
            process.deleteLater()
        self._check_state = (state, details or {})
        self._render()

    def _on_check_finished(self, _exit_code, _status):
        if self._check is None:
            return
        output = bytes(self._check.readAllStandardOutput()).decode("utf-8", "replace").strip()
        try:
            report = json.loads(output.splitlines()[-1])
            if type(report) is not dict:
                raise ValueError("report")
        except (ValueError, IndexError):
            self._finish_check("failed", {"error": ""})
            return
        self._finish_check("ok" if report.get("ok") else "failed", report)

    def _on_check_error(self, _error):
        if self._check is not None:
            self._finish_check("failed", {"error": ""})

    def _on_check_timeout(self):
        if self._check is not None:
            self._check.kill()
            self._finish_check("failed", {"error": ""})

    @property
    def _server_state(self):
        return self._server_note or self._server.state

    def toggle_server(self):
        if self._server.running():
            self.stop_server()
            return
        if self.invalid_fields() or not self.server_bind_edit.text().strip() or not self._clients():
            self._server_note = ("invalid", {})
            self._render()
            return
        if not self._read_key():
            self._server_note = ("no_key", {})
            self._render()
            return
        self._server_note = None
        self._server.start()

    def _open_panel(self):
        from gui.recognition_server_panel import open_recognition_server_panel
        open_recognition_server_panel()

    def stop_server(self):
        self._server_note = None
        self._server.stop()
        self._render()

    def server_running(self) -> bool:
        return self._server.running()

    def _on_server_changed(self):
        self._server_note = None
        self._render()

    # --- presentation -----------------------------------------------------
    _key_note = ""

    def _fallback_title(self, policy):
        return {
            "local": self.tr("Распознавать на этом компьютере и предупреждать"),
            "error": self.tr("Завершать распознавание ошибкой"),
        }[policy]

    def _render(self):
        self.update_crop_availability()
        state, details = self._check_state
        self.remote_status_label.setText({
            "idle": "",
            "running": self.tr("Проверяю связь с сервером…"),
            "invalid": self.tr("Укажите адрес сервера в виде IPv4, например 192.168.1.10."),
            "ok": self.tr("Сервер отвечает за {ms} мс: потоков {threads}, устройство {device}.").format(
                ms=details.get("round_trip_ms", "?"), threads=details.get("threads", "?"),
                device=details.get("device") or "?"),
            "failed": self.tr("Сервер не ответил: {error}").format(
                error=details.get("error") or self.tr("нет связи или неверный ключ")),
        }[state])

        state, details = self._server_state
        self.server_status_label.setText({
            "stopped": self.tr("Сервер остановлен."),
            "starting": self.tr("Запускаю сервер и загружаю модель…"),
            "invalid": self.tr("Укажите адрес этого компьютера и хотя бы один разрешённый адрес клиента."),
            "no_key": self.tr("Сначала создайте или вставьте ключ обмена."),
            "ready": self.tr("Работает на {bind}:{port}, устройство {device}, потоков {threads}. "
                             "Проекты разметки: {projects}. Обработано запросов: {served}.").format(
                bind=details.get("bind", ""), port=details.get("port", ""),
                device=details.get("device") or "?", threads=details.get("threads", "?"),
                projects=", ".join(details.get("projects") or ()) or self.tr("нет"),
                served=details.get("served", 0)),
            "failed": self.tr("Сервер не запустился: {error}").format(error=details.get("error", "")),
        }[state])
        self.server_toggle_button.setText(
            self.tr("Остановить сервер") if self._server.running() else self.tr("Запустить сервер"))

        clients = self._clients()
        if clients:
            self.firewall_label.setText(self.tr(
                "Брандмауэр Windows должен пропускать входящие подключения к этому порту только "
                "с разрешённых адресов. Команда для PowerShell с правами администратора:\n{command}"
            ).format(command=(
                "New-NetFirewallRule -DisplayName 'Screph OCR LAN' -Direction Inbound -Action Allow "
                f"-Protocol TCP -LocalPort {self.server_port_spin.value()} "
                f"-RemoteAddress {','.join(clients)}")))
        else:
            self.firewall_label.setText(self.tr(
                "Сервер принимает запросы только с перечисленных адресов. "
                "Адреса клиентов указываются через запятую."))

        has_key = self._read_key() is not None
        note = {"saved": self.tr(" Ключ сохранён."), "copied": self.tr(" Ключ скопирован в буфер обмена."),
                "failed": self.tr(" Ключ не сохранён: нужен текст не короче 32 символов.")}.get(self._key_note, "")
        self.key_status_label.setText((
            self.tr("Ключ обмена задан на этом компьютере.") if has_key
            else self.tr("Ключ обмена не задан.")) + note)
        self.key_copy_button.setEnabled(has_key)

    def update_crop_availability(self):
        enabled = self.reuse_controls["send_tracked_crop"].isChecked()
        self.reuse_labels["tracked_crop_percent"].setEnabled(enabled)
        self.reuse_controls["tracked_crop_percent"].setEnabled(enabled)

    def retranslate_ui(self):
        self.remote_group.setTitle(self.tr("Использовать сервер распознавания"))
        self.remote_enabled_chk.setText(self.tr("Отправлять распознавание RapidOCR на другой компьютер сети"))
        self.remote_enabled_chk.setToolTip(self.tr(
            "Подготовленные области изображения уходят на указанный компьютер локальной сети "
            "и распознаются там. В интернет они не передаются."))
        self.remote_host_label.setText(self.tr("Адрес и порт:"))
        self.remote_host_edit.setAccessibleName(self.tr("Адрес сервера распознавания"))
        self.remote_port_spin.setAccessibleName(self.tr("Порт сервера распознавания"))
        self.remote_fallback_label.setText(self.tr("Если сервер недоступен:"))
        for index, policy in enumerate(FALLBACKS):
            self.remote_fallback_combo.setItemText(index, self._fallback_title(policy))
        self.remote_check_button.setText(self.tr("Проверить связь"))
        self.server_group.setTitle(self.tr("Этот компьютер — сервер распознавания"))
        self.server_bind_label.setText(self.tr("Адрес и порт:"))
        self.server_bind_edit.setAccessibleName(self.tr("Адрес этого компьютера в локальной сети"))
        self.server_bind_edit.setToolTip(self.tr(
            "Адрес этого компьютера в локальной сети, на котором слушает сервер."))
        self.server_port_spin.setAccessibleName(self.tr("Порт сервера на этом компьютере"))
        self.server_detect_button.setText(self.tr("Определить"))
        self.server_detect_button.setToolTip(self.tr("Подставить адрес этого компьютера в локальной сети"))
        self.server_clients_label.setText(self.tr("Разрешённые клиенты:"))
        self.server_clients_edit.setToolTip(self.tr(
            "Адреса компьютеров, которым разрешено распознавать на этом компьютере, через запятую."))
        self.server_projects_label.setText(self.tr("Проекты разметки:"))
        self.server_projects_edit.setAccessibleName(self.tr("Проекты разметки для клиентов сервера"))
        self.server_projects_edit.setToolTip(self.tr(
            "Проекты разметки, сохранённые привязки которых сервер исполняет на кадрах клиентов. "
            "Каждый записывается как имя=полный путь к файлу проекта; несколько — через точку с запятой. "
            "Клиент называет проект по имени. Пустое поле оставляет только распознавание текста."))
        self.server_autostart_chk.setText(self.tr("Запускать сервер при запуске программы"))
        self.server_autostart_chk.setToolTip(self.tr(
            "Сервер запускается вместе с программой и останавливается при её закрытии."))
        self.server_panel_button.setText(self.tr("Панель управления сервером…"))
        self.server_panel_button.setToolTip(self.tr(
            "Состояние службы распознавания на этом компьютере, нагрузка, запуск и остановка, "
            "замер железа и выбор устройства поиска по шаблону."))
        self.reuse_group.setTitle(self.tr("Повторное использование результатов"))
        controls = self.reuse_controls
        controls["reuse_position"].setText(self.tr("Проверять шаблон на прежнем месте"))
        controls["reuse_position"].setToolTip(self.tr(
            "Если изображение на месте совпадения не изменилось, сервер пропускает поиск. "
            "Прозрачные части шаблона не учитываются."))
        controls["reuse_misses"].setText(self.tr("Запоминать, что шаблон не найден"))
        controls["reuse_misses"].setToolTip(self.tr(
            "Сервер пропускает повторный поиск, только если вся область поиска осталась прежней."))
        controls["reuse_text"].setText(self.tr("Использовать прежний текст неизменной области"))
        controls["send_tracked_crop"].setText(self.tr("По возможности передавать только область поиска"))
        self.reuse_labels["tracked_crop_percent"].setText(self.tr("Максимальная доля площади кадра, %"))
        crop_hint = self.tr(
            "Если область больше указанной доли, клиент отправит весь кадр. "
            "Для кадра, который уже есть на сервере, клиент передаст ссылку.")
        controls["send_tracked_crop"].setToolTip(crop_hint)
        controls["tracked_crop_percent"].setToolTip(crop_hint)
        self.reuse_labels["reuse_ttl_s"].setText(self.tr("Срок хранения результата, с"))
        self.reuse_labels["reuse_entries"].setText(self.tr("Максимум записей в кэше"))
        self.reuse_labels["reuse_mib"].setText(self.tr("Размер кэша, МиБ"))
        self.reuse_hint.setText(self.tr(
            "Чтобы применить изменения, перезапустите службу распознавания и подключите клиент заново."))
        self.key_group.setTitle(self.tr("Ключ обмена"))
        self.key_generate_button.setText(self.tr("Создать новый"))
        self.key_generate_button.setToolTip(self.tr(
            "Создать новый ключ на этом компьютере. Прежний ключ перестанет действовать."))
        self.key_copy_button.setText(self.tr("Скопировать"))
        self.key_copy_button.setToolTip(self.tr("Скопировать ключ, чтобы вставить его на другом компьютере"))
        self.key_paste_button.setText(self.tr("Вставить из буфера"))
        self.key_paste_button.setToolTip(self.tr("Сохранить ключ, скопированный на другом компьютере"))
        self.hint_label.setText(self.tr(
            "Оба компьютера должны хранить один и тот же ключ: создайте его на сервере, скопируйте "
            "и вставьте на клиенте. Ключ хранится в защищённом хранилище и по сети не передаётся — "
            "им подписывается каждый запрос. Изображения и результаты идут по локальной сети без "
            "шифрования, поэтому используйте сервер только в доверенной сети. Сервер работает, "
            "пока открыта программа; потоки и устройство он берёт с вкладки RapidOCR. "
            "Кроме текста сервер исполняет разметку перечисленных проектов на кадрах клиентов; "
            "клиент получает документ разметки без изображений-образцов."))
        self._render()
