"""Source-image edit operations: pixels, provenance and screen mapping."""

import numpy as np
import pytest

from screen_selector.selector.application.image_edit_session import (
    ImageEditOrigin,
    ImageEditSession,
)
from screen_selector.selector.domain.image_edit import (
    AutoContrast,
    ColorToAlpha,
    Crop,
    EditRect,
    Equalize,
    FillRect,
    Flatten,
    Flip,
    ImageEditError,
    ImageEditRecipe,
    Opacity,
    Pad,
    Pixelate,
    RegionAlpha,
    Resize,
    Rotate,
    Threshold,
    border_color,
    square_padding,
    trim_rect,
)


def rgba(height=4, width=6):
    image = np.zeros((height, width, 4), dtype=np.uint8)
    image[..., 0] = np.arange(width, dtype=np.uint8)[None, :] * 10
    image[..., 1] = np.arange(height, dtype=np.uint8)[:, None] * 20
    image[..., 3] = 255
    return image


def test_geometry_operations_move_pixels_exactly():
    image = rgba()
    cropped = Crop(EditRect(1, 2, 3, 2)).apply(image)
    assert cropped.shape == (2, 3, 4)
    assert np.array_equal(cropped, image[2:4, 1:4])
    rotated = Rotate(1).apply(image)
    assert rotated.shape == (6, 4, 4)
    # Clockwise: the bottom-left pixel becomes the top-left one.
    assert np.array_equal(rotated[0, 0], image[-1, 0])
    assert np.array_equal(Rotate(3).apply(rotated), image)
    assert np.array_equal(Flip("horizontal").apply(image)[:, 0], image[:, -1])
    assert np.array_equal(Flip("vertical").apply(image)[0], image[-1])
    padded = Pad(1, 2, 3, 4).apply(image)
    assert padded.shape == (4 + 6, 6 + 4, 4)
    assert padded[0, 0, 3] == 0
    assert np.array_equal(padded[2:6, 1:7], image)


def test_nearest_resize_keeps_ui_pixels_and_smooth_resize_respects_alpha():
    image = np.zeros((2, 2, 4), dtype=np.uint8)
    image[0, 0] = (255, 0, 0, 255)
    doubled = Resize(200, "nearest").apply(image)
    assert doubled.shape == (4, 4, 4)
    assert np.array_equal(doubled[:2, :2], np.broadcast_to(image[0, 0], (2, 2, 4)))
    # Transparent pixels hide a colour that must not bleed into the visible one.
    image[0, 1] = (0, 255, 0, 0)
    smooth = Resize(50, "smooth").apply(image)
    assert smooth.shape == (1, 1, 4)
    assert smooth[0, 0, 0] > 200 and smooth[0, 0, 1] < 10


def test_alpha_operations():
    image = rgba()
    assert Opacity(50).apply(image)[0, 0, 3] == 128
    keyed = ColorToAlpha(tuple(int(v) for v in image[1, 2, :3]), 0).apply(image)
    assert keyed[1, 2, 3] == 0 and keyed[0, 0, 3] == 255
    outside = RegionAlpha(EditRect(1, 1, 2, 2), keep="inside").apply(image)
    assert outside[0, 0, 3] == 0 and outside[1, 1, 3] == 255
    inside = RegionAlpha(EditRect(1, 1, 2, 2), keep="outside").apply(image)
    assert inside[0, 0, 3] == 255 and inside[1, 1, 3] == 0
    half = image.copy()
    half[..., :3] = 0
    half[..., 3] = 0
    flat = Flatten((255, 255, 255)).apply(half)
    assert np.all(flat == 255)


def test_tone_and_redaction_operations():
    image = rgba()
    binary = Threshold(60).apply(image)
    assert set(np.unique(binary[..., :3]).tolist()) <= {0, 255}
    assert np.array_equal(binary[..., 3], image[..., 3])
    stretched = AutoContrast(0).apply(image)
    assert stretched[..., :3].min() == 0 and stretched[..., :3].max() == 255
    assert Equalize(adaptive=False).apply(image).shape == image.shape
    block = Pixelate(EditRect(0, 0, 4, 4), block=2).apply(image)
    cell = image[0:2, 0:2].reshape(-1, 4).mean(axis=0)
    assert np.array_equal(block[0, 0], np.rint(cell).astype(np.uint8))
    assert np.array_equal(block[1, 1], block[0, 0])
    # Edge blocks average their own pixels only.
    edge = Pixelate(EditRect(0, 0, 5, 1), block=2).apply(image)
    assert np.array_equal(edge[0, 4], image[0, 4])
    filled = FillRect(EditRect(0, 0, 2, 2), (1, 2, 3, 255)).apply(image)
    assert tuple(filled[1, 1]) == (1, 2, 3, 255) and tuple(filled[2, 2]) == tuple(image[2, 2])


def test_recipe_round_trip_translation_and_validation():
    recipe = ImageEditRecipe((Crop(EditRect(5, 6, 10, 10)), Pad(2, 3, 0, 0), Opacity(80)))
    restored = ImageEditRecipe.from_list(recipe.to_list())
    assert restored == recipe
    assert recipe.translation() == (3, 3)
    assert recipe.appended(Rotate(2)).translation() is None
    with pytest.raises(ImageEditError):
        Rotate(4)
    with pytest.raises(ImageEditError):
        Opacity(True)
    with pytest.raises(ImageEditError):
        ImageEditRecipe.from_list([{"kind": "unknown"}])
    with pytest.raises(ImageEditError):
        Crop(EditRect(50, 50, 2, 2)).apply(rgba())
    with pytest.raises(ImageEditError):
        Resize(800).apply(np.zeros((1, 5000, 4), dtype=np.uint8))


def test_trim_border_and_square_helpers():
    image = np.zeros((10, 12, 4), dtype=np.uint8)
    image[..., :3] = 200
    image[..., 3] = 255
    image[3:6, 4:9, :3] = 10
    assert trim_rect(image) == EditRect(4, 3, 5, 3)
    assert border_color(image) == (200, 200, 200)
    transparent = np.zeros_like(image)
    transparent[2:4, 2:3] = (1, 2, 3, 255)
    assert trim_rect(transparent) == EditRect(2, 2, 1, 2)
    assert trim_rect(np.full_like(image, 255)) is None
    assert square_padding(10, 4) == (0, 3, 0, 3)


def origin(**context):
    return ImageEditOrigin(
        source_revision=4, project_generation=2, source_ref="asset@1",
        frame_ref="asset@1:0", source_image_sha256="a" * 64, width=6, height=4,
        capture_context={
            "capture_origin": {"x": 100, "y": 50},
            "logical_window_rect": {"x": 90, "y": 40, "w": 10, "h": 10},
            "source_image_hash": "a" * 64,
            "preview_timeline_context": {"frame_index": 0},
            "device_pixel_ratio": 1.0,
            **context,
        },
    )


def test_session_history_pending_and_rect_lifecycle():
    image = rgba()
    session = ImageEditSession(image, origin())
    image[...] = 0  # the draft owns detached pixels
    assert session.original[0, 1, 0] == 10
    session.set_rect(EditRect(1, 1, 10, 10))
    assert session.rect == EditRect(1, 1, 5, 3)
    session.set_pending(Opacity(10))
    assert session.preview()[0, 0, 3] == 26 and session.working[0, 0, 3] == 255
    assert session.confirm_pending() and len(session.recipe) == 1
    session.apply(Crop(session.rect))
    assert session.size() == (5, 3) and session.rect is None
    assert session.undo() and session.size() == (6, 4)
    assert session.redo() and session.size() == (5, 3)
    session.undo()
    session.apply(Flip("vertical"))
    assert not session.can_redo
    assert session.reset() and not session.modified
    with pytest.raises(ImageEditError):
        session.apply(Crop(EditRect(40, 40, 1, 1)))
    assert not session.modified


def test_derived_context_keeps_exact_screen_mapping_only_for_translation():
    session = ImageEditSession(rgba(), origin())
    session.apply(Crop(EditRect(2, 1, 3, 2)))
    context = session.derived_capture_context()
    assert context["capture_origin"] == {"x": 102, "y": 51}
    assert context["raw_size_px"] == {"w": 3, "h": 2}
    assert context["logical_window_rect"] == {"x": 90, "y": 40, "w": 10, "h": 10}
    for stale in ("source_image_hash", "preview_timeline_context"):
        assert stale not in context
    edit = context["image_edit"]
    assert edit["derived_from"]["frame_ref"] == "asset@1:0"
    assert edit["operations"] == [{"kind": "crop", "rect": {"x": 2, "y": 1, "w": 3, "h": 2}}]
    assert edit["screen_translation"] == [2, 1]

    session.apply(Rotate(1))
    rotated = session.derived_capture_context()
    assert rotated["screen_mapping"] == "unavailable"
    assert "capture_origin" not in rotated and "logical_window_rect" not in rotated

    # An image that already lost its mapping cannot regain it by cropping.
    again = ImageEditSession(rgba(), origin(screen_mapping="unavailable"))
    again.apply(Crop(EditRect(0, 0, 2, 2)))
    assert "capture_origin" not in again.derived_capture_context()
