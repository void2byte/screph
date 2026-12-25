r"""Interactive dev window for tuning selector pixel-grid line styles.

Run from the project root:

    .\.venv\Scripts\python.exe `
        tools\screen_selector\pixel_grid_tuning_window.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QPointF, QRectF, Signal  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.ui.canvas.rendering import (pixel_grid_renderer as grid_renderer)

PixelGridLineStyle = grid_renderer.PixelGridLineStyle
PixelGridRenderer = grid_renderer.PixelGridRenderer
PixelGridStyle = grid_renderer.PixelGridStyle


class ColorButton(QPushButton):
    color_changed = Signal(QColor)

    def __init__(self, title: str, color: QColor) -> None:
        super().__init__(title)
        self._title = title
        self._color = QColor(color)
        self.clicked.connect(self._choose_color)
        self._refresh()

    def color(self) -> QColor:
        return QColor(self._color)

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self._refresh()
        self.color_changed.emit(QColor(self._color))

    def _choose_color(self) -> None:
        color = QColorDialog.getColor(
            self._color,
            self,
            self._title,
            QColorDialog.ColorDialogOption.ShowAlphaChannel,
        )
        if color.isValid():
            self.set_color(color)

    def _refresh(self) -> None:
        color = self._color
        self.setText(color.name(QColor.NameFormat.HexArgb))
        self.setStyleSheet(
            "QPushButton {"
            f"background-color: rgba({color.red()}, {color.green()}, "
            f"{color.blue()}, {color.alpha()});"
            "}"
        )


class LineStyleEditor(QGroupBox):
    changed = Signal()

    def __init__(self, title: str, style: PixelGridLineStyle) -> None:
        super().__init__(title)
        self._length = QDoubleSpinBox()
        self._length.setRange(0.05, 100.0)
        self._length.setDecimals(3)
        self._length.setSingleStep(0.25)
        self._length.setSuffix(" %")

        self._width = QDoubleSpinBox()
        self._width.setRange(0.25, 16.0)
        self._width.setDecimals(2)
        self._width.setSingleStep(0.25)

        self._dark_color = ColorButton(self.tr("Цвет тёмной черты"), style.dark_color)
        self._light_color = ColorButton(
            self.tr("Цвет светлой черты"),
            style.light_color,
        )

        self._dark_alpha = QSpinBox()
        self._dark_alpha.setRange(0, 255)

        self._light_alpha = QSpinBox()
        self._light_alpha.setRange(0, 255)

        layout = QFormLayout(self)
        layout.addRow(self.tr("Длина от расстояния блока"), self._length)
        layout.addRow(self.tr("Ширина линии, px"), self._width)
        layout.addRow(self.tr("Тёмная черта"), self._dark_color)
        layout.addRow(self.tr("Контраст тёмной"), self._dark_alpha)
        layout.addRow(self.tr("Светлая черта"), self._light_color)
        layout.addRow(self.tr("Контраст светлой"), self._light_alpha)

        self.set_style(style)
        self._length.valueChanged.connect(self.changed)
        self._width.valueChanged.connect(self.changed)
        self._dark_alpha.valueChanged.connect(self._sync_dark_alpha)
        self._light_alpha.valueChanged.connect(self._sync_light_alpha)
        self._dark_color.color_changed.connect(self.changed)
        self._light_color.color_changed.connect(self.changed)

    def set_style(self, style: PixelGridLineStyle) -> None:
        self._length.setValue(style.dash_length_block_fraction * 100.0)
        self._width.setValue(style.width_device_px)
        self._dark_color.set_color(style.dark_color)
        self._light_color.set_color(style.light_color)
        self._dark_alpha.setValue(style.dark_color.alpha())
        self._light_alpha.setValue(style.light_color.alpha())

    def style(self) -> PixelGridLineStyle:
        dark = self._dark_color.color()
        dark.setAlpha(self._dark_alpha.value())
        light = self._light_color.color()
        light.setAlpha(self._light_alpha.value())
        return PixelGridLineStyle(
            dash_length_block_fraction=self._length.value() / 100.0,
            width_device_px=self._width.value(),
            dark_color=dark,
            light_color=light,
        )

    def _sync_dark_alpha(self, alpha: int) -> None:
        color = self._dark_color.color()
        color.setAlpha(alpha)
        self._dark_color.set_color(color)
        self.changed.emit()

    def _sync_light_alpha(self, alpha: int) -> None:
        color = self._light_color.color()
        color.setAlpha(alpha)
        self._light_color.set_color(color)
        self.changed.emit()


class PixelGridPreview(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._style = PixelGridStyle.default()
        self._scale = 16.0
        self._mode = "mixed"
        self.setMinimumSize(820, 560)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

    def set_style(self, style: PixelGridStyle) -> None:
        self._style = style
        self.update()

    def set_scale(self, scale: float) -> None:
        self._scale = scale
        self.update()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(34, 34, 34))
        image = self._make_source_image(40, 28)
        target = QRectF(
            16.0,
            16.0,
            image.width() * self._scale,
            image.height() * self._scale,
        )

        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawImage(target, image)

        renderer = PixelGridRenderer(style=self._style)
        renderer.draw_screen_grid(
            painter,
            visible_rect=QRectF(self.rect()).intersected(target),
            grid_origin=QPointF(target.left(), target.top()),
            cell_width=self._scale,
            cell_height=self._scale,
        )
        painter.end()

    def _make_source_image(self, width: int, height: int) -> QImage:
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        for y in range(height):
            for x in range(width):
                image.setPixelColor(x, y, self._pixel_color(x, y, width))
        return image

    def _pixel_color(self, x: int, y: int, width: int) -> QColor:
        if self._mode == "dark":
            return QColor(0, 0, 0)
        if self._mode == "light":
            return QColor(255, 255, 255)
        if self._mode == "checker":
            value = 32 if (x + y) % 2 else 224
            return QColor(value, value, value)

        quarter = width / 4.0
        if x < quarter:
            return QColor(0, 0, 0)
        if x < quarter * 2:
            return QColor(255, 255, 255)
        if x < quarter * 3:
            value = int((x - quarter * 2) / quarter * 255)
            return QColor(value, value, value)
        return QColor(
            (x * 37 + y * 17) % 256,
            (x * 11 + y * 53) % 256,
            (x * 71 + y * 7) % 256,
        )


class PixelGridTuningWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(self.tr("Настройка пиксельной сетки"))
        self.resize(1280, 760)

        self._preview = PixelGridPreview()
        default_style = PixelGridStyle.default()
        self._minor = LineStyleEditor(
            self.tr("Обычные линии каждого пикселя"),
            default_style.minor,
        )
        self._mid = LineStyleEditor(
            self.tr("Линии через каждые 5 пикселей"),
            default_style.mid,
        )
        self._major = LineStyleEditor(
            self.tr("Линии через каждые 10 пикселей"),
            default_style.major,
        )
        self._scale = QDoubleSpinBox()
        self._scale.setRange(4.0, 60.0)
        self._scale.setDecimals(1)
        self._scale.setSingleStep(1.0)
        self._scale.setValue(16.0)

        self._mode = QComboBox()
        self._mode.addItem(self.tr("Смешанный фон"), "mixed")
        self._mode.addItem(self.tr("Чёрный фон"), "dark")
        self._mode.addItem(self.tr("Белый фон"), "light")
        self._mode.addItem(self.tr("Шахматный фон"), "checker")

        self._json = QTextEdit()
        self._json.setReadOnly(True)
        self._json.setMinimumHeight(190)

        controls = QWidget()
        controls_layout = QVBoxLayout(controls)
        controls_layout.addWidget(self._global_group())
        controls_layout.addWidget(self._minor)
        controls_layout.addWidget(self._mid)
        controls_layout.addWidget(self._major)
        controls_layout.addWidget(QLabel(self.tr("Текущий стиль JSON")))
        controls_layout.addWidget(self._json)
        controls_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(controls)
        scroll.setMinimumWidth(430)

        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.addWidget(scroll)
        root_layout.addWidget(self._preview, 1)
        self.setCentralWidget(root)

        self._minor.changed.connect(self._apply)
        self._mid.changed.connect(self._apply)
        self._major.changed.connect(self._apply)
        self._scale.valueChanged.connect(self._apply)
        self._mode.currentIndexChanged.connect(self._apply)
        self._apply()

    def _global_group(self) -> QGroupBox:
        group = QGroupBox(self.tr("Предпросмотр"))
        layout = QFormLayout(group)
        layout.addRow(self.tr("Масштаб, px на пиксель"), self._scale)
        layout.addRow(self.tr("Тестовое изображение"), self._mode)

        buttons = QWidget()
        buttons_layout = QHBoxLayout(buttons)
        buttons_layout.setContentsMargins(0, 0, 0, 0)

        copy_button = QPushButton(self.tr("Копировать JSON"))
        copy_button.clicked.connect(self._copy_json)
        reset_button = QPushButton(self.tr("Сбросить настройки"))
        reset_button.clicked.connect(self._reset_defaults)

        buttons_layout.addWidget(copy_button)
        buttons_layout.addWidget(reset_button)
        layout.addRow(buttons)
        return group

    def _current_style(self) -> PixelGridStyle:
        return PixelGridStyle(
            minor=self._minor.style(),
            mid=self._mid.style(),
            major=self._major.style(),
        )

    def _apply(self) -> None:
        style = self._current_style()
        self._preview.set_style(style)
        self._preview.set_scale(self._scale.value())
        self._preview.set_mode(self._mode.currentData())
        self._json.setPlainText(self._style_to_json(style))

    def _copy_json(self) -> None:
        QApplication.clipboard().setText(self._json.toPlainText())

    def _reset_defaults(self) -> None:
        style = PixelGridStyle.default()
        self._minor.set_style(style.minor)
        self._mid.set_style(style.mid)
        self._major.set_style(style.major)
        self._scale.setValue(16.0)
        self._mode.setCurrentIndex(0)
        self._apply()

    def _style_to_json(self, style: PixelGridStyle) -> str:
        payload = {
            "minor": self._line_style_to_dict(style.minor),
            "mid": self._line_style_to_dict(style.mid),
            "major": self._line_style_to_dict(style.major),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @staticmethod
    def _line_style_to_dict(
        style: PixelGridLineStyle,
    ) -> dict[str, float | str]:
        return {
            "dash_length_block_fraction": style.dash_length_block_fraction,
            "width_device_px": style.width_device_px,
            "dark_color": style.dark_color.name(QColor.NameFormat.HexArgb),
            "light_color": style.light_color.name(QColor.NameFormat.HexArgb),
        }


def main() -> int:
    app = QApplication(sys.argv)
    window = PixelGridTuningWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
