from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QRect

from screen_selector.cv.results import exporters


@pytest.mark.parametrize("filled", [False, True])
@pytest.mark.parametrize("cancel", [False, True])
def test_svg_export_freezes_result_and_style_before_modal_dialog(monkeypatch, filled, cancel):
    contour = np.array([[[1, 2]], [[3, 4]], [[5, 6]]], dtype=np.int32)
    original = contour.copy()
    style = {"stroke": 2, "r": 10, "g": 20, "b": 30, "alpha": 128}
    value = lambda key: SimpleNamespace(value=lambda: style[key])
    panel = SimpleNamespace(
        _selection_context_status="current", last_contours=[contour],
        last_roi_rect=QRect(7, 9, 10, 10), stroke_width=value("stroke"),
        color_r=value("r"), color_g=value("g"), color_b=value("b"),
        alpha_slider=value("alpha"),
    )
    base_size = [100, 80]
    base = SimpleNamespace(width=lambda: base_size[0], height=lambda: base_size[1])
    calls = []

    def dialog(*_args):
        # Model a direct callback or nested modal event loop replacing the source
        # and mutating the old contour array in place while the dialog is open.
        contour[:] = 99
        panel.last_contours = [np.zeros_like(contour)]
        panel.last_roi_rect = QRect(70, 90, 20, 20)
        panel._selection_context_status = "stale"
        style.update(stroke=8, r=255, g=255, b=255, alpha=0)
        base_size[:] = [200, 160]
        return ("", "") if cancel else ("synthetic.svg", "SVG")

    monkeypatch.setattr(exporters, "real_source_pixmap", lambda *_args, **_kwargs: base)
    monkeypatch.setattr(exporters.QFileDialog, "getSaveFileName", dialog)
    monkeypatch.setattr(exporters, "write_contours_svg", lambda *args, **kw: calls.append((args, kw)))
    monkeypatch.setattr(exporters, "write_filled_svg", lambda *args, **kw: calls.append((args, kw)))
    (exporters.export_mask_svg if filled else exporters.export_svg)(panel)
    if cancel:
        assert calls == []
        return
    (args, kwargs), = calls
    assert np.array_equal(args[0][0], original)
    assert args[1:5] == (7, 9, 100, 80)
    if filled:
        assert kwargs == {"fill_color": "#0a141e", "fill_opacity": 128 / 255}
    else:
        assert kwargs == {"stroke_width": 2}
