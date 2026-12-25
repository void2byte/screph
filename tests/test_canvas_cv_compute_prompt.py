from types import SimpleNamespace
from unittest.mock import Mock
from pathlib import Path
import pytest

from PySide6.QtCore import QObject, QRect, Signal, Qt
from PySide6.QtCore import QTranslator
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLineEdit, QMenu, QScrollArea, QVBoxLayout, QWidget
from shiboken6 import isValid

from screen_selector.selector.ui.canvas.widgets.cv_compute_prompt import (CanvasCVComputePrompt)
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.cv_compute_actions import add_deferred_compute_action
from screen_selector.selector.ui.canvas.cv_compute_callout import CVComputeCallout
from screen_selector.cv.panel.compute_cost_control import (
    create_compute_cost_control,
    retranslate_compute_cost_control,
)
from test_cv_automatic_compute import AutoPanel


class CanvasSignals(QObject):
    selection_subject_changed = Signal(object)
    source_image_changed = Signal(object)
    element_geometry_committed = Signal(object)
    element_geometry_edit_pending = Signal(object)
    visible = True

    def is_element_visible(self, _element_id):
        return self.visible


def test_callout_tracks_roi_and_survives_description_focus_then_expires(
    qtbot, monkeypatch
):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    panel.bind_external_signal = lambda signal, callback: signal.connect(callback)
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    description = QLineEdit(window)
    layout.addWidget(description)
    scroll = QScrollArea(window)
    layout.addWidget(scroll)
    view = CanvasWidgetView()
    image = QImage(1000, 800, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    view.set_base_pixmap(QPixmap.fromImage(image))
    scroll.setWidget(view)
    pane = SimpleNamespace(pane_id="primary", canvas_view=view, scroll_area=scroll)
    canvas = CanvasSignals()
    owner = SimpleNamespace(
        canvas_workspace=SimpleNamespace(active_pane=lambda: pane),
        canvas_controller=canvas,
    )
    prompt = CanvasCVComputePrompt(owner, panel)
    element = ScreenElement(id="one", x1=45, y1=45, x2=200, y2=140)
    view.elements_to_draw = {element.id: element}
    window.resize(700, 460)
    window.show()
    panel.apply(force_save=False, automatic=True)
    qtbot.waitUntil(lambda: prompt.widget is not None and prompt.widget.isVisible())
    assert prompt.expiry.interval() == 120000
    assert scroll.viewport().rect().contains(prompt.widget.geometry())
    description.setFocus()
    qtbot.keyClicks(description, "Description of this region")
    prompt._position()
    assert prompt.widget.isVisible() and not panel.submitted
    view.scale_factor = 2
    prompt._position()
    assert scroll.viewport().rect().contains(prompt.widget.geometry())
    canvas.visible = False
    prompt._position()
    assert not prompt.widget.isVisible()
    canvas.visible = True
    prompt._position()
    prompt._expire()
    assert panel.automatic_compute.pending is None and not prompt.widget.isVisible()
    panel.automatic_compute.shutdown()


def test_frame_context_menu_captures_anchor_and_survives_other_selection(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    service = SimpleNamespace(has_binding=lambda key: key == "one", run=Mock())
    owner = SimpleNamespace(deferred_cv_binding=service)
    menu = QMenu(window)
    assert add_deferred_compute_action(menu, owner, "other") is None
    action = add_deferred_compute_action(menu, owner, "one")
    assert action.isEnabled() and action.objectName() == "calculateAndApplyDeferredCV"
    action.trigger()
    service.run.assert_called_once_with("one")


@pytest.mark.parametrize("deleted_owner", ["viewport", "panel"])
def test_deferred_callout_stops_following_when_its_owner_is_destroyed(
    qtbot, monkeypatch, deleted_owner
):
    panel = AutoPanel(
        qtbot, monkeypatch, mode="Text / OCR", register=deleted_owner != "panel"
    )
    panel.bind_external_signal = lambda signal, callback: signal.connect(callback)
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    view = CanvasWidgetView()
    scroll.setWidget(view)
    view.elements_to_draw = {"one": ScreenElement(id="one", x1=10, y1=10, x2=50, y2=50)}
    pane = SimpleNamespace(pane_id="primary", canvas_view=view, scroll_area=scroll)
    owner = SimpleNamespace(
        canvas_workspace=SimpleNamespace(active_pane=lambda: pane),
        canvas_controller=CanvasSignals(),
    )
    prompt = CanvasCVComputePrompt(owner, panel)
    panel.apply(force_save=False, automatic=True)
    callout = prompt.widget
    assert callout is not None and prompt.follow.isActive()
    target = scroll.viewport() if deleted_owner == "viewport" else panel
    target.deleteLater()
    qtbot.waitUntil(lambda: not isValid(callout))
    if deleted_owner == "viewport":
        assert prompt.widget is None
        assert not prompt.follow.isActive() and not prompt.expiry.isActive()
    else:
        assert not isValid(prompt)


@pytest.mark.parametrize(
    "locale,button_text",
    [("ru_RU", "Рассчитать сейчас"), ("en_US", "Calculate now"), ("zh_CN", "立即计算")],
)
def test_cost_controls_use_compiled_translations(
    qapp, qtbot, monkeypatch, locale, button_text
):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.request_auto_recalculate_result = Mock()
    checkbox = create_compute_cost_control(panel)
    callout = CVComputeCallout(panel)
    translator = QTranslator()
    assert translator.load(
        str(Path(__file__).parents[1] / "i18n" / f"{locale}_auto.qm")
    )
    qapp.installTranslator(translator)
    try:
        retranslate_compute_cost_control(panel)
        callout.retranslate_ui()
        assert callout.run_button.text() == button_text
        assert (
            checkbox.text()
            == {
                "ru_RU": "Учитывать сложность расчёта",
                "en_US": "Consider computation cost",
                "zh_CN": "考虑计算开销",
            }[locale]
        )
        assert callout.run_button.accessibleDescription()
        checkbox.setChecked(False)
        assert panel.automatic_compute.enabled is False
        panel.request_auto_recalculate_result.assert_called_once()
    finally:
        qapp.removeTranslator(translator)
