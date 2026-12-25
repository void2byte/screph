from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import cv2
import pytest
from PySide6.QtCore import QEvent, QPoint, QRectF, Qt
from PySide6.QtWidgets import QApplication, QDialog, QDoubleSpinBox, QSpinBox, QStyle, QStyleOptionSlider

from screen_selector.cv.lighting import LightingDialog
from screen_selector.cv.lighting import controller as preview_module
from vision.cv_algorithms.lighting import LIGHTING_DEFAULTS, analyze_lighting, apply_lighting


def _fixture(width=1200, height=750):
    x = np.linspace(15, 195, width, dtype=np.uint8)
    y = np.linspace(0, 45, height, dtype=np.uint8)[:, None]
    gray = x[None, :] + y
    image = np.stack((gray, np.maximum(gray, 35), np.minimum(gray + 10, 245)), axis=2)
    for row, label in enumerate(('Lighting workbench', 'Small text and edges', '0123456789 ABCDEF')):
        cv2.putText(image, label, (60, 100 + 85 * row), cv2.FONT_HERSHEY_SIMPLEX,
                    1.2, (35, 35, 35), 2, cv2.LINE_AA)
    for index, color in enumerate(((55, 55, 185), (65, 155, 65), (185, 85, 55), (180, 180, 180))):
        cv2.rectangle(image, (60 + 150 * index, 390), (160 + 150 * index, 490), color, -1)
    for index in range(20):
        cv2.line(image, (60 + 9 * index, 550), (60 + 9 * index, 650), (50, 50, 50), 1)
    return image


def _shown(qtbot, params=None, **kwargs):
    dialog = LightingDialog(_fixture(), params or {}, source_label='ROI 1200×750', **kwargs)
    qtbot.addWidget(dialog)
    dialog.resize(1100, 700)
    dialog.show()
    qtbot.waitExposed(dialog)
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled(), timeout=5000)
    return dialog


def _spin(dialog, key):
    return dialog.findChild(QSpinBox, 'lighting_' + key) or dialog.findChild(QDoubleSpinBox, 'lighting_' + key)


def test_manual_draft_cancel_and_undo_are_isolated(qtbot):
    params = dict(LIGHTING_DEFAULTS)
    dialog = _shown(qtbot, params)
    _spin(dialog, 'brightness').setValue(24)
    assert not dialog.accept_button.isEnabled()
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    qtbot.mouseClick(dialog.undo_button, Qt.MouseButton.LeftButton)
    assert dialog.get_params()['brightness'] == 0
    qtbot.mouseClick(dialog.redo_button, Qt.MouseButton.LeftButton)
    assert dialog.get_params()['brightness'] == 24
    qtbot.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert params == LIGHTING_DEFAULTS
    assert dialog.controller._closed


def test_one_slider_drag_is_one_undo_and_actual_size_explains_hidpi(qtbot):
    dialog = _shown(qtbot)
    slider = dialog._rows['brightness'][1]
    dialog.tools_scroll.ensureWidgetVisible(slider)
    qtbot.waitUntil(lambda: slider.visibleRegion().contains(slider.rect().center()))
    option = QStyleOptionSlider()
    slider.initStyleOption(option)
    handle = slider.style().subControlRect(QStyle.ComplexControl.CC_Slider, option,
                                          QStyle.SubControl.SC_SliderHandle, slider)
    start = handle.center()
    changes = []
    slider.valueChanged.connect(changes.append)
    qtbot.mousePress(slider, Qt.MouseButton.LeftButton, pos=start)
    for offset in (12, 24, 36):
        qtbot.mouseMove(slider, QPoint(start.x() + offset, start.y()))
    qtbot.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=QPoint(start.x() + 36, start.y()))
    assert len(changes) >= 2
    final = dialog.get_params()['brightness']
    assert final > 0
    assert len(dialog._undo) == 1
    qtbot.mouseClick(dialog.undo_button, Qt.MouseButton.LeftButton)
    assert dialog.get_params()['brightness'] == 0
    assert not dialog.undo_button.isEnabled()
    qtbot.mouseClick(dialog.redo_button, Qt.MouseButton.LeftButton)
    assert dialog.get_params()['brightness'] == final
    qtbot.keyClick(slider, Qt.Key.Key_Right)
    assert len(dialog._undo) == 2
    assert 'логическую единицу Qt' in dialog.actual_button.toolTip()
    assert 'HiDPI' in dialog.actual_button.accessibleDescription()


def test_accept_validates_source_only_at_final_accept(qtbot):
    checks = []
    dialog = _shown(qtbot, validate_context=lambda: checks.append('accept') or True)
    _spin(dialog, 'gamma').setValue(.75)
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    assert checks == []
    qtbot.mouseClick(dialog.accept_button, Qt.MouseButton.LeftButton)
    assert checks == ['accept']
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.get_params()['gamma'] == .75


def test_stale_source_and_invalid_levels_cannot_accept(qtbot):
    dialog = _shown(qtbot, validate_context=lambda: False)
    _spin(dialog, 'black_point').setValue(180)
    _spin(dialog, 'white_point').setValue(150)
    assert not dialog.accept_button.isEnabled()
    dialog.accept()
    assert dialog.isVisible()
    assert 'выше' in dialog.status_label.text()
    _spin(dialog, 'white_point').setValue(220)
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    qtbot.mouseClick(dialog.accept_button, Qt.MouseButton.LeftButton)
    assert dialog.isVisible()
    assert not dialog.accept_button.isEnabled()
    assert 'изменились' in dialog.status_label.text()


def test_preview_changes_preserve_real_pixel_zoom_and_pan(qtbot):
    dialog = _shown(qtbot)
    qtbot.mouseClick(dialog.actual_button, Qt.MouseButton.LeftButton)
    view = dialog.image_view
    view.zoom_by(1.3)
    view.centerOn(810, 420)
    transform = view.transform()
    center = view.mapToScene(view.viewport().rect().center())
    _spin(dialog, 'brightness').setValue(15)
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    assert view.image.size().width() == 1200
    assert view.transform() == transform
    assert view.mapToScene(view.viewport().rect().center()) == center
    dialog.mode_box.setCurrentIndex(2)
    assert view.transform() == transform
    assert view.mapToScene(view.viewport().rect().center()) == center


def test_full_view_marks_selection_and_roi_view_recomputes_the_exact_crop(qtbot):
    rectangle = (75, 65, 320, 240)
    dialog = _shown(qtbot, {'clahe_strength': .7}, selection_rect=rectangle)
    original = _fixture()
    full_result = dialog._result_image.copy()
    params = dialog.get_params()
    assert not dialog.selection_button.isChecked()
    assert dialog.image_view.selection_rect == QRectF(*rectangle)
    np.testing.assert_array_equal(dialog._image, original)
    assert dialog._original_stats == analyze_lighting(original)
    qtbot.mouseClick(dialog.clipping_box, Qt.MouseButton.LeftButton)

    qtbot.mouseClick(dialog.selection_button, Qt.MouseButton.LeftButton)
    assert not dialog.accept_button.isEnabled()
    assert dialog.image_view._clipping_item is None
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    crop = original[65:305, 75:395]
    expected, _ = apply_lighting(crop, **params)
    np.testing.assert_array_equal(dialog._image, crop)
    np.testing.assert_array_equal(dialog._result_image, expected)
    # CLAHE depends on the processed image: a full-frame crop is not its result.
    assert not np.array_equal(full_result[65:305, 75:395], expected)
    assert dialog._original_stats == analyze_lighting(crop)
    assert dialog.image_view.selection_rect is None
    assert dialog.image_view._clipping_item is not None
    assert dialog.get_params() == params
    assert not dialog._undo and not dialog._redo
    assert dialog.selection_button.text() == 'Показать полное изображение'
    dialog._pixel_hovered((10, 20))
    assert '(85, 85)' in dialog.pixel_label.text()

    qtbot.mouseClick(dialog.selection_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    np.testing.assert_array_equal(dialog._image, original)
    np.testing.assert_array_equal(dialog._result_image, full_result)
    assert dialog.image_view.selection_rect == QRectF(*rectangle)
    assert dialog.get_params() == params
    assert not dialog._undo and not dialog._redo
    assert dialog._original_stats == analyze_lighting(original)


def test_no_selection_still_opens_full_view_with_crop_button_disabled(qtbot):
    dialog = _shown(qtbot)
    assert not dialog.selection_button.isEnabled()
    assert not dialog.selection_button.isChecked()
    assert dialog.image_view.selection_rect is None
    assert dialog._image.shape == (750, 1200, 3)


def test_switching_to_roi_discards_an_inflight_full_frame_preview(qtbot, monkeypatch):
    dialog = _shown(qtbot, selection_rect=(75, 65, 320, 240))
    entered, release = threading.Event(), threading.Event()
    original_apply = preview_module.apply_lighting
    published = []

    def slow(image, **params):
        if image.shape[:2] == (750, 1200):
            entered.set()
            assert release.wait(3)
        return original_apply(image, **params)

    monkeypatch.setattr(preview_module, 'apply_lighting', slow)
    dialog.controller.ready.connect(lambda value: published.append(value['image'].shape))
    _spin(dialog, 'brightness').setValue(10)
    qtbot.waitUntil(entered.is_set)
    qtbot.mouseClick(dialog.selection_button, Qt.MouseButton.LeftButton)
    release.set()
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled(), timeout=5000)
    assert published == [(240, 320, 3)]
    assert dialog.get_params()['brightness'] == 10
    assert dialog._original_stats == analyze_lighting(_fixture()[65:305, 75:395])


def test_latest_draft_wins_even_before_debounce_dispatch(qtbot, monkeypatch):
    dialog = _shown(qtbot)
    entered, release = threading.Event(), threading.Event()
    original_apply = preview_module.apply_lighting
    calls, published = [], []

    def slow(image, **params):
        calls.append(params['brightness'])
        if params['brightness'] == 10:
            entered.set()
            assert release.wait(3)
        return original_apply(image, **params)

    monkeypatch.setattr(preview_module, 'apply_lighting', slow)
    dialog.controller.ready.connect(lambda value: published.append(value['params']['brightness']))
    _spin(dialog, 'brightness').setValue(10)
    qtbot.waitUntil(entered.is_set)
    _spin(dialog, 'brightness').setValue(20)
    _spin(dialog, 'brightness').setValue(30)
    release.set()
    assert not dialog.accept_button.isEnabled()
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled(), timeout=5000)
    assert calls == [10, 30]
    assert published == [30]
    assert dialog.get_params()['brightness'] == 30


def test_close_during_preview_is_nonblocking_and_drains_owned_job(qtbot, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original_apply = preview_module.apply_lighting

    def slow(image, **params):
        entered.set()
        assert release.wait(3)
        return original_apply(image, **params)

    monkeypatch.setattr(preview_module, 'apply_lighting', slow)
    dialog = LightingDialog(_fixture(), {})
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(entered.is_set)
    published = []
    dialog.controller.ready.connect(published.append)
    started = time.monotonic()
    dialog.close()
    assert time.monotonic() - started < .3
    assert dialog.controller._closed
    release.set()
    qtbot.waitUntil(lambda: dialog.controller.jobs.cleanup_complete, timeout=5000)
    assert published == []
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_auto_replaces_tone_draft_and_can_be_undone(qtbot):
    dialog = _shown(qtbot, {'brightness': 35, 'contrast': 2.0, 'gamma': 1.4})
    before = dialog.get_params()
    qtbot.mouseClick(dialog.levels_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    after = dialog.get_params()
    assert after['brightness'] == 0
    assert after['contrast'] == 1
    assert after['gamma'] == 1
    assert after['black_point'] > 0
    assert after['white_point'] < 255
    assert 'черновик' in dialog.recommendation_label.text()
    qtbot.mouseClick(dialog.undo_button, Qt.MouseButton.LeftButton)
    assert dialog.get_params() == before


def test_failed_preview_cannot_accept_and_new_draft_can_recover(qtbot, monkeypatch):
    dialog = _shown(qtbot)
    original_apply = preview_module.apply_lighting

    def fail(image, **params):
        raise RuntimeError('deterministic preview failure')

    monkeypatch.setattr(preview_module, 'apply_lighting', fail)
    _spin(dialog, 'gamma').setValue(.9)
    qtbot.waitUntil(lambda: dialog._status_kind == 'failed')
    assert not dialog.accept_button.isEnabled()
    dialog.accept()
    assert dialog.isVisible()
    monkeypatch.setattr(preview_module, 'apply_lighting', original_apply)
    _spin(dialog, 'gamma').setValue(.8)
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    assert dialog.get_params()['gamma'] == .8


def test_clipping_overlay_is_display_only_and_escape_exits_fullscreen_first(qtbot):
    dialog = _shown(qtbot)
    params = dialog.get_params()
    pixels = dialog._result_image.copy()
    qtbot.mouseClick(dialog.clipping_box, Qt.MouseButton.LeftButton)
    assert dialog.image_view._clipping_item is not None
    assert dialog.get_params() == params
    np.testing.assert_array_equal(dialog._result_image, pixels)
    qtbot.keyClick(dialog, Qt.Key.Key_F11)
    qtbot.waitUntil(dialog.isFullScreen)
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not dialog.isFullScreen())
    assert dialog.isVisible()
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_adaptive_layout_and_language_change_screenshot(qtbot):
    dialog = _shown(qtbot)
    assert dialog.size().width() <= 1100
    assert dialog.size().height() <= 700
    assert dialog.image_view.viewport().width() >= 240
    assert dialog.tools_scroll.verticalScrollBar().maximum() > 0
    for key, (_label, _slider, spin, *_rest) in dialog._rows.items():
        assert spin.height() >= spin.minimumSizeHint().height(), (
            key, spin.geometry(), spin.minimumSizeHint(), spin.parentWidget().geometry())
    assert dialog.accept_button.isVisible()
    assert dialog.accept_button.geometry().height() > 0
    assert _spin(dialog, 'brightness').accessibleName()
    assert dialog.histogram.accessibleName()
    before = dialog.get_params()
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.get_params() == before
    assert dialog.accept_button.text() == 'Применить параметры'
    dialog.tools_scroll.verticalScrollBar().setValue(dialog.tools_scroll.verticalScrollBar().maximum())
    assert dialog.undo_button.isVisible()
    dialog.tools_scroll.verticalScrollBar().setValue(0)
    _spin(dialog, 'brightness').setValue(12)
    qtbot.waitUntil(lambda: dialog.accept_button.isEnabled())
    qtbot.waitUntil(lambda: dialog.stats_label.grid.itemAtPosition(1, 2).widget().isVisible())
    path = Path('.tmp/lighting-workbench.png')
    path.parent.mkdir(exist_ok=True)
    assert dialog.grab().save(str(path))


@pytest.mark.parametrize('theme_mode', ['light', 'dark'])
def test_fullscreen_numeric_controls_keep_their_readable_height(qtbot, qapp, theme_mode):
    from types import SimpleNamespace
    from gui.theme import apply_global_theme
    previous = qapp.style().objectName(), qapp.palette(), qapp.styleSheet()
    try:
        apply_global_theme(qapp, SimpleNamespace(get_setting=lambda *args: theme_mode))
        dialog = LightingDialog(_fixture(), {})
        qtbot.addWidget(dialog)
        dialog.showFullScreen()
        qtbot.waitUntil(dialog.isFullScreen)
        qtbot.waitUntil(lambda: dialog.accept_button.isEnabled(), timeout=5000)
        for key, (_label, _slider, spin, *_rest) in dialog._rows.items():
            assert spin.height() >= max(spin.minimumSizeHint().height(), spin.fontMetrics().height()), (
                key, spin.geometry(), spin.minimumSizeHint(), spin.parentWidget().geometry())
        dialog.close()
    finally:
        qapp.setStyle(previous[0])
        qapp.setPalette(previous[1])
        qapp.setStyleSheet(previous[2])


@pytest.mark.parametrize('image', [np.zeros((2, 2), np.float32), np.zeros((2, 2), np.uint16),
                                  np.zeros((2, 2, 4), np.uint8), np.zeros((0, 2), np.uint8)])
def test_unsupported_input_fails_explicitly(qtbot, image):
    with pytest.raises(ValueError, match='uint8'):
        LightingDialog(image, {})
