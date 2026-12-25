"""Compose the library, advanced tasks and optional shared assistant.

All commands return to the retained dialog or a typed project owner. No solver,
acquisition or separate LLM lifecycle lives in this presentation adapter.
"""
from dataclasses import asdict
import json
from pathlib import Path

from PySide6.QtCore import QObject, QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import (QPushButton, QGridLayout, QScrollArea, QFileDialog, QApplication,
    QDialog, QDialogButtonBox, QFormLayout, QSpinBox, QVBoxLayout, QLabel)

from camera_calibration.assistant.port import CameraCalibrationAgentPort
from camera_calibration.application.recipes import make_correction_recipe, visual_odometry_parameters, uav_calibration_bundle
from camera_calibration.domain.binding import ProfileRef, SourceBinding
from camera_calibration.persistence import save_profile
from vision.calibration import TargetSpec
from .advanced import AdvancedCalibrationWidget
from .assistant import CameraAssistantPanel
from .library import CalibrationLibraryWidget


class CalibrationExtensions(QObject):
    def __init__(self, dialog, *, project_service=None, source_provider=None, runtime=None):
        super().__init__(dialog)
        self.d = dialog
        self.service = project_service
        self.source_provider = source_provider
        self.locks = {}
        self._agent_jobs = {}
        self._collection_job = ""
        self._collection_generation = None
        self.validation_profile = None
        self.validation_report = None
        self.timeline_provider = None
        self.library = None
        if project_service is not None:
            self.library = CalibrationLibraryWidget(project_service, dialog, source_provider=source_provider)
            self.library.profile_selected.connect(self.select_profile)
            self._add_tab(self.library, QT_TRANSLATE_NOOP("CalibrationDialog", "Библиотека"))
        self.advanced = AdvancedCalibrationWidget(dialog)
        self.advanced.set_action_admission(dialog._admitted)
        self.advanced.result_ready.connect(self._advanced_ready)
        if self.library is not None:
            self.library.advanced_selected.connect(self.select_advanced)
        if self.service is not None:
            self.advanced.set_profiles(self.service.library.profiles)
            self.service.changed.connect(lambda: self.advanced.set_profiles(self.service.library.profiles))
        self.advanced_scroll = self._add_tab(self.advanced, QT_TRANSLATE_NOOP("CalibrationDialog", "Плоскость и сенсоры"))
        callbacks = {name: self._callback(name) for name in ("prepare_draft", "start_collection", "stop_collection",
            "solve", "compare_models", "validate", "publish", "bind", "plane", "stereo", "rig", "hand_eye", "sensors",
            "job_status", "cancel_job")}
        self.port = CameraCalibrationAgentPort(self.snapshot, callbacks, dialog._admitted, self.cancel_agent_jobs)
        self.assistant = CameraAssistantPanel(port=self.port, runtime=runtime, parent=dialog)
        self._add_tab(self.assistant, QT_TRANSLATE_NOOP("CalibrationDialog", "Помощник"))
        collection_actions = QGridLayout()
        result_actions = QGridLayout()
        geometry_actions = QGridLayout()
        self.buttons = {}
        for name, text, handler in (("target", QT_TRANSLATE_NOOP("CalibrationDialog", "Создать мишень…"), self.target),
                ("import_target", QT_TRANSLATE_NOOP("CalibrationDialog", "Определение мишени…"), self.import_target),
                ("sequence", QT_TRANSLATE_NOOP("CalibrationDialog", "Кадры таймлайна…"), self.import_sequence),
                ("compare", QT_TRANSLATE_NOOP("CalibrationDialog", "Сравнить модели"), self.compare),
                ("repeatability", QT_TRANSLATE_NOOP("CalibrationDialog", "Устойчивость параметров"), self.repeatability),
                ("validate", QT_TRANSLATE_NOOP("CalibrationDialog", "Проверить новыми кадрами"), self.validate), ("publish", QT_TRANSLATE_NOOP("CalibrationDialog", "В библиотеку проекта"), self.publish),
                ("recipe", QT_TRANSLATE_NOOP("CalibrationDialog", "Рецепт для программы…"), self.export_recipe),
                ("publish_geometry", QT_TRANSLATE_NOOP("CalibrationDialog", "Геометрия в проект"), self.publish_geometry)):
            button = QPushButton(QCoreApplication.translate("CalibrationDialog", text), dialog)
            button.setObjectName("calibration_" + name)
            button.clicked.connect(handler)
            if name in {"target", "import_target", "sequence", "compare"}:
                collection_actions.addWidget(button, collection_actions.count() // 2, collection_actions.count() % 2)
            elif name == "publish_geometry":
                geometry_actions.addWidget(button, 0, 0)
            else:
                result_actions.addWidget(button, result_actions.count() // 2, result_actions.count() % 2)
            self.buttons[name] = (button, text)
        dialog.collection_layout.insertLayout(1, collection_actions)
        dialog.result_layout.insertLayout(1, result_actions)
        self.advanced.layout().addLayout(geometry_actions)
        dialog.profile_available.connect(self.advanced.set_lens_profile)
        dialog.profile_available.connect(self.retain_validation_profile)
        self.save_validation = QPushButton(QCoreApplication.translate("CalibrationDialog", "Сохранить отчёт проверки…"), dialog)
        self.save_validation.setObjectName("calibrationSaveValidationReport")
        self.save_validation.hide()
        self.save_validation.clicked.connect(self.save_validation_report)
        dialog.result_layout.insertWidget(dialog.result_layout.count() - 1, self.save_validation)
        # Values changed directly by the operator become stable manual locks.
        dialog.model.activated.connect(lambda *_: self.lock("model", dialog.model.currentData()))
        dialog.target_kind.activated.connect(lambda *_: self.lock("target", asdict(dialog._target())))
        dialog.dictionary.activated.connect(lambda *_: self.lock("target", asdict(dialog._target())))
        dialog.metric_enabled.clicked.connect(lambda *_: self.lock("target", asdict(dialog._target())))
        dialog.camera_name.textEdited.connect(lambda value: self.lock("camera_name", value))
        for control in (dialog.columns, dialog.rows, dialog.square_size, dialog.marker_ratio):
            control.editingFinished.connect(lambda: self.lock("target", asdict(dialog._target())))
        dialog.blur.editingFinished.connect(lambda: self.lock("min_blur", dialog.blur.value()))
        dialog.unlock_field.clicked.connect(self.unlock)
        dialog.tabs.currentChanged.connect(dialog._sync)
        from .presentation import CalibrationPresentation
        self.presentation = CalibrationPresentation(dialog)
        self.advanced.tabs.currentChanged.connect(self._advanced_page_changed)

    def _add_tab(self, widget, title):
        scroll = QScrollArea(self.d)
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        index = self.d.tabs.addTab(scroll, QCoreApplication.translate("CalibrationDialog", title))
        scroll.setProperty("calibrationTitle", title)
        return scroll

    def _advanced_page_changed(self, *_):
        self.advanced_scroll.verticalScrollBar().setValue(0)
        self.d._sync()

    @property
    def is_busy(self):
        return self.advanced.is_busy

    def sync(self):
        d = self.d
        d.diagnostics.setVisible(d.diagnostics.report is not None)
        if hasattr(d.diagnostics, "set_detailed"):
            d.diagnostics.set_detailed(d.details.isChecked())
        if hasattr(self.advanced, "set_detailed"):
            self.advanced.set_detailed(d.details.isChecked())
        enabled = d._allow_actions and d._admission() and not d.jobs.is_running and not self.advanced.is_busy and not d._auto_timer.isActive()
        for button, _ in self.buttons.values():
            button.setEnabled(enabled)
        self.buttons["compare"][0].setVisible(d.details.isChecked())
        self.buttons["import_target"][0].setEnabled(enabled and not d.session.samples)
        self.buttons["sequence"][0].setEnabled(enabled and callable(self.timeline_provider) and d.raw_confirmed.isChecked())
        self.buttons["repeatability"][0].setVisible(d.details.isChecked())
        self.buttons["repeatability"][0].setEnabled(enabled and self._repeatability_ready())
        self.buttons["compare"][0].setEnabled(enabled and d.session.ready and d.raw_confirmed.isChecked())
        validation_count = len(self.validation_observations())
        self.buttons["validate"][0].setEnabled(enabled and self.validation_profile is not None and validation_count >= 3 and d.raw_confirmed.isChecked())
        candidate = self.validation_profile
        self.buttons["validate"][0].setToolTip(QCoreApplication.translate("CalibrationDialog", "Профиль для проверки: {profile}. Новых кадров: {count}/3 минимум. K и D останутся фиксированными.").format(
            profile=(candidate.name + " · " + candidate.digest[:12]) if candidate else QCoreApplication.translate("CalibrationDialog", "не выбран"), count=validation_count))
        self.save_validation.setVisible(self.validation_report is not None)
        self.save_validation.setEnabled(enabled)
        self.buttons["publish"][0].setEnabled(enabled and self.service is not None and d._profile is not None)
        self.buttons["recipe"][0].setEnabled(enabled and d._profile is not None)
        current_geometry = self.advanced.current_result_available
        self.buttons["publish_geometry"][0].setVisible(current_geometry)
        self.buttons["publish_geometry"][0].setEnabled(enabled and self.service is not None and current_geometry)
        self.advanced.set_action_admission(lambda: d._allow_actions and d._admission() and not d.jobs.is_running and not d._auto_timer.isActive())
        self.sync_locks(enabled)
        self.assistant.refresh_context()

    def retranslate(self):
        self.presentation.retranslate_ui()
        self.save_validation.setText(QCoreApplication.translate("CalibrationDialog", "Сохранить отчёт проверки…"))
        for button, text in self.buttons.values():
            button.setText(QCoreApplication.translate("CalibrationDialog", text))
        for index in range(2, self.d.tabs.count()):
            widget = self.d.tabs.widget(index)
            self.d.tabs.setTabText(index, QCoreApplication.translate("CalibrationDialog", widget.property("calibrationTitle")))
        for widget in (self.library, self.advanced, self.assistant):
            if widget is not None:
                widget.retranslate_ui()

    def select_profile(self, profile):
        d = self.d
        if profile is None or d.is_busy or not d._admitted():
            return
        path = d.workspace / f"profile-{profile.digest}.json"
        save_profile(path, profile)
        d.advance_profile_context()
        d._clear_result()
        d._profile, d.session.profile_path = profile, str(path)
        d._show_result()
        d.profile_available.emit(profile)
        d._sync()

    def target(self):
        d = self.d
        if not d._admitted() or d.is_busy:
            return
        path, _ = QFileDialog.getSaveFileName(d, QCoreApplication.translate("CalibrationDialog", "Мишень: печать 100%, затем измерьте шаг"), "calibration-target.png",
                                             "PNG (*.png);;SVG (*.svg);;PDF (*.pdf);;JSON (*.json)")
        if path:
            if Path(path).suffix.lower() in {".svg", ".pdf"} and not d._target().metric:
                d.details.setChecked(True)
                d.tabs.setCurrentIndex(0)
                d.metric_enabled.setFocus()
                d.status.setText(QCoreApplication.translate("CalibrationDialog", "Для SVG/PDF задайте физический шаг мишени в подробных параметрах. Если набор уже содержит кадры, создайте новый набор с измеренным шагом."))
                return
            d._start("generate_target", {"path": path, "target": asdict(d._target())})

    def import_target(self):
        d = self.d
        if d.is_busy or not d._admitted() or d.session.samples:
            return
        path, _ = QFileDialog.getOpenFileName(d, QCoreApplication.translate("CalibrationDialog", "Определение мишени Screph"), "", QCoreApplication.translate("CalibrationDialog", "Определения мишени (*.json *.png *.svg)"))
        if path:
            d._start("import_target", {"path": path})

    def import_sequence(self):
        d = self.d
        if not d._admitted() or d.is_busy or not callable(self.timeline_provider) or not d.raw_confirmed.isChecked():
            return
        try:
            count = self.timeline_provider()
            if count < 1:
                raise ValueError(QCoreApplication.translate("CalibrationDialog", "Откройте видео или папку снимков во вкладке «Захват»."))
            chooser = QDialog(d)
            chooser.setWindowTitle(QCoreApplication.translate("CalibrationDialog", "Кадры таймлайна для калибровки"))
            layout = QVBoxLayout(chooser)
            hint = QLabel(QCoreApplication.translate("CalibrationDialog", "Выберите до 200 кадров. Подтверждение одной камеры и неизменной оптики относится ко всему диапазону."), chooser)
            hint.setWordWrap(True)
            layout.addWidget(hint)
            form = QFormLayout()
            controls = []
            for text, value, low, high in ((QCoreApplication.translate("CalibrationDialog", "Первый кадр (с 0)"), 0, 0, count - 1),
                    (QCoreApplication.translate("CalibrationDialog", "Последний кадр"), count - 1, 0, count - 1),
                    (QCoreApplication.translate("CalibrationDialog", "Шаг"), max(1, (count + 29) // 30), 1, count)):
                spin = QSpinBox(chooser); spin.setRange(low, high); spin.setValue(value)
                spin.setAccessibleName(text); form.addRow(text, spin); controls.append(spin)
            layout.addLayout(form)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, chooser)
            buttons.accepted.connect(chooser.accept); buttons.rejected.connect(chooser.reject)
            layout.addWidget(buttons)
            if chooser.exec() == QDialog.DialogCode.Accepted:
                if not d._admitted() or d.is_busy or not d.raw_confirmed.isChecked():
                    return
                payload = self.timeline_provider(*(control.value() for control in controls))
                payload["target"] = asdict(d._target())
                d._start("import_sequence", payload)
        except (ValueError, RuntimeError) as exc:
            d.status.setText(str(exc))

    def repeatability(self):
        try:
            if not self._repeatability_ready():
                raise ValueError(QCoreApplication.translate("CalibrationDialog", "Сначала рассчитайте профиль по текущему набору."))
            payload = self._solve_payload()
            payload["profile_path"] = self.d.session.profile_path
            self.d._start("analyze_repeatability", payload)
        except ValueError as exc:
            self.d.status.setText(str(exc))

    def _repeatability_ready(self):
        d = self.d
        report = d._profile.report if d._profile else None
        return bool(d.session.ready and report and d._profile.model == d.session.model
                    and set(report.training_ids) == {s.uid for s in d.session.samples if s.role == "training"}
                    and set(report.validation_ids) == set(d.session.validation_ids)
                    and dict(report.observation_digests) == {o.uid: o.image_digest for o in d.session.observations})

    def complete_job(self, kind, result):
        d = self.d
        if kind == "import_target":
            if d.session.samples:
                raise ValueError(QCoreApplication.translate("CalibrationDialog", "Начните новый набор перед заменой определения мишени."))
            target = TargetSpec(**result["target"])
            d._updating = True
            try:
                d.target_kind.setCurrentIndex(d.target_kind.findData(target.kind))
                d.columns.setValue(target.columns); d.rows.setValue(target.rows)
                d.metric_enabled.setChecked(target.metric); d.square_size.setValue(target.square_size)
                d.marker_ratio.setValue(target.marker_ratio)
                d.dictionary.setCurrentIndex(d.dictionary.findData(target.dictionary))
            finally:
                d._updating = False
            d._target_changed()
            self.lock("target", asdict(target))
            d.status.setText(QCoreApplication.translate("CalibrationDialog", "Определение мишени загружено. Проверьте её печатный размер линейкой."))
        elif kind == "import_sequence":
            d.session.add(result["items"], automatic=d.auto_select.isChecked(), min_blur=d.blur.value())
            d._clear_result(); d._refresh_table()
            d.status.setText(QCoreApplication.translate("CalibrationDialog", "Кадры таймлайна добавлены с происхождением и проверенными копиями файлов."))
        elif kind == "analyze_repeatability":
            if d._profile is None or result.get("profile_digest") != d._profile.digest:
                raise ValueError("Repeatability profile context changed")
            d.diagnostics.set_report(result["diagnostics"])
            d.diagnostics.show()
            d.tabs.setCurrentIndex(1)
            d.status.setText(QCoreApplication.translate("CalibrationDialog", "Повторные расчёты завершены. Разброс параметров описывает чувствительность к набору; он не заменяет независимую проверку."))
        else:
            return False
        return True

    def select_advanced(self, artifact):
        if artifact is None or self.d.is_busy or not self.d._admitted():
            return
        try:
            self.advanced.load_artifact(artifact)
            self.d._sync()
        except (ValueError, RuntimeError) as exc:
            self.d.status.setText(str(exc))

    def _solve_payload(self):
        d = self.d
        if not d.raw_confirmed.isChecked():
            raise ValueError("raw_capture_confirmation_required")
        return {"observations": [asdict(o) for o in d.session.observations], "model": d.session.model,
            "validation_ids": list(d.session.validation_ids), "target": asdict(d.session.target),
            "name": d.camera_name.text().strip() or QCoreApplication.translate("CalibrationDialog", "Моя камера"), "camera_label": d.camera_name.text()}

    def compare(self):
        try:
            self.d._start("compare_models", self._solve_payload())
        except ValueError as exc:
            self.d.status.setText(str(exc))

    def validate(self):
        try:
            self.d._start("validate_profile", self.validation_payload())
        except ValueError as exc:
            self.d.status.setText(str(exc))

    def retain_validation_profile(self, profile):
        self.validation_profile = profile
        self.validation_report = None

    def validation_observations(self):
        profile = self.validation_profile
        if profile is None:
            return ()
        used_ids = set(profile.report.training_ids + profile.report.validation_ids) if profile.report else set()
        used_pixels = {digest for _, digest in profile.report.observation_digests} if profile.report else set()
        return tuple(view for view in self.d.session.observations
            if view.uid not in used_ids and view.image_digest not in used_pixels)

    def validation_payload(self):
        if self.validation_profile is None or len(self.validation_observations()) < 3:
            raise ValueError(QCoreApplication.translate("CalibrationDialog", "Выберите профиль и добавьте минимум три новых кадра для его независимой проверки."))
        payload = self._solve_payload()
        path = self.d.workspace / ("validation-" + self.validation_profile.digest + ".json")
        save_profile(path, self.validation_profile)
        payload.update(profile_path=str(path), observations=[asdict(view) for view in self.validation_observations()])
        return payload

    def save_validation_report(self):
        if self.validation_report is None or not self.d._admitted() or self.d.is_busy:
            return
        path, _ = QFileDialog.getSaveFileName(self.d, QCoreApplication.translate("CalibrationDialog", "Отчёт независимой проверки"), "camera-validation.json", "JSON (*.json)")
        if path:
            try:
                from camera_calibration.application.job_protocol import write_json
                write_json(Path(path), self.validation_report)
                self.d.status.setText(QCoreApplication.translate("CalibrationDialog", "Отчёт проверки сохранён: {path}").format(path=path))
            except (ValueError, OSError) as exc:
                self.d.status.setText(str(exc))

    def publish(self):
        if self.service is None or self.d._profile is None or self.d.is_busy:
            return
        try:
            self.service.publish(self.d._profile)
            self.d.status.setText(QCoreApplication.translate("CalibrationDialog", "Точная версия добавлена в проект. Сохраните проект для переноса на другую машину."))
        except ValueError as exc:
            self.d.status.setText(str(exc))

    def _advanced_ready(self, artifact):
        # The result is retained for review. Publication is explicit via the
        # advanced result save or the Agent publish action, never model confidence.
        self.d._sync()

    def publish_geometry(self):
        if (self.service is None or not self.advanced.current_result_available
                or self.d.is_busy or not self.d._admitted()):
            return
        try:
            self.service.publish_advanced(self.advanced._artifact)
            self.d.status.setText(QCoreApplication.translate("CalibrationDialog", "Пространственная калибровка добавлена в проект вместе с точными ссылками на оптику."))
        except ValueError as exc:
            self.d.status.setText(str(exc))

    def export_recipe(self):
        d = self.d
        if not d._profile or not d._admitted() or d.is_busy:
            return
        path, _ = QFileDialog.getSaveFileName(d, QCoreApplication.translate("CalibrationDialog", "Переносимый рецепт коррекции"), "camera-recipe.json", "JSON (*.json)")
        if not path:
            return
        try:
            source = self.source_provider() if self.source_provider else None
            binding = self.service.binding_for_source(source["source_id"]) if source and self.service else None
            if binding and binding.profile_ref != ProfileRef.of(d._profile):
                binding = None
            recipe = make_correction_recipe(d._profile, binding)
            from camera_calibration.application.job_protocol import write_json
            write_json(Path(path), recipe)
            QApplication.clipboard().setText(json.dumps(recipe, ensure_ascii=False))
            d.status.setText(QCoreApplication.translate("CalibrationDialog", "Рецепт сохранён и скопирован. В CV добавьте «Коррекция объектива» и вставьте рецепт; программа использует execute_correction с тем же рецептом."))
        except (ValueError, OSError) as exc:
            d.status.setText(str(exc))

    def lock(self, field, value):
        self.locks[field] = {"value": value, "origin": "user", "reason": "manual_control"}
        self.sync_locks(not self.d.is_busy)

    def sync_locks(self, enabled):
        d = self.d
        titles = {"model": QCoreApplication.translate("CalibrationDialog", "Модель объектива"), "target": QCoreApplication.translate("CalibrationDialog", "Мишень"),
                  "camera_name": QCoreApplication.translate("CalibrationDialog", "Название камеры"), "min_blur": QCoreApplication.translate("CalibrationDialog", "Порог резкости")}
        selected = d.lock_field.currentData()
        d.lock_field.blockSignals(True)
        d.lock_field.clear()
        for field in self.locks:
            d.lock_field.addItem(titles[field], field)
        index = d.lock_field.findData(selected)
        if index >= 0:
            d.lock_field.setCurrentIndex(index)
        d.lock_field.blockSignals(False)
        d.lock_hint.setText(QCoreApplication.translate("CalibrationDialog", "Зафиксировано вручную: {fields}. Помощник сохраняет эти значения.").format(
            fields=", ".join(titles[field] for field in self.locks)) if self.locks else
            QCoreApplication.translate("CalibrationDialog", "Ручных фиксаций нет. Изменённые вами параметры защищаются от замены помощником."))
        d.lock_field.setVisible(bool(self.locks))
        d.unlock_field.setVisible(bool(self.locks))
        d.lock_field.setEnabled(enabled)
        d.unlock_field.setEnabled(enabled)

    def unlock(self):
        if not self.d._admitted() or self.d.is_busy:
            return
        field = self.d.lock_field.currentData()
        self.locks.pop(field, None)
        self.d._sync()

    def snapshot(self):
        d = self.d
        diagnostics = d.diagnostics.report
        diagnostic_summary = None
        if diagnostics is not None:
            fields = ("points", "rms_px", "median_px", "p95_px", "max_px")
            diagnostic_summary = {part: {key: diagnostics[part][key] for key in fields}
                                  for part in ("training", "held_out")}
            diagnostic_summary["next_region"] = diagnostics["next_region"]
            diagnostic_summary["conditional_uncertainty"] = {
                key: diagnostics["conditional_uncertainty"][key]
                for key in ("status", "qualification", "parameters", "assumptions", "reason")
                if key in diagnostics["conditional_uncertainty"]}
            diagnostic_summary["repeatability"] = {key: diagnostics["repeatability"][key]
                for key in ("status", "qualification") if key in diagnostics["repeatability"]}
            diagnostic_summary["acquisition_diversity"] = d.session.diversity_summary()
        binding_template = None
        if self.source_provider is not None:
            source = self.source_provider()
            if source and source.get("geometry"):
                binding_template = {key: source.get(key, "") for key in ("source_id", "source_revision", "camera_identity", "lens_state")}
                binding_template.update(geometry=asdict(source["geometry"]), identity_basis="operator_confirmed",
                    profile_ref=asdict(ProfileRef.of(d._profile)) if d._profile else None)
        return {"session_id": d._session_id, "revision": d.session.revision,
            "source_key": self.source_key(), "dataset_source_key": d.session.source_key,
            "model": d.session.model, "target": asdict(d.session.target),
            "training_count": d.session.training_count, "validation_count": len(d.session.validation_ids),
            "observations": [{"uid": s.uid, "role": s.role, "reason": s.reason,
                "quality": asdict(s.observation.quality) if s.observation else {}} for s in d.session.samples],
            "qualification": "target_reprojection" if d._profile and d._profile.report else "not_evaluated",
            "profile_ref": asdict(ProfileRef.of(d._profile)) if d._profile else None,
            "validation_profile_ref": asdict(ProfileRef.of(self.validation_profile)) if self.validation_profile else None,
            "new_validation_count": len(self.validation_observations()),
            "diagnostics_summary": diagnostic_summary,
            "locks": self.locks, "busy": d.is_busy, "job_id": d._job_id,
            "capabilities": list(self.port.callbacks) if hasattr(self, "port") else [], "binding_template": binding_template}

    def _callback(self, operation):
        return lambda arguments: self.dispatch(operation, arguments)

    def source_key(self):
        return getattr(self.d, "_active_source_key", self.d.session.source_key)

    def collection_pending(self):
        d = self.d
        return self._collection_generation == d._auto_generation and (d._auto_timer.isActive()
            or (d.jobs.is_running and d._job_id == d._auto_job_id))

    def _guard(self, arguments):
        d = self.d
        if not d._admitted():
            raise ValueError("camera.mode_denied")
        expected = (str(arguments.get("session_id", "")), str(arguments.get("expected_revision", "")), str(arguments.get("source_key", "")))
        if expected != (d._session_id, str(d.session.revision), self.source_key()):
            raise ValueError("camera.context_stale")

    def dispatch(self, operation, arguments):
        d = self.d
        if self.source_provider is not None:
            self.source_provider()  # Refresh the active lease before admission/status.
        if operation in {"job_status", "cancel_job"}:
            job_id = arguments["job_id"]
            origin = self._agent_jobs.get(job_id)
            if not origin:
                raise ValueError("camera.foreign_job")
            if operation == "cancel_job":
                if job_id == d._job_id or (job_id == self._collection_job and self.collection_pending()):
                    d.cancel_work()
                elif job_id == getattr(self.advanced, "_active_id", ""):
                    self.advanced.cancel_work()
            if origin[0] != d._session_id or origin[2] != self.source_key():
                return {"state": "stale", "terminal": True, "job_id": job_id}
            if job_id == self._collection_job:
                return {"job_id": job_id, "state": "pending" if self.collection_pending() else "completed",
                    "terminal": not self.collection_pending(), "revision": d.session.revision}
            receipt = d._job_receipts.get(job_id)
            if receipt is None:
                receipt = self.advanced.job_status(job_id) if job_id != d._job_id else {"status": "pending"}
            state = receipt.get("state", receipt.get("status", "pending"))
            if state == "accepted":
                state = "pending"
            expected_revision = receipt.get("revision", origin[1])
            if d.session.revision != expected_revision:
                state = "stale"
            result = receipt.get("result", {})
            summary = {key: result[key] for key in ("rms_px", "qualification", "profile_digest", "automatic_apply") if key in result}
            return {"job_id": job_id, "state": state, "terminal": state not in {"pending", "running", "cleanup_blocked"},
                "revision": d.session.revision, "evidence": summary, "reason": receipt.get("reason", receipt.get("message", ""))}
        self._guard(arguments)
        params = dict(arguments.get("parameters", {}))
        if operation == "stop_collection":
            if self._collection_job and self.collection_pending():
                d.cancel_work()
            return {"state": "completed"}
        if d.is_busy:
            raise ValueError("camera.owner_busy")
        if operation == "prepare_draft":
            if d.session.samples:
                raise ValueError("camera.nonempty_dataset")
            if set(params) - {"target", "model", "min_blur", "camera_name"}:
                raise ValueError("camera.unknown_parameter")
            for key, value in params.items():
                if key in self.locks and self.locks[key]["value"] != value:
                    raise ValueError("camera.manual_lock_conflict:" + key)
            target = TargetSpec(**params.get("target", asdict(d.session.target)))
            model = params.get("model", d.session.model)
            if model not in {"pinhole_brown5", "opencv_fisheye4"}:
                raise ValueError("camera.unsupported_model")
            if not 0 <= float(params.get("min_blur", d.blur.value())) <= 1000:
                raise ValueError("camera.invalid_blur")
            manifest = {"target": asdict(target), "model": model, "items": [], "camera_label": str(params.get("camera_name", d.camera_name.text()))[:128]}
            session_id, revision = d._session_id, d.session.revision
            d._restore_manifest(manifest)
            d._session_id, d.session.revision = session_id, revision + 1
            d.blur.setValue(float(params.get("min_blur", d.blur.value())))
            return {"state": "completed", "revision": d.session.revision}
        if operation == "publish":
            if self.service is None:
                raise ValueError("camera.project_unavailable")
            if params.get("advanced"):
                self.service.publish_advanced(self.advanced._artifact)
            else:
                if not d._profile:
                    raise ValueError("camera.profile_missing")
                self.service.publish(d._profile)
            return {"state": "completed", "profile_ref": self.snapshot()["profile_ref"]}
        if operation == "bind":
            if self.service is None or self.source_provider is None:
                raise ValueError("camera.project_unavailable")
            binding = SourceBinding.from_dict(params["binding"])
            source = self.source_provider()
            if not source or binding.source_id != source["source_id"] or binding.source_revision != source["source_revision"] or binding.geometry != source.get("geometry"):
                raise ValueError("camera.source_changed")
            if self.library is None or not self.library.confirm.isChecked() or binding.camera_identity != self.library.inputs["camera_identity"].text().strip() or binding.lens_state != self.library.inputs["lens_state"].text().strip():
                raise ValueError("camera.operator_identity_confirmation_required")
            self.service.bind(binding)
            return {"state": "completed"}
        if operation == "start_collection":
            if not d.raw_confirmed.isChecked() or d._frame_provider is None:
                raise ValueError("camera.capture_confirmation_required")
            from uuid import uuid4
            job_id = "collection-" + uuid4().hex
            d.auto_capture.setChecked(True)
            if not d._auto_timer.isActive():
                # A restored or full set and a replaced source stop at once.
                raise ValueError("camera.job_not_started")
            self._collection_job = job_id
            self._collection_generation = d._auto_generation
        elif operation == "sensors":
            action = params.get("operation", "validate")
            if action == "validate":
                job_id = self.advanced.submit(params["document"])
            elif action in {"prepare", "import"}:
                job_id = self.advanced.submit_sensor(action, document=params["document"],
                    path=params.get("path"), solver_release=params.get("solver_release", ""))
            else:
                # Executable selection remains the explicit configured UI route.
                raise ValueError("camera.sensor_execution_requires_configured_ui")
        elif operation in {"plane", "stereo", "rig", "hand_eye"}:
            job_id = self.advanced.submit(params["document"])
        else:
            payload = self._solve_payload()
            kind = {"solve": "solve", "compare_models": "compare_models", "validate": "validate_profile"}[operation]
            if kind == "validate_profile":
                payload = self.validation_payload()
            if not d._start(kind, payload):
                raise ValueError("camera.job_not_started")
            job_id = d._job_id
        self._agent_jobs[job_id] = (d._session_id, d.session.revision, self.source_key())
        while len(self._agent_jobs) > 64:
            del self._agent_jobs[next(iter(self._agent_jobs))]
        if operation == "start_collection":
            return {"state": "completed", "job_id": job_id, "collection": "started", "terminal": True}
        return {"state": "pending", "job_id": job_id, "terminal": False}

    def cancel_agent_jobs(self):
        if self.d._job_id in self._agent_jobs or (self._collection_job and self.collection_pending()):
            self.d.cancel_work()
        active = getattr(self.advanced, "_active_id", "")
        if active in self._agent_jobs:
            self.advanced.cancel_work()
