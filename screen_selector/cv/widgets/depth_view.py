from __future__ import annotations

"""Read-only inspection of a numeric depth result."""

from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vision.depth import DepthMap, colourize_depth, export_depth

from .result_image_view import ResultImageView


class DepthMapDialog(QDialog):
    """Display one detached depth snapshot without modifying its numeric values."""

    def __init__(self, payload: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        source = DepthMap.from_payload(payload)
        # A result may be replaced or reused by the caller while this dialog is open.
        self._depth = DepthMap(
            np.array(source.values, copy=True),
            np.array(source.valid_mask, copy=True),
            source.semantics,
            source.units,
            dict(source.provenance),
        )
        self._depth.values.setflags(write=False)
        self._depth.valid_mask.setflags(write=False)
        valid_values = self._depth.values[self._depth.valid_mask]
        self._auto_min = float(np.min(valid_values)) if valid_values.size else 0.0
        self._auto_max = float(np.max(valid_values)) if valid_values.size else 1.0

        self.setObjectName("depthMapDialog")
        self.resize(720, 560)
        self.setMinimumSize(380, 360)

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.palette_label = QLabel(self)
        self.palette_combo = QComboBox(self)
        self.palette_combo.setObjectName("depthPaletteCombo")
        for key in ("turbo", "viridis", "gray"):
            self.palette_combo.addItem("", key)
        controls.addWidget(self.palette_label)
        controls.addWidget(self.palette_combo)
        controls.addStretch(1)
        self.auto_range = QCheckBox(self)
        self.auto_range.setObjectName("depthAutoRangeCheck")
        self.auto_range.setChecked(True)
        controls.addWidget(self.auto_range)
        layout.addLayout(controls)

        range_form = QFormLayout()
        self.minimum_label = QLabel(self)
        self.minimum_spin = self._make_range_spin("depthMinimumSpin", self._auto_min)
        self.maximum_label = QLabel(self)
        self.maximum_spin = self._make_range_spin("depthMaximumSpin", self._auto_max)
        range_form.addRow(self.minimum_label, self.minimum_spin)
        range_form.addRow(self.maximum_label, self.maximum_spin)
        layout.addLayout(range_form)

        self.origin_label = QLabel(self)
        self.origin_label.setObjectName("depthOriginLabel")
        self.origin_label.setWordWrap(True)
        layout.addWidget(self.origin_label)

        self.image_view = ResultImageView(self)
        self.image_view.setObjectName("depthImageView")
        layout.addWidget(self.image_view, 1)

        self.legend_swatch = QLabel(self)
        self.legend_swatch.setObjectName("depthLegendSwatch")
        self.legend_swatch.setFixedHeight(12)
        self.legend_swatch.setScaledContents(True)
        layout.addWidget(self.legend_swatch)
        self.legend_label = QLabel(self)
        self.legend_label.setObjectName("depthLegendLabel")
        self.legend_label.setWordWrap(True)
        layout.addWidget(self.legend_label)
        self.pixel_label = QLabel(self)
        self.pixel_label.setObjectName("depthPixelLabel")
        layout.addWidget(self.pixel_label)

        footer = QHBoxLayout()
        self.export_button = QPushButton(self)
        self.export_button.setObjectName("depthExportButton")
        footer.addWidget(self.export_button)
        footer.addStretch(1)
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.button_box.setObjectName("depthButtonBox")
        self.button_box.rejected.connect(self.reject)
        footer.addWidget(self.button_box)
        layout.addLayout(footer)

        self.palette_combo.currentIndexChanged.connect(self._update_image)
        self.auto_range.toggled.connect(self._range_mode_changed)
        self.minimum_spin.valueChanged.connect(self._update_image)
        self.maximum_spin.valueChanged.connect(self._update_image)
        self.image_view.pixel_hovered.connect(self._show_pixel)
        self.export_button.clicked.connect(self._export)
        self._range_mode_changed()
        self.retranslate_ui()

    def _make_range_spin(self, name: str, value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox(self)
        spin.setObjectName(name)
        spin.setDecimals(6)
        spin.setRange(-1e30, 1e30)
        spin.setValue(value)
        return spin

    def _range_mode_changed(self) -> None:
        fixed = not self.auto_range.isChecked()
        self.minimum_spin.setEnabled(fixed)
        self.maximum_spin.setEnabled(fixed)
        self._update_image()

    def _display_range(self) -> tuple[float, float]:
        if self.auto_range.isChecked():
            return self._auto_min, self._auto_max
        return self.minimum_spin.value(), self.maximum_spin.value()

    def _update_image(self) -> None:
        minimum, maximum = self._display_range()
        if minimum > maximum:
            self.legend_label.setText(self.tr("Минимум должен быть не больше максимума"))
            return
        palette = self.palette_combo.currentData() or "turbo"
        bgr = np.ascontiguousarray(
            colourize_depth(self._depth, palette=palette, minimum=minimum, maximum=maximum)
        )
        rgb = np.ascontiguousarray(bgr[:, :, ::-1])
        height, width = rgb.shape[:2]
        image = QImage(rgb.data, width, height, rgb.strides[0], QImage.Format.Format_RGB888)
        self.image_view.set_image(image.copy())

        # The legend uses the same renderer as the image, on numeric samples.
        ramp = np.linspace(minimum, maximum, 256, dtype=np.float32)[None, :]
        if self._depth.semantics == "metric_depth":
            ramp = np.maximum(ramp, np.finfo(np.float32).tiny)
        else:
            ramp = np.maximum(ramp, 0.0)
        sample = DepthMap(
            ramp, np.ones_like(ramp, dtype=bool), self._depth.semantics,
            self._depth.units, {},
        )
        swatch_bgr = colourize_depth(sample, palette=palette, minimum=minimum, maximum=maximum)
        swatch_rgb = np.ascontiguousarray(swatch_bgr[:, :, ::-1])
        swatch = QImage(swatch_rgb.data, 256, 1, swatch_rgb.strides[0], QImage.Format.Format_RGB888)
        self.legend_swatch.setPixmap(QPixmap.fromImage(swatch.copy()))
        self._update_legend()

    def _update_legend(self) -> None:
        minimum, maximum = self._display_range()
        if minimum > maximum:
            return
        invalid = self._depth.valid_mask.size - int(np.count_nonzero(self._depth.valid_mask))
        if self._depth.semantics == "relative_inverse_depth":
            meaning = self.tr("Относительная обратная глубина · больше = ближе")
        else:
            meaning = self.tr("Метрическая глубина")
        self.legend_label.setText(
            self.tr("{meaning} · диапазон {minimum:g}–{maximum:g} {units} · недопустимых пикселей: {invalid}").format(
                meaning=meaning,
                minimum=minimum,
                maximum=maximum,
                units=self._units_text(),
                invalid=invalid,
            )
        )

    def _show_pixel(self, pixel: object) -> None:
        if pixel is None:
            self.pixel_label.setText(self.tr("Пиксель: —"))
            return
        x, y = pixel[:2]
        if not self._depth.valid_mask[y, x]:
            self.pixel_label.setText(self.tr("Пиксель ({x}, {y}): недопустим").format(x=x, y=y))
            return
        value = float(self._depth.values[y, x])
        self.pixel_label.setText(
            self.tr("Пиксель ({x}, {y}): {value:g} {units}").format(
                x=x, y=y, value=value, units=self._units_text()
            )
        )

    def _units_text(self) -> str:
        if self._depth.units == "relative":
            return self.tr("относительные единицы")
        return self.tr("м")

    def _update_origin(self) -> None:
        provenance = self._depth.provenance
        if provenance.get("import_kind") == "depth_npz":
            origin = self.tr("Источник: импортированная карта глубины (NPZ).")
        elif provenance.get("source") == "imported_numeric":
            origin = self.tr("Источник: импортированная числовая карта глубины.")
        elif provenance.get("source") == "depth_anything_v2":
            origin = self.tr("Источник: предсказание модели Depth Anything V2.")
        else:
            origin = self.tr("Источник: числовая карта глубины (происхождение не указано).")
        details = []
        profile = provenance.get("profile")
        device = provenance.get("device")
        if isinstance(profile, str) and profile:
            details.append(self.tr("Профиль: {profile}").format(profile=profile[:64]))
        if isinstance(device, str) and device:
            details.append(self.tr("Устройство: {device}").format(device=device[:64]))
        self.origin_label.setText(" ".join((origin, *details)))

    def _export(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self, self.tr("Экспорт карты глубины"), "", self.tr("NumPy архив (*.npz)")
        )
        if not path:
            return
        if Path(path).suffix.lower() != ".npz":
            path += ".npz"
        try:
            export_depth(path, self._depth)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(
                self, self.tr("Ошибка экспорта"),
                self.tr("Не удалось сохранить карту глубины: {error}").format(error=exc),
            )

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Карта глубины"))
        self.palette_label.setText(self.tr("Палитра"))
        for index, key in enumerate(("turbo", "viridis", "gray")):
            self.palette_combo.setItemText(index, {
                "turbo": self.tr("Turbo"),
                "viridis": self.tr("Viridis"),
                "gray": self.tr("Серая"),
            }[key])
        self.auto_range.setText(self.tr("Авто диапазон"))
        self.minimum_label.setText(self.tr("Минимум"))
        self.maximum_label.setText(self.tr("Максимум"))
        self.export_button.setText(self.tr("Экспорт NPZ…"))
        self.button_box.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Закрыть"))
        self.image_view.setAccessibleName(self.tr("Цветная карта глубины"))
        self.legend_swatch.setAccessibleName(self.tr("Шкала цветов глубины"))
        self._update_origin()
        self._update_legend()
        self._show_pixel(None)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "legend_label"):
            self.retranslate_ui()
        super().changeEvent(event)
