"""Advanced offline workflows inside the camera calibration owner window."""
from dataclasses import asdict
from pathlib import Path
import json
import shutil
import tempfile

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                              QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                              QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from camera_calibration.application.advanced import INPUT_SCHEMA
from camera_calibration.application.jobs import CalibrationJobs
from vision.calibration.advanced_geometry import CameraGeometry
from vision.calibration.plane import measure_plane_distance


class _WorkspaceRetirement(QObject):
    """Keep temporary storage until the independently owned jobs have drained."""
    def __init__(self, widget, jobs, path):
        super().__init__(QCoreApplication.instance())
        self.path, self.jobs, self.retired = path, jobs, False
        self.jobs_destroyed = False
        self.cleaned = False
        widget.destroyed.connect(self.retire)
        jobs.completed.connect(self.cleanup)
        jobs.failed.connect(self.cleanup)
        jobs.cancelled.connect(self.cleanup)
        jobs.destroyed.connect(self.drained)

    def retire(self, *_):
        self.retired = True
        if not self.jobs_destroyed:
            self.jobs.close()
        self.cleanup()

    def drained(self, *_):
        # Closed CalibrationJobs suppress terminal result signals and retire
        # only after their native thread/process lease has drained.
        self.jobs_destroyed = True
        self.cleanup()

    def cleanup(self, *_):
        if not self.cleaned and self.retired and (self.jobs_destroyed or not self.jobs.is_running):
            self.cleaned = True
            shutil.rmtree(self.path)
            self.deleteLater()


class AdvancedCalibrationWidget(QWidget):
    """Heavy decoding/solving/exports use the shared bounded process service."""
    result_ready = Signal(object)

    def __init__(self, parent=None, *, jobs=None, workspace=None):
        super().__init__(parent)
        self.setObjectName("cameraCalibrationAdvanced")
        self.jobs = jobs or CalibrationJobs(self)
        self.workspace = Path(workspace) if workspace is not None else Path(tempfile.mkdtemp(prefix="screph-advanced-calibration-"))
        if workspace is None:
            self._retirement = _WorkspaceRetirement(self, self.jobs, self.workspace)
        self._active_id = ""
        self._active_kind = ""
        self._input_path = ""
        self._solve_ready = False
        self._task = ""
        self._artifact = None
        self._camera = None
        self._package_directory = ""
        self._package_path = ""
        self._preview_pixmap = None
        self.result_path = ""
        self._admission = True
        self._generation = 0
        self._job_generation = 0
        self._history = {}
        self._rows = []
        self._detailed = False
        self._latest_receipt = None
        self._receipt_tab_index = None
        self._job_tab_index = None
        self._build()
        self.jobs.completed.connect(self._completed)
        self.jobs.failed.connect(self._failed)
        self.jobs.cancelled.connect(self._cancelled)
        self.jobs.cleanup_blocked.connect(self._cleanup_blocked)
        self.retranslate_ui()
        self._refresh()

    def _button(self, name, callback):
        button = QPushButton(self)
        button.setObjectName(name)
        button.clicked.connect(callback)
        return button

    def _build(self):
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("calibrationAdvancedTasks")
        layout.addWidget(self.tabs)
        plane = QWidget(self.tabs)
        plane_layout = QVBoxLayout(plane)
        self.plane_intro = QLabel(plane)
        self.plane_intro.setWordWrap(True)
        plane_layout.addWidget(self.plane_intro)
        form = QFormLayout()
        self.frame = QLineEdit("measurement_plane", plane)
        self.frame.setObjectName("calibrationPlaneFrame")
        self.width, self.height = QSpinBox(plane), QSpinBox(plane)
        for control, name, value in ((self.width, "calibrationPlaneWidth", 640), (self.height, "calibrationPlaneHeight", 480)):
            control.setRange(2, 16384)
            control.setValue(value)
            control.setObjectName(name)
        self.minimum_height, self.maximum_height, self.tolerance = QDoubleSpinBox(plane), QDoubleSpinBox(plane), QDoubleSpinBox(plane)
        for control, name in ((self.minimum_height, "calibrationPlaneMinHeight"), (self.maximum_height, "calibrationPlaneMaxHeight")):
            control.setRange(-1e6, 1e6)
            control.setDecimals(3)
            control.setSuffix(" mm")
            control.setObjectName(name)
        self.tolerance.setRange(0.001, 10000)
        self.tolerance.setDecimals(3)
        self.tolerance.setValue(1)
        self.tolerance.setSuffix(" mm")
        self.tolerance.setObjectName("calibrationPlaneTolerance")
        self._form_controls = [(self.frame, "Система координат плоскости"), (self.width, "Ширина исходного растра (px)"), (self.height, "Высота исходного растра (px)"),
                               (self.minimum_height, "Минимальная высота объекта"), (self.maximum_height, "Максимальная высота объекта"),
                               (self.tolerance, "Допустимая контрольная ошибка")]
        for control, text in self._form_controls:
            form.addRow(self.tr(text), control)
        plane_layout.addLayout(form)
        self.use_lens = QCheckBox(plane)
        self.use_lens.setObjectName("calibrationPlaneUseLens")
        self.use_lens.setEnabled(False)
        plane_layout.addWidget(self.use_lens)
        from .guided_plane import PlanePointPicker
        self.plane_picker = PlanePointPicker(self)
        plane_layout.addWidget(self.plane_picker)
        self.points = QTableWidget(0, 5, plane)
        self.points.setObjectName("calibrationPlaneControlPoints")
        self.points.horizontalHeader().setStretchLastSection(True)
        plane_layout.addWidget(self.points)
        row = QGridLayout()
        self.add_training = self._button("calibrationPlaneAddTraining", lambda: self.add_plane_point(False))
        self.add_control = self._button("calibrationPlaneAddValidation", lambda: self.add_plane_point(True))
        self.remove_point = self._button("calibrationPlaneRemovePoint", self._remove_point)
        self.solve_plane = self._button("calibrationPlaneSolve", self._solve_plane)
        for index, control in enumerate((self.add_training, self.add_control, self.remove_point, self.solve_plane)):
            row.addWidget(control, index // 2, index % 2)
        plane_layout.addLayout(row)
        self.measure_group = QGroupBox(plane)
        measurement_layout = QGridLayout(self.measure_group)
        self.measure_points = []
        for name in ("x1", "y1", "x2", "y2"):
            control = QDoubleSpinBox(self.measure_group)
            control.setObjectName("calibrationPlaneMeasure" + name.upper())
            control.setRange(0., 16384.)
            control.setDecimals(3)
            control.setPrefix(name.upper() + " ")
            self.measure_points.append(control)
            index = len(self.measure_points) - 1
            measurement_layout.addWidget(control, index // 2, index % 2)
        self.measure_height = QDoubleSpinBox(self.measure_group)
        self.measure_height.setRange(-1e6, 1e6)
        self.measure_height.setDecimals(3)
        self.measure_height.setSuffix(" mm")
        self.measure_height.setObjectName("calibrationPlaneMeasureHeight")
        measurement_layout.addWidget(self.measure_height, 2, 0)
        self.measure = self._button("calibrationPlaneMeasure", self._measure_plane)
        measurement_layout.addWidget(self.measure, 2, 1)
        plane_layout.addWidget(self.measure_group)
        self.tabs.addTab(plane, "")

        offline = QWidget(self.tabs)
        offline_layout = QVBoxLayout(offline)
        self.offline_intro = QLabel(offline)
        self.offline_intro.setWordWrap(True)
        offline_layout.addWidget(self.offline_intro)
        row = QHBoxLayout()
        self.load_input = self._button("calibrationAdvancedLoad", self._load_input)
        self.calculate = self._button("calibrationAdvancedSolve", lambda: self._start("advanced_solve", {"input_path": self._input_path}))
        self.save = self._button("calibrationAdvancedSave", self._save)
        for control in (self.load_input, self.calculate):
            row.addWidget(control)
        offline_layout.addLayout(row)
        self.loaded = QLabel(offline)
        self.loaded.setWordWrap(True)
        self.loaded.setObjectName("calibrationAdvancedInputSummary")
        offline_layout.addWidget(self.loaded)
        self.pair_id = QLineEdit(offline)
        self.pair_id.setObjectName("calibrationAdvancedPreviewPair")
        self.rectify = self._button("calibrationAdvancedRectify", self._rectify)
        self._rectify_controls = QGridLayout()
        self._rectify_controls.addWidget(self.pair_id, 0, 0)
        self._rectify_controls.addWidget(self.rectify, 1, 0)
        self.sensor_group = QGroupBox(offline)
        sensor_layout = QVBoxLayout(self.sensor_group)
        self.sensor_intro = QLabel(self.sensor_group)
        self.sensor_intro.setWordWrap(True)
        sensor_layout.addWidget(self.sensor_intro)
        self.solver_release = QLineEdit(self.sensor_group)
        self.solver_release.setObjectName("calibrationKalibrRelease")
        sensor_layout.addWidget(self.solver_release)
        row = QHBoxLayout()
        self.prepare = self._button("calibrationKalibrPrepare", lambda: self._start("advanced_sensor_prepare", {"input_path": self._input_path}))
        self.import_sensor = self._button("calibrationKalibrImport", self._import_sensor)
        self.execute_sensor = self._button("calibrationKalibrExecute", self._execute_sensor)
        for control in (self.prepare, self.import_sensor, self.execute_sensor):
            row.addWidget(control)
        sensor_layout.addLayout(row)
        self.export_package = self._button("calibrationKalibrExportPackage", self._export_package)
        sensor_layout.addWidget(self.export_package)
        offline_layout.addWidget(self.sensor_group)
        offline_layout.addStretch(1)
        self.tabs.addTab(offline, "")
        from .stereo_setup import StereoSetupWidget
        self.stereo_setup = StereoSetupWidget(self)
        self.tabs.addTab(self.stereo_setup, "")
        from .guided_rig import GuidedRigWidget
        from .guided_robot import GuidedRobotWidget
        from .guided_imu import GuidedImuWidget
        self.guided_rig = GuidedRigWidget(self)
        self.guided_robot = GuidedRobotWidget(self)
        self.guided_imu = GuidedImuWidget(self)
        for page in (self.guided_rig, self.guided_robot, self.guided_imu):
            self.tabs.addTab(page, "")
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setObjectName("calibrationAdvancedStatus")
        layout.addWidget(self.status)
        layout.addLayout(self._rectify_controls)
        self.preview = QLabel(self)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setObjectName("calibrationAdvancedRectificationPreview")
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.preview.hide()
        layout.addWidget(self.preview)
        self.report = QPlainTextEdit(self)
        self.report.setReadOnly(True)
        self.report.setObjectName("calibrationAdvancedReport")
        layout.addWidget(self.report, 1)
        self.result_summary = QLabel(self)
        self.result_summary.setWordWrap(True)
        self.result_summary.setObjectName("calibrationAdvancedReadableResult")
        layout.insertWidget(layout.indexOf(self.report), self.result_summary)
        self.cancel = self._button("calibrationAdvancedCancel", self.jobs.cancel)
        actions = QGridLayout()
        actions.addWidget(self.save, 0, 0)
        actions.addWidget(self.cancel, 0, 1)
        layout.addLayout(actions)
        self._plane_form = form
        self.set_detailed(False)
        self.tabs.currentChanged.connect(self._task_tab_changed)

    @property
    def current_result_available(self):
        """An exact result is presented only by the matching task section."""
        if self._artifact is None:
            return False
        index = self.tabs.currentIndex()
        tasks = {0: ("plane", "camera_pose"), 2: ("stereo",), 3: ("rig",),
                 4: ("hand_eye", "robot_world"), 5: ("camera_imu",)}
        return index == 1 or self._artifact["task"] in tasks.get(index, ())

    def _task_tab_changed(self, *_):
        self._sync_result_presentation(update_status=True)

    def _sync_result_presentation(self, *, update_status=False):
        available = self.current_result_available
        receipt_scope = (available if self._latest_receipt and "artifact" in self._latest_receipt
                         else self.tabs.currentIndex() in (1, self._receipt_tab_index))
        receipt = self._latest_receipt if receipt_scope else None
        if receipt is None and available:
            receipt = {"artifact": self._artifact}
        self.save.setVisible(available)
        self.result_summary.setVisible(receipt is not None)
        self.report.setVisible(self._detailed and receipt is not None)
        if receipt is not None:
            self.result_summary.setText(self._describe_result(receipt))
            self.report.setPlainText(json.dumps(receipt.get("artifact", receipt), ensure_ascii=False, indent=2))
        stereo = available and self._artifact["task"] == "stereo"
        self.pair_id.setVisible(stereo)
        self.rectify.setVisible(stereo)
        self.preview.setVisible(stereo and self._preview_pixmap is not None)
        if not update_status or self.is_busy:
            return
        if receipt is not None and "artifact" not in receipt:
            self.status.setText(self._describe_result(receipt))
        elif available:
            self.status.setText(self.tr("Независимая проверка пройдена") if self._artifact["result"]["qualified"]
                                else self.tr("Результат доступен; независимая проверка не подтверждена"))
        else:
            text = {0: self.tr("Задайте опорные и независимые контрольные точки плоскости."),
                    1: self.tr("Откройте расширенный набор или точную версию результата."),
                    2: self.tr("Выберите объективы, сопоставьте исходные пары и проверьте роли."),
                    3: self.tr("Импортируйте изображения системы камер и проверьте связи и роли."),
                    4: self.tr("Сопоставьте записанные позы робота и камеры и проверьте независимые роли."),
                    5: self.tr("Подготовьте запись камеры и IMU или импортируйте внешний результат.")}
            self.status.setText(text.get(self.tabs.currentIndex(), ""))

    def set_detailed(self, enabled):
        """The owner setting exposes expert JSON without hiding guided actions."""
        self._detailed = bool(enabled)
        self.tabs.setTabVisible(1, self._detailed)
        self._sync_result_presentation()

    def retranslate_ui(self):
        self.tabs.setTabText(0, self.tr("Плоскость и метрические измерения"))
        self.tabs.setTabText(1, self.tr("Подробный контроль JSON"))
        self.tabs.setTabText(2, self.tr("Стереопары из папок"))
        self.tabs.setTabText(3, self.tr("Система камер"))
        self.tabs.setTabText(4, self.tr("Робот и камера"))
        self.tabs.setTabText(5, self.tr("Камера и IMU"))
        self.stereo_setup.retranslate_ui()
        self.plane_picker.retranslate_ui()
        for page in (self.guided_rig, self.guided_robot, self.guided_imu):
            page.retranslate_ui()
        self.plane_intro.setText(self.tr("Введите координаты эталона в миллиметрах и точки исходного изображения. Нужны минимум четыре опорные и три отдельные контрольные точки внутри рабочей области. Z=0 — плоскость эталона."))
        self.offline_intro.setText(self.tr("Откройте офлайн-набор JSON или сохранённую точную версию. Точки стереопары должны соответствовать одним точкам мишени. Для движущейся мишени нужны времена экспозиции и общие часы. Для системы камер и робота нужны отдельные контрольные наблюдения."))
        self.sensor_intro.setText(self.tr("Подготовьте пакет изображений и IMU, запустите установленный Kalibr с выбранной конфигурацией и ROS bag, затем импортируйте его результат. Независимые метрические позы проверяют гироскоп и ускорение. Модуль не устанавливает программы и не управляет движением оборудования."))
        self.sensor_group.setTitle(self.tr("Внешний расчёт камера–IMU"))
        labels = [(self.load_input, self.tr("Открыть набор / результат")), (self.calculate, self.tr("Рассчитать и проверить")), (self.save, self.tr("Сохранить точную версию")),
                  (self.rectify, self.tr("Показать выравнивание пары")), (self.prepare, self.tr("Подготовить пакет Kalibr")), (self.import_sensor, self.tr("Импорт результата Kalibr")),
                  (self.execute_sensor, self.tr("Запустить настроенный Kalibr")), (self.cancel, self.tr("Отменить расчёт")),
                  (self.add_training, self.tr("Добавить опорную точку")), (self.add_control, self.tr("Добавить контрольную точку")),
                  (self.remove_point, self.tr("Удалить выбранную точку")), (self.solve_plane, self.tr("Рассчитать плоскость")),
                  (self.measure, self.tr("Измерить расстояние")), (self.export_package, self.tr("Экспорт проверенного пакета сенсоров"))]
        for control, text in labels:
            control.setText(text)
            control.setAccessibleName(text)
        form_labels = (self.tr("Система координат плоскости"), self.tr("Ширина исходного растра (px)"), self.tr("Высота исходного растра (px)"),
                       self.tr("Минимальная высота объекта"), self.tr("Максимальная высота объекта"), self.tr("Допустимая контрольная ошибка"))
        for (control, _), text in zip(self._form_controls, form_labels):
            self._plane_form.labelForField(control).setText(text)
            control.setAccessibleName(text)
        self.use_lens.setText(self.tr("Исправить точки по выбранной точной версии объектива"))
        self.measure_group.setTitle(self.tr("Проверить расстояние между двумя точками исходного изображения"))
        for control, text in zip(self.measure_points, (self.tr("X первой точки исходного изображения"), self.tr("Y первой точки исходного изображения"), self.tr("X второй точки исходного изображения"), self.tr("Y второй точки исходного изображения"))):
            control.setAccessibleName(text)
        self.measure_height.setAccessibleName(self.tr("Высота измеряемого объекта в миллиметрах"))
        self.points.setHorizontalHeaderLabels([self.tr("X изображения (px)"), self.tr("Y изображения (px)"), self.tr("X плоскости (mm)"), self.tr("Y плоскости (mm)"), self.tr("Роль")])
        self.points.setAccessibleName(self.tr("Опорные и независимые контрольные точки плоскости"))
        self.pair_id.setPlaceholderText(self.tr("ID пары для просмотра выравнивания"))
        self.pair_id.setAccessibleName(self.tr("Идентификатор стереопары"))
        self.solver_release.setPlaceholderText(self.tr("Версия или commit внешнего Kalibr"))
        self.solver_release.setAccessibleName(self.tr("Версия внешнего расчёта"))
        self.report.setAccessibleName(self.tr("Отчёт расширенной калибровки для чтения"))
        self.result_summary.setAccessibleName(self.tr("Результат расчёта и независимые контрольные ошибки"))
        self.preview.setAccessibleName(self.tr("Выровненные исходные кадры стереопары с эпиполярными направляющими"))
        for role in self._rows:
            role.setItemText(0, self.tr("Для расчёта"))
            role.setItemText(1, self.tr("Независимая проверка"))
        self._sync_result_presentation()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_preview()

    def _fit_preview(self):
        if self._preview_pixmap is not None:
            width = max(1, self.rect().width() - self.layout().contentsMargins().left() - self.layout().contentsMargins().right())
            self.preview.setPixmap(self._preview_pixmap.scaled(width, 360, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def set_lens_profile(self, profile):
        camera = CameraGeometry.from_profile(profile) if profile is not None else None
        if camera != self._camera and self._active_kind == "advanced_solve" and self.use_lens.isChecked():
            self._generation += 1
        self._camera = camera
        self.use_lens.setEnabled(self._camera is not None)
        if self._camera is None:
            self.use_lens.setChecked(False)
        else:
            self.width.setValue(self._camera.image_size[0])
            self.height.setValue(self._camera.image_size[1])
        self._refresh()

    def set_profiles(self, profiles):
        profiles = tuple(profiles)
        self.stereo_setup.set_profiles(profiles)
        self.guided_rig.set_profiles(profiles)
        self.guided_imu.set_profiles(profiles)

    @property
    def is_busy(self):
        return self.jobs.is_running

    def cancel_work(self):
        self.jobs.cancel()

    def set_action_admission(self, value):
        """One owner policy applies to controls and direct agent entrypoints."""
        if not isinstance(value, bool) and not callable(value):
            raise TypeError("Action admission must be boolean or callable")
        previous = self._allowed()
        self._admission = value
        if previous != self._allowed():
            self._generation += 1
        self._refresh()

    def _allowed(self):
        try:
            return bool(self._admission() if callable(self._admission) else self._admission)
        except Exception:
            return False

    def _require_action(self):
        if not self._allowed():
            raise RuntimeError(self.tr("Действия калибровки недоступны в текущем контексте"))

    def submit(self, document):
        """Agent/UI caller supplies a finite typed input, never code or commands."""
        self._require_action()
        return self._start("advanced_solve", {"document": document}, propagate=True)

    def submit_sensor(self, operation, *, document=None, path=None, solver_release="", config=None):
        """Finite sensor preparation/import/execution adapter for owner tools.

        Execution requires the same explicitly configured installed executable,
        ROS bag and YAML paths as the visible external-solver action.
        """
        self._require_action()
        if operation == "prepare":
            payload, kind = {"document": document}, "advanced_sensor_prepare"
        elif operation == "import":
            payload = {"document": document, "path": path, "solver_release": solver_release}
            kind = "advanced_sensor_import"
        elif operation == "execute":
            if not self._package_directory:
                raise ValueError(self.tr("Сначала подготовьте входной пакет сенсоров"))
            payload = {"config": config, "package_directory": self._package_directory}
            kind = "advanced_sensor_execute"
        else:
            raise ValueError("Unsupported sensor operation")
        return self._start(kind, payload, propagate=True)

    def load_artifact(self, artifact):
        """Reopen a library snapshot through the bounded native codec worker."""
        self._require_action()
        if self.is_busy:
            raise RuntimeError(self.tr("Дождитесь завершения текущего расчёта"))
        if artifact is None:
            self._generation += 1
            self._artifact, self.result_path, self._input_path, self._task = None, "", "", ""
            self._solve_ready = False
            self._latest_receipt = None
            self._receipt_tab_index = None
            self.result_summary.clear()
            self.report.clear()
            self.preview.clear()
            self._preview_pixmap = None
            self.preview.hide()
            self.status.clear()
            self._refresh()
            return ""
        return self._start("advanced_load", {"artifact": artifact}, propagate=True)

    def job_status(self, job_id):
        return dict(self._history.get(job_id, {"status": "unknown", "job_id": job_id}))

    def add_plane_point(self, validation=False, values=None):
        self._require_action()
        if self.is_busy:
            raise RuntimeError(self.tr("Дождитесь завершения текущего расчёта"))
        row = self.points.rowCount()
        self.points.insertRow(row)
        for column, value in enumerate(values or (0, 0, 0, 0)):
            self.points.setItem(row, column, QTableWidgetItem(str(value)))
        role = QComboBox(self.points)
        role.setObjectName(f"calibrationPlaneRole{row}")
        role.addItem(self.tr("Для расчёта"), False)
        role.addItem(self.tr("Независимая проверка"), True)
        role.setCurrentIndex(int(validation))
        self.points.setCellWidget(row, 4, role)
        self._rows.append(role)

    def _remove_point(self):
        self._require_action()
        if self.is_busy:
            raise RuntimeError(self.tr("Дождитесь завершения текущего расчёта"))
        row = self.points.currentRow()
        if row >= 0:
            self.points.removeRow(row)
            self._rows.pop(row)

    def _solve_plane(self):
        try:
            self._require_action()
            training, validation = [], []
            for row in range(self.points.rowCount()):
                values = [float(self.points.item(row, col).text()) for col in range(4)]
                (validation if self.points.cellWidget(row, 4).currentData() else training).append(values)
            document = {"schema": INPUT_SCHEMA, "version": 1, "task": "plane", "units": "mm",
                        "image_size": [self.width.value(), self.height.value()], "image_points": [row[:2] for row in training],
                        "plane_points_mm": [row[2:] for row in training], "validation_image_points": [row[:2] for row in validation],
                        "validation_plane_points_mm": [row[2:] for row in validation],
                        "options": {"frame": self.frame.text(), "height_range_mm": [self.minimum_height.value(), self.maximum_height.value()],
                                    "validation_tolerance_mm": self.tolerance.value()}}
            if self.plane_picker.source_path:
                if (self.width.value(), self.height.value()) != self.plane_picker.image.image_size:
                    raise ValueError(self.tr("Размер исходного изображения отличается от выбранного растра"))
                document["source_image"] = {"timestamp_ns": 0, "path": self.plane_picker.source_path, "sha256": self.plane_picker.source_sha256}
            if self.use_lens.isChecked() and self._camera:
                document["camera"] = asdict(self._camera)
            self._start("advanced_solve", {"document": document})
        except (ValueError, AttributeError, RuntimeError) as exc:
            self.status.setText(self.tr("Некорректные точки плоскости: {error}").format(error=str(exc)))

    def _measure_plane(self):
        try:
            self._require_action()
            if self._artifact is None or self._artifact["task"] != "plane":
                raise ValueError(self.tr("Сначала рассчитайте или откройте калибровку плоскости"))
            values = [control.value() for control in self.measure_points]
            distance = measure_plane_distance(self._artifact["result"], values[:2], values[2:], height_mm=self.measure_height.value())
            self.status.setText(self.tr("Измеренное расстояние: {distance} mm").format(distance=format(distance, ".6g")))
        except (ValueError, RuntimeError) as exc:
            self.status.setText(self.tr("Измерение заблокировано: {error}").format(error=str(exc)))

    def _start(self, kind, payload, *, propagate=False):
        try:
            self._require_action()
            self._active_id = self.jobs.start(kind, payload, self.workspace)
            self._active_kind = kind
            self._job_tab_index = self.tabs.currentIndex()
            self._job_generation = self._generation
            self._history[self._active_id] = {"job_id": self._active_id, "status": "accepted", "operation": kind}
            while len(self._history) > 40:
                self._history.pop(next(iter(self._history)))
            self.status.setText(self.tr("Расчёт выполняется в ограниченном процессе…"))
        except Exception as exc:
            self.status.setText(self.tr("Не удалось начать: {error}").format(error=str(exc)))
            if propagate:
                raise
        self._refresh()
        return self._active_id

    def _load_input(self):
        self._require_action()
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Открыть расширенный набор или результат"), "", self.tr("Файлы JSON (*.json)"))
        if path:
            self._start("advanced_load", {"path": path})

    def _save(self):
        self._require_action()
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Сохранить точную версию калибровки"), "calibration-advanced.json", self.tr("Файлы JSON (*.json)"))
        if path:
            self._start("advanced_export", {"artifact": self._artifact, "path": path})

    def _rectify(self):
        self._require_action()
        self._start("advanced_rectify", {"input_path": self._input_path, "artifact": self._artifact, "pair_id": self.pair_id.text()})

    def _import_sensor(self):
        self._require_action()
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Импорт связей камер Kalibr"), "", self.tr("Файлы YAML (*.yaml *.yml)"))
        if path:
            self._start("advanced_sensor_import", {"input_path": self._input_path, "path": path, "solver_release": self.solver_release.text()})

    def _execute_sensor(self):
        self._require_action()
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Выбрать конфигурацию установленного Kalibr"), "", self.tr("Файлы JSON (*.json)"))
        if path:
            self._start("advanced_sensor_execute", {"config_path": path, "package_directory": self._package_directory})

    def _export_package(self):
        self._require_action()
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Экспорт входного пакета Kalibr"), "kalibr-package.zip", self.tr("Архивы ZIP (*.zip)"))
        if path:
            self._start("advanced_export", {"package_path": self._package_path, "path": path})

    def _completed(self, job_id, result):
        if job_id != self._active_id:
            return
        self._active_id = ""
        if not self._allowed() or self._job_generation != self._generation:
            self._history[job_id] = {"job_id": job_id, "status": "stale", "result_path": result.get("result_path", "")}
            self.status.setText(self.tr("Результат относится к прежнему контексту; публикация заблокирована"))
            self._refresh()
            return
        self._history[job_id] = {"job_id": job_id, "status": "completed", "result_path": result.get("result_path", ""),
                               **{key: result[key] for key in ("package_path", "package_directory", "receipt_path", "path") if key in result}}
        if "input_path" in result:
            self._input_path, self._task = result["input_path"], result["task"]
            self._solve_ready = result.get("solve_ready", True)
            self._artifact = None
            self._preview_pixmap = None
            self.preview.clear()
            self.preview.hide()
            self.loaded.setText(self.tr("Зафиксирован набор {task}: {counts}").format(task=self._task, counts=str(result.get("counts", {}))))
        if "artifact" in result:
            self._artifact = result["artifact"]
            self._task = self._artifact["task"]
            self.result_path = result["result_path"]
            if self._active_kind == "advanced_load":
                index = {"plane": 0, "camera_pose": 0, "stereo": 2, "rig": 3,
                         "hand_eye": 4, "robot_world": 4, "camera_imu": 5}[self._task]
                self.tabs.setCurrentIndex(index)
            self.result_ready.emit(self._artifact)
        if "package_directory" in result:
            self._package_directory = result["package_directory"]
            self._package_path = result["package_path"]
        if "preview_path" in result and result.get("guided_workflow") != "plane_image":
            self._preview_pixmap = QPixmap(result["preview_path"])
            self._fit_preview()
            self.preview.show()
        workflow = result.get("guided_workflow")
        if workflow in ("rig", "robot"):
            getattr(self, "guided_" + workflow).apply_import(result)
        elif workflow in ("imu", "imu_validation"):
            self.guided_imu.apply_import(result)
        elif workflow == "stereo_match":
            self.stereo_setup.apply_match(result)
        elif workflow == "plane_image":
            self.plane_picker.apply_snapshot(result)
        self.guided_imu.handle_result(result)
        self.report.setPlainText(json.dumps(result.get("artifact", result), ensure_ascii=False, indent=2))
        self._latest_receipt = result
        self._receipt_tab_index = self.tabs.currentIndex() if self._active_kind == "advanced_load" and "artifact" in result else self._job_tab_index
        self.result_summary.setText(self._describe_result(result))
        self.status.setText(self.tr("Независимая проверка пройдена") if result.get("artifact", {}).get("result", {}).get("qualified", False)
                            else self.tr("Завершено; проверьте статус и отчёт"))
        self._refresh()
        self._sync_result_presentation(update_status=True)

    def _describe_result(self, receipt):
        artifact = receipt.get("artifact")
        if not artifact:
            if "preview_path" in receipt and self.current_result_available and self._artifact["task"] == "stereo":
                return self._describe_result({"artifact": self._artifact})
            if receipt.get("guided_workflow") == "template":
                return self.tr("Шаблон CSV сохранён: {path}. Замените пример реальными данными и добавьте независимые контрольные наблюдения.").format(path=receipt["path"])
            if receipt.get("guided_workflow"):
                return self.tr("Набор импортирован и зафиксирован. Проверьте сопоставление и роли перед расчётом.")
            if "package_path" in receipt:
                return self.tr("Входной пакет Kalibr подготовлен: {path}. Внешний расчёт и независимая проверка выполняются отдельными шагами.").format(path=receipt["package_path"])
            if "input_path" in receipt:
                return self.tr("Набор импортирован и зафиксирован: {path}. Проверьте входные данные перед расчётом.").format(path=receipt["input_path"])
            if "path" in receipt:
                return self.tr("Файл сохранён: {path}.").format(path=receipt["path"])
            return self.tr("Операция завершена. Подробные данные доступны в расширенном режиме.")
        result = artifact["result"]
        status = self.tr("Независимая проверка пройдена.") if result["qualified"] else self.tr("Независимая проверка не подтверждена.")
        task = result["task"]
        if task == "plane":
            return status + " " + self.tr("Максимальная контрольная ошибка: {error:.6g} mm; предел: {limit:.6g} mm.").format(error=result["validation_max_mm"], limit=result["validation_tolerance_mm"])
        if task == "rig":
            distances = []
            for camera, transform in result["T_camera_from_anchor"].items():
                length = sum(transform[axis][3] ** 2 for axis in range(3)) ** .5
                distances.append(f"{camera}: {length:.6g} mm")
            return status + " " + self.tr("Опорная камера: {anchor}. Расстояния от неё: {distances}. Контрольный RMS: {error:.6g} px; предел: {limit:.6g} px. Преобразования направлены из опорной системы в систему каждой камеры.").format(anchor=result["anchor"], distances="; ".join(distances), error=result["validation_rms_px"], limit=result["validation_tolerance_px"])
        if task in ("hand_eye", "robot_world"):
            controls = [row for row in result["closure_errors"] if row["held_out"]]
            return status + " " + self.tr("Независимых поз: {count}. Максимальная ошибка замыкания: {rotation:.6g}° / {translation:.6g} mm; пределы: {rlimit:.6g}° / {tlimit:.6g} mm. Связи: {directions}.").format(count=len(controls), rotation=max(row["rotation_deg"] for row in controls), translation=max(row["translation_mm"] for row in controls), rlimit=result["rotation_tolerance_deg"], tlimit=result["translation_tolerance_mm"], directions=", ".join(key for key in result if key.startswith("T_")))
        if task == "camera_imu":
            validation = result.get("validation")
            if validation:
                return status + " " + self.tr("Сессия: {session}. Максимальная ошибка вращения: {rotation:.6g}°; ускорения: {acceleration:.6g} m/s². Связь направлена IMU → camera; t_IMU = t_camera + {shift:.9g} s.").format(session=validation["independent_session_id"], rotation=max(validation["rotation_errors_deg"]), acceleration=max(validation["acceleration_errors_m_s2"]), shift=result["timeshift_cam_imu_seconds"])
            return status + " " + self.tr("Внешний результат импортирован: IMU → camera; t_IMU = t_camera + {shift:.9g} s. Теперь используйте отдельную контрольную запись.").format(shift=result["timeshift_cam_imu_seconds"])
        if task == "stereo":
            return status + " " + self.tr("База камер: {baseline:.6g} mm; контрольный RMS: {error:.6g} px. Преобразование направлено left → right.").format(baseline=result["baseline_mm"], error=result["validation_rms_px"])
        return status

    def _failed(self, job_id, message):
        if job_id != self._active_id:
            return
        self._active_id = ""
        self._history[job_id] = {"job_id": job_id, "status": "failed", "message": message}
        self.status.setText(self.tr("Ошибка калибровки: {error}").format(error=message))
        self._refresh()

    def _cancelled(self, job_id):
        if job_id == self._active_id:
            self._active_id = ""
            self._history[job_id] = {"job_id": job_id, "status": "cancelled"}
            self.status.setText(self.tr("Расчёт отменён"))
            self._refresh()

    def _cleanup_blocked(self, job_id, message):
        if job_id == self._active_id:
            self._history[job_id] = {"job_id": job_id, "status": "cleanup_blocked", "message": message}
            self.status.setText(self.tr("Освобождение процесса заблокировано: {error}").format(error=message))
            self._refresh()

    def _refresh(self):
        idle = not bool(self._active_id) and self._allowed()
        for control in (self.frame, self.width, self.height, self.minimum_height, self.maximum_height, self.tolerance,
                        *self.measure_points, self.measure_height, self.pair_id, self.solver_release):
            control.setEnabled(idle)
        self.use_lens.setEnabled(idle and self._camera is not None)
        self.points.setEnabled(idle)
        self.add_training.setEnabled(idle)
        self.add_control.setEnabled(idle)
        self.remove_point.setEnabled(idle)
        self.measure.setEnabled(idle and self._artifact is not None and self._artifact["task"] == "plane" and self._artifact["result"]["qualified"])
        self.load_input.setEnabled(idle)
        self.solve_plane.setEnabled(idle)
        self.calculate.setEnabled(idle and bool(self._input_path) and self._solve_ready)
        self.save.setEnabled(idle and self._artifact is not None)
        self.rectify.setEnabled(idle and self._artifact is not None and self._artifact["task"] == "stereo" and bool(self._input_path))
        self.prepare.setEnabled(idle and self._task == "camera_imu" and bool(self._input_path))
        self.import_sensor.setEnabled(idle and self._task == "camera_imu" and bool(self._input_path))
        self.execute_sensor.setEnabled(idle and bool(self._package_directory))
        self.export_package.setEnabled(idle and bool(self._package_path))
        self.cancel.setEnabled(bool(self._active_id))
        self.stereo_setup.refresh()
        self.plane_picker.refresh()
        for page in (self.guided_rig, self.guided_robot, self.guided_imu):
            page.refresh()
        self._sync_result_presentation()
