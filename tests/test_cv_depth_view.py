from __future__ import annotations

import numpy as np
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox

from screen_selector.cv.widgets.depth_view import DepthMapDialog
from vision.depth import DepthMap


def _payload() -> dict:
    return DepthMap(
        np.array([[0.1, 0.5, 0.9], [0.2, 0.0, 0.8]], dtype=np.float32),
        np.array([[True, True, True], [True, False, True]]),
        "relative_inverse_depth",
        "relative",
        {"source": "depth_anything_v2", "profile": "relative_small", "device": "cpu"},
    ).to_payload()


def _dialog(qtbot) -> DepthMapDialog:
    dialog = DepthMapDialog(_payload())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog


def _hover(dialog: DepthMapDialog, x: int, y: int) -> None:
    dialog.image_view.actual_size()
    view = dialog.image_view
    position = view.mapFromScene(QPointF(x + 0.2, y + 0.2))
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(position),
        QPointF(view.viewport().mapToGlobal(position)),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view.viewport(), event)


def test_depth_palette_and_range_only_change_preview(qtbot):
    dialog = _dialog(qtbot)
    original = dialog._depth.values.copy()
    original_mask = dialog._depth.valid_mask.copy()
    first = dialog.image_view.image
    assert first is not None
    assert "больше = ближе" in dialog.legend_label.text()
    assert "недопустимых пикселей: 1" in dialog.legend_label.text()
    assert "относительные единицы" in dialog.legend_label.text()
    assert "предсказание модели" in dialog.origin_label.text()
    assert "relative_small" in dialog.origin_label.text()
    assert "cpu" in dialog.origin_label.text()

    dialog.palette_combo.setCurrentIndex(dialog.palette_combo.findData("viridis"))
    second = dialog.image_view.image
    assert second is not None
    assert first.pixelColor(2, 0) != second.pixelColor(2, 0)
    dialog.auto_range.setChecked(False)
    dialog.minimum_spin.setValue(0.25)
    dialog.maximum_spin.setValue(0.75)
    assert "0.25–0.75" in dialog.legend_label.text()
    assert np.array_equal(dialog._depth.values, original)
    assert np.array_equal(dialog._depth.valid_mask, original_mask)
    assert dialog._depth.values.flags.writeable is False


def test_depth_hover_reports_numeric_and_invalid_pixels(qtbot):
    dialog = _dialog(qtbot)
    _hover(dialog, 1, 0)
    assert "(1, 0)" in dialog.pixel_label.text()
    assert "0.5" in dialog.pixel_label.text()
    _hover(dialog, 1, 1)
    assert dialog.pixel_label.text() == "Пиксель (1, 1): недопустим"
    dialog.reject()
    assert not dialog.isVisible()


def test_depth_export_preserves_raw_values_and_mask(qtbot, monkeypatch, tmp_path):
    dialog = _dialog(qtbot)
    destination = tmp_path / "depth-export"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(destination), "")
    )
    dialog.palette_combo.setCurrentIndex(dialog.palette_combo.findData("gray"))
    dialog.auto_range.setChecked(False)
    dialog.minimum_spin.setValue(0.3)
    dialog.maximum_spin.setValue(0.6)
    dialog.export_button.click()

    with np.load(destination.with_suffix(".npz"), allow_pickle=False) as data:
        assert np.array_equal(data["values"], dialog._depth.values)
        assert np.array_equal(data["valid_mask"], dialog._depth.valid_mask)
    assert dialog.findChild(QLabel, "depthLegendLabel") is dialog.legend_label


def test_depth_export_failure_is_reported(qtbot, monkeypatch, tmp_path):
    dialog = _dialog(qtbot)
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName",
        lambda *args, **kwargs: (str(tmp_path / "unwritable.npz"), ""),
    )
    def fail_export(*args):
        raise OSError("disk full")

    messages = []
    monkeypatch.setattr("screen_selector.cv.widgets.depth_view.export_depth", fail_export)
    monkeypatch.setattr(
        QMessageBox, "critical",
        lambda _parent, title, message: messages.append((title, message)),
    )
    dialog.export_button.click()
    assert len(messages) == 1
    assert "disk full" in messages[0][1]


def test_all_invalid_metric_depth_still_opens(qtbot):
    depth = DepthMap(
        np.zeros((2, 2), dtype=np.float32),
        np.zeros((2, 2), dtype=bool),
        "metric_depth", "m", {},
    )
    dialog = DepthMapDialog(depth.to_payload())
    qtbot.addWidget(dialog)
    assert dialog.image_view.image is not None
    assert "недопустимых пикселей: 4" in dialog.legend_label.text()


def test_import_origin_and_compact_layout(qtbot):
    depth = DepthMap(
        np.array([[1.0, 2.0]], dtype=np.float32),
        np.ones((1, 2), dtype=bool),
        "metric_depth", "m", {"source": "imported_numeric", "source_format": "npy"},
    )
    dialog = DepthMapDialog(depth.to_payload())
    qtbot.addWidget(dialog)
    dialog.resize(480, 480)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert "импортированная числовая карта" in dialog.origin_label.text()
    assert "Профиль" not in dialog.origin_label.text()
    assert " 1–2 м " in dialog.legend_label.text()
    assert dialog.minimumSizeHint().width() <= 480
    assert dialog.minimumSizeHint().height() <= 480
    assert dialog.image_view.height() >= dialog.image_view.minimumSizeHint().height()
    assert dialog.export_button.geometry().bottom() <= dialog.height()
