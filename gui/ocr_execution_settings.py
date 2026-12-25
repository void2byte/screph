"""RapidOCR execution preferences: CPU threads, device and a device probe.

The widget only edits and probes. The CV settings page persists the values
(`cv.ocr.neural.threads`, `cv.ocr.neural.device`); the Text/OCR runner reads
them on the next recognition and the worker refuses an unavailable device.
"""
import json

from PySide6.QtCore import QProcess, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

DEVICES = ("auto", "cpu", "cuda", "directml")
# Order in which the "auto" policy tries the GPUs of the selected environment.
AUTO_ORDER = ("cuda", "directml")
PROVIDERS = {
    "cpu": "CPUExecutionProvider",
    "cuda": "CUDAExecutionProvider",
    "directml": "DmlExecutionProvider",
}
PROBE_TIMEOUT_MS = 30_000
# Runs in the selected OCR Python: one JSON line, no model, no network.
PROBE_SOURCE = (
    "import json, onnxruntime as ort;"
    "print(json.dumps({'onnxruntime': ort.__version__,"
    " 'providers': ort.get_available_providers()}))"
)


class OCRExecutionSettings(QWidget):
    """Edits RapidOCR threads/device and probes the selected OCR Python."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._command_provider = None
        self._process = None
        self._probe_state = ("idle", {})
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(PROBE_TIMEOUT_MS)
        self._timeout.timeout.connect(self._on_probe_timeout)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        root.addLayout(form)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.threads_label = QLabel(self)
        self.threads_spin = QSpinBox(self)
        self.threads_spin.setObjectName("ocrNeuralThreads")
        self.threads_spin.setRange(1, 64)
        self.threads_spin.setKeyboardTracking(False)
        form.addRow(self.threads_label, self.threads_spin)

        self.device_label = QLabel(self)
        device_row = QHBoxLayout()
        self.device_combo = QComboBox(self)
        self.device_combo.setObjectName("ocrNeuralDevice")
        for device in DEVICES:
            self.device_combo.addItem("", device)
        self.check_button = QPushButton(self)
        self.check_button.setObjectName("ocrNeuralDeviceCheck")
        device_row.addWidget(self.device_combo, 1)
        device_row.addWidget(self.check_button)
        form.addRow(self.device_label, device_row)

        self.status_label = QLabel(self)
        self.status_label.setObjectName("ocrNeuralDeviceStatus")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        form.addRow("", self.status_label)

        self.hint_label = QLabel(self)
        self.hint_label.setObjectName("ocrNeuralExecutionHint")
        self.hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hint_label.setWordWrap(True)
        root.addWidget(self.hint_label)

        # One user action is one settings commit: no save on intermediate typing.
        self.threads_spin.editingFinished.connect(self.changed.emit)
        self.device_combo.activated.connect(self._on_device_activated)
        self.check_button.clicked.connect(self.probe)
        self.retranslate_ui()

    def set_command_provider(self, provider):
        """`provider()` returns the selected OCR Python command or raises."""
        self._command_provider = provider

    def threads(self) -> int:
        return int(self.threads_spin.value())

    def device(self) -> str:
        return str(self.device_combo.currentData() or "auto")

    def set_values(self, threads: int, device: str) -> None:
        self.threads_spin.setValue(int(threads))
        index = self.device_combo.findData(device)
        self.device_combo.setCurrentIndex(max(0, index))
        self._set_probe_state("idle")

    def _on_device_activated(self, _index):
        self._set_probe_state("idle")
        self.changed.emit()

    def probe(self):
        """Ask the selected OCR Python which devices its onnxruntime provides."""
        if self._process is not None:
            return
        try:
            command = list(self._command_provider()) if self._command_provider else []
            if not command:
                raise RuntimeError("no OCR Python command")
        except Exception as error:
            self._set_probe_state("unavailable", {"reason": str(error)})
            return
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.finished.connect(self._on_probe_finished)
        process.errorOccurred.connect(self._on_probe_error)
        self._process = process
        self._set_probe_state("running")
        self.check_button.setEnabled(False)
        self._timeout.start()
        process.start(command[0], [*command[1:], "-I", "-B", "-c", PROBE_SOURCE])

    def _finish_probe(self):
        self._timeout.stop()
        process, self._process = self._process, None
        self.check_button.setEnabled(True)
        if process is not None:
            process.deleteLater()
        return process

    def _on_probe_finished(self, exit_code, _status):
        process = self._process
        if process is None:
            return
        output = bytes(process.readAllStandardOutput()).decode("utf-8", "replace")
        self._finish_probe()
        try:
            if exit_code != 0:
                raise ValueError("probe exit code")
            report = json.loads(output.strip().splitlines()[-1])
            providers = [str(name) for name in report["providers"]]
            version = str(report["onnxruntime"])
        except (ValueError, KeyError, IndexError, TypeError):
            self._set_probe_state("failed")
            return
        self._set_probe_state("done", {"providers": providers, "version": version})

    def _on_probe_error(self, _error):
        if self._process is None:
            return
        self._finish_probe()
        self._set_probe_state("failed")

    def _on_probe_timeout(self):
        process = self._process
        if process is None:
            return
        process.kill()
        self._finish_probe()
        self._set_probe_state("failed")

    def _set_probe_state(self, state, details=None):
        self._probe_state = (state, details or {})
        self._render_status()

    def _device_title(self, device):
        return {
            "auto": self.tr("Авто: видеокарта, если доступна"),
            "cpu": self.tr("Процессор (CPU)"),
            "cuda": self.tr("Видеокарта NVIDIA (CUDA)"),
            "directml": self.tr("Видеокарта DirectX 12 (DirectML)"),
        }[device]

    def _render_status(self):
        state, details = self._probe_state
        if state == "idle":
            text = ""
        elif state == "running":
            text = self.tr("Проверяю выбранную среду OCR…")
        elif state == "unavailable":
            text = self.tr("Среда RapidOCR не готова: {reason}").format(
                reason=details.get("reason", "")
            )
        elif state == "failed":
            text = self.tr(
                "Не удалось опросить выбранную среду OCR: в ней нет onnxruntime "
                "или она не запускается."
            )
        else:
            available = [
                self._device_title(device)
                for device in PROVIDERS
                if PROVIDERS[device] in details["providers"]
            ]
            selected = self.device()
            if selected == "auto":
                candidate = next(
                    (d for d in AUTO_ORDER if PROVIDERS[d] in details["providers"]), "cpu"
                )
                verdict = self.tr(
                    "Авто попробует: {device}. Если видеокарта не запустится, "
                    "будет использован CPU; фактическое устройство указано в "
                    "результате распознавания."
                ).format(device=self._device_title(candidate))
            elif PROVIDERS[selected] in details["providers"]:
                verdict = self.tr("Выбранное устройство доступно.")
            else:
                verdict = self.tr(
                    "Выбранное устройство недоступно в этой среде: распознавание "
                    "завершится ошибкой, пока не выбрано «Авто», CPU или другая среда OCR."
                )
            text = self.tr("onnxruntime {version}. Доступно: {devices}. {verdict}").format(
                version=details["version"], devices=", ".join(available), verdict=verdict
            )
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))

    def retranslate_ui(self):
        self.threads_label.setText(self.tr("Потоки CPU:"))
        self.threads_spin.setToolTip(self.tr(
            "Сколько потоков процессора модель RapidOCR использует на этом компьютере. "
            "Больше потоков ускоряет средние и крупные области, но отнимает процессор "
            "у других программ."
        ))
        self.threads_spin.setAccessibleName(self.tr("Потоки CPU для RapidOCR"))
        self.device_label.setText(self.tr("Устройство:"))
        for index, device in enumerate(DEVICES):
            self.device_combo.setItemText(index, self._device_title(device))
        self.device_combo.setToolTip(self.tr(
            "Где выполняется модель RapidOCR. Видеокарта работает только в среде OCR "
            "с подходящей сборкой onnxruntime."
        ))
        self.device_combo.setAccessibleName(self.tr("Устройство выполнения RapidOCR"))
        self.check_button.setText(self.tr("Проверить"))
        self.check_button.setToolTip(self.tr(
            "Спросить выбранную среду OCR, какие устройства в ней доступны"
        ))
        self.hint_label.setText(self.tr(
            "Изменения применяются к следующему распознаванию. Модель, привязанная "
            "к запущенному приложению, сохраняет прежние потоки и устройство до закрытия "
            "этого приложения.\n"
            "«Авто» использует видеокарту, если выбранная среда OCR её предоставляет "
            "и она действительно запускается, иначе — CPU. Управляемая среда RapidOCR "
            "содержит сборку только для CPU; для видеокарты выберите в «Компоненты и "
            "среды» свою среду Python: с onnxruntime-gpu и библиотеками CUDA для NVIDIA "
            "или с onnxruntime-directml для DirectML. Явно выбранная видеокарта, которая "
            "не запускается, даёт ошибку распознавания без перехода на CPU."
        ))
        self._render_status()
