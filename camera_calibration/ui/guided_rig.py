"""Image-manifest route to a connected camera rig with independent views."""
from dataclasses import asdict

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QHeaderView, QHBoxLayout, QLineEdit, QTableWidget, QTableWidgetItem

from vision.calibration.advanced_geometry import CameraGeometry
from vision.calibration.contracts import CalibrationError
from camera_calibration.application.guided_jobs import rig_readiness
from .guided_common import GuidedPage


class GuidedRigWidget(GuidedPage):
    def __init__(self, owner):
        super().__init__(owner, "rig")
        self.profiles = ()
        self.cameras = QTableWidget(0, 2, self)
        self.cameras.setObjectName("calibrationRigCameraProfiles")
        self.cameras.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.cameras.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.layout_box.insertWidget(1, self.cameras)
        self.add_camera = self.button(QCoreApplication.translate(
            "CalibrationMessages",
            "Добавить камеру",
        ), self._add_camera, "calibrationRigAddCamera")
        self.remove_camera = self.button(QCoreApplication.translate(
            "CalibrationMessages",
            "Удалить выбранную камеру",
        ), self._remove_camera, "calibrationRigRemoveCamera")
        camera_actions = QHBoxLayout()
        for button in (self.add_camera, self.remove_camera):
            self.layout_box.removeWidget(button)
            camera_actions.addWidget(button)
        self.layout_box.insertLayout(2, camera_actions)
        self.anchor = self.edit(QCoreApplication.translate(
            "CalibrationMessages",
            "Опорная камера (ID)",
        ), "camera-1")
        self.manifest = self.file(QCoreApplication.translate(
            "CalibrationMessages",
            "Таблица изображений системы камер",
        ))
        self.add_target()
        self.raw_confirmed = self.confirmation(QCoreApplication.translate(
            "CalibrationMessages",
            "Изображения содержат исходный растр выбранных объективов без коррекции и "
            "обрезки",
        ))
        self.static_verified = self.confirmation(QCoreApplication.translate(
            "CalibrationMessages",
            "Мишень и камеры неподвижны при съёмке всех изображений каждого наблюдения",
        ))
        self.protocol = self.edit(QCoreApplication.translate(
            "CalibrationMessages",
            "Способ обеспечения неподвижности",
        ))
        self.clock = self.edit(QCoreApplication.translate(
            "CalibrationMessages",
            "Общие часы экспозиции для движущейся мишени",
        ))
        self.timestamp_units = self.choice(QCoreApplication.translate(
            "CalibrationMessages",
            "Единицы времени CSV",
        ), [(QCoreApplication.translate(
            "CalibrationMessages",
            "Целые наносекунды (ns)",
        ), "ns"), (QCoreApplication.translate(
            "CalibrationMessages",
            "Десятичные секунды (s)",
        ), "s")])
        self.skew = self.number(QCoreApplication.translate(
            "CalibrationMessages",
            "Максимальный сдвиг экспозиции (ms)",
        ), 2, .001, 1000, 3)
        self.tolerance = self.number(QCoreApplication.translate(
            "CalibrationMessages",
            "Контрольная ошибка (px)",
        ), 1, .001, 100, 3)
        self.template = self.button(QCoreApplication.translate(
            "CalibrationMessages",
            "Сохранить шаблон таблицы изображений",
        ), lambda: self.export_template("rig"), "calibrationRigTemplate")
        self.import_button = self.button(QCoreApplication.translate(
            "CalibrationMessages",
            "Импортировать, найти мишени и проверить связи",
        ), self.start_import, "calibrationRigImport")
        self.run = self.button(QCoreApplication.translate(
            "CalibrationMessages",
            "Рассчитать систему камер и независимые ошибки",
        ), lambda: self.owner.submit(self.reviewed_document()), "calibrationRigSolve")
        self.cameras.itemChanged.connect(self.mark_dirty)
        self.cameras.verticalHeader().sectionResized.connect(self._fit_camera_rows)
        self.cameras.horizontalHeader().geometriesChanged.connect(self._fit_camera_rows)
        self.retranslate_ui()
        self.refresh()

    def set_profiles(self, profiles):
        profiles = tuple(profiles)
        if tuple(profile.digest for profile in profiles) == tuple(profile.digest for profile in self.profiles):
            return
        self.profiles = profiles
        for index in range(self.cameras.rowCount()):
            combo = self.cameras.cellWidget(index, 1)
            selected = combo.currentData()
            digest = selected.digest if selected is not None else None
            with QSignalBlocker(combo):
                combo.clear()
                for profile in self.profiles:
                    combo.addItem(f"{profile.name} · r{profile.revision} · {profile.digest[:10]}", profile)
                    if profile.digest == digest:
                        combo.setCurrentIndex(combo.count() - 1)
        self.mark_dirty()
        if self.cameras.rowCount() == 0:
            for _ in range(min(2, len(self.profiles))):
                self._add_camera()

    def _add_camera(self):
        if self.cameras.rowCount() >= 12:
            raise CalibrationError(self.tr("Поддерживается не более двенадцати камер"))
        index = self.cameras.rowCount()
        used = {self.cameras.item(row, 0).text().strip() for row in range(index)}
        identity = next("camera-" + str(number) for number in range(1, 13)
                        if "camera-" + str(number) not in used)
        self.cameras.insertRow(index)
        self.cameras.setItem(index, 0, QTableWidgetItem(identity))
        combo = QComboBox(self.cameras)
        combo.setObjectName("calibrationRigProfile" + str(index))
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        for profile in self.profiles:
            combo.addItem(f"{profile.name} · r{profile.revision} · {profile.digest[:10]}", profile)
            combo.setItemData(combo.count() - 1, profile.digest, Qt.ItemDataRole.ToolTipRole)
        if index < combo.count():
            combo.setCurrentIndex(index)
        combo.currentIndexChanged.connect(self.mark_dirty)
        self.cameras.setCellWidget(index, 1, combo)
        self.cameras.resizeRowToContents(index)
        self._fit_camera_rows()
        self.mark_dirty()

    def _remove_camera(self):
        if self.cameras.currentRow() >= 0:
            self.cameras.removeRow(self.cameras.currentRow())
            self._fit_camera_rows()
            self.mark_dirty()

    def _fit_camera_rows(self, *_):
        """Show up to four actual camera rows; longer rigs scroll internally."""
        visible = min(self.cameras.rowCount(), 4)
        rows = sum(self.cameras.rowHeight(index) for index in range(visible))
        if not visible:
            rows = self.cameras.verticalHeader().defaultSectionSize()
        header = self.cameras.horizontalHeader().height()
        height = header + rows + 2 * self.cameras.frameWidth()
        if self.cameras.horizontalScrollBar().maximum() > 0:
            height += self.cameras.horizontalScrollBar().sizeHint().height()
        if self.cameras.minimumHeight() != height or self.cameras.maximumHeight() != height:
            self.cameras.setFixedHeight(height)

    def import_payload(self):
        cameras = {}
        for index in range(self.cameras.rowCount()):
            uid = self.cameras.item(index, 0).text().strip()
            profile = self.cameras.cellWidget(index, 1).currentData()
            if not uid or uid in cameras or profile is None:
                raise CalibrationError(self.tr("У каждой камеры должны быть уникальный ID и точная версия объектива"))
            cameras[uid] = asdict(CameraGeometry.from_profile(profile))
        return {"cameras": cameras, "anchor": self.anchor.text().strip(), "manifest_path": self.manifest.text(), "target": self.target(),
                "raw_confirmed": self.raw_confirmed.isChecked(), "static_verified": self.static_verified.isChecked(),
                "static_protocol": self.protocol.text().strip(), "clock_domain": self.clock.text().strip(),
                "timestamp_units": self.timestamp_units.currentData(), "max_skew_ms": self.skew.value(), "validation_tolerance_px": self.tolerance.value()}

    def reviewed_document(self):
        document = super().reviewed_document()
        summary = rig_readiness(document["views"], document["cameras"], document["anchor"], document["validation_ids"])
        if summary["blockers"]:
            raise CalibrationError("; ".join(summary["blockers"]))
        self.summary.setText(self.format_summary(summary))
        return document

    def format_summary(self, summary):
        graph = "; ".join(f"{edge['from']} ↔ {edge['to']}: {edge['shared_training_views']}" for edge in summary["edges"])
        return self.tr("Связи камер (общие наблюдения для расчёта): {graph}. Для расчёта: {training}; независимая проверка: {validation}. Граф связан; разнообразие наклонов и физическая база проверяются при расчёте.").format(graph=graph, training=summary["training"], validation=summary["validation"])

    def refresh(self):
        super().refresh()
        self.cameras.setEnabled(self.owner._allowed() and not self.owner.is_busy)
        if hasattr(self, "target_kind"):
            charuco = self.target_kind.currentData() == "charuco"
            for control in (self.target_marker_ratio, self.target_dictionary):
                control.setEnabled(self.owner._allowed() and not self.owner.is_busy and charuco)

    def retranslate_ui(self):
        super().retranslate_ui()
        self.intro.setText(self.tr("Выберите точные версии объективов и опорную камеру. CSV связывает view_id, camera_id, path, role и timestamp. Один view_id означает одно положение общей мишени; роль одинакова для всех его камер. Частичное перекрытие поддерживается. Нужны четыре расчётных наблюдения и две независимые проверки каждой камеры; соединяющие камеры видят мишень вместе минимум в трёх расчётных наблюдениях."))
        self.cameras.setHorizontalHeaderLabels([self.tr("ID камеры в CSV"), self.tr("Точная версия объектива")])
        self.cameras.setAccessibleName(self.tr("Камеры системы и точные версии объективов"))
        self._fit_camera_rows()
