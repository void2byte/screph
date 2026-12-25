"""Nonmodal calibration workflow; no camera acquisition or solver in the UI."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import shutil
import tempfile
import time
from uuid import uuid4

from PySide6.QtCore import QEvent, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QMessageBox, QTableWidgetItem

from camera_calibration.application.jobs import CalibrationJobs
from camera_calibration.application.session import CalibrationSession, MAX_SAMPLES, ROLES, Sample, observation_from_dict
from camera_calibration.application.autocapture import StableCaptureGate, PreliminaryProgress, frame_provenance
from camera_calibration.persistence import load_profile, save_profile
from vision.calibration import TargetSpec
from .layout import build_dialog, retranslate


class CalibrationDialog(QDialog):
    profile_available = Signal(object)

    def __init__(self, parent=None, *, frame_provider=None, admission=None, project_service=None, source_provider=None, agent_runtime=None):
        super().__init__(parent)
        self.session = CalibrationSession()
        self._session_id = uuid4().hex
        self._job_receipts = {}
        self._frame_provider = frame_provider
        self._admission = admission or (lambda: True)
        self.workspace = Path(tempfile.mkdtemp(prefix="screph-calibration-"))
        self.jobs = CalibrationJobs(self)
        self._job_id = ""
        self._job_kind = ""
        self._job_revision = 0
        self._job_source_key = None
        self._auto_generation = 0
        self._auto_job_id = ""
        self._auto_target_count = 15
        self._auto_gate = StableCaptureGate()
        self._preliminary_progress = PreliminaryProgress()
        self._auto_attempts = 0
        self._capture_provenance = None
        self._job_auto_generation = None
        self._profile = None
        self._analysis_result = None
        self._restored_dataset = False
        self._corrected_path = ""
        self._corrected_profile_digest = ""
        self._updating = False
        self._allow_actions = True
        self._saved_revision = 0
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(500)
        self._auto_timer.timeout.connect(self._auto_tick)
        self.setModal(False)
        build_dialog(self)
        self.diagnostics.view_selected.connect(self._select_diagnostic_view)
        self.details.toggled.connect(self._sync)
        self.target_kind.currentIndexChanged.connect(self._target_changed)
        self.model.currentIndexChanged.connect(self._target_changed)
        for control in (self.columns, self.rows, self.square_size, self.marker_ratio):
            control.valueChanged.connect(self._target_changed)
        self.dictionary.currentIndexChanged.connect(self._target_changed)
        self.metric_enabled.toggled.connect(self._target_changed)
        self.camera_name.textChanged.connect(self._sync)
        self.raw_confirmed.toggled.connect(self._sync)
        self.add_files.clicked.connect(self._choose_images)
        self.add_frame.clicked.connect(self._take_frame)
        self.auto_capture.toggled.connect(self._auto_capture_changed)
        self.new_set.clicked.connect(self._new_set)
        self.table.currentCellChanged.connect(self._selected_sample)
        self.solve.clicked.connect(self._solve)
        self.cancel.clicked.connect(self.cancel_work)
        self.close_button.clicked.connect(self.close)
        self.load_profile.clicked.connect(self._open_profile)
        self.save_profile.clicked.connect(self._save_profile)
        self.correct_image.clicked.connect(self._correct_image)
        self.export_image.clicked.connect(self._export_image)
        self.save_set.clicked.connect(self._save_set)
        self.load_set.clicked.connect(self._load_set)
        self.jobs.completed.connect(self._completed)
        self.jobs.failed.connect(self._failed)
        self.jobs.cancelled.connect(self._cancelled)
        self.jobs.cleanup_blocked.connect(self._failed)
        root, jobs = self.workspace, self.jobs
        self.destroyed.connect(lambda: _retire_workspace(root, jobs))
        from .extensions import CalibrationExtensions
        self.extensions = CalibrationExtensions(self, project_service=project_service, source_provider=source_provider, runtime=agent_runtime)
        self.retranslate_ui()
        self._sync()

    def retranslate_ui(self):
        retranslate(self)
        if hasattr(self, "extensions"):
            self.extensions.retranslate()
        self._refresh_table()
        self._show_result()
        self._sync()

    def advance_profile_context(self):
        """Invalidate action leases without dirtying an unchanged dataset ZIP."""
        was_saved = not self.has_unsaved_dataset
        self.session.invalidate()
        if was_saved:
            self._saved_revision = self.session.revision

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "tabs"):
            self.retranslate_ui()

    def set_action_admission(self, allowed: bool):
        self._allow_actions = bool(allowed)
        if not allowed and self._auto_timer.isActive():
            self.cancel_work()
        self._sync()

    @property
    def is_busy(self):
        return self.jobs.is_running or self._auto_timer.isActive() or (hasattr(self, "extensions") and self.extensions.is_busy)

    @property
    def has_unsaved_dataset(self):
        return bool(self.session.samples) and self.session.revision != self._saved_revision

    def set_frame_provider(self, provider):
        if self._auto_timer.isActive():
            self.cancel_work()
        self._frame_provider = provider
        self._sync()

    def _auto_capture_changed(self, checked):
        if checked and self._frame_provider and not self._restored_dataset and self.raw_confirmed.isChecked() and self._admitted():
            self._auto_generation += 1
            self._auto_target_count = max(15, len(self.session.observations) + 3)
            self._discard_probe_rows(self._auto_gate.reset())
            self._preliminary_progress = PreliminaryProgress()
            self._auto_attempts = 0
            self._auto_timer.start()
            self._auto_tick()
        else:
            self._auto_timer.stop()
            self._auto_generation += 1
            self._discard_probe_rows(self._auto_gate.reset())
            if self._job_id and self._job_auto_generation is not None:
                self.jobs.cancel()
            if checked:
                self.auto_capture.blockSignals(True)
                self.auto_capture.setChecked(False)
                self.auto_capture.blockSignals(False)
        retranslate(self)
        self._sync()

    def _auto_tick(self):
        if self.jobs.is_running:
            return
        if hasattr(self, "extensions") and self.extensions.is_busy:
            self._discard_probe_rows(self._auto_gate.reset())
            return
        if (not self._admitted() or not self.raw_confirmed.isChecked() or len(self.session.samples) >= MAX_SAMPLES
                or self._auto_attempts >= 600):
            self.auto_capture.setChecked(False)
            if self._auto_attempts >= 600:
                self.status.setText(self.tr("Автосбор остановлен после 600 проб. Проверьте мишень и покрытие; принятые кадры сохранены."))
            return
        enough = len(self.session.observations) >= self._auto_target_count and self.session.ready
        if enough and self.session.diversity_summary()["ready"] and self._preliminary_progress.plateau:
            self.auto_capture.setChecked(False)
            self.status.setText(self.tr("Сбор завершён: покрытие и предварительные параметры устойчивы. Это подсказка к расчёту, точность ещё не проверена. Нажмите «Рассчитать»."))
            return
        if self._preliminary_progress.due(self.session.training_count):
            payload = {"observations": [asdict(s.observation) for s in self.session.samples if s.role == "training" and s.observation],
                       "model": self.session.model}
            if self._start("preliminary_solve", payload):
                self._preliminary_progress.started(self.session.training_count)
            return
        self._auto_attempts += 1
        self._take_frame()
        if not self.jobs.is_running:
            self.auto_capture.setChecked(False)

    def cancel_work(self):
        self.auto_capture.setChecked(False)
        self._auto_timer.stop()
        self.jobs.cancel()
        if hasattr(self, "extensions"):
            self.extensions.advanced.cancel_work()

    def _admitted(self):
        if not self._allow_actions or not self._admission():
            self.status.setText(self.tr("Калибровка недоступна в текущем режиме программы."))
            return False
        return True

    def _target(self):
        return TargetSpec(kind=self.target_kind.currentData(), columns=self.columns.value(), rows=self.rows.value(),
                          square_size=self.square_size.value() if self.metric_enabled.isChecked() else 1.0,
                          metric=self.metric_enabled.isChecked(), marker_ratio=self.marker_ratio.value(),
                          dictionary=self.dictionary.currentData())

    def _target_changed(self, *_args):
        if self._updating:
            return
        if self._auto_timer.isActive():
            self.cancel_work()
        self._preliminary_progress = PreliminaryProgress()
        self.session.target = self._target()
        self.session.model = self.model.currentData()
        self.session.invalidate()
        self._clear_result()
        retranslate(self)
        self._sync()

    def _clear_result(self):
        self._profile = None
        self._analysis_result = None
        self._corrected_path = ""
        self._corrected_profile_digest = ""
        self.diagnostics.set_report(None)
        self.corrected_preview.show_path("")
        self.corrected_preview.hide()
        self._show_result()

    def _start(self, kind, payload):
        if not self._admitted() or self.jobs.is_running or (hasattr(self, "extensions") and self.extensions.is_busy):
            return False
        if self._auto_timer.isActive() and kind not in {"detect", "preliminary_solve"}:
            self.auto_capture.setChecked(False)
        try:
            self._job_revision = self.session.revision
            self._job_source_key = getattr(self, "_active_source_key", None)
            self._job_kind = kind
            self._job_auto_generation = self._auto_generation if self._auto_timer.isActive() else None
            self._job_id = self.jobs.start(kind, payload, self.workspace)
        except Exception as exc:
            self.status.setText(self.tr("Не удалось начать: {error}").format(error=str(exc)))
            return False
        self.status.setText(self.tr("Обработка… Можно отменить. Принятые кадры сохраняются в текущем наборе."))
        self._sync()
        return True

    def add_image_paths(self, paths):
        """Same admitted entry point for the file picker and integration tests."""
        if not self.raw_confirmed.isChecked() or not self._admitted() or self.is_busy:
            return False
        paths = list(paths)
        if not paths or len(self.session.samples) + len(paths) > MAX_SAMPLES:
            self.status.setText(self.tr("В наборе может быть не больше 200 кадров."))
            return False
        items = [{"uid": uuid4().hex, "name": Path(path).name, "path": str(path)} for path in paths]
        return self._start("detect", {"items": items, "target": asdict(self.session.target)})

    def _choose_images(self):
        paths, _ = QFileDialog.getOpenFileNames(self, self.tr("Снимки калибровочной мишени"), "", self.tr("Изображения (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)"))
        if paths:
            self.add_image_paths(paths)

    def _take_frame(self):
        if (not self._frame_provider or not self.raw_confirmed.isChecked() or not self._admitted()
                or self.jobs.is_running or (hasattr(self, "extensions") and self.extensions.is_busy)):
            return
        if self._restored_dataset:
            self.status.setText(self.tr("Восстановленный набор не привязан к живой камере. Для нового живого сбора начните новый набор; файлы той же камеры можно добавить после проверки условий съёмки."))
            return
        if len(self.session.samples) >= MAX_SAMPLES:
            self.status.setText(self.tr("В наборе может быть не больше 200 кадров."))
            return
        try:
            frame = self._frame_provider()
            key = str(frame["source_key"])
            if self.session.source_key and key != self.session.source_key:
                raise ValueError(self.tr("Источник камеры изменился. Начните новый набор для другой сессии захвата."))
            provenance = frame_provenance(frame)
            item = {"uid": uuid4().hex, "name": self.tr("Камера · кадр {sequence}").format(sequence=frame["sequence"]), "image": frame["image"]}
            if self._start("detect", {"items": [item], "target": asdict(self.session.target)}):
                self._capture_provenance = {item["uid"]: provenance}
                self.session.source_key = key
                if self._auto_timer.isActive():
                    self._auto_job_id = self._job_id
        except Exception as exc:
            self.status.setText(str(exc))

    def _solve(self):
        if not self.session.ready or not self.raw_confirmed.isChecked():
            return
        name = self.camera_name.text().strip() or self.tr("Моя камера")
        payload = {"observations": [asdict(o) for o in self.session.observations], "model": self.session.model,
                   "validation_ids": list(self.session.validation_ids), "target": asdict(self.session.target),
                   "name": name, "camera_label": name}
        self._start("solve", payload)

    def _completed(self, job_id, result):
        if job_id != self._job_id:
            return
        kind = self._job_kind
        self._job_id = ""
        if (self._job_revision != self.session.revision or not self._admitted()
                or (self._job_source_key is not None and self._job_source_key != getattr(self, "_active_source_key", None))
                or (self._job_auto_generation is not None and self._job_auto_generation != self._auto_generation)):
            if kind == "detect":
                self._discard_probe_rows(result.get("items", ()))
            self._job_receipts[job_id] = {"state": "stale"}
            self.status.setText(self.tr("Результат устарел и не принят."))
            self._sync()
            return
        try:
            if kind == "detect":
                rows = result["items"]
                provenance = self._capture_provenance or {}
                self._capture_provenance = None
                for row in rows:
                    if row["uid"] in provenance:
                        row["provenance"] = provenance[row["uid"]]
                if self._job_auto_generation is not None:
                    decision = self._auto_gate.offer(rows[0], time.monotonic(), min_blur=self.blur.value())
                    self._discard_probe_rows(decision.released)
                    rows = [decision.selected] if decision.selected else []
                    self.status.setText(self._reason(decision.reason))
                if rows:
                    self.session.add(rows, automatic=self.auto_select.isChecked(), min_blur=self.blur.value())
                self._clear_result()
                self._refresh_table()
                if self.session.samples:
                    self.table.selectRow(len(self.session.samples) - 1)
                if rows:
                    self.status.setText(self._reason(self.session.samples[-1].reason) if self._auto_timer.isActive() else self.tr("Кадры разобраны. Назначение и причины пропуска видны в таблице."))
            elif kind == "preliminary_solve":
                self._preliminary_progress.record(result["preliminary"])
                self.status.setText(self.tr("Предварительная ошибка расчёта: {rms:.3f} px. Проверочные кадры не использованы; точность ещё не подтверждена.").format(rms=result["preliminary"]["training_rms"]))
            elif kind == "solve":
                self._clear_result()
                self.advance_profile_context()
                self._profile = load_profile(result["profile_path"])
                self.session.profile_path = result["profile_path"]
                if result.get("diagnostics_path"):
                    from camera_calibration.application.job_protocol import read_json
                    self.diagnostics.set_report(read_json(Path(result["diagnostics_path"])))
                    self._selected_sample(self.table.currentRow())
                self._show_result()
                self.tabs.setCurrentIndex(1)
                self.profile_available.emit(self._profile)
                self.status.setText(self.tr("Расчёт завершён. Проверьте отложенные кадры и ограничения перед применением."))
            elif kind == "undistort":
                self._corrected_path = result["image_path"]
                self._corrected_profile_digest = self._profile.digest
                self.corrected_preview.show_comparison(result["raw_preview_path"], result["preview_path"], result.get("support_preview_path", ""))
                self.corrected_preview.show()
                self.status.setText(self.tr("Исправление показано в исходном размере с тем же K. Края могут быть пустыми. Исходный кадр сохранён."))
            elif kind == "save_dataset":
                self._saved_revision = self.session.revision
                self.status.setText(self.tr("Набор кадров сохранён: {path}").format(path=result["path"]))
            elif kind == "export_image":
                self.status.setText(self.tr("Изображение сохранено. Точный профиль коррекции встроен в PNG: {path}").format(path=result["path"]))
            elif kind == "load_dataset":
                self._restore_manifest(result["manifest"])
                self.status.setText(self.tr("Набор восстановлен. Подтвердите условия съёмки; проверка выполняется заново."))
            elif kind == "generate_target":
                self.status.setText(self.tr("Мишень сохранена: {path}. Печатайте без подгонки и измерьте клетку линейкой.").format(path=result["path"]))
            elif kind in {"compare_models", "validate_profile"}:
                if kind == "compare_models":
                    for sample in self.session.samples:
                        if sample.role == "validation":
                            sample.role, sample.development, sample.reason = "training", True, "model_selection_development"
                    self.session.invalidate()
                    self._clear_result()
                    self._refresh_table()
                else:
                    candidate = self.extensions.validation_profile
                    if candidate is None or result.get("profile_digest") != candidate.digest:
                        raise ValueError("Validation profile context changed")
                    # The exact candidate remains usable after fresh frames clear
                    # the draft result. Validation never changes its K/D or origin.
                    path = self.workspace / ("validation-" + candidate.digest + ".json")
                    save_profile(path, candidate)
                    self._profile, self.session.profile_path = candidate, str(path)
                    self._show_result()
                    self.extensions.validation_report = result
                self._analysis_result = result
                if result.get("diagnostics"):
                    self.diagnostics.set_report(result["diagnostics"])
                self._show_result()
                self.tabs.setCurrentIndex(1)
                self.status.setText(self.tr("Проверка завершена. Сравнение моделей использует проверочные кадры для выбора: после него нужен новый независимый набор.") if kind == "compare_models" else self.tr("Точный профиль проверен на новых кадрах без пересчёта K и D."))
            elif hasattr(self.extensions, "complete_job"):
                self.extensions.complete_job(kind, result)
            self._job_receipts[job_id] = {"state": "completed", "result": result, "revision": self.session.revision}
            while len(self._job_receipts) > 64:
                self._job_receipts.pop(next(iter(self._job_receipts)))
        except Exception as exc:
            self._job_receipts[job_id] = {"state": "failed", "reason": str(exc)[:2048]}
            self.status.setText(self.tr("Результат не принят: {error}").format(error=str(exc)))
        self._sync()

    def _failed(self, job_id, error):
        if job_id == self._job_id:
            self._job_receipts[job_id] = {"state": "failed", "reason": error}
            self._job_id = ""
            if self._job_kind != "preliminary_solve":
                self.auto_capture.setChecked(False)
            self.status.setText(self.tr("Не удалось завершить: {error}").format(error=error))
            self._sync()

    def _cancelled(self, job_id):
        if job_id == self._job_id:
            self._job_receipts[job_id] = {"state": "cancelled"}
            self._job_id = ""
            self.status.setText(self.tr("Отменено. Ранее принятые кадры остались в наборе. Если сохранение уже завершилось, файл остаётся на диске."))
            self._sync()

    def _discard_probe_rows(self, rows):
        """Delete only retired worker probes, never an admitted sample directory."""
        protected = {Path(s.path).parent.resolve() for s in self.session.samples if s.path}
        pending = {Path(row["path"]).parent.resolve() for _, row, _ in self._auto_gate.pending if row.get("path")}
        for row in rows:
            if not row.get("path"):
                continue
            directory = Path(row["path"]).parent.resolve()
            if directory.parent == self.workspace.resolve() and directory not in protected | pending:
                shutil.rmtree(directory, ignore_errors=True)

    def _refresh_table(self):
        selected = self.table.currentRow()
        self.table.setRowCount(len(self.session.samples))
        for row, sample in enumerate(self.session.samples):
            self.table.setItem(row, 0, QTableWidgetItem(sample.name))
            role = QComboBox(self.table)
            for title, value in zip((self.tr("Расчёт"), self.tr("Проверка"), self.tr("Пропустить")), ROLES):
                role.addItem(title, value)
            role.setCurrentIndex(ROLES.index(sample.role))
            role.setObjectName(f"calibrationSampleRole_{row}")
            role.currentIndexChanged.connect(lambda _index, row=row, role=role: self._set_role(row, role.currentData()))
            self.table.setCellWidget(row, 1, role)
            self.table.setItem(row, 2, QTableWidgetItem(self._reason(sample.reason)))
            blur = sample.observation.quality.blur if sample.observation else None
            self.table.setItem(row, 3, QTableWidgetItem(f"{blur:.1f}" if blur is not None else "—"))
            for column in (0, 2, 3):
                item = self.table.item(row, column)
                item.setToolTip(item.text())
        if 0 <= selected < len(self.session.samples):
            self.table.selectRow(selected)

    def _reason(self, code):
        return {"duplicate_image": self.tr("Повтор того же изображения"),
                "duplicate_correspondences": self.tr("Повтор тех же точек мишени; нужен новый ракурс"),
                "invalid_sample_identity": self.tr("Идентификатор кадра повторяется или не совпадает с наблюдением"),
                "image_size_mismatch": self.tr("Другое разрешение"),
                "low_sharpness": self.tr("Низкая резкость · можно включить вручную"),
                "similar_view": self.tr("Похожий ракурс · можно включить вручную"),
                "hold_target_still": self.tr("Удерживайте мишень неподвижно: нужны три свежих устойчивых кадра."),
                "frozen_capture_frame": self.tr("Capture повторяет кадр. Ожидается новое изображение камеры."),
                "capture_cooldown": self.tr("Ракурс принят. Переместите мишень к следующей области."),
                "stable_capture": self.tr("Устойчивый кадр выбран по резкости."),
                "invalid_capture_identity": self.tr("Кадр не содержит идентификатор и номер сессии Capture."),
                "corrected_capture_frame": self.tr("Для калибровки нужен исходный кадр без коррекции."),
                "model_selection_development": self.tr("Использован для выбора модели; для независимой проверки нужен новый кадр"),
                "detected": self.tr("Мишень найдена"),
                "target_not_found": self.tr("Мишень не найдена"),
                "insufficient_target_corners": self.tr("Недостаточно углов ChArUco"),
                "": self.tr("Мишень найдена")}.get(code, str(code))

    def _set_role(self, row, role):
        if self.jobs.is_running or not self._admitted():
            return
        try:
            self.session.set_role(row, role)
            self._clear_result()
        except ValueError as exc:
            self.status.setText(self._reason(str(exc)))
            self._refresh_table()
        self._sync()

    def _selected_sample(self, row, *_args):
        if 0 <= row < len(self.session.samples):
            sample = self.session.samples[row]
            self.preview.show_path(sample.preview_path)
            self.diagnostics.select_view(sample.uid)
            if sample.observation:
                self.preview.set_residuals(self.diagnostics.selected_view(), sample.observation.image_size)

    def _select_diagnostic_view(self, uid):
        for index, sample in enumerate(self.session.samples):
            if sample.uid == uid:
                self.tabs.setCurrentIndex(0)
                self.table.selectRow(index)
                self._selected_sample(index)
                self.tabs.setCurrentIndex(0)
                break

    def _show_result(self):
        if self._analysis_result is not None:
            from .reporting import analysis_text
            summary, details = analysis_text(self, self._analysis_result)
            self.result_summary.setText(summary)
            self.result_details.setText(details)
            return
        profile = self._profile
        if profile is None:
            candidate = getattr(getattr(self, "extensions", None), "validation_profile", None)
            if candidate is not None:
                self.result_summary.setText(self.tr("Для независимой проверки сохранён профиль «{name}» · {digest}. Добавьте минимум три новых кадра и нажмите «Проверить новыми кадрами»: K и D останутся фиксированными. Для нового расчёта нужны 8 ракурсов и 3 проверочных кадра.").format(name=candidate.name, digest=candidate.digest[:12]))
            else:
                self.result_summary.setText(self.tr("Результата пока нет. Для расчёта нужны минимум 8 ракурсов и ещё 3 кадра для проверки."))
            self.result_details.clear()
            return
        report = profile.report
        if report is None:
            self.result_summary.setText(self.tr("{name} · {model} · {width} × {height}\nВнешние параметры. Независимая проверка отсутствует; импорт не подтверждает точность и совпадение камеры.").format(name=profile.name, model=profile.model, width=profile.image_size[0], height=profile.image_size[1]))
            self.result_details.setText("K: " + str(profile.K) + "\nD: " + str(profile.D) + "\nSHA-256: " + profile.digest)
            return
        validation = "—" if report.heldout_rms is None else f"{report.heldout_rms:.3f}"
        self.result_summary.setText(self.tr("{name} · {model} · {width} × {height}\nОшибка расчёта: {training:.3f} px. Ошибка на отложенных кадрах: {validation} px.\nЭто оценка проекции мишени; она не подтверждает точность измерений в миллиметрах и пригодность другой оптики или режима камеры.").format(name=profile.name, model=profile.model, width=profile.image_size[0], height=profile.image_size[1], training=report.training_rms, validation=validation))
        if report.warnings:
            self.result_summary.setText(self.result_summary.text() + "\n" + "\n".join(self._warning(w) for w in report.warnings))
        matrix = "\n".join("  ".join(f"{value:.6g}" for value in row) for row in profile.K)
        details = ["K:\n" + matrix, "D: " + ", ".join(f"{value:.8g}" for value in profile.D),
                   self.tr("Версия: {id} / {revision}\nSHA-256: {digest}").format(id=profile.id, revision=profile.revision, digest=profile.digest)]
        if report.warnings:
            details.append(self.tr("Ограничения: ") + "\n" + "\n".join(self._warning(w) for w in report.warnings))
        names = {sample.uid: sample.name for sample in self.session.samples}
        details.append(self.tr("Ошибка по кадрам, px:"))
        details.extend(f"{names.get(view.uid, view.uid)}: {view.rms:.3f} · " + (self.tr("проверка") if view.held_out else self.tr("расчёт")) for view in report.view_errors)
        self.result_details.setText("\n\n".join(details))

    def _warning(self, code):
        return {"limited_image_coverage_diversity": self.tr("Мало разнообразия положения мишени; добавьте кадры по краям."),
                "limited_target_size_diversity": self.tr("Мало разнообразия размеров мишени в кадре."),
                "limited_projective_slant_diversity": self.tr("Мало наклонных ракурсов."),
                "heldout_error_exceeds_training_error": self.tr("Ошибка проверки заметно выше ошибки расчёта."),
                "no_independent_validation": self.tr("Независимая проверка отсутствует."),
                "exploratory_admission_below_8_training_3_heldout": self.tr("Недостаточно кадров для обычного протокола проверки.")}.get(code, code)

    def _sync(self, *_args):
        busy = self.jobs.is_running or (hasattr(self, "extensions") and self.extensions.is_busy)
        auto = self._auto_timer.isActive()
        enabled = self._allow_actions and self._admission() and not busy and not auto
        detail = self.details.isChecked()
        self.model.setToolTip(self.model.currentText())
        self.expert.setVisible(detail)
        self.result_details.setVisible(detail)
        self.table.setColumnHidden(3, not detail)
        self.parameters.setEnabled(enabled)
        for control in (self.target_kind, self.columns, self.rows, self.metric_enabled, self.square_size, self.marker_ratio, self.dictionary):
            control.setEnabled(enabled and not self.session.samples)
        self.raw_confirmed.setEnabled(enabled)
        self.details.setEnabled(not busy)
        self.auto_select.setEnabled(enabled)
        self.blur.setEnabled(enabled)
        self.square_size.setEnabled(enabled and not self.session.samples and self.metric_enabled.isChecked())
        charuco = self.target_kind.currentData() == "charuco"
        for control in (self.marker_ratio, self.marker_label, self.dictionary, self.dictionary_label):
            control.setVisible(charuco)
        for row in range(self.table.rowCount()):
            control = self.table.cellWidget(row, 1)
            if control:
                control.setEnabled(enabled and detail)
        confirmed = self.raw_confirmed.isChecked()
        self.add_files.setEnabled(enabled and confirmed and len(self.session.samples) < MAX_SAMPLES)
        self.add_frame.setVisible(self._frame_provider is not None)
        self.auto_capture.setVisible(self._frame_provider is not None)
        self.auto_capture.setEnabled(auto or (enabled and confirmed and not self._restored_dataset and len(self.session.samples) < MAX_SAMPLES))
        self.add_frame.setEnabled(enabled and confirmed and not self._restored_dataset and len(self.session.samples) < MAX_SAMPLES)
        self.solve.setEnabled(enabled and confirmed and self.session.ready)
        self.cancel.setVisible(busy or auto)
        self.cancel.setEnabled(busy or auto)
        self.new_set.setEnabled(enabled)
        self.load_set.setEnabled(enabled)
        self.save_set.setEnabled(enabled and bool(self.session.samples))
        for control in (self.load_set, self.save_set, self.solve):
            control.setVisible(self.tabs.currentIndex() == 0)
        self.load_profile.setEnabled(enabled)
        self.save_profile.setEnabled(enabled and self._profile is not None)
        self.correct_image.setEnabled(enabled and self._profile is not None and confirmed)
        self.export_image.setEnabled(enabled and bool(self._corrected_path) and self._profile is not None
                                     and self._corrected_profile_digest == self._profile.digest)
        train, validation = self.session.training_count, len(self.session.validation_ids)
        omitted = len(self.session.samples) - train - validation
        observations = self.session.observations
        diversity = self.session.diversity_summary()
        quadrants = diversity["quadrants"]
        if not observations:
            advice = self.tr("Начните с целой мишени в центре, затем снимите её у краёв и с наклоном.")
        elif quadrants < 4:
            training = [s.observation for s in self.session.samples if s.role == "training" and s.observation]
            covered = {(o.quality.center_x > .5, o.quality.center_y > .5) for o in training}
            regions = {(False, False): self.tr("левому верхнему"), (True, False): self.tr("правому верхнему"),
                       (False, True): self.tr("левому нижнему"), (True, True): self.tr("правому нижнему")}
            region = next(regions[q] for q in regions if q not in covered)
            advice = self.tr("Сместите мишень к {region} краю и удерживайте неподвижно. Покрытие: {count}/4.").format(region=region, count=quadrants)
        elif diversity["edge_views"] < 2:
            advice = self.tr("Сместите мишень ближе к краю изображения; сохраните все точки в кадре.")
        elif diversity["scale_span"] < .05:
            advice = self.tr("Поднесите мишень ближе или отодвиньте: нужны разные размеры в кадре.")
        elif diversity["axis_spans"][0] < .08:
            advice = self.tr("Наклоните мишень вокруг вертикальной оси и удерживайте неподвижно.")
        elif diversity["axis_spans"][1] < .08:
            advice = self.tr("Наклоните мишень вокруг горизонтальной оси и удерживайте неподвижно.")
        else:
            advice = self.tr("Добавьте наклоны в две стороны. Автоотбор — подсказка; подробный режим сохраняет ручной контроль.")
        self.guidance.setText(self.tr("Расчёт: {train}/8 минимум · Проверка: {validation}/3 минимум · Пропущено: {omitted}\n{advice}").format(train=train, validation=validation, omitted=omitted, advice=advice))
        if self.tabs.currentIndex() == 0:
            if self._restored_dataset:
                next_step = self.tr("Восстановленный набор: живой сбор отключён, поскольку совпадение камеры не подтверждено. Проверяйте сохранённые снимки или начните новый набор.")
            elif not confirmed:
                next_step = self.tr("Следующий шаг: укажите мишень и подтвердите условия съёмки, чтобы добавить кадры.")
            elif self.session.ready:
                next_step = self.tr("Набор готов к расчёту. Нажмите «Рассчитать», затем проверьте результат.")
            else:
                next_step = self.tr("Следующий шаг: добавляйте разные ракурсы до 8 кадров расчёта и 3 независимых кадров проверки.")
        elif self.tabs.currentIndex() == 1:
            next_step = self.tr("Проверьте результат, затем сохраните профиль или добавьте его в библиотеку проекта. Для новой проверки вернитесь к кадрам.")
        else:
            next_step = self.tr("Выберите точный профиль и нужную задачу. Подробный контроль сохраняет общий набор и результаты.")
        self.next_step.setText(next_step)
        if hasattr(self, "extensions"):
            self.extensions.sync()

    def _open_profile(self):
        if not self._admitted() or self.jobs.is_running:
            return
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Профиль камеры"), "", "JSON (*.json)")
        if not path:
            return
        try:
            profile = load_profile(path)
            # Keep an exact immutable copy: a later user edit of the input file
            # cannot change the recipe used by the correction worker.
            frozen = self.workspace / f"profile-{profile.digest}.json"
            save_profile(frozen, profile)
            self.advance_profile_context()
            self.session.profile_path = str(frozen)
            self._profile = profile
            self._corrected_path = ""
            self.corrected_preview.show_path("")
            self.corrected_preview.hide()
            self._show_result()
            self.profile_available.emit(profile)
            self.status.setText(self.tr("Профиль прочитан и проверен. Совпадение камеры и условий съёмки проверяется пользователем."))
        except Exception as exc:
            self.status.setText(str(exc))
        self._sync()

    def _save_profile(self):
        if self._profile is None or not self._admitted() or self.jobs.is_running:
            return
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Сохранить профиль"), "camera-calibration.json", "JSON (*.json)")
        if path:
            try:
                save_profile(path, self._profile)
                self.status.setText(self.tr("Профиль сохранён: {path}").format(path=path))
            except Exception as exc:
                self.status.setText(str(exc))

    def _correct_image(self):
        if not self._profile or not self.raw_confirmed.isChecked():
            return
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Исходный снимок этой камеры"), "", self.tr("Изображения (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)"))
        if path:
            self._start("undistort", {"profile_path": self.session.profile_path, "image_path": path})

    def _export_image(self):
        if (not self._corrected_path or self._profile is None or self._corrected_profile_digest != self._profile.digest
                or not self._admitted() or self.jobs.is_running):
            return
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Исправленное изображение"), "undistorted.png", "PNG (*.png)")
        if path:
            self._start("export_image", {"image_path": self._corrected_path, "path": path,
                                         "profile_path": self.session.profile_path})

    def _save_set(self):
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Сохранить набор калибровки"), "calibration-dataset.zip", "ZIP (*.zip)")
        if path:
            self.save_dataset_path(path)

    def save_dataset_path(self, path):
        if not self.session.samples:
            return False
        manifest = {"target": asdict(self.session.target), "model": self.session.model,
                    "camera_label": self.camera_name.text(), "items": [asdict(s) for s in self.session.samples]}
        return self._start("save_dataset", {"path": str(path), "manifest": manifest})

    def _load_set(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Набор калибровки"), "", "ZIP (*.zip)")
        if path:
            self._start("load_dataset", {"path": path})

    def _restore_manifest(self, manifest):
        target = TargetSpec(**manifest["target"])
        samples = [Sample(uid=s["uid"], name=s["name"], path=s["path"], preview_path=s.get("preview_path", ""),
                          observation=observation_from_dict(s["observation"]) if s.get("observation") else None,
                          reason=s.get("reason", ""), role=s["role"], development=s.get("development", False), provenance=s.get("provenance", {})) for s in manifest["items"]]
        self.session = CalibrationSession(target=target, model=manifest["model"], samples=samples)
        self._discard_probe_rows(self._auto_gate.reset())
        self._preliminary_progress = PreliminaryProgress()
        self._restored_dataset = bool(samples)
        self._session_id = uuid4().hex
        self._saved_revision = self.session.revision
        self._updating = True
        try:
            self.target_kind.setCurrentIndex(self.target_kind.findData(target.kind))
            self.columns.setValue(target.columns)
            self.rows.setValue(target.rows)
            self.metric_enabled.setChecked(target.metric)
            self.square_size.setValue(target.square_size if target.metric else 25)
            self.marker_ratio.setValue(target.marker_ratio)
            self.dictionary.setCurrentIndex(self.dictionary.findData(target.dictionary))
            self.model.setCurrentIndex(self.model.findData(self.session.model))
            self.camera_name.setText(str(manifest.get("camera_label", "")))
            self.raw_confirmed.setChecked(False)
        finally:
            self._updating = False
        self._clear_result()
        self._refresh_table()
        retranslate(self)

    def _new_set(self):
        if not self._admitted() or self.is_busy:
            return
        if self.session.samples and QMessageBox.question(self, self.tr("Новый набор"), self.tr("Очистить текущий набор? Для продолжения позже сначала сохраните его в ZIP.")) != QMessageBox.StandardButton.Yes:
            return
        self.session.clear()
        self._discard_probe_rows(self._auto_gate.reset())
        self._preliminary_progress = PreliminaryProgress()
        self._restored_dataset = False
        self._session_id = uuid4().hex
        self._saved_revision = self.session.revision
        self._clear_result()
        # No worker owns the directory now, and the user explicitly discarded
        # this draft. Reclaim frozen pixels instead of accumulating old sets.
        try:
            for path in self.workspace.iterdir():
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            self.status.clear()
        except OSError as exc:
            self.status.setText(self.tr("Не удалось очистить часть временных файлов: {error}. Повторите «Новый набор» после освобождения файлов.").format(error=str(exc)))
        self._refresh_table()
        self.preview.show_path("")
        self.raw_confirmed.setChecked(False)
        self._sync()

    def closeEvent(self, event):
        self.cancel_work()
        if hasattr(self, "extensions"):
            self.extensions.assistant.pause_for_owner_hide()
        event.accept()  # Retain the draft; reopening uses this same dialog.


def _retire_workspace(root, jobs):
    def release(*_args):
        if not jobs.is_running:
            shutil.rmtree(root, ignore_errors=True)
    if jobs.is_running:
        # Logical owner destruction closes the service and suppresses terminal
        # publication. Its own destruction proves process/thread drainage.
        jobs.destroyed.connect(lambda: shutil.rmtree(root, ignore_errors=True))
        jobs.close()
    else:
        release()
