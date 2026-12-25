"""Machine-local layout and one optional embedded shared Agent workspace."""
import json
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, QTimer, Qt, QCoreApplication
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from utils.app_paths import get_runtime_file


class CalibrationPresentation(QObject):
    def __init__(self, dialog, *, state_path=None):
        super().__init__(dialog)
        self.d = dialog
        # Composition activates durable state; standalone component previews do
        # not overwrite the application's machine-local preferences.
        self.path = Path(state_path) if state_path else None
        self._sizes = [500, 420]
        self._loading = True
        self.timer = QTimer(self)
        self.timer.setSingleShot(True); self.timer.setInterval(400)
        self.timer.timeout.connect(self.save)
        dialog.installEventFilter(self)
        dialog.splitter.splitterMoved.connect(self.changed)
        dialog.details.toggled.connect(self.changed)
        dialog.assistant_side.toggled.connect(self.toggle_assistant)
        layout = QVBoxLayout(dialog.assistant_host)
        actions = QHBoxLayout()
        self.detach = QPushButton(QCoreApplication.translate("CalibrationDialog", "Отдельное окно"), dialog.assistant_host)
        self.hide = QPushButton(QCoreApplication.translate("CalibrationDialog", "Скрыть помощника"), dialog.assistant_host)
        self.detach.setObjectName("calibrationDetachAssistant")
        self.hide.setObjectName("calibrationHideAssistant")
        self.detach.clicked.connect(self.detach_assistant)
        self.hide.clicked.connect(lambda: dialog.assistant_side.setChecked(False))
        actions.addWidget(self.detach); actions.addWidget(self.hide)
        layout.addLayout(actions)
        self.load()
        self._loading = False
        self.adapt()

    def load(self):
        if self.path is None or not self.path.exists():
            return
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(4097)
            if len(raw) > 4096:
                raise ValueError("layout state exceeds limit")
            value = json.loads(raw)
            if (not isinstance(value, dict) or set(value) != {"schema", "details", "sample_sizes"}
                    or type(value["schema"]) is not int or value["schema"] != 1 or type(value["details"]) is not bool):
                raise ValueError("invalid layout state")
            sizes = value["sample_sizes"]
            if not isinstance(sizes, list) or len(sizes) != 2 or any(type(v) is not int or not 100 <= v <= 10000 for v in sizes):
                raise ValueError("invalid splitter sizes")
            self._sizes = sizes
            self.d.details.setChecked(value["details"])
            self.d.splitter.setSizes(sizes)
        except (ValueError, OSError) as exc:
            self.d.status.setText(QCoreApplication.translate("CalibrationDialog", "Не удалось восстановить компоновку калибровки: {error}").format(error=str(exc)))

    def activate_persistence(self, path=None):
        self.path = Path(path) if path else get_runtime_file("runtime", "camera_calibration", "ui_state.json")
        self._loading = True
        try:
            self.load()
        finally:
            self._loading = False

    def changed(self, *_):
        if self._loading:
            return
        if self.d.splitter.orientation() == Qt.Orientation.Horizontal:
            sizes = self.d.splitter.sizes()
            if min(sizes) >= 100:
                self._sizes = sizes
        self.timer.start()

    def save(self):
        if self.path is None:
            return
        from camera_calibration.application.job_protocol import write_json
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.path, {"schema": 1, "details": self.d.details.isChecked(), "sample_sizes": self._sizes})
        except (ValueError, OSError) as exc:
            self.d.status.setText(QCoreApplication.translate("CalibrationDialog", "Компоновка не сохранена: {error}").format(error=str(exc)))

    def eventFilter(self, watched, event):
        if watched is self.d:
            if event.type() == QEvent.Type.Resize:
                self.adapt()
            elif event.type() == QEvent.Type.Hide and self.timer.isActive():
                self.timer.stop(); self.save()
        return super().eventFilter(watched, event)

    def adapt(self):
        horizontal = self.d.width() >= 1100
        self.d.workspace_splitter.setOrientation(Qt.Orientation.Horizontal if horizontal else Qt.Orientation.Vertical)
        # The sample strip stacks only when its actual available width is small.
        self.d.splitter.setOrientation(Qt.Orientation.Vertical if self.d.tabs.width() < 650 else Qt.Orientation.Horizontal)

    def retranslate_ui(self):
        self.detach.setText(QCoreApplication.translate("CalibrationDialog", "Отдельное окно"))
        self.hide.setText(QCoreApplication.translate("CalibrationDialog", "Скрыть помощника"))

    def toggle_assistant(self, checked):
        d = self.d
        panel = d.extensions.assistant
        if checked:
            try:
                panel._require_panel_active()
            except ValueError:
                with QSignalBlocker(d.assistant_side):
                    d.assistant_side.setChecked(False)
                d.assistant_host.hide()
                d.status.setText(QCoreApplication.translate("CalibrationDialog", "Помощник недоступен в текущем состоянии калибровки."))
                return
            panel._open_chat()
            window = panel._chat_window
            if window is None:
                with QSignalBlocker(d.assistant_side):
                    d.assistant_side.setChecked(False)
                d.status.setText(panel.evidence.toPlainText())
                return
            window.hide()
            window.setParent(d.assistant_host, Qt.WindowType.Widget)
            d.assistant_host.layout().addWidget(window, 1)
            window.views.history_panel.hide()
            d.assistant_host.show(); window.show()
            d.workspace_splitter.setSizes([600, 480])
        else:
            window = panel._chat_window
            if window is not None and window.parentWidget() is d.assistant_host:
                window.close()
            d.assistant_host.hide()
        self.adapt()

    def detach_assistant(self):
        d = self.d
        window = d.extensions.assistant._chat_window
        if window is None:
            return
        window.hide()
        window.setParent(d, Qt.WindowType.Window)
        window.views.history_panel.show()
        with QSignalBlocker(d.assistant_side):
            d.assistant_side.setChecked(False)
        d.assistant_host.hide()
        window.show(); window.raise_()
