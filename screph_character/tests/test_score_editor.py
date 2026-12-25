"""The score form edits the author's document, including Unicode and Undo."""
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QStandardItem, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget

from screph_character.action_catalog import TARGET_ACTIONS
from screph_character.score_editor import SpeechScoreEditor
from screph_character.speech_score import parse_score


def score_for(qtbot, text="Привет!"):
    host = QWidget()
    layout = QVBoxLayout(host)
    speech = QPlainTextEdit(host)
    speech.setPlainText(text)
    result = QPlainTextEdit(host)
    result.setPlainText("Готово!")
    score = SpeechScoreEditor(speech, result, host)
    layout.addWidget(speech)
    layout.addWidget(result)
    layout.addWidget(score)
    qtbot.addWidget(host)
    host.resize(700, 850)
    host.show()
    qtbot.waitExposed(host)
    host.activateWindow()
    qtbot.waitUntil(host.isActiveWindow)
    return host, speech, result, score


def click(qtbot, button):
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)


def test_insert_edit_delete_are_single_document_undo_blocks(qtbot):
    host, speech, result, score = score_for(qtbot)
    speech.moveCursor(QTextCursor.MoveOperation.End)
    score.at_seconds.setValue(1.2)
    score.action.setCurrentIndex(score.action.findData("nod"))
    score.seconds.setValue(1.5)
    click(qtbot, score.insert)
    first = speech.toPlainText()
    assert first == "Привет![[skrep 00:01.200 nod 1.5s]]"
    assert score.clean_text.toPlainText() == "Привет!"
    assert score.table.rowCount() == 1
    score.insert.setFocus()
    qtbot.keyClick(score.insert, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert speech.toPlainText() == "Привет!"
    qtbot.keyClick(score.insert, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert speech.toPlainText() == first
    score.at_seconds.setValue(4)
    click(qtbot, score.update)
    changed = speech.toPlainText()
    assert parse_score(changed).cues[0].at_seconds == 4
    speech.undo()
    assert speech.toPlainText() == first
    speech.redo()
    click(qtbot, score.delete)
    assert speech.toPlainText() == "Привет!"
    speech.undo()
    assert speech.toPlainText() == changed


def test_unicode_span_and_source_switch_edit_only_selected_document(qtbot):
    raw = "😀 Здесь [[skrep 00:01.000 nod 1.5s]] текст."
    _, speech, result, score = score_for(qtbot, raw)
    # Select from the actual table; parser offsets must account for emoji.
    score.table.clearSelection()
    score.table.setCurrentCell(-1, -1)
    score.table.setCurrentCell(0, 0)
    assert speech.textCursor().selectedText() == "[[skrep 00:01.000 nod 1.5s]]"
    click(qtbot, score.delete)
    assert speech.toPlainText() == "😀 Здесь  текст."
    speech.undo()
    assert speech.toPlainText() == raw
    score.source_choice.setCurrentIndex(1)
    result.moveCursor(QTextCursor.MoveOperation.End)
    score.at_seconds.setValue(3)
    click(qtbot, score.insert)
    assert len(parse_score(result.toPlainText()).cues) == 1
    assert speech.toPlainText() == raw


def test_invalid_draft_has_diagnostic_and_error_span_without_moving_caret(qtbot):
    host, speech, result, score = score_for(qtbot)
    speech.moveCursor(QTextCursor.MoveOperation.End)
    speech.insertPlainText(" 😀 [[skrep 00:")
    raw = speech.toPlainText()
    caret = speech.textCursor().position()
    assert "Исправьте" in score.diagnostic.text()
    assert not score.insert.isEnabled()
    assert not score.update.isEnabled()
    assert not score.clean_text.toPlainText()
    assert speech.textCursor().position() == caret
    with qtbot.waitSignal(score.edit_text_requested) as emitted:
        click(qtbot, score.edit_text)
    assert emitted.args == [speech]
    assert speech.textCursor().selectedText() == "[[skrep 00:"
    assert speech.toPlainText() == raw
    speech.undo()
    assert score.insert.isEnabled()


def test_overlap_rejected_without_changing_document_or_undo(qtbot):
    raw = "[[skrep 00:01.000 nod 1.5s]] Рассказ. [[skrep 00:04.000 wave 2s]]"
    host, speech, result, score = score_for(qtbot, raw)
    score.table.setCurrentCell(1, 0)
    score.at_seconds.setValue(1.5)
    click(qtbot, score.update)
    assert "Метка не изменена" in score.diagnostic.text()
    assert speech.toPlainText() == raw
    assert not speech.document().isUndoAvailable()


def test_cross_source_overlap_is_reported_and_rejected(qtbot):
    _, speech, result, score = score_for(qtbot, "Начало [[skrep 00:01.000 nod 1.5s]]")
    score.source_choice.setCurrentIndex(1)
    result.moveCursor(QTextCursor.MoveOperation.End)
    score.at_seconds.setValue(1.5)
    click(qtbot, score.insert)
    assert "Метка не изменена" in score.diagnostic.text()
    assert result.toPlainText() == "Готово!"
    result.insertPlainText(" [[skrep 00:01.500 nod 1s]]")
    assert not score.valid_scores()
    assert "overlap" in score.diagnostic.text()
    assert score._highlighters[1].error_span is not None


def test_bound_source_readonly_limit_and_language_change(qtbot):
    raw = " ".join(f"[[skrep 00:{index * 2:02}.000 nod 1s]]" for index in range(8)) + " Рассказ."
    host, speech, result, score = score_for(qtbot, raw)
    assert score.table.rowCount() == 8
    assert not score.insert.isEnabled()
    assert TARGET_ACTIONS.isdisjoint({score.action.itemData(i) for i in range(score.action.count())})
    speech.setReadOnly(True)
    score.refresh()
    assert not score.update.isEnabled()
    assert not score.delete.isEnabled()
    QCoreApplication.sendEvent(score, QEvent(QEvent.Type.LanguageChange))
    assert speech.toPlainText() == raw
    assert score.table.accessibleName()
    assert score.edit_text.accessibleName()


def item_wrappers():
    return {id(wrapper) for wrapper in shiboken6.getAllValidWrappers() if isinstance(wrapper, QStandardItem)}


def test_hidden_result_row_is_switched_without_wrapping_its_native_item(qtbot):
    """PySide keeps a wrapper taken with ``model().item()`` after Qt deletes the item.

    The next Qt object at that address reaches Python as a QStandardItem:
    ``tests/test_demo_live_editor.py`` ended with an access violation in the
    ``event.type()`` of the inventory's application-wide event filter.
    """
    host = QWidget()
    layout = QVBoxLayout(host)
    speech, result = QPlainTextEdit(host), QPlainTextEdit(host)
    before = item_wrappers()
    score = SpeechScoreEditor(speech, result, host)
    for widget in (speech, result, score):
        layout.addWidget(widget)
    qtbot.addWidget(host)
    host.show()
    model = score.source_choice.model()
    row = model.index(1, score.source_choice.modelColumn())
    assert model.flags(row) & Qt.ItemFlag.ItemIsEnabled

    score.source_choice.setCurrentIndex(1)
    result.hide()
    score.refresh()

    assert not model.flags(row) & Qt.ItemFlag.ItemIsEnabled
    assert model.flags(row) & Qt.ItemFlag.ItemIsSelectable  # only the availability changed
    assert score.source_choice.currentIndex() == 0

    result.show()
    score.refresh()

    assert model.flags(row) & Qt.ItemFlag.ItemIsEnabled
    assert item_wrappers() == before


def test_screenshot_component(qtbot, tmp_path):
    host, _, _, score = score_for(qtbot, "Покажем результат. [[skrep 00:01.200 nod 1.5s]] Теперь продолжим. [[skrep 00:04.000 wave 2.2s]]")
    assert score.table.rowCount() == 2
    assert "[[" not in score.clean_text.toPlainText()
    assert host.grab().save(str(tmp_path / "speech-score-editor.png"))
