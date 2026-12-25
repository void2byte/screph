"""ROS program input editor, independent of the authoring Capture source."""
from PySide6.QtCore import QT_TRANSLATE_NOOP, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                              QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QWidget)
from ros_integration.node_input import MODES, SCHEMA, validate_input


class RosNodeInputWidget(QGroupBox):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("rosNodeInput")
        self._active_mode = None
        self._drafts = {}
        form = QFormLayout(self)
        self.mode = QComboBox(self); self.mode.setObjectName("rosNodeInputMode")
        for mode in MODES:
            self.mode.addItem(mode, mode)
        self.location = QLineEdit(self); self.location.setObjectName("rosNodeInputLocation")
        self.browse = QPushButton(self); self.browse.setObjectName("rosNodeInputBrowse")
        row = QWidget(self); layout = QHBoxLayout(row); layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.location); layout.addWidget(self.browse)
        self.message_type = QComboBox(self); self.message_type.setObjectName("rosNodeInputMessageType")
        for value in ("sensor_msgs/msg/Image", "sensor_msgs/msg/CompressedImage"):
            self.message_type.addItem(value, value)
        self.qos = QComboBox(self); self.qos.setObjectName("rosNodeInputQos")
        for value in ("sensor_data", "reliable"):
            self.qos.addItem(value, value)
        self.device = QLineEdit("0", self); self.device.setObjectName("rosNodeInputCameraDevice")
        self.backend = QComboBox(self); self.backend.setObjectName("rosNodeInputCameraBackend")
        for value in ("auto", "dshow", "msmf", "v4l2"):
            self.backend.addItem(value, value)
        self.width = QSpinBox(self); self.width.setRange(0, 16384); self.width.setObjectName("rosNodeInputWidth")
        self.height = QSpinBox(self); self.height.setRange(0, 16384); self.height.setObjectName("rosNodeInputHeight")
        self.interval = QSpinBox(self); self.interval.setRange(1, 60000); self.interval.setValue(100)
        self.interval.setObjectName("rosNodeInputInterval")
        self.repeat = QCheckBox(self); self.repeat.setObjectName("rosNodeInputRepeat")
        self.url_env = QLineEdit(self); self.url_env.setObjectName("rosNodeInputUrlEnvironment")
        self.frame_id = QLineEdit("input_image", self); self.frame_id.setObjectName("rosNodeInputFrameId")
        self.open_timeout = QSpinBox(self); self.open_timeout.setRange(100, 30000); self.open_timeout.setValue(3000)
        self.read_timeout = QSpinBox(self); self.read_timeout.setRange(100, 30000); self.read_timeout.setValue(1000)
        self._rows = []
        for title, control, modes in (
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Источник"), self.mode, MODES),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Топик / путь / URL"), row, ("ros_interface", "ros_topic", "image_file", "image_folder", "video_file", "network_stream")),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Тип сообщения"), self.message_type, ("ros_interface", "ros_topic")), ("QoS", self.qos, ("ros_interface", "ros_topic")),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Индекс или путь камеры"), self.device, ("camera",)), (QT_TRANSLATE_NOOP(
                "RosNodeInputWidget",
                "Драйвер камеры",
            ), self.backend, ("camera",)),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Ширина (0 — устройство)"), self.width, ("camera",)), (QT_TRANSLATE_NOOP(
                "RosNodeInputWidget",
                "Высота (0 — устройство)",
            ), self.height, ("camera",)),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Интервал, мс"), self.interval, ("image_file", "image_folder", "video_file")),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Повторять после окончания"), self.repeat, ("image_file", "image_folder", "video_file")),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Переменная окружения для секретного URL"), self.url_env, ("network_stream",)),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Таймаут подключения, мс"), self.open_timeout, ("network_stream",)),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Таймаут чтения, мс"), self.read_timeout, ("network_stream",)),
            (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Система координат изображения (frame_id)"), self.frame_id, ("camera", "image_file", "image_folder", "video_file", "network_stream")),
        ):
            label = QLabel(self); label.setBuddy(control); form.addRow(label, control)
            self._rows.append((label, title, control, modes))
        self.note = QLabel(self); self.note.setWordWrap(True); form.addRow(self.note)
        for edit in (self.location, self.device, self.url_env, self.frame_id):
            edit.textChanged.connect(self.changed)
        for combo in (self.message_type, self.qos, self.backend):
            combo.currentIndexChanged.connect(self.changed)
        for spin in (self.width, self.height, self.interval, self.open_timeout, self.read_timeout):
            spin.valueChanged.connect(self.changed)
        self.repeat.toggled.connect(self.changed)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.browse.clicked.connect(self._browse)
        self.retranslate_ui(); self._mode_changed()

    def _mode_changed(self, *_args, notify=True):
        mode = self.mode.currentData()
        if self._active_mode != mode:
            if self._active_mode is not None:
                self._drafts[self._active_mode] = self._raw_state()
            self._active_mode = mode
            state = self._drafts.get(mode, {"location": "image" if mode == "ros_interface" else
                                          "/camera/image_raw" if mode == "ros_topic" else "",
                                          "device": "0", "url_env": "", "repeat": False,
                                          "frame_id": "input_image", "open_timeout": 3000, "read_timeout": 1000,
                                          "width": 0, "height": 0, "interval": 100,
                                          "backend": "auto", "message_type": "sensor_msgs/msg/Image", "qos": "sensor_data"})
            for key in ("location", "device", "url_env", "frame_id"):
                getattr(self, key).setText(state[key])
            for key in ("width", "height", "interval", "open_timeout", "read_timeout"):
                getattr(self, key).setValue(state[key])
            for key in ("backend", "message_type", "qos"):
                combo = getattr(self, key); combo.setCurrentIndex(combo.findData(state[key]))
            self.repeat.setChecked(state["repeat"])
        for label, _, control, modes in self._rows:
            label.setVisible(mode in modes); control.setVisible(mode in modes)
        location_title = {"ros_interface": QT_TRANSLATE_NOOP(
            "RosNodeInputWidget",
            "Входной порт ROS",
        ), "ros_topic": QT_TRANSLATE_NOOP(
            "RosNodeInputWidget",
            "Входной топик",
        ),
                          "image_file": QT_TRANSLATE_NOOP("RosNodeInputWidget", "Файл изображения"), "image_folder": QT_TRANSLATE_NOOP(
                              "RosNodeInputWidget",
                              "Папка изображений",
                          ),
                          "video_file": QT_TRANSLATE_NOOP("RosNodeInputWidget", "Видеофайл"), "network_stream": QT_TRANSLATE_NOOP(
                              "RosNodeInputWidget",
                              "URL потока",
                          )}.get(mode, QT_TRANSLATE_NOOP(
                              "RosNodeInputWidget",
                              "Источник",
                          ))
        self._rows[1][0].setText(self.tr(location_title))
        self.note.setText(self.tr("Источник выбирать необязательно: узел принимает изображения на порту image. "
                                 "Подключите издателя средствами ROS, например remap image:=/camera/image_raw.")
                          if mode == "ros_interface" else self.tr(
                              "Вход исполняемой программы, а не снимок Capture. Пути и камера относятся к целевой машине. "
                              "Папка читается по именам без пропуска кадров. Секретный URL задайте через переменную окружения."))
        self.browse.setVisible(mode in {"image_file", "image_folder", "video_file"})
        if notify:
            self.changed.emit()

    def _raw_state(self):
        return {**{key: getattr(self, key).text() for key in ("location", "device", "url_env", "frame_id")},
                **{key: getattr(self, key).value() for key in ("width", "height", "interval", "open_timeout", "read_timeout")},
                **{key: getattr(self, key).currentData() for key in ("backend", "message_type", "qos")},
                "repeat": self.repeat.isChecked()}

    def _browse(self):
        if self.mode.currentData() == "image_folder":
            path = QFileDialog.getExistingDirectory(self, self.tr("Папка изображений"))
        else:
            path, _ = QFileDialog.getOpenFileName(self, self.tr("Входной файл программы ROS"))
        if path:
            self.location.setText(path)

    def get_input(self):
        mode = self.mode.currentData(); value = {"schema": SCHEMA, "mode": mode}
        if mode in {"ros_interface", "ros_topic"}:
            value.update(topic=self.location.text().strip(), message_type=self.message_type.currentData(), qos=self.qos.currentData())
        elif mode == "camera":
            device = self.device.text().strip()
            value.update(device=int(device) if device.isdecimal() else device, backend=self.backend.currentData(),
                         width=self.width.value(), height=self.height.value())
        elif mode == "network_stream":
            value.update(url=self.location.text().strip(), url_env=self.url_env.text().strip(),
                         open_timeout_ms=self.open_timeout.value(), read_timeout_ms=self.read_timeout.value())
        else:
            value.update(path=self.location.text().strip(), interval_ms=self.interval.value(), repeat=self.repeat.isChecked())
            if mode == "image_folder":
                value["order"] = "name"
        if mode not in {"ros_interface", "ros_topic"}:
            value["frame_id"] = self.frame_id.text().strip()
        return validate_input(value)

    def set_input(self, value):
        value = validate_input(value)
        self.mode.setCurrentIndex(self.mode.findData(value["mode"]))
        self.location.setText(value.get("topic", value.get("path", value.get("url", ""))))
        self.message_type.setCurrentIndex(self.message_type.findData(value.get("message_type", "sensor_msgs/msg/Image")))
        self.qos.setCurrentIndex(self.qos.findData(value.get("qos", "sensor_data")))
        self.device.setText(str(value.get("device", 0)))
        self.backend.setCurrentIndex(self.backend.findData(value.get("backend", "auto")))
        self.width.setValue(value.get("width", 0)); self.height.setValue(value.get("height", 0))
        self.interval.setValue(value.get("interval_ms", 100)); self.repeat.setChecked(value.get("repeat", False))
        self.url_env.setText(value.get("url_env", ""))
        self.frame_id.setText(value.get("frame_id", "input_image"))
        self.open_timeout.setValue(value.get("open_timeout_ms", 3000))
        self.read_timeout.setValue(value.get("read_timeout_ms", 1000))
        self._mode_changed(notify=False)

    def retranslate_ui(self):
        self.setTitle(self.tr("Вход программы ROS"))
        names = (QT_TRANSLATE_NOOP("RosNodeInputWidget", "Вход изображений ROS"), QT_TRANSLATE_NOOP("RosNodeInputWidget", "Топик ROS"), QT_TRANSLATE_NOOP(
            "RosNodeInputWidget",
            "Изображение",
        ), QT_TRANSLATE_NOOP(
            "RosNodeInputWidget",
            "Папка изображений",
        ), QT_TRANSLATE_NOOP(
            "RosNodeInputWidget",
            "Видеофайл",
        ), QT_TRANSLATE_NOOP(
            "RosNodeInputWidget",
            "Сетевой видеопоток",
        ))
        labels = {"ros_interface": names[0], "ros_topic": names[1], "camera": QT_TRANSLATE_NOOP(
            "RosNodeInputWidget",
            "Камера",
        ),
                  "image_file": names[2], "image_folder": names[3], "video_file": names[4], "network_stream": names[5]}
        for index, mode in enumerate(MODES):
            self.mode.setItemText(index, self.tr(labels[mode]))
        for label, title, _, _ in self._rows:
            label.setText(self.tr(title))
        self.browse.setText(self.tr("Выбрать…"))
        self.note.setText(self.tr("Вход исполняемой программы, а не снимок Capture. Пути и камера относятся к целевой машине. "
                                 "Папка читается по именам без пропуска кадров. URL с паролем или query задайте через переменную окружения."))
        self._mode_changed(notify=False)
