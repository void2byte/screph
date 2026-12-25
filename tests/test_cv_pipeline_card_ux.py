from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor


def _editor(qtbot, monkeypatch, steps=()):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda _self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda _self: None)
    panel = QWidget()
    qtbot.addWidget(panel)
    editor = PipelineEditor(panel)
    qtbot.addWidget(editor)
    editor.hydrate_spec(PipelineSpec(steps=list(steps)))
    return editor


def test_pipeline_cards_have_stage_labels_and_explicit_actions(qtbot, monkeypatch):
    editor = _editor(
        qtbot,
        monkeypatch,
        [
            StepSpec(id="edges", type="canny", params={}),
            StepSpec(id="invert", type="invert_mask", params={}),
        ],
    )

    first = editor._step_cards["edges"]
    second = editor._step_cards["invert"]
    assert first.handle_lbl.text() == "01"
    assert second.handle_lbl.text() == "02"
    assert first.settings_btn.text() == "Параметры"
    assert first.settings_btn.objectName() == "StepSettingsButton"
    assert first.title_lbl.font().bold()
    assert first.enabled_chk.accessibleName() == "Состояние шага"
    assert editor.add_btn.objectName() == "PipelineAddStepButton"
    assert editor.add_btn.accessibleName() == "Добавить шаг в цепочку"
    assert editor.steps_summary_lbl.text() == "Шаги: 2 включено из 2"


def test_toggle_updates_summary_without_rebuilding_card_and_shows_state(qtbot, monkeypatch):
    editor = _editor(
        qtbot,
        monkeypatch,
        [StepSpec(id="edges", type="canny", params={})],
    )
    card = editor._step_cards["edges"]

    qtbot.mouseClick(card.enabled_chk, Qt.MouseButton.LeftButton)

    assert editor._step_cards["edges"] is card
    assert editor.steps_summary_lbl.text() == "Шаги: 0 включено из 1"
    assert card.state_lbl.text() == "Отключён"
    assert not card.state_lbl.isHidden()


def test_card_issue_keeps_full_detail_in_tooltip_and_empty_state_is_guiding(qtbot, monkeypatch):
    editor = _editor(
        qtbot,
        monkeypatch,
        [StepSpec(id="edges", type="canny", params={})],
    )
    card = editor._step_cards["edges"]
    card.set_issue_text("Первичная проблема\nПодробности диагностики")
    assert card.issue_lbl.text() == "Ошибка: Первичная проблема"
    assert card.issue_lbl.toolTip() == "Первичная проблема\nПодробности диагностики"
    card.set_issue_text("")
    assert card.issue_lbl.isHidden()
    assert not card.issue_lbl.text()

    editor.hydrate_spec(PipelineSpec())
    assert not editor.steps_empty_lbl.isHidden()
    assert "Добавить шаг" in editor.steps_empty_lbl.text()


def test_unknown_disabled_card_preserves_draft_without_offering_enable(qtbot, monkeypatch):
    editor = _editor(
        qtbot,
        monkeypatch,
        [
            StepSpec(id="missing", type="unregistered_method", enabled=False, params={"value": 2}),
        ],
    )
    card = editor._step_cards["missing"]
    assert not card.enabled_chk.isEnabled()
    assert not card.settings_btn.isEnabled()
    assert "сохранены" in card.state_lbl.text()
    assert editor.get_spec().steps[0].params == {"value": 2}


def test_compact_pipeline_keeps_parameter_action_inside_visible_card(qtbot, monkeypatch):
    editor = _editor(qtbot, monkeypatch, [StepSpec(id="invalid", type="invert_mask")])
    editor.parentWidget().resize(700, 560)
    editor.parentWidget().show()
    editor.resize(700, 560)
    editor.show()
    editor.pipeline_body_splitter.setSizes([240, 450])
    QApplication.processEvents()
    card = editor._step_cards["invalid"]
    viewport = editor.steps_list.viewport()
    button_rect = QRect(card.settings_btn.mapTo(viewport, QPoint()), card.settings_btn.size())
    assert viewport.rect().contains(button_rect)
    assert editor.steps_list.horizontalScrollBar().maximum() == 0
    assert card.issue_lbl.isVisible()
    assert card.issue_lbl.text().startswith("Ошибка:")
    font = card.font()
    font.setPointSize(14)
    card.setFont(font)
    editor.retranslate_ui()
    QApplication.processEvents()
    button_rect = QRect(card.settings_btn.mapTo(viewport, QPoint()), card.settings_btn.size())
    assert viewport.rect().contains(button_rect)
    assert editor.steps_list.horizontalScrollBar().maximum() == 0
