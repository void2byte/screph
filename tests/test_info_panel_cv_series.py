from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.results import cv_saver
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.panel.apply_handler import finalize_apply
from screen_selector.selector.domain.models import (
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import (
    InfoPanelController,
)


def test_add_current_view_to_series_runs_fresh_cv_capture():
    element = ScreenElement(
        x1=10,
        y1=20,
        x2=30,
        y2=40,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )
    apply_calls = []
    cv_panel = SimpleNamespace(
        apply=lambda **kwargs: apply_calls.append(kwargs),
    )

    class _SelectionManager:
        def get_element_by_id(self, element_id):
            return element if element_id == "1" else None

    controller = SimpleNamespace(
        current_selected_element_id="1",
        main_window=SimpleNamespace(cv_panel_widget=cv_panel),
        selection_manager=_SelectionManager(),
    )

    InfoPanelController.on_add_current_view_to_series(controller)

    assert apply_calls == [
        {
            "force_save": True,
            "show_warning_dialogs": True,
            "series_target_element_id": "1",
            "series_annotation": "1",
        }
    ]


def test_first_processed_view_replaces_initial_unprocessed_entry():
    initial_path = "session/initial_view_element_1.png"
    initial_entry = ImageAnnotationEntry(
        image_path=initial_path,
        annotation="0",
        cv_metadata={"series_entry_role": "initial_unprocessed"},
    )
    element = ScreenElement(
        x1=10,
        y1=20,
        x2=30,
        y2=40,
        id="1",
        name="Element",
        image_series=[initial_entry],
        properties={},
    )
    apply_calls = []
    cv_panel = SimpleNamespace(apply=lambda **kwargs: apply_calls.append(kwargs))
    controller = SimpleNamespace(
        current_selected_element_id="1",
        main_window=SimpleNamespace(cv_panel_widget=cv_panel),
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: element
            if element_id == "1"
            else None
        ),
    )

    InfoPanelController.on_add_current_view_to_series(controller)

    assert apply_calls == [
        {
            "force_save": True,
            "show_warning_dialogs": True,
            "series_target_element_id": "1",
            "series_annotation": "0",
            "series_replace_image_path": initial_path,
        }
    ]


def test_cv_result_is_not_added_when_provenance_bundle_write_fails(
    monkeypatch,
    tmp_path,
):
    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )
    preview = QImage(8, 6, QImage.Format.Format_RGB888)
    preview.fill(QColor(20, 90, 150))
    refreshed = []

    class _SelectionManager:
        selected_element_id = "1"

        def get_element_by_id(self, element_id):
            return element if element_id == "1" else None

    panel = SimpleNamespace(
        mw=SimpleNamespace(
            screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
            selection_manager=_SelectionManager(),
            info_panel_controller=SimpleNamespace(
                refresh_element_tree=lambda element_id: refreshed.append(element_id)
            ),
            mark_dirty=lambda: None,
        )
    )
    monkeypatch.setattr(
        cv_saver,
        "_persist_cv_bundle_for_panel",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        cv_saver,
        "_resolve_output_selection_state",
        lambda *_a, **_k: {"primary_output_kind": "cutout"},
    )
    monkeypatch.setattr(
        cv_saver,
        "register_region_from_image_file",
        lambda *_a, **_k: SimpleNamespace(region_id="region-1"),
    )

    entry = cv_saver.save_preview_to_results(
        panel,
        preview,
        target_element=element,
        select_element_id="1",
        annotation="1",
    )

    assert entry is None
    assert element.image_series == []
    assert refreshed == []


def test_cv_result_does_not_drop_structured_payload_through_image_fallback(
    monkeypatch,
    tmp_path,
):
    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )
    preview = QImage(8, 6, QImage.Format.Format_RGB888)
    panel = SimpleNamespace(
        last_detections=[{"id": "det-1"}],
        mw=SimpleNamespace(
            screenshot_manager=SimpleNamespace(
                session_data_path=str(tmp_path)
            ),
            selection_manager=SimpleNamespace(selected_element_id="1"),
        ),
    )
    monkeypatch.setattr(
        cv_saver,
        "_persist_cv_bundle_for_panel",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        cv_saver,
        "_resolve_output_selection_state",
        lambda *_a, **_k: {"primary_output_kind": "cutout"},
    )
    entry = cv_saver.save_preview_to_results(
        panel,
        preview,
        target_element=element,
        select_element_id="1",
    )

    assert entry is None
    assert element.image_series == []


def test_current_cv_result_uses_mask_when_runtime_preview_is_missing():
    mask = np.zeros((6, 8), dtype=np.uint8)
    mask[1:5, 2:7] = 255
    panel = SimpleNamespace(last_preview_qimg=None, last_mask=mask)

    preview = cv_saver.current_result_preview_qimage(panel)

    assert isinstance(preview, QImage)
    assert not preview.isNull()
    assert preview.size().width() == 8
    assert preview.size().height() == 6


def test_image_only_preview_keeps_exact_non_rectangular_roi_alpha():
    preview = QImage(5, 4, QImage.Format.Format_RGB888)
    preview.fill(QColor(20, 90, 150))
    roi = np.full((4, 5, 3), 200, dtype=np.uint8)
    roi_shape_mask = np.zeros((4, 5), dtype=np.uint8)
    roi_shape_mask[1:3, 1:4] = 255
    frame = CVFrame(image=roi.copy(), base_image=roi.copy())
    raster = cv_saver.CVPersistenceRaster(
        roi=roi, mask=None, shape_mask=roi_shape_mask, input_token={}, frame=frame,
    )

    clipped = cv_saver._preview_with_roi_shape_alpha(raster, preview)

    rgba = clipped.convertToFormat(QImage.Format.Format_RGBA8888)
    stride = rgba.bytesPerLine()
    pixels = np.frombuffer(
        rgba.bits(),
        dtype=np.uint8,
        count=stride * rgba.height(),
    ).reshape(rgba.height(), stride)[:, : rgba.width() * 4]
    alpha = pixels.reshape(rgba.height(), rgba.width(), 4)[:, :, 3]
    assert np.all(alpha[roi_shape_mask == 0] == 0)
    assert np.all(alpha[roi_shape_mask > 0] == 255)


@pytest.mark.parametrize("payload", [None, {"text": "4826"}, {"text": ""}, {"contours": []}])
def test_finalize_apply_saves_processed_result_as_new_series_entry(monkeypatch, payload):
    preview = QImage(8, 6, QImage.Format.Format_RGB888)
    preview.fill(QColor(20, 90, 150))
    if payload is not None:
        preview = None
    target_element = object()
    captured = {}

    class _SelectionManager:
        def get_element_by_id(self, element_id):
            return target_element if element_id == "6" else None

    panel = SimpleNamespace(
        mw=SimpleNamespace(selection_manager=_SelectionManager()),
        preview=SimpleNamespace(),
        metrics_label=SimpleNamespace(setText=lambda _text: None),
        apply_to_full_image_chk=SimpleNamespace(isChecked=lambda: False),
        _format_metrics_label=lambda _mode: "",
        _update_overlay_for_roi=lambda: None,
        _auto_save_on_apply=True,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._scale_preview_pixmap",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._clear_preview_safely",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._refresh_outputs_bar_safely",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._emit_result_ready",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.cv_save_settings_for_panel",
        lambda _panel: SimpleNamespace(save_ocr_images=False),
    )
    monkeypatch.setattr(cv_saver, "current_result_preview_qimage", lambda *_a: preview)
    monkeypatch.setattr(
        cv_saver,
        "save_preview_to_results",
        lambda *args, **kwargs: captured.update(args=args, kwargs=kwargs),
    )

    frame = CVFrame(preview_qimg=preview, **(payload or {}))
    finalize_apply(
        panel,
        frame,
        "Pipeline",
        force_save=True,
        series_target_element_id="6",
        series_annotation="3",
        series_replace_image_path="session/initial.png",
    )

    assert captured["args"] == (panel, preview)
    assert captured["kwargs"] == {
        "overwrite": False,
        "target_element": target_element,
            "select_element_id": "6",
            "annotation": "3",
            "result_frame": frame,
            "replace_image_path": "session/initial.png",
        }


def test_save_preview_replaces_requested_series_entry(monkeypatch):
    initial = ImageAnnotationEntry(
        image_path="session/initial.png",
        annotation="0",
        cv_metadata={"series_entry_role": "initial_unprocessed"},
    )
    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[initial],
        properties={},
    )
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            selection_manager=SimpleNamespace(
                get_element_by_id=lambda _element_id: element
            )
        )
    )
    metadata = {
        "primary_output_path": "session/canny.png",
        "primary_output_kind": "mask",
    }
    monkeypatch.setattr(
        cv_saver,
        "_persist_cv_bundle_for_panel",
        lambda *_args, **_kwargs: metadata,
    )
    monkeypatch.setattr(
        cv_saver,
        "_resolve_output_selection_state",
        lambda *_args, **_kwargs: {"primary_output_kind": "mask"},
    )
    monkeypatch.setattr(
        cv_saver,
        "register_region_from_image_file",
        lambda *_args, **_kwargs: SimpleNamespace(region_id="region-canny"),
    )

    cv_saver.save_preview_to_results(
        panel,
        QImage(8, 6, QImage.Format.Format_RGB888),
        target_element=element,
        select_element_id="1",
        annotation="0",
        replace_image_path="session/initial.png",
    )

    assert len(element.image_series) == 1
    assert element.image_series[0].image_path == "session/canny.png"
    assert element.image_series[0].annotation == "0"


def test_finalize_apply_binds_add_new_mask_to_completed_request(monkeypatch):
    preview = QImage(8, 6, QImage.Format.Format_RGB888)
    saved = []
    panel = SimpleNamespace(
        preview=SimpleNamespace(),
        metrics_label=SimpleNamespace(setText=lambda _text: None),
        apply_to_full_image_chk=SimpleNamespace(isChecked=lambda: False),
        _format_metrics_label=lambda _mode: "",
        _update_overlay_for_roi=lambda: None,
        _auto_save_on_apply=True,
    )
    for name in (
        "_clear_preview_safely",
        "_refresh_outputs_bar_safely",
        "_emit_result_ready",
    ):
        monkeypatch.setattr(
            f"screen_selector.cv.panel.apply_handler.{name}",
            lambda *_args, **_kwargs: None,
        )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._scale_preview_pixmap",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.cv_save_settings_for_panel",
        lambda _panel: SimpleNamespace(save_ocr_images=False),
    )
    monkeypatch.setattr(
        cv_saver,
        "save_mask_to_results",
        lambda _panel, *, overwrite, result_frame: saved.append(
            (overwrite, result_frame)
        ),
    )
    monkeypatch.setattr(
        cv_saver,
        "save_preview_to_results",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("preview must not be saved for add-new-mask intent")
        ),
    )

    frame = CVFrame(
        mask=np.full((6, 8), 255, dtype=np.uint8),
        preview_qimg=preview,
    )
    finalize_apply(
        panel,
        frame,
        "Edges",
        force_save=True,
        save_mask_as_new=True,
    )

    assert saved == [(False, frame)]
