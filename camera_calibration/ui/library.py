"""Accessible retained project library, exact revisions and explicit source binding."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QListWidget, QListView,
    QListWidgetItem, QPushButton, QLabel, QFileDialog, QInputDialog,
    QFormLayout, QLineEdit, QCheckBox)

from camera_calibration.domain.binding import AcquisitionGeometry, ProfileRef, SourceBinding
from camera_calibration.persistence import load_profile, save_profile
from camera_calibration.persistence.external_formats import DIALECTS, MAX_EXTERNAL_BYTES, import_optical_profile, export_optical_profile
from vision.calibration import CalibrationError


class CalibrationLibraryWidget(QWidget):
    profile_selected = Signal(object)
    binding_changed = Signal(object)
    use_visual_odometry = Signal(object)
    use_uav = Signal(object)
    advanced_selected = Signal(object)

    def __init__(self, service, parent=None, *, source_provider=None):
        super().__init__(parent)
        self.service = service
        self.source_provider = source_provider
        self.setObjectName("cameraCalibrationLibrary")
        layout = QVBoxLayout(self)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.profiles = QListWidget(self)
        self.profiles.setObjectName("cameraCalibrationProfiles")
        self.profiles.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.profiles.setWordWrap(True)
        self.profiles.setResizeMode(QListView.ResizeMode.Adjust)
        self.profiles.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.profiles)
        self.profiles.currentItemChanged.connect(self._selected)
        actions = QGridLayout()
        layout.addLayout(actions)
        self.import_native = self._button("cameraCalibrationImportNative", self._import_native, None)
        self.import_external = self._button("cameraCalibrationImportExternal", self._import_external, None)
        self.export_native = self._button("cameraCalibrationExportNative", self._export_native, None)
        self.export_external = self._button("cameraCalibrationExportExternal", self._export_external, None)
        for index, control in enumerate((self.import_native, self.import_external, self.export_native, self.export_external)):
            actions.addWidget(control, index // 2, index % 2)
        consumers = QHBoxLayout()
        layout.addLayout(consumers)
        self.vo_button = self._button("cameraCalibrationUseVisualOdometry", lambda: self.use_visual_odometry.emit(self._profile()), consumers)
        self.uav_button = self._button("cameraCalibrationUseUav", lambda: self.use_uav.emit(self._profile()), consumers)
        self.advanced_label = QLabel(self)
        layout.addWidget(self.advanced_label)
        self.advanced_artifacts = QListWidget(self)
        self.advanced_artifacts.setObjectName("cameraCalibrationAdvancedArtifacts")
        self.advanced_artifacts.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.advanced_artifacts.setWordWrap(True)
        self.advanced_artifacts.setResizeMode(QListView.ResizeMode.Adjust)
        self.advanced_artifacts.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.advanced_artifacts)
        self.advanced_artifacts.currentItemChanged.connect(lambda *_: self._run(self._selected_advanced))
        self.advanced_summary = QLabel(self)
        self.advanced_summary.setObjectName("cameraCalibrationAdvancedSummary")
        self.advanced_summary.setWordWrap(True)
        self.advanced_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.advanced_summary)
        self.inputs = {}
        self.labels = {}
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        for name in ("source_id", "source_revision", "camera_identity", "sensor_mode", "lens_state"):
            label = QLabel(self)
            label.setWordWrap(True)
            control = QLineEdit(self)
            control.setObjectName("cameraCalibrationBinding_" + name)
            label.setBuddy(control)
            form.addRow(label, control)
            self.labels[name], self.inputs[name] = label, control
        self.confirm = QCheckBox(self)
        self.confirm.setObjectName("cameraCalibrationConfirmSource")
        confirmation = QHBoxLayout()
        self.confirm_caption = QLabel(self)
        self.confirm_caption.setWordWrap(True)
        self.confirm_caption.setBuddy(self.confirm)
        self.confirm_caption.installEventFilter(self)
        confirmation.addWidget(self.confirm, 0, Qt.AlignmentFlag.AlignTop)
        confirmation.addWidget(self.confirm_caption, 1)
        layout.addLayout(confirmation)
        binding_actions = QHBoxLayout()
        layout.addLayout(binding_actions)
        self.bind_button = self._button("cameraCalibrationBindSource", self._bind, binding_actions)
        self.unbind_button = self._button("cameraCalibrationUnbindSource", self._unbind, binding_actions)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setObjectName("cameraCalibrationLibraryStatus")
        layout.addWidget(self.status)
        service.changed.connect(self.refresh)
        self.retranslate_ui()
        self.refresh()

    def _button(self, name, callback, layout):
        control = QPushButton(self)
        control.setObjectName(name)
        control.clicked.connect(lambda: self._run(callback))
        if layout is not None:
            layout.addWidget(control)
        return control

    def _run(self, callback):
        try:
            callback()
        except (ValueError, OSError, RuntimeError) as exc:
            self.status.setText(self.tr("Ошибка: {message}").format(message=str(exc)))

    def selected_ref(self):
        item = self.profiles.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _profile(self):
        ref = self.selected_ref()
        if ref is None:
            raise CalibrationError(self.tr("Выберите точную версию профиля."))
        return self.service.resolve(ref)

    def _selected(self, *_):
        ref = self.selected_ref()
        self.profile_selected.emit(self.service.resolve(ref) if ref is not None else None)

    def selected_advanced_ref(self):
        item = self.advanced_artifacts.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def selected_advanced_artifact(self):
        ref = self.selected_advanced_ref()
        return self.service.library.resolve_advanced(ref) if ref is not None else None

    def _selected_advanced(self):
        artifact = self.selected_advanced_artifact()
        self._describe_advanced(artifact)
        self.advanced_selected.emit(artifact)

    def _describe_advanced(self, artifact):
        if artifact is None:
            self.advanced_summary.setText(self.tr("Выберите точную версию пространственного результата для просмотра."))
            return
        qualified = self.tr("Независимая проверка пройдена") if artifact["result"]["qualified"] else self.tr("Независимая проверка не пройдена")
        self.advanced_summary.setText(self.tr("Задача: {task}\nВерсия: {id} r{revision}\nSHA-256: {digest}\n{status}").format(
            task=artifact["task"], id=artifact["id"], revision=artifact["revision"], digest=artifact["digest"], status=qualified))

    def refresh(self):
        selected = self.selected_ref()
        selected_advanced = self.selected_advanced_ref()
        self.profiles.blockSignals(True)
        self.profiles.clear()
        for profile in self.service.library.profiles:
            status = self.tr("Внешние параметры; проверка отсутствует") if profile.origin == "external" else self.tr("Расчёт Screph")
            item = QListWidgetItem(f"{profile.name} · r{profile.revision} · {profile.model} · {status}")
            ref = ProfileRef.of(profile)
            item.setData(Qt.ItemDataRole.UserRole, ref)
            item.setToolTip(f"{profile.name}\nr{profile.revision}\n{profile.model}\n{profile.digest}")
            self.profiles.addItem(item)
            if ref == selected:
                self.profiles.setCurrentItem(item)
        self.profiles.blockSignals(False)
        self.advanced_artifacts.blockSignals(True)
        self.advanced_artifacts.clear()
        for artifact in self.service.library.advanced_artifacts:
            status = self.tr("Проверен") if artifact["result"]["qualified"] else self.tr("Не проверен")
            item = QListWidgetItem(f"{artifact['task']} · r{artifact['revision']} · {status} · {artifact['digest'][:12]}")
            ref = {key: artifact[key] for key in ("id", "revision", "digest")}
            item.setData(Qt.ItemDataRole.UserRole, ref)
            item.setToolTip(artifact["digest"])
            self.advanced_artifacts.addItem(item)
            if ref == selected_advanced:
                self.advanced_artifacts.setCurrentItem(item)
        self.advanced_artifacts.blockSignals(False)
        self._describe_advanced(self.selected_advanced_artifact())
        self.summary.setText(self.tr("Переносимая библиотека проекта: {profiles} оптических версий, {advanced} пространственных результатов, {bindings} привязок. Рецепты сохраняют точную версию и SHA-256.").format(profiles=len(self.service.library.profiles), advanced=len(self.service.library.advanced_artifacts), bindings=len(self.service.library.bindings)))
        admitted = bool(self.service.admission())
        for control in (self.import_native, self.import_external, self.bind_button, self.unbind_button, self.vo_button, self.uav_button, self.confirm, *self.inputs.values()):
            control.setEnabled(admitted)
        self.confirm_caption.setEnabled(admitted)
        self.set_source_context()

    def set_source_context(self, source=None):
        source = source if source is not None else self.source_provider() if self.source_provider is not None else None
        if source is None:
            for control in self.inputs.values():
                control.clear()
            self.confirm.setChecked(False)
            return
        for key, control in self.inputs.items():
            if key in source:
                control.setText(str(source[key]))
        self.confirm.setChecked(False)

    def _import_native(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Импорт профиля"), "", "JSON (*.json)")
        if path:
            self.service.publish(load_profile(path))

    def _external_options(self):
        name, ok = QInputDialog.getItem(self, self.tr("Формат оптики"), self.tr("Явный формат и версия адаптера"), list(DIALECTS), 0, False)
        if not ok:
            return None
        model = None
        key = ""
        if name.startswith("opencv_"):
            model, ok = QInputDialog.getItem(self, self.tr("Модель объектива"), self.tr("Модель должна соответствовать источнику"), ["pinhole_brown5", "opencv_fisheye4"], 0, False)
        if name in ("kalibr", "caliscope"):
            key, ok = QInputDialog.getText(self, self.tr("Камера"), self.tr("Точный ключ камеры в файле"))
        return dict(format_name=name, format_version=DIALECTS[name], model=model, camera_key=key) if ok else None

    def _import_external(self):
        options = self._external_options()
        if options is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Импорт внешней оптики"), "", "Calibration (*.yaml *.yml *.xml *.toml *.cameramodel)")
        if path:
            with Path(path).open("rb") as stream:
                encoded = stream.read(MAX_EXTERNAL_BYTES + 1)
            self.service.publish(import_optical_profile(encoded, name=Path(path).stem, **options))

    def _export_native(self):
        profile = self._profile()
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Экспорт профиля"), "", "JSON (*.json)")
        if path:
            save_profile(path, profile)

    def _export_external(self):
        profile = self._profile()
        options = self._external_options()
        if options is None:
            return
        options.pop("model")
        if not options["camera_key"]:
            options["camera_key"] = "cam0"
        encoded = export_optical_profile(profile, **options)
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Экспорт оптических параметров"), "", "Calibration (*.yaml *.xml *.toml *.cameramodel)")
        if path:
            from camera_calibration.persistence.atomic import publish_bytes
            publish_bytes(path, encoded)

    def _bind(self):
        if not self.confirm.isChecked():
            raise CalibrationError(self.tr("Подтвердите идентичность камеры, оптики и исходного растра."))
        profile = self._profile()
        source = self.source_provider() if self.source_provider is not None else None
        values = {key: control.text().strip() for key, control in self.inputs.items()}
        geometry = source.get("geometry") if source else None
        if geometry is None:
            raise CalibrationError(self.tr("Нет подтверждённой геометрии текущего источника."))
        if not isinstance(geometry, AcquisitionGeometry):
            geometry = AcquisitionGeometry(**geometry)
        if geometry.sensor_mode != values.pop("sensor_mode"):
            raise CalibrationError(self.tr("Режим сенсора отличается от текущего источника."))
        if source and any(values[key] != str(source[key]) for key in ("source_id", "source_revision") if key in source):
            raise CalibrationError(self.tr("Источник изменился; обновите привязку."))
        binding = SourceBinding(**values, identity_basis="operator_confirmed", geometry=geometry, profile_ref=ProfileRef.of(profile))
        self.service.bind(binding)
        self.binding_changed.emit(binding)
        self.status.setText(self.tr("Точная версия назначена подтверждённому источнику."))

    def _unbind(self):
        self.service.unbind(self.inputs["source_id"].text().strip())
        self.binding_changed.emit(None)

    def retranslate_ui(self):
        captions = {self.import_native: self.tr("Импорт профиля…"), self.import_external: self.tr("Импорт внешнего…"), self.export_native: self.tr("Экспорт профиля…"), self.export_external: self.tr("Экспорт оптики…"), self.bind_button: self.tr("Назначить источнику"), self.unbind_button: self.tr("Убрать привязку"), self.vo_button: self.tr("В визуальную одометрию"), self.uav_button: self.tr("В UAV")}
        for control, caption in captions.items():
            control.setText(caption)
            control.setAccessibleName(control.text())
        labels = {"source_id": self.tr("Источник"), "source_revision": self.tr("Ревизия материала"), "camera_identity": self.tr("Камера / подтверждённый alias"), "sensor_mode": self.tr("Режим сенсора"), "lens_state": self.tr("Объектив / фокус / зум")}
        for key, caption in labels.items():
            self.labels[key].setText(caption)
            self.inputs[key].setAccessibleName(caption)
        confirmation = self.tr("Подтверждаю камеру, состояние оптики и геометрию исходного растра")
        self.confirm_caption.setText(confirmation)
        self.confirm.setAccessibleName(confirmation)
        self.profiles.setAccessibleName(self.tr("Точные версии профилей камеры"))
        self.advanced_label.setText(self.tr("Пространственные результаты проекта"))
        self.advanced_artifacts.setAccessibleName(self.tr("Точные версии пространственных результатов"))
        self.advanced_summary.setAccessibleName(self.tr("Отчёт выбранного пространственного результата"))
        self.refresh()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def eventFilter(self, watched, event):
        if (watched is self.confirm_caption and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton and self.confirm.isEnabled()):
            self.confirm.click()
            return True
        return super().eventFilter(watched, event)
