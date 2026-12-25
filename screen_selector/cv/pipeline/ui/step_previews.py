"""Shared, selection-driven result inspector for chain and graph editors."""

from __future__ import annotations

import json

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QSizePolicy, QSplitter, QToolButton, QVBoxLayout, QWidget,
)

from ui_common.combobox import clear_standard_combo_items

from ...widgets.result_image_view import ResultImageView
from ..registry import get_step_title
from .step_result_model import ResultMaterial, StepResult, collect_step_results
from .contour_measurements import ContourMeasurementsWidget, contour_measurements


class StepPreviewsPanel(QWidget):
    stage_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("CVStepResults")
        self.stages: tuple[StepResult, ...] = ()
        self._requested_stage_id: str | None = None
        self._stale = False
        self._material_stage_id = None
        self._supplementary_details = ""
        self._inspection_preview = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        self.title = QLabel(self)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        root.addWidget(self.title)
        self.run_label = QLabel(self)
        self.run_label.setWordWrap(True)
        root.addWidget(self.run_label)

        navigation = QHBoxLayout()
        self.previous_button = QToolButton(self)
        self.previous_button.setObjectName("CVResultPreviousStep")
        self.previous_button.setText("‹")
        self.stage_box = self._combo("CVResultStage")
        self.next_button = QToolButton(self)
        self.next_button.setObjectName("CVResultNextStep")
        self.next_button.setText("›")
        navigation.addWidget(self.previous_button)
        navigation.addWidget(self.stage_box, 1)
        navigation.addWidget(self.next_button)
        root.addLayout(navigation)
        self.metadata_label = QLabel(self)
        self.metadata_label.setWordWrap(True)
        self.metadata_label.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.metadata_label)

        self.material_box = self._combo("CVResultMaterial")
        toolbar = QHBoxLayout()
        toolbar.setSpacing(4)
        self.fit_button = QPushButton(self)
        self.fit_button.setObjectName("CVResultFit")
        self.actual_size_button = QPushButton("100%", self)
        self.actual_size_button.setObjectName("CVResultActualSize")
        self.zoom_out_button = QToolButton(self)
        self.zoom_out_button.setText("−")
        self.zoom_out_button.setObjectName("CVResultZoomOut")
        self.zoom_in_button = QToolButton(self)
        self.zoom_in_button.setText("+")
        self.zoom_in_button.setObjectName("CVResultZoomIn")
        self.zoom_label = QLabel(self)
        self.compare_check = QCheckBox(self)
        self.compare_check.setObjectName("CVResultCompare")
        for control in (self.fit_button, self.actual_size_button, self.zoom_out_button,
                        self.zoom_in_button, self.zoom_label):
            toolbar.addWidget(control)
        toolbar.addStretch(1)
        root.addLayout(toolbar)

        root.addWidget(self.compare_check)
        self.comparison_box = self._combo("CVResultReference")
        self.comparison_hint = QLabel(self)
        self.comparison_hint.setWordWrap(True)
        self.image_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.image_splitter.setChildrenCollapsible(False)
        self.primary_pane = QWidget(self.image_splitter)
        primary_layout = QVBoxLayout(self.primary_pane)
        primary_layout.setContentsMargins(0, 0, 0, 0)
        primary_layout.setSpacing(4)
        primary_layout.addWidget(self.material_box)
        self.image_view = ResultImageView(self.primary_pane)
        self.image_view.setObjectName("CVResultImage")
        primary_layout.addWidget(self.image_view, 1)
        self.image_info = QLabel(self.primary_pane)
        self.image_info.setWordWrap(True)
        primary_layout.addWidget(self.image_info)
        self.reference_pane = QWidget(self.image_splitter)
        reference_layout = QVBoxLayout(self.reference_pane)
        reference_layout.setContentsMargins(0, 0, 0, 0)
        reference_layout.setSpacing(4)
        reference_layout.addWidget(self.comparison_box)
        self.reference_view = ResultImageView(self.reference_pane)
        self.reference_view.setObjectName("CVResultReferenceImage")
        reference_layout.addWidget(self.reference_view, 1)
        self.reference_info = QLabel(self.reference_pane)
        self.reference_info.setWordWrap(True)
        reference_layout.addWidget(self.reference_info)
        self.image_splitter.addWidget(self.primary_pane)
        self.image_splitter.addWidget(self.reference_pane)
        self.result_splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.result_splitter.setObjectName("CVResultImageAndMeasurements")
        self.result_splitter.setChildrenCollapsible(False)
        self.result_splitter.addWidget(self.image_splitter)
        self.contour_measurements = ContourMeasurementsWidget(self.result_splitter)
        self.result_splitter.addWidget(self.contour_measurements)
        self.result_splitter.setStretchFactor(0, 3)
        self.result_splitter.setStretchFactor(1, 2)
        self._image_minimum_height = self.image_view.minimumHeight()
        root.addWidget(self.result_splitter, 1)
        root.addWidget(self.comparison_hint)
        self.pixel_label = QLabel(self)
        self.pixel_label.setTextFormat(Qt.TextFormat.PlainText)
        self.pixel_label.setWordWrap(True)
        root.addWidget(self.pixel_label)
        self.empty_label = QLabel(self)
        self.empty_label.setObjectName("CVStepPreviewsEmptyState")
        self.empty_label.setWordWrap(True)
        root.addWidget(self.empty_label)

        self.details_button = QToolButton(self)
        self.details_button.setObjectName("CVResultDetailsToggle")
        self.details_button.setCheckable(True)
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        root.addWidget(self.details_button)
        self.details = QPlainTextEdit(self)
        self.details.setObjectName("CVResultDetails")
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(self.details.fontMetrics().lineSpacing() * 4)
        root.addWidget(self.details)
        self.stage_box.currentIndexChanged.connect(self._stage_changed)
        self.material_box.currentIndexChanged.connect(self._material_changed)
        self.previous_button.clicked.connect(lambda: self.stage_box.setCurrentIndex(self.stage_box.currentIndex() - 1))
        self.next_button.clicked.connect(lambda: self.stage_box.setCurrentIndex(self.stage_box.currentIndex() + 1))
        self.compare_check.toggled.connect(self._refresh_comparison)
        self.comparison_box.currentIndexChanged.connect(self._refresh_comparison)
        self.fit_button.clicked.connect(self._fit_images)
        self.actual_size_button.clicked.connect(self._actual_size_images)
        self.zoom_in_button.clicked.connect(lambda: self.image_view.zoom_by(1.25))
        self.zoom_out_button.clicked.connect(lambda: self.image_view.zoom_by(0.8))
        self.image_view.zoom_changed.connect(lambda zoom: self.zoom_label.setText(f"{zoom * 100:.0f}%"))
        self.image_view.pixel_hovered.connect(self._show_pixel)
        self.details_button.toggled.connect(self._toggle_details)
        self.retranslate_ui()
        self.clear()
        # Both orientations share a useful single-pane minimum. The two-pane
        # layout must not prevent the resize event that switches to vertical.
        self.setMinimumWidth(max(navigation.minimumSize().width(), toolbar.minimumSize().width(),
                                 self.image_view.minimumSizeHint().width()))

    def _combo(self, name: str) -> QComboBox:
        combo = QComboBox(self)
        combo.setObjectName(name)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(16)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        combo.setProperty("screph_allow_expanding_width", True)
        combo.setStyleSheet(
            # Qt adds the combo frame to a stylesheet max-width. Keep the
            # resulting QWidget limit legal while overriding the global 300px.
            "QComboBox { max-width: 16777213px; "
            "qproperty-sizeAdjustPolicy: AdjustToMinimumContentsLengthWithIcon; "
            "qproperty-minimumContentsLength: 16; }"
        )
        return combo

    @staticmethod
    def _find_data(combo: QComboBox, value: object) -> int:
        # Structured Python item data are not compared by value by every Qt build.
        return next((index for index in range(combo.count()) if combo.itemData(index) == value), -1)

    @property
    def selected_stage_id(self) -> str:
        index = self.stage_box.currentIndex()
        return self.stages[index].stage_id if 0 <= index < len(self.stages) else ""

    def set_trace(self, trace: object, *, publication=None) -> None:
        self.result_publication = publication
        self.stages = collect_step_results(trace)
        self._stale = False
        self._rebuild_choices()

    def clear(self) -> None:
        self._requested_stage_id = None
        self.set_trace([])

    def mark_stale(self, stale: bool = True) -> None:
        self._stale = bool(stale)
        self._refresh_run_label()

    def select_stage(self, stage_id: str, *, emit: bool = False) -> None:
        self._requested_stage_id = str(stage_id or "")
        index = next((i for i, stage in enumerate(self.stages) if stage.stage_id == stage_id), -1)
        if index == self.stage_box.currentIndex():
            return
        with QSignalBlocker(self.stage_box):
            self.stage_box.setCurrentIndex(index)
        self._stage_changed(index, emit=emit)

    def _stage_title(self, stage: StepResult) -> str:
        return stage.title or get_step_title(stage.stage_type) or stage.stage_type or self.tr("Шаг")

    def _material_title(self, material: ResultMaterial) -> str:
        if material.direction == "preview":
            return self.tr("Предпросмотр шага")
        pattern = self.tr("Выход · {port}") if material.direction == "output" else self.tr("Вход · {port}")
        label = material.label
        if material.port_key and material.port_key != label:
            label = f"{label} ({material.port_key})"
        text = pattern.format(port=label)
        return f"{text} · {material.kind}" if material.kind else text

    def _rebuild_choices(self) -> None:
        with QSignalBlocker(self.stage_box):
            clear_standard_combo_items(self.stage_box)
            for index, stage in enumerate(self.stages):
                title = self._stage_title(stage)
                self.stage_box.addItem(f"{index + 1:02d} · {title}", stage.stage_id)
                self.stage_box.setItemData(index, title, Qt.ItemDataRole.ToolTipRole)
            if self._requested_stage_id is not None:
                self.stage_box.setCurrentIndex(self.stage_box.findData(self._requested_stage_id))
        self._stage_changed(self.stage_box.currentIndex(), emit=False)
        self._refresh_run_label()

    def _refresh_run_label(self) -> None:
        if not self.stages:
            text = self.tr("Запустите схему — здесь появятся результаты её шагов.")
        elif self._stale:
            text = self.tr("Схема изменена. Показан предыдущий запуск; запустите обработку заново.")
        else:
            text = self.tr("Последний запуск · шагов: {count}").format(count=len(self.stages))
        self.run_label.setText(text)

    def _stage_changed(self, index: int, *, emit: bool = True) -> None:
        stage = self.stages[index] if 0 <= index < len(self.stages) else None
        old_material = self.material_box.currentData()
        with QSignalBlocker(self.material_box):
            clear_standard_combo_items(self.material_box)
            if stage is not None:
                for material in stage.materials:
                    self.material_box.addItem(self._material_title(material), material.identity)
                selected = self._find_data(self.material_box, old_material)
                if self._material_stage_id != stage.stage_id:
                    selected = next((i for i, material in enumerate(stage.materials)
                        if material.available and material.direction == "output"
                        and contour_measurements(material.table) is not None), selected)
                self.material_box.setCurrentIndex(max(0, selected))
        self._material_stage_id = stage.stage_id if stage is not None else None
        self.previous_button.setEnabled(index > 0)
        self.next_button.setEnabled(0 <= index < len(self.stages) - 1)
        self.stage_box.setEnabled(bool(self.stages))
        self.material_box.setEnabled(stage is not None)
        self.metadata_label.setText(self._stage_metadata(stage) if stage else "")
        self.metadata_label.setVisible(bool(self.metadata_label.text()))
        self._material_changed()
        if emit and stage is not None:
            self._requested_stage_id = stage.stage_id
            if stage.stage_id:
                self.stage_selected.emit(stage.stage_id)

    def _stage_metadata(self, stage: StepResult) -> str:
        statuses = {
            "ok": self.tr("Готово"), "executed": self.tr("Готово"),
            "error": self.tr("Ошибка"), "failed": self.tr("Ошибка"),
            "skipped": self.tr("Пропущен"), "inactive": self.tr("Не выполнялся"),
            "disabled": self.tr("Отключён"), "cancelled": self.tr("Отменён"),
        }
        parts = [statuses.get(stage.status, stage.status)] if stage.status else []
        if stage.elapsed_ms is not None:
            parts.append(self.tr("{value} мс").format(value=stage.elapsed_ms))
        if stage.coverage is not None:
            try:
                parts.append(self.tr("Маска: {value:.1f}%").format(value=float(stage.coverage) * 100))
            except (TypeError, ValueError):
                pass
        if stage.warnings:
            parts.append(self.tr("Предупреждений: {count}").format(count=len(stage.warnings)))
        if stage.reason:
            parts.append(stage.reason)
        return " · ".join(parts)

    def _current_material(self) -> ResultMaterial | None:
        stage_index, material_index = self.stage_box.currentIndex(), self.material_box.currentIndex()
        if 0 <= stage_index < len(self.stages):
            materials = self.stages[stage_index].materials
            if 0 <= material_index < len(materials):
                return materials[material_index]
        return None

    def _material_changed(self, *_args) -> None:
        self._inspection_preview = None
        material = self._current_material()
        image = material.image if material is not None and material.available else None
        message = self.tr("В этом запуске нет изображения для выбранных данных.") if material else (
            self.tr("Для выбранного шага нет результата в последнем запуске.") if self.stages
            else self.tr("Запустите обработку, чтобы изучить результат.")
        )
        self.image_view.set_image(image, empty_text=message)
        self.material_box.show()
        self.primary_pane.show()
        self.result_splitter.show()
        self.empty_label.setText(message)
        self.empty_label.setVisible(image is None)
        self.image_splitter.setVisible(material is not None)
        self.image_info.setText(self._image_description(material) if material else "")
        self.pixel_label.clear()
        for button in (self.fit_button, self.actual_size_button, self.zoom_in_button, self.zoom_out_button):
            button.setEnabled(image is not None)
        if image is None:
            self.zoom_label.clear()
        stage = self.stages[self.stage_box.currentIndex()] if material else None
        lines = [stage.reason, *stage.warnings, material.summary] if stage else []
        if material and not material.available:
            lines.append(self.tr("Эти данные не были получены в запуске."))
        self.contour_measurements.set_measurements(material.table if material and material.available else None)
        measured = self.contour_measurements.measurements is not None
        self.image_view.setMinimumHeight(max(self._image_minimum_height,
            self.image_view.minimumSizeHint().height()) if measured else self._image_minimum_height)
        self._layout_results()
        if material and material.table:
            lines.append(json.dumps(material.table, ensure_ascii=False, indent=2, default=str))
        lines.append(self._supplementary_details)
        self.details.setPlainText("\n".join(line for line in lines if line))
        self.details_button.setEnabled(bool(self.details.toPlainText()))
        with QSignalBlocker(self.details_button):
            self.details_button.setChecked(bool(self.details.toPlainText()) and (self.details_button.isChecked() or image is None))
        self._toggle_details(self.details_button.isChecked())
        self._choose_reference()
        self.compare_check.setEnabled(image is not None and self.comparison_box.currentIndex() >= 0)
        self._refresh_comparison()

    def set_inspection_preview(self, image: QImage | None) -> None:
        """Show a recorded port/row projection without changing trace or selection."""
        available = isinstance(image, QImage) and not image.isNull()
        self._inspection_preview = (QImage(image) if available else None,)
        self.image_view.set_image(image if available else None,
            empty_text=self.tr("Для выбранных данных нет предпросмотра."))
        self.result_splitter.show()
        self.image_splitter.show()
        self.primary_pane.show()
        self.material_box.hide()
        self.contour_measurements.set_measurements(None)
        self.image_info.setText(self.tr("Предпросмотр выбранных данных · {width} × {height} пикселей").format(
            width=image.width(), height=image.height()) if available else "")
        self.empty_label.setVisible(not available)
        self.empty_label.setText(self.tr("Для выбранных данных нет предпросмотра."))
        self.pixel_label.clear()
        for button in (self.fit_button, self.actual_size_button, self.zoom_in_button, self.zoom_out_button):
            button.setEnabled(available)
        if not available:
            self.zoom_label.clear()
        self.compare_check.setEnabled(False)
        self._refresh_comparison()
        self._layout_results()

    def set_supplementary_details(self, text: str) -> None:
        self._supplementary_details = text
        self._material_changed()

    def _layout_results(self) -> None:
        measured = self.contour_measurements.measurements is not None
        minimum_pair = (self.image_view.minimumSizeHint().width() * 2
                        + self.contour_measurements.minimumSizeHint().width()
                        + self.result_splitter.handleWidth())
        orientation = (Qt.Orientation.Horizontal if measured and self.width() >= minimum_pair
                       else Qt.Orientation.Vertical)
        if self.result_splitter.orientation() != orientation:
            self.result_splitter.setOrientation(orientation)
            self.result_splitter.setSizes([self.width() * 3 // 5, self.width() * 2 // 5])

    def _image_description(self, material: ResultMaterial) -> str:
        projection = material.projection
        if projection.get("kind") == "omitted_budget":
            return self.tr("Изображение не сохранено: достигнут лимит памяти истории.")
        image = material.image
        if image is None:
            return ""
        size = self.tr("{width} × {height} пикселей").format(width=image.width(), height=image.height())
        source = projection.get("source_size") or ()
        if projection.get("kind") == "thumbnail" and len(source) == 2:
            return self.tr("Миниатюра {size} · исходный размер {width} × {height}. 100% и координаты относятся к миниатюре.").format(size=size, width=source[0], height=source[1])
        return size

    def _choose_reference(self) -> None:
        current = self.stage_box.currentIndex()
        stage = self.stages[current] if 0 <= current < len(self.stages) else None
        material = self._current_material()
        current_identity = (stage.trace_key, material.identity) if stage and material else None
        previous_reference = self.comparison_box.currentData()
        with QSignalBlocker(self.comparison_box):
            clear_standard_combo_items(self.comparison_box)
            for index, candidate in enumerate(self.stages):
                title = self._stage_title(candidate)
                for result in candidate.materials:
                    identity = (candidate.trace_key, result.identity)
                    if result.image is not None and result.available and identity != current_identity:
                        self.comparison_box.addItem(
                            f"{index + 1:02d} · {title} / {self._material_title(result)}", identity,
                        )
            self.comparison_box.setCurrentIndex(self._find_data(self.comparison_box, previous_reference))
        if stage is None or self.comparison_box.currentIndex() >= 0:
            return
        candidates = [(stage.trace_key, m.identity) for m in stage.materials if m.direction == "input" and m.image is not None]
        if current > 0:
            before = self.stages[current - 1]
            candidates.extend((before.trace_key, m.identity) for m in before.materials if m.direction != "input" and m.image is not None)
        candidates.extend(self.comparison_box.itemData(i) for i in range(self.comparison_box.count()))
        for identity in candidates:
            if identity == current_identity:
                continue
            index = self._find_data(self.comparison_box, identity)
            if index >= 0:
                with QSignalBlocker(self.comparison_box):
                    self.comparison_box.setCurrentIndex(index)
                return
        with QSignalBlocker(self.comparison_box):
            self.comparison_box.setCurrentIndex(-1)

    def _refresh_comparison(self, *_args) -> None:
        visible = self.compare_check.isChecked() and self.compare_check.isEnabled()
        for widget in (self.reference_pane, self.comparison_hint):
            widget.setVisible(visible)
        identity = self.comparison_box.currentData()
        reference = next((m for s in self.stages for m in s.materials
                          if (s.trace_key, m.identity) == identity), None)
        self.reference_view.set_image(reference.image if visible and reference else None)
        self.reference_info.setText(self._image_description(reference) if visible and reference else "")
        self.comparison_hint.setText(self.tr("Масштаб и координаты каждого изображения независимы."))

    def _fit_images(self) -> None:
        self.image_view.fit_image()
        if self.compare_check.isChecked():
            self.reference_view.fit_image()

    def _actual_size_images(self) -> None:
        self.image_view.actual_size()
        if self.compare_check.isChecked():
            self.reference_view.actual_size()

    def _show_pixel(self, value) -> None:
        self.pixel_label.setText(self.tr("x {x} · y {y}    R {r}  G {g}  B {b}  A {a}").format(
            x=value[0], y=value[1], r=value[2], g=value[3], b=value[4], a=value[5],
        ) if value else "")

    def _toggle_details(self, checked: bool) -> None:
        visible = bool(checked and self.details.toPlainText())
        self.details.setVisible(visible)
        self.details_button.setArrowType(Qt.ArrowType.DownArrow if visible else Qt.ArrowType.RightArrow)

    def retranslate_ui(self) -> None:
        inspection = self._inspection_preview
        self.title.setText(self.tr("Результаты шагов"))
        self.fit_button.setText(self.tr("Вписать"))
        self.compare_check.setText(self.tr("Сравнить"))
        self.details_button.setText(self.tr("Данные и диагностика"))
        for widget, label in (
            (self.previous_button, self.tr("Предыдущий шаг")), (self.next_button, self.tr("Следующий шаг")),
            (self.stage_box, self.tr("Шаг последнего запуска")), (self.material_box, self.tr("Вход или выход шага")),
            (self.comparison_box, self.tr("Изображение для сравнения")),
            (self.zoom_in_button, self.tr("Увеличить")), (self.zoom_out_button, self.tr("Уменьшить")),
            (self.actual_size_button, self.tr("Один пиксель предпросмотра на пиксель экрана")),
        ):
            widget.setAccessibleName(label)
            widget.setToolTip(label)
        self.fit_button.setToolTip(self.tr("Вписать изображения в область просмотра (0)"))
        self.image_view.setToolTip(self.tr("Колесо — масштаб; перетаскивание — перемещение; 0 — вписать; 1 — 100%."))
        self._rebuild_choices()
        if inspection is not None:
            self.set_inspection_preview(inspection[0])

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "details"):
            self.retranslate_ui()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_results()
        minimum_pair = self.image_view.minimumSizeHint().width() * 2 + self.image_splitter.handleWidth()
        orientation = Qt.Orientation.Horizontal if self.image_splitter.width() >= minimum_pair else Qt.Orientation.Vertical
        if self.image_splitter.orientation() != orientation:
            self.image_splitter.setOrientation(orientation)
