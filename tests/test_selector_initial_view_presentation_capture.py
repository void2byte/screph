from types import SimpleNamespace

from PySide6.QtGui import QColor, QImage, QPixmap

from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import (
    InfoPanelController,
)
from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement


def _pixmap(color: QColor) -> QPixmap:
    image = QImage(4, 3, QImage.Format.Format_RGBA8888)
    image.fill(color)
    return QPixmap.fromImage(image)


def test_initial_view_uses_active_presentation_capture_instead_of_canvas_base(qtbot):
    presentation_image = QImage(4, 3, QImage.Format.Format_RGBA8888)
    presentation_image.fill(QColor(0, 0, 0))
    capture = SimpleNamespace(
        image=presentation_image,
        presentation_id="working-mask",
        material_revision=7,
        display_mode="result",
        cv_metadata=lambda: {
            "presentation_id": "working-mask",
            "material_kind": "mask",
        },
    )
    presentations = SimpleNamespace(
        presentation_capture_for_pane=lambda pane_id: (
            capture if pane_id == "view_b" else None
        )
    )
    workspace = SimpleNamespace(
        active_pane=lambda: SimpleNamespace(pane_id="view_b")
    )
    owner = SimpleNamespace(
        main_window=SimpleNamespace(
            canvas_presentation_controller=presentations,
            canvas_workspace=workspace,
            canvas_controller=SimpleNamespace(
                view=SimpleNamespace(base_pixmap=_pixmap(QColor(220, 10, 20)))
            ),
        )
    )

    pixmap, metadata, source = InfoPanelController._initial_view_capture_source(owner)

    assert pixmap.toImage().pixelColor(0, 0).getRgb()[:3] == (0, 0, 0)
    assert metadata["presentation_id"] == "working-mask"
    assert source.startswith("presentation:working-mask")


def test_unavailable_active_presentation_does_not_fall_back_to_canvas_base(qtbot):
    owner = SimpleNamespace(
        main_window=SimpleNamespace(
            canvas_presentation_controller=SimpleNamespace(
                presentation_capture_for_pane=lambda _pane_id: None
            ),
            canvas_workspace=SimpleNamespace(
                active_pane=lambda: SimpleNamespace(pane_id="view_b")
            ),
            canvas_controller=SimpleNamespace(
                view=SimpleNamespace(base_pixmap=_pixmap(QColor(220, 10, 20)))
            ),
        )
    )

    pixmap, metadata, source = InfoPanelController._initial_view_capture_source(owner)

    assert pixmap is None
    assert metadata == {}
    assert source == "presentation:view_b:unavailable"


def test_initial_view_can_always_use_canonical_source_from_duplicate(qtbot):
    active_image = QImage(4, 3, QImage.Format.Format_RGBA8888)
    active_image.fill(QColor(0, 0, 0))
    source_image = QImage(4, 3, QImage.Format.Format_RGBA8888)
    source_image.fill(QColor(220, 10, 20))
    active_capture = SimpleNamespace(
        image=active_image,
        presentation_id="working-mask",
        material_revision=7,
        display_mode="result",
        cv_metadata=lambda: {"presentation_id": "working-mask"},
    )
    source_capture = SimpleNamespace(image=source_image)
    owner = SimpleNamespace(
        main_window=SimpleNamespace(
            canvas_presentation_controller=SimpleNamespace(
                presentation_capture_for_pane=lambda _pane_id: active_capture,
                canonical_source_capture=lambda: source_capture,
            ),
            canvas_workspace=SimpleNamespace(
                active_pane=lambda: SimpleNamespace(pane_id="view_b"),
                crop_source_mode="canonical_source",
            ),
        )
    )

    pixmap, metadata, source = InfoPanelController._initial_view_capture_source(owner)

    assert pixmap.toImage().pixelColor(0, 0).getRgb()[:3] == (220, 10, 20)
    assert metadata == {}
    assert source == "canonical-source"


def test_initial_view_entry_receives_active_presentation_pixels_and_metadata(
    monkeypatch,
    qtbot,
    tmp_path,
):
    from screen_selector.cv.results import cv_saver

    presentation_image = QImage(4, 3, QImage.Format.Format_RGBA8888)
    presentation_image.fill(QColor(0, 0, 0))
    capture = SimpleNamespace(
        image=presentation_image,
        presentation_id="working-mask",
        material_revision=7,
        display_mode="result",
        cv_metadata=lambda: {
            "presentation_id": "working-mask",
            "material_kind": "mask",
            "display_mode": "result",
        },
    )
    captured = {}

    def capture_element_view(_element, *, filename_prefix, source_pixmap):
        captured["pixel"] = source_pixmap.toImage().pixelColor(0, 0).getRgb()[:3]
        captured["prefix"] = filename_prefix
        return str(tmp_path / "initial_view.png")

    def append_image(_main, element, image_path, annotation, kind, **kwargs):
        captured["metadata"] = dict(kwargs.get("cv_metadata") or {})
        element.image_series.append(
            ImageAnnotationEntry(image_path=image_path, annotation=annotation)
        )

    monkeypatch.setattr(cv_saver, "append_image_to_element_series", append_image)
    element = ScreenElement(0, 0, 2, 2, id="element")
    main_window = SimpleNamespace(
        canvas_presentation_controller=SimpleNamespace(
            presentation_capture_for_pane=lambda _pane_id: capture
        ),
        canvas_workspace=SimpleNamespace(
            active_pane=lambda: SimpleNamespace(pane_id="view_b")
        ),
        canvas_controller=SimpleNamespace(
            view=SimpleNamespace(base_pixmap=_pixmap(QColor(220, 10, 20)))
        ),
        screenshot_manager=SimpleNamespace(capture_element_view=capture_element_view),
    )
    owner = SimpleNamespace(
        main_window=main_window,
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: (
                element if element_id == "element" else None
            )
        ),
        current_selected_element_id=None,
    )
    owner._initial_view_capture_source = lambda: (
        InfoPanelController._initial_view_capture_source(owner)
    )

    InfoPanelController.add_initial_view_for_element_if_needed(owner, "element")

    assert captured["pixel"] == (0, 0, 0)
    assert captured["prefix"] == "initial_view"
    assert captured["metadata"]["presentation_id"] == "working-mask"
    assert captured["metadata"]["material_kind"] == "mask"
    assert captured["metadata"]["primary_output_path"].endswith("initial_view.png")
    assert captured["metadata"]["series_entry_role"] == "initial_unprocessed"
