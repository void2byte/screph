"""Exact geometry and dialog retranslation preserve the user's in-flight input."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QTranslator
from screen_selector.selector.domain.geometry import GeometryKind
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.authoring.frames.clipboard import (capture_frames)
from screen_selector.selector.ui.authoring.frames.clipboard_dialog import (FramePasteDialog)
from screen_selector.selector.ui.authoring.frames.geometry_dialog import (FrameGeometryDialog)
from learning_workspace.canvas_frame_batch import CanvasFrameClassDialog
from test_canvas_select_drag import scene


@pytest.mark.parametrize("locale", ["en_US", "zh_CN"])
def test_live_dialog_translation_preserves_values(scene, qtbot, qapp, locale):
    canvas, view, frame, feature, history = scene
    subject = SelectionSubject.element(frame.id)
    geometry = FrameGeometryDialog(canvas, (subject,))
    clipboard = FramePasteDialog(canvas, capture_frames(canvas, (subject,)))
    store = SimpleNamespace(
        list_classes=lambda: (SimpleNamespace(name="Part", class_id="class:part"),)
    )
    classes = CanvasFrameClassDialog(canvas, store, 1, True)
    for dialog in (geometry, clipboard, classes):
        qtbot.addWidget(dialog)
        dialog.show()
    geometry.fields["x"].setValue(25)
    translator = QTranslator()
    assert translator.load(
        str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm")
    )
    qapp.installTranslator(translator)
    try:
        qtbot.waitUntil(
            lambda: geometry.windowTitle()
            == translator.translate("FrameGeometryDialog", "Геометрия областей")
        )
        assert clipboard.windowTitle() == translator.translate(
            "FrameActions", "Копирование областей"
        )
        assert classes.windowTitle() == translator.translate(
            "CanvasFrameBatch", "Назначить класс выбранным областям"
        )
        assert geometry.fields["x"].value() == 25
        assert clipboard.mapping.currentData() == "pixels"
        assert classes.classes.currentData() == "class:part"
    finally:
        geometry.reject()
        qapp.removeTranslator(translator)
        QCoreApplication.processEvents()
    assert frame.x1 == 10 and history.stack.count() == 0


def test_numeric_edit_preserves_horizontal_open_path(scene, qtbot):
    canvas, view, frame, feature, history = scene
    frame.geometry_v1 = replace(
        frame.geometry_v1, kind=GeometryKind.POLYLINE, points=((10, 20), (40, 20))
    )
    dialog = FrameGeometryDialog(canvas, (SelectionSubject.element(frame.id),))
    qtbot.addWidget(dialog)
    assert dialog.fields["height"].value() == 0
    dialog.fields["x"].setValue(30)
    dialog.accept()
    assert tuple(frame.geometry_v1.points) == ((30, 20), (60, 20))
    assert history.stack.count() == 1
