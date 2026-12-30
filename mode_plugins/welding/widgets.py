"""Welding-owned Qt surface, attached only through the neutral extension host."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import time

import cv2
import numpy as np
from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QListWidget, QPushButton,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from runtime.qt_jobs import JobStatus, QtJobController
from .extraction import extract
from .model import Parameters, Review, Source, validate_roi
from . import persistence


class ImagePreview(QLabel):
    """Read-only raster preview; source authoring remains with the host."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("weldingPreview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(180, 150)
        self._image = QImage()

    def set_image(self, image):
        self._image = image
        self._rescale()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self):
        if not self._image.isNull():
            self.setPixmap(QPixmap.fromImage(self._image).scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        else:
            self.clear()


class WeldingWorkspace(QWidget):
    def __init__(self, host):
        super().__init__(host.parent)
        self.setObjectName("weldingWorkspace")
        self.host = host
        self.review: Review | None = None
        self._snapshot = None
        self._source = None
        self._stale = False
        self._status = "ready"
        self._error = ""
        self._busy_kind = ""
        self._closed = False
        self._updating = False
        self._endpoint_valid = True
        self._exported = None
        self._pending_export = None
        self.jobs = QtJobController(self, current_context_revision=self._job_context)
        self.jobs.finished.connect(self._finished)
        self.jobs.idle.connect(lambda _request: self._sync_controls())

        root = QVBoxLayout(self)
        self.intro = QLabel(self)
        self.intro.setWordWrap(True)
        root.addWidget(self.intro)
        self.status = QLabel(self)
        self.status.setObjectName("weldingStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.status)
        self.preview = ImagePreview(self)
        root.addWidget(self.preview, 1)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget(scroll)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        content = QVBoxLayout(body)
        self.source_label = QLabel(body)
        self.source_label.setWordWrap(True)
        self.source_label.setTextFormat(Qt.TextFormat.PlainText)
        content.addWidget(self.source_label)
        row = QHBoxLayout()
        self.capture = self._button("weldingCapture", self.use_current, row)
        self.run = self._button("weldingExtract", self.run_extraction, row)
        self.stop = self._button("weldingStop", lambda: self.jobs.cancel(), row)
        content.addLayout(row)

        self.settings_group = QGroupBox(body)
        self.settings_group.setCheckable(True)
        self.settings_group.setChecked(False)
        group_layout = QVBoxLayout(self.settings_group)
        self.settings_body = QWidget(self.settings_group)
        form = QFormLayout(self.settings_body)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.settings_group.toggled.connect(self.settings_body.setVisible)
        self.settings_body.setVisible(False)
        group_layout.addWidget(self.settings_body)
        self.roi_fields = []
        self.roi_labels = []
        for name in ("x", "y", "width", "height"):
            field = QSpinBox(self.settings_body)
            field.setObjectName("weldingRoi_" + name)
            field.setRange(0 if name in {"x", "y"} else 8, 8192)
            label = QLabel(self.settings_body)
            label.setBuddy(field)
            form.addRow(label, field)
            self.roi_fields.append(field)
            self.roi_labels.append(label)
            field.valueChanged.connect(self._input_changed)
        self.gap_min = QSpinBox(self.settings_body)
        self.gap_min.setObjectName("weldingMinGap")
        self.gap_min.setRange(2, 128)
        self.gap_min.setValue(2)
        self.gap_max = QSpinBox(self.settings_body)
        self.gap_max.setObjectName("weldingMaxGap")
        self.gap_max.setRange(2, 128)
        self.gap_max.setValue(40)
        self.contrast = QSpinBox(self.settings_body)
        self.contrast.setObjectName("weldingContrast")
        self.contrast.setRange(5, 200)
        self.contrast.setValue(30)
        self.parameter_labels = []
        for field in (self.gap_min, self.gap_max, self.contrast):
            label = QLabel(self.settings_body)
            label.setBuddy(field)
            form.addRow(label, field)
            self.parameter_labels.append(label)
            field.valueChanged.connect(self._input_changed)
        content.addWidget(self.settings_group)

        self.candidate_label = QLabel(body)
        content.addWidget(self.candidate_label)
        self.candidates = QListWidget(body)
        self.candidates.setObjectName("weldingCandidates")
        self.candidates.setMaximumHeight(110)
        self.candidates.currentRowChanged.connect(self._selection_changed)
        content.addWidget(self.candidates)
        endpoints = QFormLayout()
        endpoints.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.endpoint_fields = []
        self.endpoint_labels = []
        for name in ("startX", "startY", "endX", "endY"):
            field = QDoubleSpinBox(body)
            field.setObjectName("welding_" + name)
            field.setRange(-1e9, 1e9)
            field.setDecimals(3)
            field.valueChanged.connect(self._edit_endpoints)
            label = QLabel(body)
            label.setBuddy(field)
            endpoints.addRow(label, field)
            self.endpoint_fields.append(field)
            self.endpoint_labels.append(label)
        content.addLayout(endpoints)
        row = QHBoxLayout()
        self.manual = self._button("weldingManual", self.add_manual, row)
        self.reverse = self._button("weldingReverse", self.reverse_direction, row)
        content.addLayout(row)
        row = QHBoxLayout()
        self.accept = self._button("weldingAccept", lambda: self.decide("accepted"), row)
        self.reject = self._button("weldingReject", lambda: self.decide("rejected"), row)
        content.addLayout(row)
        row = QHBoxLayout()
        self.open_button = self._button("weldingOpen", self.open_dialog, row)
        self.save_button = self._button("weldingSave", self.save_dialog, row)
        content.addLayout(row)
        self.folder_button = self._button("weldingOpenPackageFolder", self.open_package_folder, content)
        content.addStretch()
        self.open_action = QAction(self)
        self.open_action.setObjectName("weldingOpenAction")
        self.open_action.triggered.connect(self.open_dialog)
        self.save_action = QAction(self)
        self.save_action.setObjectName("weldingSaveAction")
        self.save_action.triggered.connect(self.save_dialog)
        self.retranslate_ui()
        self._sync_controls()

    def _button(self, name, callback, layout):
        button = QPushButton(self)
        button.setObjectName(name)
        button.clicked.connect(lambda _checked=False: self._attempt(callback))
        layout.addWidget(button)
        return button

    def _attempt(self, callback):
        try:
            callback()
        except (ValueError, OSError, RuntimeError) as exc:
            self._status, self._error = "error", str(exc)
            self._show_status()
            self._sync_controls()

    def use_current(self):
        if self.jobs.is_running:
            return
        snapshot = self.host.image_snapshot()
        source = Source.capture(snapshot)
        self._snapshot, self._source = snapshot, source
        self._stale = False
        self._updating = True
        try:
            # Large images need an explicitly smaller analysis region.
            roi = (0, 0, min(source.width, 2000), min(source.height, 2000))
            for field, value in zip(self.roi_fields, roi):
                field.setValue(value)
        finally:
            self._updating = False
        self.review = Review(source, roi, self._parameters(), (), "empty")
        self._status = "captured"
        self._populate()

    def _parameters(self):
        return Parameters(self.gap_min.value(), self.gap_max.value(), self.contrast.value())

    def _roi(self):
        return tuple(field.value() for field in self.roi_fields)

    def _input_changed(self):
        if self._updating or self.review is None:
            return
        # The original review remains viewable evidence. A changed recipe requires a new run.
        self._stale = True
        self._status = "recipe_changed"
        self._show_status()
        self._draw_preview()
        self._sync_controls()

    def _job_context(self):
        if self._busy_kind in {"extract", "export"}:
            try:
                revision = repr(Source.capture(self.host.image_snapshot())) + repr(self._roi()) + repr(self._parameters())
                if self._busy_kind == "export":
                    revision += repr(self.review) + repr(self.host.service("project.target").current())
                return revision
            except (ValueError, RuntimeError, OSError):
                return "unavailable"
        return ""

    def run_extraction(self):
        if self.jobs.is_running:
            return
        # A rerun always freezes the actual current material; no cached-image fallback.
        snapshot = self.host.image_snapshot()
        source = Source.capture(snapshot)
        if self._source is None:
            self.use_current()
        roi, params = self._roi(), self._parameters()
        validate_roi(source, roi)
        params.validate()
        self._snapshot, self._source = snapshot, source
        image = np.array(snapshot.image, copy=True)
        self._busy_kind = "extract"
        self.jobs.start("welding.extract", lambda _request, token: extract(image, source, roi, params, token.checkpoint),
                        context_revision=self._job_context(), timeout_seconds=15)
        self._status = "running"
        self._show_status()
        self._sync_controls()

    def _finished(self, result):
        kind, self._busy_kind = self._busy_kind, ""
        if result.status == JobStatus.CANCELLED:
            self._status = "cancelled"
        elif result.status == JobStatus.STALE:
            self._stale, self._status = True, "stale"
        elif not result.ok:
            self._status = "error"
            self._error = result.error.message if result.error else ""
        elif kind in {"extract", "load"}:
            self.review = result.value
            self._stale = False
            try:
                current_snapshot = self.host.image_snapshot()
                current_source = Source.capture(current_snapshot)
                self._stale = not self.review.current(current_source)
                if not self._stale:
                    self._snapshot, self._source = current_snapshot, current_source
            except (ValueError, RuntimeError, OSError):
                self._stale = True
            if kind == "load":
                self._set_inputs(self.review)
            self._status = "stale" if self._stale else self.review.outcome
            self._populate()
        elif kind == "export":
            self._exported = (result.value, *self._pending_export)
            self._status = "exported"
        else:
            self._status = "saved"
        self._show_status()
        self._sync_controls()

    def export_dialog(self):
        self._check_current()
        if self.jobs.is_running:
            raise RuntimeError(self.transition_blocker())
        if not any(item.status == "accepted" for item in self.review.candidates):
            raise ValueError(self.tr("Сначала проверьте и примите хотя бы одну линию стыка."))
        parent = QFileDialog.getExistingDirectory(self, self.tr("Выберите папку для нового пакета"))
        if not parent:
            return False
        # The modal dialog can process source/context changes; recheck in export_path.
        selected = self.host.service("project.target").current()
        path = Path(parent) / ("welding-" + selected["platform_id"] + "-" + str(time.time_ns()))
        return self.export_path(path)

    def export_path(self, path):
        from .platform_export import export_bundle
        if self.jobs.is_running:
            raise RuntimeError(self.transition_blocker())
        self._check_current()
        if not any(item.status == "accepted" for item in self.review.candidates):
            raise ValueError(self.tr("Сначала проверьте и примите хотя бы одну линию стыка."))
        service = self.host.service("project.target")
        service.describe()
        selection, review = service.current(), self.review
        self._pending_export = (review, selection)
        self._busy_kind = "export"
        self.jobs.start("welding.platform_export",
                        lambda _request, token: export_bundle(path, review, selection, token.checkpoint),
                        timeout_seconds=30)
        self._status = "exporting"
        self._show_status()
        self._sync_controls()
        return True

    def _current_package(self):
        if self.jobs.is_running:
            raise RuntimeError(self.transition_blocker())
        self._check_current()
        selected = self.host.service("project.target").current()
        if self._exported is None or self._exported[1:] != (self.review, selected):
            raise ValueError(self.tr("Подготовьте новый пакет для текущей проверки и выбранной платформы."))
        path = self._exported[0]
        if not Path(path).is_dir():
            raise ValueError(self.tr("Папка пакета больше не доступна. Подготовьте пакет заново."))
        from .platform_export import validate_bundle
        try:
            validate_bundle(path, self.review, selected)
        except (ValueError, OSError) as exc:
            raise ValueError(self.tr("Данные или цель пакета изменены. Подготовьте новый пакет из текущей проверки.")) from exc
        return path

    def open_package_in_code(self):
        path = self._current_package()
        return self.host.service("project.target").open_package(path)

    def open_package_folder(self):
        return QDesktopServices.openUrl(QUrl.fromLocalFile(self._current_package()))

    def _set_inputs(self, review):
        self._updating = True
        try:
            for field, value in zip(self.roi_fields, review.roi):
                field.setValue(value)
            for field, value in zip((self.gap_min, self.gap_max, self.contrast),
                                    (review.parameters.min_gap, review.parameters.max_gap, review.parameters.contrast)):
                field.setValue(value)
        finally:
            self._updating = False

    def refresh(self):
        if self._closed:
            return
        if self.review is not None and not self._stale:
            try:
                self._stale = not self.review.current(Source.capture(self.host.image_snapshot()))
            except (ValueError, RuntimeError, OSError):
                self._stale = True
            if self._stale:
                self._status = "stale"
                self._show_status()
                self._draw_preview()
        self._sync_controls()

    def _check_current(self):
        self.refresh()
        if self.review is None or self._stale:
            raise ValueError(self.tr("Кадр или параметры изменились. Выполните новый поиск."))
        return Source.capture(self.host.image_snapshot())

    def _selected(self):
        row = self.candidates.currentRow()
        if self.review is not None and 0 <= row < len(self.review.candidates):
            return self.review.candidates[row]
        return None

    def decide(self, status):
        source = self._check_current()
        if not self._endpoint_valid:
            raise ValueError(self.tr("Исправьте координаты концов перед принятием."))
        candidate = self._selected()
        if candidate is None:
            return
        self.review = self.review.decide(candidate.id, status, source)
        self._status = status
        self._populate(self.candidates.currentRow())

    def add_manual(self):
        self._check_current()
        self.review = self.review.add_manual()
        self._status = "manual_review"
        self._populate(len(self.review.candidates) - 1)

    def reverse_direction(self):
        self._check_current()
        candidate = self._selected()
        if candidate is not None:
            self.review = self.review.edit(candidate.id, candidate.end, candidate.start)
            self._status = "edited"
            self._populate(self.candidates.currentRow())

    def _edit_endpoints(self):
        if self._updating or self.jobs.is_running:
            return
        candidate = self._selected()
        if candidate is None:
            return
        values = [field.value() for field in self.endpoint_fields]
        try:
            self._check_current()
            self.review = self.review.edit(candidate.id, tuple(values[:2]), tuple(values[2:]))
            self._endpoint_valid = True
            self._status = "edited"
            self._populate(self.candidates.currentRow(), update_fields=False)
        except ValueError as exc:
            self._endpoint_valid = False
            self._status, self._error = "error", str(exc)
            # Invalid control text is never represented as accepted geometry.
            self.review = replace(self.review, candidates=tuple(
                replace(c, status="review") if c.id == candidate.id else c for c in self.review.candidates),
                revision=self.review.revision + 1)
            self._populate(self.candidates.currentRow(), update_fields=False)
            self.accept.setEnabled(False)
        self._show_status()

    def _populate(self, selected=0, *, update_fields=True):
        self._updating = True
        try:
            self.candidates.clear()
            if self.review:
                for candidate in self.review.candidates:
                    state = self._candidate_state(candidate.status)
                    origin = self.tr("вручную") if candidate.origin == "manual" else self.tr("пара границ")
                    self.candidates.addItem(self.tr("%1 · %2 · %3").replace("%1", candidate.id)
                                            .replace("%2", origin).replace("%3", state))
                if self.review.candidates:
                    self.candidates.setCurrentRow(max(0, min(selected, len(self.review.candidates) - 1)))
                source = self.review.source
                self.source_label.setText(self.tr("Источник: %1 · ревизия %2 · SHA-256 %3\nКоординаты: пиксели исходного изображения.")
                                          .replace("%1", source.ref).replace("%2", str(source.revision))
                                          .replace("%3", source.digest[:16]))
        finally:
            self._updating = False
        if update_fields:
            self._selection_changed()
        else:
            self._draw_preview()
        self._show_status()
        self._sync_controls()

    def _selection_changed(self, *_args):
        if self._updating:
            return
        candidate = self._selected()
        self._endpoint_valid = True
        self._updating = True
        try:
            if candidate:
                for field, value in zip(self.endpoint_fields, (*candidate.start, *candidate.end)):
                    field.setValue(value)
        finally:
            self._updating = False
        self._draw_preview()
        self._sync_controls()

    def _draw_preview(self):
        if self._snapshot is None or self.review is None or self._source != self.review.source:
            self.preview.set_image(QImage())
            self.preview.setText(self.tr("Для наложения нужен исходный кадр сохранённого результата."))
            return
        image = self._snapshot.image
        h, w = image.shape[:2]
        scale = min(1., 720 / max(h, w))
        raster = cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))))
        if raster.ndim == 2:
            raster = cv2.cvtColor(raster, cv2.COLOR_GRAY2BGR)
        source = self.review.source
        x, y, rw, rh = self.review.roi
        cv2.rectangle(raster, (round(x * scale), round(y * scale)),
                      (round((x + rw - 1) * scale), round((y + rh - 1) * scale)), (200, 200, 200), 1)
        selected = self._selected()
        for candidate in self.review.candidates:
            def mapped(point):
                return (round((point[0] - source.rect[0]) * w / source.rect[2] * scale),
                        round((point[1] - source.rect[1]) * h / source.rect[3] * scale))
            color = (0, 180, 0) if candidate.status == "accepted" and not self._stale else (
                (70, 70, 230) if candidate.status == "rejected" else (0, 200, 255))
            thickness = 3 if selected and candidate.id == selected.id else 1
            cv2.arrowedLine(raster, mapped(candidate.start), mapped(candidate.end), color, thickness, tipLength=.08)
        rgb = cv2.cvtColor(raster, cv2.COLOR_BGR2RGB)
        self.preview.set_image(QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0],
                                     QImage.Format.Format_RGB888).copy())

    def open_dialog(self):
        if self.jobs.is_running:
            return
        path, _filter = QFileDialog.getOpenFileName(self, self.tr("Открыть проверку сварного стыка"), "",
                                                    self.tr("Проверка сварного стыка (*.json)"))
        if path:
            self.load_path(path)

    def save_dialog(self):
        if self.jobs.is_running or self.review is None:
            return
        path, _filter = QFileDialog.getSaveFileName(self, self.tr("Сохранить проверку сварного стыка"), "",
                                                    self.tr("Проверка сварного стыка (*.json)"))
        if path:
            self.save_path(path)

    def load_path(self, path):
        if self.jobs.is_running:
            return
        self._busy_kind = "load"
        self.jobs.start("welding.load", lambda _request, token: (token.checkpoint(), persistence.load(path))[1],
                        timeout_seconds=15)
        self._status = "loading"
        self._show_status()
        self._sync_controls()

    def save_path(self, path):
        if self.jobs.is_running or self.review is None:
            return
        # Store original evidence when stale. No re-binding or implicit acceptance occurs.
        review = self.review
        self._busy_kind = "save"
        def write(_request, token):
            token.checkpoint()
            persistence.save(path, review)
            return str(Path(path))
        self.jobs.start("welding.save", write, timeout_seconds=15)
        self._status = "saving"
        self._show_status()
        self._sync_controls()

    def transition_blocker(self):
        if self.jobs.is_running:
            return self.tr("Сварка: дождитесь завершения операции или нажмите «Стоп».")
        return None

    def shutdown(self):
        self._closed = True
        self.jobs.shutdown()
        self._sync_controls()

    def _sync_controls(self):
        busy = self.jobs.is_running or self._closed
        selected = self._selected() is not None
        current = self.review is not None and not self._stale
        for field in (*self.roi_fields, self.gap_min, self.gap_max, self.contrast):
            field.setEnabled(not busy)
        for field in self.endpoint_fields:
            field.setEnabled(not busy and current and selected)
        for button in (self.reject, self.reverse):
            button.setEnabled(not busy and current and selected)
        self.accept.setEnabled(not busy and current and selected and self._endpoint_valid)
        self.manual.setEnabled(not busy and current and len(self.review.candidates) < 32)
        self.capture.setEnabled(not busy)
        self.run.setEnabled(not busy)
        self.stop.setEnabled(self.jobs.is_running and self._busy_kind != "save")
        self.open_button.setEnabled(not busy)
        self.open_action.setEnabled(not busy)
        self.save_button.setEnabled(not busy and self.review is not None)
        self.save_action.setEnabled(not busy and self.review is not None)
        self.folder_button.setEnabled(not busy and current and self._exported is not None)
        self.candidates.setEnabled(not busy)

    def _candidate_state(self, status):
        return {"review": self.tr("требует проверки"), "accepted": self.tr("принят"),
                "rejected": self.tr("отклонён")}[status]

    def _show_status(self):
        messages = {
            "ready": self.tr("Выберите кадр и область с видимым зазором между двумя пластинами."),
            "captured": self.tr("Кадр зафиксирован. Уточните область, затем найдите пары границ или добавьте линию вручную."),
            "running": self.tr("Поиск пар границ…"),
            "found": self.tr("Найдена одна пара границ. Проверьте её соответствие стыку и направление."),
            "empty": self.tr("Подходящий видимый зазор не найден. Уточните область или добавьте линию вручную."),
            "ambiguous": self.tr("Неоднозначный результат: несколько зазоров или слишком много границ. Выберите и проверьте кандидата либо сузьте область."),
            "manual_review": self.tr("Линия задана вручную. Проверьте концы и направление перед принятием."),
            "edited": self.tr("Геометрия изменена. Требуется повторное принятие; автоматическая ширина зазора сброшена."),
            "accepted": self.tr("Кандидат принят в исходных пикселях. Нажмите «Подготовить результат» для выбранной платформы или сохраните проверку в JSON."),
            "rejected": self.tr("Кандидат отклонён пользователем."),
            "stale": self.tr("Источник изменился или недоступен. Результат сохранён для просмотра; принятие запрещено. Выполните новый поиск."),
            "recipe_changed": self.tr("Область или параметры изменились. Выполните новый поиск перед проверкой."),
            "cancelled": self.tr("Операция отменена. Новый результат не опубликован."),
            "loading": self.tr("Чтение проверки…"), "saving": self.tr("Сохранение проверки…"),
            "saved": self.tr("Проверка сохранена в JSON. Исходное изображение в файл не включено."),
            "exporting": self.tr("Подготовка пакета для выбранной платформы…"),
            "exported": self.tr("Пакет подготовлен. Откройте его в Code или в папке и выполните шаги README.md."),
            "error": self.tr("Операция не выполнена: %1").replace("%1", self._error),
        }
        text = messages.get(self._status, messages["ready"])
        if self._stale and self._status == "saved":
            text += " " + messages["stale"]
        self.status.setText(text)

    def retranslate_ui(self):
        self.intro.setText(self.tr("До сварки · экспериментальная 2D-подготовка\nПрямой видимый зазор, камера неподвижна. Результат требует проверки человека. Единицы — пиксели; калибровка и управление роботом не подключены."))
        self.preview.setAccessibleName(self.tr("Предпросмотр области и направлений кандидатов"))
        self.capture.setText(self.tr("Взять кадр"))
        self.run.setText(self.tr("Найти зазор"))
        self.stop.setText(self.tr("Стоп"))
        self.settings_group.setTitle(self.tr("Область и параметры поиска"))
        for label, text in zip(self.roi_labels, (self.tr("X области"), self.tr("Y области"),
                                               self.tr("Ширина области"), self.tr("Высота области"))):
            label.setText(text)
            label.buddy().setAccessibleName(text)
        for label, text in zip(self.parameter_labels, (self.tr("Минимальный зазор, px"),
                                                      self.tr("Максимальный зазор, px"), self.tr("Контраст, 0–255"))):
            label.setText(text)
            label.buddy().setAccessibleName(text)
        self.candidate_label.setText(self.tr("Кандидаты стыка"))
        self.candidates.setAccessibleName(self.tr("Кандидаты стыка"))
        for label, text in zip(self.endpoint_labels, (self.tr("Начало X, px"), self.tr("Начало Y, px"),
                                                    self.tr("Конец X, px"), self.tr("Конец Y, px"))):
            label.setText(text)
            label.buddy().setAccessibleName(text)
        self.manual.setText(self.tr("Добавить вручную"))
        self.reverse.setText(self.tr("Сменить направление"))
        self.accept.setText(self.tr("Принять"))
        self.reject.setText(self.tr("Отклонить"))
        self.open_button.setText(self.tr("Открыть JSON…"))
        self.save_button.setText(self.tr("Сохранить JSON…"))
        self.folder_button.setText(self.tr("Открыть папку результата"))
        self.open_action.setText(self.tr("Открыть проверку сварного стыка…"))
        self.save_action.setText(self.tr("Сохранить проверку сварного стыка…"))
        self._populate(self.candidates.currentRow())

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
