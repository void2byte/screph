from types import SimpleNamespace as NS
from hashlib import sha256

import numpy as np
import pytest
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel

from application_test_lab.guided_tour.mask_focus import (
    _current_mask_preview,
    _mask_tile,
    _tile_preview,
)
from screen_selector.selector.ui.info_panel.views.image_series_widget import (
    ImageSeriesWidget,
)


def test_mask_focus_matches_the_persisted_mask_tile_for_the_current_run(qtbot, tmp_path):
    image_path = tmp_path / "accepted-mask.png"
    image = QImage(3, 2, QImage.Format.Format_Grayscale8)
    image.fill(255)
    assert image.save(str(image_path), "PNG")

    series = ImageSeriesWidget()
    qtbot.addWidget(series)
    series.update_list(
        [
            {
                "entry_ref": {},
                "outputs": [
                    {"kind": "preview", "cv_run_id": "old", "image_path": str(image_path)},
                    {"kind": "mask", "cv_run_id": "accepted", "image_path": str(image_path)},
                ],
            }
        ]
    )
    series.show()
    qtbot.waitExposed(series)

    selector = NS(info_panel_widget=NS(image_series=series))
    tile = _mask_tile(selector, "accepted")
    assert tile is not None
    assert _tile_preview(tile) is not None
    assert _mask_tile(selector, "old") is None


def test_mask_focus_requires_a_rendered_nonempty_cv_mask(qtbot):
    preview = QLabel()
    qtbot.addWidget(preview)
    image = QImage(3, 2, QImage.Format.Format_Grayscale8)
    image.fill(255)
    preview.setPixmap(QPixmap.fromImage(image))
    mask = np.full((2, 3), 255, dtype=np.uint8)
    panel = NS(
        preview=preview,
        last_mask=mask,
        current_result_receipt=lambda: NS(
            method_id="Edges",
            mask_digest=sha256(mask.tobytes()).hexdigest(),
        ),
    )

    assert _current_mask_preview(panel) is preview

    panel.current_result_receipt = lambda: NS(method_id="Edges", mask_digest="stale")
    with pytest.raises(RuntimeError, match="текущей принятой маске"):
        _current_mask_preview(panel)
