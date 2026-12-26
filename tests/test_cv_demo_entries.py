"""CV demonstration entries stay beside the matching operation or chain."""

from types import SimpleNamespace

from PySide6.QtWidgets import QLabel, QToolButton, QWidget

from application_test_lab.context_help import DemoHelpButton
from application_test_lab.help_topics import get_topic
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.panel.panel_block import PanelBlock
from screen_selector.cv.panel.panel_layout import _set_method_demo_button


class _Panel(QWidget):
    def __init__(self):
        super().__init__()
        self._method_params_by_mode = {}
        self.mw = SimpleNamespace(settings_manager=SimpleNamespace(
            get_setting=lambda key, default=None, expected_type=None: (
                "general" if key == "cv.app_mode" else default
            ),
            set_setting=lambda *_args: True,
        ))

    def _mark_params_dirty(self):
        pass


def test_cv_topic_tracks_selected_operation_and_hides_for_unrelated_methods(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    button = DemoHelpButton("cv-edges", panel.mw.settings_manager, panel)
    editor.step_type_changed.connect(lambda step: _set_method_demo_button(button, step))

    for mode, topic, scenarios in (
        ("Edges", "cv-edges", ("demo.cv-methods", "demo.cv-practice-edges")),
        ("Color", "cv-color", ("demo.cv-practice-color", "demo.applied-color")),
        ("AdaptiveThreshold", "cv-threshold", ("demo.cv-practice-threshold", "demo.applied-document")),
        ("PythonCode", "cv-code", ("demo.cv-code-method",)),
        ("AIRequest", "cv-ai", ("demo.cv-ai-method",)),
    ):
        editor.set_mode(mode)
        assert button.topic_key == topic
        assert get_topic(topic).scenario_ids == scenarios
        assert not button.isHidden()
        assert button.objectName() == f"demoHelp_{topic}"

    assert get_topic("cv-ai").title == "Операция «Запрос к модели VLM»"
    editor.set_mode("")
    assert button.isHidden()


def test_cv_header_action_shares_existing_help_row(qtbot):
    existing_help = QToolButton()
    block = PanelBlock("Параметры шага", existing_help)
    qtbot.addWidget(block)
    button = DemoHelpButton("cv-edges", object(), block)
    block.set_header_widget(button)
    block.setContent(QLabel("Параметры", block))
    block.resize(360, 140)
    block.show()
    qtbot.waitUntil(block.isVisible)

    assert block._body.title() == "Параметры шага"
    assert abs(existing_help.mapTo(block, existing_help.rect().center()).y()
               - button.mapTo(block, button.rect().center()).y()) <= 2
    block.setTitle("Новые параметры")
    assert block._body.title() == "Новые параметры"
    block.setExpanded(False)
    assert not button.isVisible()
    block.setExpanded(True)
    assert button.isVisible()


def test_linear_chain_topic_is_specific_to_pipeline():
    assert get_topic("cv-pipeline").scenario_ids == ("demo.applied-color", "demo.cv-pipeline")
