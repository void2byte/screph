import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QLabel

from screen_selector.cv.panel.segmentation import (
    _build_preview_output_items, refresh_selected_outputs_bar,
)
from screen_selector.cv.panel.selected_outputs_bar import SelectedOutputsBar


_APP = QApplication.instance() or QApplication([])


def test_build_preview_output_items_creates_individual_output_thumbnails():
    roi = np.zeros((14, 18, 3), dtype=np.uint8)
    roi[:, :, 1] = 200
    mask = np.zeros((14, 18), dtype=np.uint8)
    mask[2:12, 4:15] = 255

    panel = SimpleNamespace(
        last_roi=roi,
        last_mask=mask,
        preview=QLabel(),
    )

    items = _build_preview_output_items(panel, ("binary", "grayscale", "cutout"))

    assert [item["mode"] for item in items] == ["binary", "grayscale", "cutout"]
    assert all(isinstance(item["preview_qimg"], QImage) for item in items)
    assert all(not item["preview_qimg"].isNull() for item in items)


def test_auto_tune_package_exports_panel_callbacks():
    from screen_selector.cv.auto_tune import (
        on_delegate_algo_toggled,
        update_auto_tune_button_label,
    )

    assert callable(on_delegate_algo_toggled)
    assert callable(update_auto_tune_button_label)


def test_selected_output_bar_refreshes_images_and_clears_inapplicable_method(qtbot):
    bar = SelectedOutputsBar()
    qtbot.addWidget(bar)
    editor = SimpleNamespace(
        set_mode=lambda _mode: None,
        has_param=lambda _name: True,
        get_params=lambda: {"output_mode": ["binary", "cutout"]},
    )
    roi = np.full((12, 16, 3), 180, dtype=np.uint8)
    mask = np.zeros((12, 16), dtype=np.uint8)
    mask[2:8, 3:9] = 255
    panel = SimpleNamespace(
        method_params_editor=editor, preview_outputs_bar=bar,
        last_roi=roi, last_mask=mask, preview=None,
    )
    refresh_selected_outputs_bar(panel, mode="Threshold")
    assert [item["mode"] for item in bar._outputs] == ["binary", "cutout"]
    assert bar._outputs[0]["preview_qimg"].pixelColor(4, 3).red() == 255
    assert bar._outputs[1]["preview_qimg"].pixelColor(0, 0).alpha() == 0
    panel.last_mask = np.full_like(mask, 255)
    refresh_selected_outputs_bar(panel, mode="Threshold", params={"output_mode": ["binary"]})
    assert len(bar._outputs) == 1
    assert bar._outputs[0]["preview_qimg"].pixelColor(0, 0).red() == 255
    editor.has_param = lambda _name: False
    refresh_selected_outputs_bar(panel, mode="Text / OCR")
    assert bar._outputs == []
    assert bar.isHidden()


def test_selected_output_bar_grows_only_when_there_is_an_image(qtbot):
    bar = SelectedOutputsBar()
    qtbot.addWidget(bar)
    bar.set_output_modes(["binary", "cutout"])
    bar.show()
    _APP.processEvents()
    empty_height = bar.minimumSizeHint().height()
    image = QImage(128, 128, QImage.Format.Format_RGB32)
    image.fill(0)
    bar.set_preview_outputs([{"mode": "binary", "preview_qimg": image}])
    _APP.processEvents()
    assert bar.minimumSizeHint().height() > empty_height + 60
    bar.set_output_modes(["binary"])
    _APP.processEvents()
    assert bar.minimumSizeHint().height() <= empty_height
