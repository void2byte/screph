"""Camera/IMU preparation, installed Kalibr and independent validation forms."""
from dataclasses import asdict
from math import isfinite

from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from vision.calibration.advanced_geometry import CameraGeometry
from vision.calibration.contracts import CalibrationError
from vision.calibration.sensors import OFFSET_CONVENTION
from .guided_common import GuidedPage
from screph_process.messages import translate


class SensorPreparationPage(GuidedPage):
    def __init__(self, owner, sensor):
        super().__init__(owner, "imu")
        self.sensor = sensor
        self.profile = self.choice(translate("CalibrationMessages", "Точная версия объектива"), [])
        self.frames_path = self.file(translate(
            "CalibrationMessages",
            "CSV исходных кадров: timestamp, path",
        ))
        self.imu_path = self.file("CSV IMU: timestamp, omega_x/y/z, accel_x/y/z")
        self.timestamp_units = self.choice(translate(
            "CalibrationMessages",
            "Единицы времени обоих CSV",
        ), [(translate(
            "CalibrationMessages",
            "Целые наносекунды (ns)",
        ), "ns"), (translate(
            "CalibrationMessages",
            "Десятичные секунды (s)",
        ), "s")])
        self.camera_clock = self.edit(translate("CalibrationMessages", "Часы экспозиции камеры"))
        self.imu_clock = self.edit(translate("CalibrationMessages", "Часы измерений IMU"))
        self.shift = self.number(translate(
            "CalibrationMessages",
            "Начальный сдвиг camera → IMU (s)",
        ), 0, -10, 10, 9)
        self.units_confirmed = self.confirmation(translate(
            "CalibrationMessages",
            "omega_x/y/z — rad/s; accel_x/y/z — измеренная specific force в m/s², включая "
            "гравитацию",
        ))
        self.raw_confirmed = self.confirmation(translate(
            "CalibrationMessages",
            "Кадры содержат исходный растр выбранного объектива без коррекции и обрезки",
        ))
        self.add_target(checkerboard_only=True)
        self.noise_fields = {}
        for key, caption, value in (("accelerometer_noise_density", translate(
            "CalibrationMessages",
            "Плотность шума акселерометра (m/s²/√Hz)",
        ), .002),
                                    ("accelerometer_random_walk", translate(
                                        "CalibrationMessages",
                                        "Random walk акселерометра (m/s³/√Hz)",
                                    ), .0001),
                                    ("gyroscope_noise_density", translate(
                                        "CalibrationMessages",
                                        "Плотность шума гироскопа (rad/s/√Hz)",
                                    ), .0001),
                                    ("gyroscope_random_walk", translate(
                                        "CalibrationMessages",
                                        "Random walk гироскопа (rad/s²/√Hz)",
                                    ), .00001),
                                    ("update_rate", translate(
                                        "CalibrationMessages",
                                        "Частота IMU (Hz)",
                                    ), 200)):
            self.noise_fields[key] = self.number(caption, value, .000000001, 1e6, 9)
        self.noise_confirmed = self.confirmation(translate(
            "CalibrationMessages",
            "Параметры непрерывного шума взяты из паспорта или измерений IMU; стартовые "
            "значения проверены",
        ))
        self.frames_template = self.button(translate("CalibrationMessages", "Шаблон таблицы кадров"), lambda: self.export_template("frames"), "calibrationImuFramesTemplate")
        self.imu_template = self.button(translate("CalibrationMessages", "Шаблон таблицы IMU"), lambda: self.export_template("imu"), "calibrationImuSamplesTemplate")
        self.import_button = self.button(translate(
            "CalibrationMessages",
            "Импортировать и проверить запись камеры и IMU",
        ), self.start_import, "calibrationImuImport")
        self.run = self.button(translate("CalibrationMessages", "Подготовить пакет Kalibr"), self.prepare, "calibrationImuPrepare")
        self.retranslate_ui()
        self.refresh()

    def context(self):
        profile = self.profile.currentData()
        if profile is None:
            raise CalibrationError(self.tr("Выберите точную версию объектива из библиотеки"))
        if not self.camera_clock.text().strip() or not self.imu_clock.text().strip():
            raise CalibrationError(self.tr("Объявите часы экспозиции камеры и измерений IMU"))
        return {"camera": asdict(CameraGeometry.from_profile(profile)), "camera_clock_domain": self.camera_clock.text().strip(),
                "imu_clock_domain": self.imu_clock.text().strip(), "offset_convention": OFFSET_CONVENTION}

    def mark_dirty(self, *_):
        super().mark_dirty()
        if hasattr(self, "sensor"):
            self.sensor.package_directory = self.sensor.package_path = ""
            if hasattr(self.sensor, "external"):
                self.sensor.external.refresh()

    def import_payload(self):
        if not self.noise_confirmed.isChecked():
            raise CalibrationError(self.tr("Подтвердите параметры шума выбранной IMU"))
        return {**self.context(), "frames_path": self.frames_path.text(), "imu_path": self.imu_path.text(),
                "timestamp_units": self.timestamp_units.currentData(), "initial_timeshift_cam_imu_seconds": self.shift.value(),
                "units_confirmed": self.units_confirmed.isChecked(), "raw_confirmed": self.raw_confirmed.isChecked(),
                "target": self.target(), "noise_model": {key: control.value() for key, control in self.noise_fields.items()}}

    def prepare(self):
        if not self.input_path:
            raise CalibrationError(self.tr("Сначала импортируйте запись камеры и IMU"))
        return self.owner._start("advanced_sensor_prepare", {"input_path": self.input_path}, propagate=True)

    def apply_import(self, result):
        super().apply_import(result)
        self.sensor.package_directory = self.sensor.package_path = ""
        self.sensor.refresh()

    def format_summary(self, summary):
        return self.tr("Исходных кадров: {frames}; измерений IMU: {imu_samples}; длительность: {duration_seconds:.3f} s; измеренная частота: {observed_rate_hz:.3f} Hz. Единицы, время, перекрытие и возбуждение осей проверены. Подготовка не выполняет внешний расчёт.").format(**summary)

    def refresh(self):
        super().refresh()
        if hasattr(self, "target_marker_ratio"):
            self.target_marker_ratio.setEnabled(False)
            self.target_dictionary.setEnabled(False)

    def retranslate_ui(self):
        super().retranslate_ui()
        self.intro.setText(self.tr("Загрузите таблицу исходных изображений и измерения IMU. Пути кадров задаются относительно CSV. Время — фактическая экспозиция и измерение, строго по возрастанию; один timebase выбран для обеих таблиц. Формула сдвига: t_IMU = t_camera + shift. Нужны минимум 10 кадров, 20 измерений IMU и 1 секунда движения с изменением по трём осям. Проверьте параметры шума по паспорту оборудования."))


class SensorExternalPage(GuidedPage):
    def __init__(self, owner, sensor):
        super().__init__(owner, "imu_external")
        self.sensor = sensor
        self.review.hide()
        self.release = self.edit(translate(
            "CalibrationMessages",
            "Версия или commit установленного Kalibr",
        ), dirty=False)
        self.chain = self.file(translate(
            "CalibrationMessages",
            "Результат Kalibr: camchain-imucam.yaml",
        ), filter_text="YAML (*.yaml *.yml)", dirty=False)
        self.import_button = self.button(translate(
            "CalibrationMessages",
            "Импортировать результат Kalibr",
        ), self.import_result, "calibrationImuImportResult")
        self.executable = self.file(translate(
            "CalibrationMessages",
            "Установленный kalibr_calibrate_imu_camera",
        ), filter_text="Kalibr (kalibr_calibrate_imu_camera kalibr_calibrate_imu_camera.exe)", dirty=False)
        self.bag = self.file(translate("CalibrationMessages", "Подготовленный ROS bag"), filter_text="ROS bag (*.bag)", dirty=False)
        self.timeout = self.number(translate("CalibrationMessages", "Лимит внешнего расчёта (s)"), 120, 1, 120, 1, dirty=False)
        self.execute = self.button(translate("CalibrationMessages", "Запустить настроенный Kalibr"), self.execute_result, "calibrationImuExecute")
        self.export = self.button(translate(
            "CalibrationMessages",
            "Экспортировать проверенный пакет сенсоров",
        ), self.owner._export_package, "calibrationImuExportPackage")
        self.retranslate_ui()
        self.refresh()

    def import_result(self):
        if not self.release.text().strip():
            raise CalibrationError(self.tr("Укажите версию внешнего Kalibr"))
        context = self.sensor.preparation.context()
        return self.owner.submit_sensor("import", document=context, path=self.chain.text(), solver_release=self.release.text().strip())

    def execute_result(self):
        if not self.sensor.package_directory:
            raise CalibrationError(self.tr("Сначала подготовьте входной пакет сенсоров"))
        if not self.release.text().strip():
            raise CalibrationError(self.tr("Укажите версию внешнего Kalibr"))
        config = {"executable": self.executable.text(), "bag_path": self.bag.text(), "solver_release": self.release.text().strip(), "timeout_seconds": self.timeout.value()}
        return self.owner._start("advanced_sensor_execute", {"config": config, "package_directory": self.sensor.package_directory}, propagate=True)

    def refresh(self):
        super().refresh()
        enabled = self.owner._allowed() and not self.owner.is_busy
        if hasattr(self, "execute"):
            self.execute.setEnabled(enabled and bool(self.sensor.package_directory))
            self.export.setEnabled(enabled and bool(self.sensor.package_path))

    def retranslate_ui(self):
        super().retranslate_ui()
        self.intro.setText(self.tr("Экспортированный пакет подходит для внешнего Kalibr/ROS bag-creator. Укажите уже установленный solver и созданный ROS bag. Запуск передаёт только фиксированные параметры подготовленного пакета и ограничен временем. Можно выполнить расчёт отдельно и импортировать YAML. T_cam_imu означает IMU → camera; смещения YAML в метрах, time shift в секундах. Совпадение frozen K/D проверяется при импорте; независимая точность подтверждается следующим шагом."))


class SensorValidationPage(GuidedPage):
    def __init__(self, owner, sensor):
        super().__init__(owner, "imu_validation")
        self.sensor = sensor
        self.review.hide()
        self.camera_path = self.file(translate(
            "CalibrationMessages",
            "CSV независимых поз camera-from-world",
        ))
        self.imu_path = self.file(translate("CalibrationMessages", "CSV IMU независимой записи"))
        self.session = self.edit(translate(
            "CalibrationMessages",
            "Идентификатор независимой сессии",
        ))
        self.independent = self.confirmation(translate(
            "CalibrationMessages",
            "Эта запись не участвовала в расчёте импортированного результата",
        ))
        self.timestamp_units = self.choice(translate(
            "CalibrationMessages",
            "Единицы времени обоих CSV",
        ), [(translate(
            "CalibrationMessages",
            "Целые наносекунды (ns)",
        ), "ns"), (translate(
            "CalibrationMessages",
            "Десятичные секунды (s)",
        ), "s")])
        self.translation_units = self.choice(translate("CalibrationMessages", "Единицы tx, ty, tz"), [(translate(
            "CalibrationMessages",
            "Миллиметры (mm)",
        ), "mm"), (translate(
            "CalibrationMessages",
            "Метры (m)",
        ), "m")])
        self.gravity = self.edit(translate("CalibrationMessages", "Гравитация в мире, XYZ (m/s²)"), "0, 0, -9.80665")
        self.gyro_bias = self.edit(translate("CalibrationMessages", "Bias гироскопа, XYZ (rad/s)"), "0, 0, 0")
        self.accel_bias = self.edit(translate(
            "CalibrationMessages",
            "Bias акселерометра, XYZ (m/s²)",
        ), "0, 0, 0")
        self.rotation_tolerance = self.number(translate(
            "CalibrationMessages",
            "Контрольная ошибка поворота (°)",
        ), 1, .001, 180, 3)
        self.acceleration_tolerance = self.number(translate(
            "CalibrationMessages",
            "Контрольная ошибка ускорения (m/s²)",
        ), .5, .001, 1000, 3)
        self.pose_template = self.button(translate(
            "CalibrationMessages",
            "Шаблон CSV метрических camera-from-world поз",
        ), lambda: self.export_template("camera_pose"), "calibrationImuPoseTemplate")
        self.import_button = self.button(translate(
            "CalibrationMessages",
            "Импортировать независимую запись",
        ), self.start_import, "calibrationImuValidationImport")
        self.run = self.button(translate(
            "CalibrationMessages",
            "Проверить гироскоп и метрическое ускорение",
        ), self.validate, "calibrationImuValidate")
        self.retranslate_ui()
        self.refresh()

    def import_payload(self):
        if self.sensor.artifact is None:
            raise CalibrationError(self.tr("Сначала импортируйте результат камера–IMU"))
        if not self.independent.isChecked():
            raise CalibrationError(self.tr("Подтвердите независимость контрольной записи"))
        def vector(edit):
            values = [float(part.strip()) for part in edit.text().split(",")]
            if len(values) != 3 or not all(isfinite(value) for value in values):
                raise CalibrationError(self.tr("Введите три конечных XYZ значения через запятую"))
            return values
        return {"artifact": self.sensor.artifact, "camera_path": self.camera_path.text(), "imu_path": self.imu_path.text(),
                "independent_session_id": self.session.text().strip(), "timestamp_units": self.timestamp_units.currentData(),
                "translation_units": self.translation_units.currentData(), "gravity_world_m_s2": vector(self.gravity),
                "gyro_bias_rad_s": vector(self.gyro_bias), "accel_bias_m_s2": vector(self.accel_bias),
                "rotation_tolerance_deg": self.rotation_tolerance.value(), "acceleration_tolerance_m_s2": self.acceleration_tolerance.value()}

    def validate(self):
        if not self.input_path:
            raise CalibrationError(self.tr("Сначала импортируйте независимую запись"))
        return self.owner._start("advanced_solve", {"input_path": self.input_path}, propagate=True)

    def format_summary(self, summary):
        return self.tr("Независимая сессия: {independent_session_id}; метрических поз: {independent_poses}; измерений IMU: {imu_samples}. Нажмите проверку для оценки вращения и ускорения.").format(**summary)

    def refresh(self):
        super().refresh()
        if hasattr(self, "import_button"):
            self.import_button.setEnabled(self.owner._allowed() and not self.owner.is_busy and self.sensor.artifact is not None)

    def retranslate_ui(self):
        super().retranslate_ui()
        self.intro.setText(self.tr("Отдельная запись содержит минимум пять метрических camera-from-world поз и независимый IMU CSV. Поза: timestamp, rx/ry/rz — Rodrigues rad, tx/ty/tz — выбранные единицы. Общие часы должны совпадать с объявленными часами импортированного результата. Гравитация и biases — заранее известные константы; они не подгоняются по контрольной записи."))


class GuidedImuWidget(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner, self.artifact = owner, None
        self.package_directory = self.package_path = ""
        self._profile_digests = ()
        self.setObjectName("calibrationGuidedImu")
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        layout.addWidget(self.tabs)
        self.preparation = SensorPreparationPage(owner, self)
        self.external = SensorExternalPage(owner, self)
        self.validation = SensorValidationPage(owner, self)
        for page in (self.preparation, self.external, self.validation):
            self.tabs.addTab(page, "")
        self.retranslate_ui()

    def set_profiles(self, profiles):
        from PySide6.QtCore import QSignalBlocker
        profiles = tuple(profiles)
        digests = tuple(profile.digest for profile in profiles)
        if digests == self._profile_digests:
            return
        self._profile_digests = digests
        selected = self.preparation.profile.currentData()
        digest = selected.digest if selected else None
        with QSignalBlocker(self.preparation.profile):
            self.preparation.profile.clear()
            for profile in profiles:
                self.preparation.profile.addItem(f"{profile.name} · r{profile.revision} · {profile.digest[:10]}", profile)
                if profile.digest == digest:
                    self.preparation.profile.setCurrentIndex(self.preparation.profile.count() - 1)
        self.preparation.mark_dirty()

    def apply_import(self, result):
        page = self.validation if result["guided_workflow"] == "imu_validation" else self.preparation
        page.apply_import(result)

    def handle_result(self, result):
        if "package_directory" in result:
            self.package_directory, self.package_path = result["package_directory"], result["package_path"]
            self.external.summary.setText(self.tr("Пакет подготовлен; экспортируйте его или выберите установленный Kalibr и ROS bag."))
        if "external_result_path" in result and result["external_result_path"]:
            self.external.chain.setText(result["external_result_path"])
            self.external.summary.setText(self.tr("Внешний расчёт завершён. Импортируйте найденный YAML; затем проверьте независимую запись."))
        if result.get("artifact", {}).get("task") == "camera_imu":
            previous = self.artifact
            self.artifact = result["artifact"]
            if previous is None or previous["digest"] != self.artifact["digest"]:
                self.validation.mark_dirty()
        self.refresh()

    def refresh(self):
        for name in ("preparation", "external", "validation"):
            if hasattr(self, name):
                getattr(self, name).refresh()

    def retranslate_ui(self):
        for index, text in enumerate((self.tr("1. Подготовка"), self.tr("2. Внешний расчёт"), self.tr("3. Независимая проверка"))):
            self.tabs.setTabText(index, text)
        for name in ("preparation", "external", "validation"):
            getattr(self, name).retranslate_ui()
