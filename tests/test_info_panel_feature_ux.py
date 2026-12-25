"""Narrow feature inspector and model-echo editing regressions."""

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QFont, QFontDatabase, QTextCursor
import pytest

from screen_selector.selector.domain.features import (
    FeatureKind, FeatureMatch, ImagePrimitiveFeature,
)
from screen_selector.selector.ui.info_panel.views.feature_properties_widget import (
    FeaturePropertiesWidget,
)


@pytest.fixture
def feature_widget(qtbot):
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists() and "Segoe UI" not in QFontDatabase.families():
        QFontDatabase.addApplicationFont(str(font_path))
    widget = FeaturePropertiesWidget()
    widget.setFont(QFont("Segoe UI", 9))
    qtbot.addWidget(widget)
    return widget


@pytest.mark.parametrize("width", [320, 360])
def test_feature_inspector_fits_narrow_width(feature_widget, qtbot, width):
    widget = feature_widget
    widget.set_feature(ImagePrimitiveFeature(
        id="feat_narrow", kind=FeatureKind.REGION_GRID,
        owner_element_id="element_very_long_owner_00000000000000000000000000000000",
        source={
            "source_image_ref": "context/source_images/shot_0000000000000000000000000000001/full_image.png",
            "source_image_sha256": "a" * 64,
        },
    ))
    widget.set_matches([FeatureMatch(feature_id="feat_narrow", id="match_narrow")])
    widget.set_relations("feat_narrow", [])
    widget.resize(width, widget.sizeHint().height())
    widget.show()
    qtbot.waitUntil(lambda: widget.description_edit.isVisible())
    qtbot.waitUntil(lambda: all(
        label.height() >= label.heightForWidth(label.width())
        for label in (widget.owner_label, widget.source_label)
    ))

    assert widget.minimumSizeHint().width() <= 320
    assert widget.width() == width
    for left, right in (
        (widget.owner_attach_button, widget.owner_detach_button),
        (widget.source_attach_current_button, widget.source_clear_button),
        (widget.match_create_button, widget.match_create_from_element_button),
        (widget.match_create_from_element_button, widget.match_delete_button),
    ):
        assert left.geometry().right() < right.geometry().left()
        assert right.geometry().right() < right.parentWidget().width()
        assert left.width() >= left.minimumSizeHint().width()
        assert right.width() >= right.minimumSizeHint().width()
    assert widget.description_edit.width() > 250
    for label in (widget.owner_label, widget.source_label):
        assert label.height() >= label.heightForWidth(label.width())
        assert label.toolTip() == label.text()


def test_description_is_plain_text_and_echo_keeps_cursor_undo(feature_widget, qtbot):
    widget = feature_widget
    feature = ImagePrimitiveFeature(
        id="feat_echo", kind=FeatureKind.REGION,
        description_human="<b>literal description</b>",
    )
    widget.set_feature(feature)
    assert widget.description_edit.toPlainText() == feature.description_human
    assert not widget.description_edit.acceptRichText()
    changes = []

    def echo(text):
        changes.append(text)
        feature.description_human = text
        widget.set_feature(feature)

    widget.description_changed.connect(echo)
    widget.show()
    widget.description_edit.setFocus()
    cursor = widget.description_edit.textCursor()
    cursor.setPosition(3)
    widget.description_edit.setTextCursor(cursor)
    qtbot.keyClicks(widget.description_edit, "XY")

    assert changes[-1] == "<b>XYliteral description</b>"
    assert widget.description_edit.textCursor().position() == 5
    assert widget.description_edit.document().isUndoAvailable()
    widget.description_edit.undo()
    assert widget.description_edit.toPlainText() == "<b>literal description</b>"


def test_match_description_echo_keeps_cursor_and_selection(feature_widget, qtbot):
    widget = feature_widget
    widget.set_feature(ImagePrimitiveFeature(id="feat_match", kind=FeatureKind.REGION))
    match = FeatureMatch(feature_id="feat_match", id="match_echo", description_human="before after")
    widget.set_matches([match], match.id)
    edits = []

    def echo(match_id, text):
        edits.append((match_id, text))
        match.description_human = text
        widget.set_matches([match], match.id)

    widget.match_description_changed.connect(echo)
    widget.show()
    widget.match_description_edit.setFocus()
    cursor = widget.match_description_edit.textCursor()
    cursor.setPosition(7)
    widget.match_description_edit.setTextCursor(cursor)
    qtbot.keyClicks(widget.match_description_edit, "new ")

    assert edits[-1] == (match.id, "before new after")
    assert widget.match_description_edit.textCursor().position() == 11
    assert widget.matches_tree.currentItem().data(0, Qt.ItemDataRole.UserRole) == match.id
    assert widget.match_description_edit.document().isUndoAvailable()
    cursor = widget.match_description_edit.textCursor()
    cursor.setPosition(7)
    cursor.setPosition(10, QTextCursor.MoveMode.KeepAnchor)
    widget.match_description_edit.setTextCursor(cursor)
    widget.set_matches([match], match.id)
    assert widget.match_description_edit.textCursor().selectedText() == "new"


def test_switching_feature_clears_description_undo(feature_widget):
    widget = feature_widget
    feature = ImagePrimitiveFeature(id="first", kind=FeatureKind.REGION, description_human="same")
    widget.set_feature(feature)
    widget.description_edit.insertPlainText("edit")
    assert widget.description_edit.document().isUndoAvailable()
    other = ImagePrimitiveFeature(id="second", kind=FeatureKind.REGION, description_human=widget.description_edit.toPlainText())
    widget.set_feature(other)
    assert not widget.description_edit.document().isUndoAvailable()


def test_empty_lists_explain_state_and_keep_create_actions(feature_widget):
    widget = feature_widget
    assert not widget.isEnabled()
    widget.set_feature(ImagePrimitiveFeature(id="feat_empty", kind=FeatureKind.REGION))
    widget.set_matches([])
    widget.set_relations("feat_empty", [])
    assert not widget.matches_hint_label.isHidden()
    assert widget.matches_hint_label.text()
    assert widget.matches_tree.isHidden()
    assert widget.match_editor_group.isHidden()
    assert not widget.match_editor_group.isEnabled()
    assert widget.match_create_button.isEnabled()
    assert widget.match_create_from_element_button.isEnabled()
    assert not widget.match_delete_button.isEnabled()
    assert not widget.relations_hint_label.isHidden()
    assert widget.relations_tree.isHidden()
    assert not widget.relation_open_button.isEnabled()
    assert not widget.owner_detach_button.isEnabled()
    assert not widget.source_clear_button.isEnabled()
    widget.set_feature(None)
    assert not widget.isEnabled()
    assert widget.matches_group.isHidden()
    assert widget.relations_group.isHidden()


def test_language_change_updates_compact_actions_hints_without_editing(feature_widget, monkeypatch):
    widget = feature_widget
    widget.set_feature(ImagePrimitiveFeature(id="translated", kind=FeatureKind.REGION, description_human="author note"))
    widget.set_matches([])
    widget.set_relations("translated", [])
    cursor = widget.description_edit.textCursor()
    cursor.setPosition(3)
    widget.description_edit.setTextCursor(cursor)
    translations = {
        "Привязать": "Attach",
        "Привязать к выбранному элементу": "Attach to the selected element",
        "У признака пока нет связей.": "This feature has no relations.",
        "Описание для генерации": "Description for code generation",
    }
    monkeypatch.setattr(widget, "tr", lambda source: translations.get(source, source))
    QCoreApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert widget.owner_attach_button.text() == "Attach"
    assert widget.owner_attach_button.toolTip() == "Attach to the selected element"
    assert widget.owner_attach_button.accessibleName() == widget.owner_attach_button.toolTip()
    assert widget.relations_hint_label.text() == "This feature has no relations."
    assert widget.description_edit.accessibleName() == "Description for code generation"
    assert widget.description_edit.toPlainText() == "author note"
    assert widget.description_edit.textCursor().position() == 3
