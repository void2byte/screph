"""Matched robot/camera pose forms; no robot command is exposed."""
from .guided_common import GuidedPage
from screph_process.messages import translate


class GuidedRobotWidget(GuidedPage):
    def __init__(self, owner):
        super().__init__(owner, "robot")
        self.task = self.choice(translate("CalibrationMessages", "Связь робота и камеры"), [(translate(
            "CalibrationMessages",
            "Камера на захвате",
        ), "eye_in_hand"), (translate(
            "CalibrationMessages",
            "Камера вне робота",
        ), "eye_to_hand"), (translate(
            "CalibrationMessages",
            "Робот и мировая система координат",
        ), "robot_world")])
        self.robot_path = self.file(translate(
            "CalibrationMessages",
            "CSV поз робота и ролей наблюдений",
        ))
        self.camera_path = self.file(translate(
            "CalibrationMessages",
            "CSV поз мишени относительно камеры",
        ))
        self.robot_direction = self.choice(translate(
            "CalibrationMessages",
            "Направление позы робота",
        ), [(translate(
            "CalibrationMessages",
            "Захват → база (T_base_from_gripper)",
        ), "forward"), (translate(
            "CalibrationMessages",
            "База → захват (T_gripper_from_base)",
        ), "inverse")])
        self.camera_direction = self.choice(translate(
            "CalibrationMessages",
            "Направление наблюдаемой позы",
        ), [(translate(
            "CalibrationMessages",
            "Мишень → камера (T_camera_from_target)",
        ), "forward"), (translate(
            "CalibrationMessages",
            "Камера → мишень (T_target_from_camera)",
        ), "inverse")])
        self.translation_units = self.choice(translate(
            "CalibrationMessages",
            "Единицы tx, ty, tz в обоих CSV",
        ), [(translate(
            "CalibrationMessages",
            "Миллиметры (mm)",
        ), "mm"), (translate(
            "CalibrationMessages",
            "Метры (m)",
        ), "m")])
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
        self.clock = self.edit(translate(
            "CalibrationMessages",
            "Общие сопоставленные часы робота и камеры",
        ))
        self.skew = self.number(translate(
            "CalibrationMessages",
            "Максимальный сдвиг robot/image (ms)",
        ), 2, .001, 1000, 3)
        self.rotation_tolerance = self.number(translate(
            "CalibrationMessages",
            "Контрольная ошибка поворота (°)",
        ), 1, .001, 180, 3)
        self.translation_tolerance = self.number(translate(
            "CalibrationMessages",
            "Контрольная ошибка смещения (mm)",
        ), 1, .001, 10000, 3)
        self.robot_template = self.button(translate("CalibrationMessages", "Шаблон CSV робота"), lambda: self.export_template("robot"), "calibrationRobotTemplate")
        self.camera_template = self.button(translate(
            "CalibrationMessages",
            "Шаблон CSV наблюдаемых поз",
        ), lambda: self.export_template("camera_pose"), "calibrationRobotCameraTemplate")
        self.import_button = self.button(translate(
            "CalibrationMessages",
            "Сопоставить позы по sample_id и проверить время",
        ), self.start_import, "calibrationRobotImport")
        self.run = self.button(translate(
            "CalibrationMessages",
            "Рассчитать связь и независимое замыкание",
        ), lambda: self.owner.submit(self.reviewed_document()), "calibrationRobotSolve")
        self.retranslate_ui()
        self.refresh()

    def import_payload(self):
        selected = self.task.currentData()
        return {"task": "robot_world" if selected == "robot_world" else "hand_eye", "configuration": selected,
                "robot_path": self.robot_path.text(), "camera_path": self.camera_path.text(),
                "robot_direction": self.robot_direction.currentData(), "camera_direction": self.camera_direction.currentData(),
                "translation_units": self.translation_units.currentData(), "timestamp_units": self.timestamp_units.currentData(),
                "clock_domain": self.clock.text().strip(), "max_skew_ms": self.skew.value(),
                "rotation_tolerance_deg": self.rotation_tolerance.value(), "translation_tolerance_mm": self.translation_tolerance.value()}

    def format_summary(self, summary):
        return self.tr("Сопоставлено поз: {paired}; без пары: {unpaired}. Для расчёта: {training}; независимая проверка: {validation}. Разнообразие осей вращения проверяется при расчёте.").format(**summary)

    def retranslate_ui(self):
        super().retranslate_ui()
        self.intro.setText(self.tr("Импортируйте два CSV с sample_id, timestamp, rx, ry, rz, tx, ty, tz. rx, ry, rz — вектор поворота Родрига в радианах. CSV робота дополнительно содержит role: training, validation или excluded. Нужны восемь разных расчётных поз и две независимые. Время соответствует экспозиции камеры и позе робота в объявленных общих часах. Модуль рассчитывает геометрию по записанным данным; движение оборудования управляется отдельно."))
