"""Provider prerequisites must not disguise output-contract failures."""
import pytest
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.custom_ai_demo import require_success
from screen_selector.cv.methods.core.types import CVFrame, CVResult


@pytest.mark.parametrize("code", ["auth_failed", "rate_limited", "not_configured"])
def test_provider_unavailability_is_blocked(code):
    frame = CVFrame().apply_result(CVResult.failure("provider unavailable", code=code))
    with pytest.raises(PrerequisiteUnavailable, match=code):
        require_success(frame)


def test_invalid_model_payload_is_a_failure_not_a_prerequisite():
    frame = CVFrame().apply_result(CVResult.failure("wrong output keys", code="invalid_output"))
    with pytest.raises(AssertionError, match="invalid_output"):
        require_success(frame)


def test_fresh_account_catalog_is_loaded_before_model_picker_is_presented(qtbot, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QComboBox
    from application_test_lab.journeys import custom_ai_demo as demo
    from screen_selector.cv.programmable import model_route

    box = QComboBox()
    qtbot.addWidget(box)
    box.setEnabled(False)
    profile = SimpleNamespace(id="chosen-account")
    service = SimpleNamespace(settings_manager=object())
    model = "chosen-image-model"
    ready = []
    monkeypatch.setattr(demo, "selected", lambda _ex, *, role: (service, profile, model))

    def account_ready(_ex, selected_service, selected_profile, selected_model, *, image):
        assert (selected_service, selected_profile, selected_model, image) == (service, profile, model, True)
        yield "catalog-loading"
        ready.append(True)

    def refresh():
        assert ready
        box.addItem("Configured image model", model)
        box.setItemData(0, profile.id, Qt.ItemDataRole.UserRole + 1)
        box.setEnabled(True)

    monkeypatch.setattr(demo, "account_ready", account_ready)
    monkeypatch.setattr(model_route, "prepare_route", lambda *_a, **_k: SimpleNamespace(accepts_images=True))
    settings = SimpleNamespace(model_selector=SimpleNamespace(combo=box, refresh=refresh))
    preparation = demo.prepare_model_picker(object(), settings)
    assert next(preparation) == "catalog-loading"
    assert not box.isEnabled()
    with pytest.raises(StopIteration) as completed:
        next(preparation)
    assert completed.value.value == (profile, model, box, 0)
    assert box.isEnabled()


def test_source_is_fitted_to_actual_small_scrolled_canvas_before_roi(qtbot):
    from types import SimpleNamespace
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtWidgets import QApplication, QMainWindow, QScrollArea
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
    from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager
    from application_test_lab.journeys.custom_code_demo import frame_source
    from application_test_lab.guided_tour.panel_focus import FullSourceFraming
    host = QMainWindow()
    qtbot.addWidget(host)
    host.resize(800, 250)
    view = CanvasWidgetView()
    area = QScrollArea(host)
    area.setWidgetResizable(False)
    area.setWidget(view)
    host.setCentralWidget(area)
    host.active_scroll_area, host.active_canvas_view = area, view
    zoom = ZoomManager()
    host.view_transform = SimpleNamespace(focus_canvas_bounds=lambda bounds:
        zoom.fit_bounds_to_viewport(view, area, bounds))
    image = QImage(640, 360, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    view.set_base_pixmap(QPixmap.fromImage(image))
    host.show()
    QApplication.processEvents()
    area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
    ex = SimpleNamespace(selector=host, scene=SimpleNamespace(view=view),
        presentation=SimpleNamespace(panel_focus=None), settle=lambda: None)
    def wait(predicate, reason):
        qtbot.waitUntil(predicate)
        return reason
    ex.wait = wait
    assert not FullSourceFraming(SimpleNamespace(selector=host, scene=ex.scene,
        panel_focus=None), (640, 360)).visible()
    for _ in frame_source(ex):
        QApplication.processEvents()
    framing = FullSourceFraming(SimpleNamespace(selector=host, scene=ex.scene,
        panel_focus=None), (640, 360))
    assert framing.visible()


def test_ai_demo_imports_exact_file_identity_before_framing_or_roi(qtbot, tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import Mock
    from PySide6.QtGui import QColor, QImage
    from application_test_lab.journeys import custom_ai_demo as demo
    from application_test_lab.guided_tour.recording import image_digest
    from screen_selector.selector.domain.image_coordinates import CanvasImageContext
    from screen_selector.selector.domain.image_source import CanvasImageSource

    # Exercise the real journey's preparation and shared Capture import helper.
    # Only the asynchronous Capture transport is controlled; the pixel/identity
    # readiness predicate stays production code.
    state = {"count": 0, "path": None}
    canvas = SimpleNamespace(image_source=None, set_image_source=Mock())
    source_controller = SimpleNamespace(is_media_update_pending=True)

    def import_media(paths):
        assert len(paths) == 1
        state["path"] = paths[0]
        assert not QImage(paths[0]).isNull()
        return True

    source_controller.replace_media_sources = import_media
    capture = SimpleNamespace(source_controller=source_controller,
        model=SimpleNamespace(get_frame_count=lambda: state["count"]))
    widget = SimpleNamespace(controller=capture, go_to_frame=Mock())
    tabs = SimpleNamespace(setCurrentWidget=Mock())
    selector = SimpleNamespace(ensure_capture_ui=Mock(), screen_capture_widget=widget,
        capture_tabs=tabs, cv_panel_scroll=object())
    ex = SimpleNamespace(selector=selector, canvas=canvas, output=tmp_path,
        scene=SimpleNamespace(canvas=canvas, view=SimpleNamespace(
            width=lambda: 800, height=lambda: 600, set_scale_factor=Mock())),
        presentation=SimpleNamespace(panel_focus=None),
        wait=lambda predicate, reason, timeout=30: (predicate, reason, timeout))
    monkeypatch.setattr(demo.cv, "configure", lambda _ex: iter(()))
    monkeypatch.setattr(demo.secrets, "randbelow", lambda _bound: 1234)
    scopes = []

    def photo_scope(owner, *, audit_name):
        assert owner is ex and audit_name == "ai_method_capture"
        scope = SimpleNamespace(widget=widget, replace_photo=lambda path: import_media([str(path)]))
        scopes.append(scope)
        return scope

    monkeypatch.setattr(demo, "OwnedPhotoCaptureScope", photo_scope)
    framed = []

    def frame_source(_ex):
        framed.append(canvas.image_source)
        yield "framed"

    monkeypatch.setattr(demo, "frame_source", frame_source)
    flow = demo.ai_method_steps(ex)
    request = next(flow)
    assert isinstance(request, tuple), "AI source framing started before Capture import"
    predicate, _, _ = request
    assert not predicate() and not framed
    state["count"] = 1
    assert not predicate()  # Count alone does not prove import completion.
    source_controller.is_media_update_pending = False
    assert predicate()
    predicate, _, _ = next(flow)
    widget.go_to_frame.assert_called_once_with(0)
    assert not predicate() and not framed
    image = QImage(state["path"])
    context = CanvasImageContext.from_image_size(width=image.width(), height=image.height())
    context = replace(context, source_image_sha256="sha256:" + "a" * 64)
    source = CanvasImageSource.from_qimage(image, context=context,
        source_ref=state["path"], frame_ref="capture-frame-0")
    for incomplete in (
        replace(source, source_ref=""),
        replace(source, frame_ref=""),
        replace(source, context=replace(context, source_image_sha256="")),
    ):
        canvas.image_source = incomplete
        assert not predicate() and not framed
    wrong_image = image.copy()
    wrong_image.setPixelColor(0, 0, QColor("red"))
    canvas.image_source = replace(source, image=wrong_image)
    assert not predicate() and not framed
    canvas.image_source = source
    assert predicate()
    assert next(flow) == "framed"
    assert image_digest(framed[0].image) == image_digest(image)
    assert framed[0].source_ref and framed[0].frame_ref
    canvas.set_image_source.assert_not_called()
    selector.ensure_capture_ui.assert_called_once_with(show=True)
    assert ex.fixture_capture_scope is scopes[0]
    tabs.setCurrentWidget.assert_called_once_with(selector.cv_panel_scroll)
    flow.close()
