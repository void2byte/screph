from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from application_test_lab.guided_tour.introduction import DemoIntroduction
from application_test_lab.journeys.agent_demo_presentation import DemoPresentation


def test_intro_keeps_title_but_hides_description_by_default(qtbot):
    dialog = DemoIntroduction("Title", "Spoken description")
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.title_label.isVisible()
    assert not dialog.description_label.isVisible()
    dialog.close()


def test_intro_description_is_an_explicit_choice(qtbot):
    dialog = DemoIntroduction("Title", "Description", show_description=True)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.description_label.isVisible()
    dialog.close()


def test_demo_disables_magnifier_on_source_changes_and_restores_it(qtbot):
    class Canvas(QObject):
        source_image_changed = Signal()

    class Magnifier:
        enabled = True

        def is_magnifier_visible(self):
            return self.enabled

        def toggle_magnifier(self, value, *, persist):
            assert persist is False
            self.enabled = value

    host = QWidget()
    qtbot.addWidget(host)
    canvas, manager = Canvas(), Magnifier()
    cleanup = ExitStack()
    execution = SimpleNamespace(
        selector=SimpleNamespace(ui_manager=manager, canvas_controller=canvas),
        parameters={}, audit=SimpleNamespace(watch=Mock()),
        defer=cleanup.callback, cancel=lambda: None,
    )
    presentation = DemoPresentation(execution, host)
    assert not manager.enabled
    presentation.overlay.present({"id": "CV", "title": "Title", "on_screen": "Text"}, "Text")
    assert not presentation.overlay.isVisible()
    manager.enabled = True
    canvas.source_image_changed.emit()
    assert not manager.enabled
    cleanup.close()
    assert manager.enabled
    canvas.source_image_changed.emit()
    assert manager.enabled
