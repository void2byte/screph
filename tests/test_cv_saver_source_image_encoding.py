from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from screen_selector.cv.results.cv_saver import (
    _panel_roi_png_bytes,
    _selection_context_payload,
)
from screen_selector.shared.selection_context import SelectionContextToken


def test_panel_roi_png_bytes_preserves_bgr_roi_colors(tmp_path):
    roi_bgr = __import__("numpy").zeros((2, 2, 3), dtype="uint8")
    roi_bgr[:, :] = (128, 237, 251)

    payload = _panel_roi_png_bytes(roi_bgr)
    target = Path(tmp_path) / "source_image.png"
    target.write_bytes(payload)

    with Image.open(target) as img:
        assert img.mode == "RGB"
        assert img.getpixel((0, 0)) == (251, 237, 128)


def test_cv_saver_rejects_stale_selection_context():
    panel = SimpleNamespace(
        _selection_context_status="stale",
        _selection_context_stale_reason="geometry_changed",
        current_selection_context_token=lambda: SelectionContextToken(
            element_id="area",
            geometry_revision=2,
        ),
    )

    with pytest.raises(RuntimeError, match="Re-run CV before saving"):
        _selection_context_payload(panel)


def test_cv_saver_serializes_current_selection_context():
    token = SelectionContextToken(element_id="area", geometry_revision=3)
    panel = SimpleNamespace(
        _selection_context_status="current",
        current_selection_context_token=lambda: token,
    )

    assert _selection_context_payload(panel) == token.to_dict()
