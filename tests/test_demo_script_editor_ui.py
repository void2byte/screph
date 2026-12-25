from __future__ import annotations

import json
import pytest

from PySide6.QtCore import QCoreApplication, QEvent, Qt

from application_test_lab.demo_authoring import ScriptStore, default_scene, empty_script
from application_test_lab.demo_script_catalog import scene_cards
from application_test_lab.ui.demo_script_editor import DemoScriptEditor
from application_test_lab.ui.demonstrations_panel import DemonstrationsPanel


SCENARIO = "demo.program-overview"


def editor_for(qtbot, tmp_path, scenario=SCENARIO, *, store=None):
    editor = DemoScriptEditor(store=store or ScriptStore(root=tmp_path))
    qtbot.addWidget(editor)
    editor.set_scenario(scenario)
    return editor


def click(qtbot, widget):
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)


def test_score_draft_survives_scene_and_route_switches_and_blocks_preview(qtbot, tmp_path):
    editor = editor_for(qtbot, tmp_path)
    raw = "Речь 😀 [[skrep 00:"
    editor.text_fields["speech_text"].setPlainText(raw)
    assert not editor.buttons["preview"].isEnabled()
    editor.scenes.setCurrentRow(1)
    editor.scenes.setCurrentRow(0)
    assert editor.text_fields["speech_text"].toPlainText() == raw
    editor.set_scenario("demo.documentation-surfaces")
    editor.set_scenario(SCENARIO)
    assert editor.text_fields["speech_text"].toPlainText() == raw
    assert not editor.buttons["preview"].isEnabled()
    editor.text_fields["speech_text"].setPlainText("Речь [[skrep 00:01.000 nod 1.5s]]")
    assert editor.save()
    assert editor.buttons["preview"].isEnabled()
    assert editor.score.table.rowCount() == 1
    assert editor.score.clean_text.toPlainText() == "Речь"
    editor.resize(800, 640)
    editor.show()
    qtbot.waitExposed(editor)
    editor.tabs.setCurrentWidget(editor.score)
    click(qtbot, editor.score.edit_text)
    assert editor.tabs.currentWidget() is editor.texts


def test_browsing_and_translation_do_not_create_overrides(qtbot, tmp_path):
    editor = editor_for(qtbot, tmp_path)
    editor.scenes.setCurrentRow(1)
    QCoreApplication.sendEvent(editor, QEvent(QEvent.Type.LanguageChange))

    assert editor.document_for(SCENARIO) == empty_script(SCENARIO)
    assert not list(tmp_path.glob("*.json"))
    editor.show()
    editor.resize(800, 640)
    assert editor.minimumSizeHint().width() <= 800
    assert editor.minimumSizeHint().height() <= 640
    assert editor.notes.accessibleName()
    assert editor.search.accessibleName()


def test_inline_cue_alone_does_not_request_new_voice_clip(qtbot, tmp_path):
    editor = editor_for(qtbot, tmp_path)
    source = editor.text_fields["speech_text"].toPlainText()
    editor.text_fields["speech_text"].setPlainText(source + " [[skrep 00:01.000 nod 1.5s]]")
    assert "совпадает" in editor.speech_status.text()
    assert editor.buttons["preview"].isEnabled()


def test_text_notes_and_absolute_timing_survive_scene_route_and_language_changes(qtbot, tmp_path):
    editor = editor_for(qtbot, tmp_path)
    original_key = editor.scenes.currentItem().data(Qt.ItemDataRole.UserRole)
    editor.text_fields["visual_text"].setPlainText("Новый экранный текст")
    editor.text_fields["speech_text"].setPlainText("Отдельная короткая речь")
    editor.notes.setPlainText("Покажи результат у выбранного объекта")
    editor.minimum_seconds.setValue(3.5)
    enabled, duration = editor.timing_controls["pointer_move"]
    enabled.setChecked(True)
    duration.setValue(1.75)
    QCoreApplication.sendEvent(editor, QEvent(QEvent.Type.LanguageChange))
    assert editor.text_fields["speech_text"].toPlainText() == "Отдельная короткая речь"
    qtbot.waitUntil(lambda: editor.store.path_for(SCENARIO).exists(), timeout=3000)
    saved = editor.store.load(SCENARIO)["scenes"][original_key]
    assert saved["visual_text"] == "Новый экранный текст"
    assert saved["speech_text"] == "Отдельная короткая речь"
    assert saved["agent_notes"] == "Покажи результат у выбранного объекта"
    assert saved["minimum_seconds"] == 3.5
    assert saved["timing"] == {"pointer_move": 1.75}
    editor.scenes.setCurrentRow(1)
    editor.set_scenario("demo.setup-models-accounts")
    editor.set_scenario(SCENARIO)
    assert editor.notes.toPlainText() == saved["agent_notes"]
    assert editor.text_fields["speech_text"].toPlainText() == saved["speech_text"]
    assert "новый" in editor.speech_status.text().lower()


def test_added_commands_are_editable_and_mandatory_commands_cannot_be_removed(qtbot, tmp_path):
    editor = editor_for(qtbot, tmp_path)
    editor.add_kind.setCurrentIndex(editor.add_kind.findData("pause"))
    click(qtbot, editor.command_buttons["add"])
    editor.command_seconds.setValue(2.25)
    editor.add_kind.setCurrentIndex(editor.add_kind.findData("caption"))
    click(qtbot, editor.command_buttons["add"])
    editor.command_text.setPlainText("Рассмотрим область")
    editor.command_speech.setPlainText("Посмотрим на эту область")
    editor.add_kind.setCurrentIndex(editor.add_kind.findData("focus"))
    click(qtbot, editor.command_buttons["add"])
    editor.command_target.setCurrentIndex(editor.command_target.findData("explicit_run"))
    editor.command_list.setCurrentRow(4)
    assert not editor.command_buttons["delete"].isEnabled()
    click(qtbot, editor.command_buttons["up"])
    assert editor.command_list.currentRow() == 3
    assert not editor.command_buttons["delete"].isEnabled()
    click(qtbot, editor.buttons["save"])
    commands = editor.store.load(SCENARIO)["scenes"]["introduction"]["commands"]
    assert [command["kind"] for command in commands] == ["narration", "pause", "caption", "action", "focus"]
    assert commands[1]["seconds"] == 2.25
    assert commands[2]["speech_text"] == "Посмотрим на эту область"
    assert commands[4]["target"] == "explicit_run"
    assert {editor.add_kind.itemData(i) for i in range(editor.add_kind.count())} == {"pause", "caption", "focus"}


def test_save_failure_keeps_draft_across_selections_and_can_retry(qtbot, tmp_path):
    class FailingStore(ScriptStore):
        failing = True

        def save(self, document):
            if self.failing:
                raise OSError("диск недоступен")
            return super().save(document)

    store = FailingStore(tmp_path)
    editor = editor_for(qtbot, tmp_path, store=store)
    editor.notes.setPlainText("Важная несохранённая заметка")
    click(qtbot, editor.buttons["save"])
    assert "диск недоступен" in editor.status.text()
    editor.scenes.setCurrentRow(1)
    editor.set_scenario("demo.setup-models-accounts")
    editor.set_scenario(SCENARIO)
    assert editor.notes.toPlainText() == "Важная несохранённая заметка"
    store.failing = False
    click(qtbot, editor.buttons["save"])
    assert store.load(SCENARIO)["scenes"]["introduction"]["agent_notes"] == editor.notes.toPlainText()
    assert "диск недоступен" not in editor.status.text()


def test_invalid_speech_is_visible_and_preserved_until_corrected(qtbot, tmp_path):
    editor = editor_for(qtbot, tmp_path)
    editor.text_fields["speech_text"].clear()
    click(qtbot, editor.buttons["save"])
    assert "Не удалось" in editor.status.text()
    assert not editor.store.path_for(SCENARIO).exists()
    editor.scenes.setCurrentRow(1)
    editor.scenes.setCurrentRow(0)
    assert not editor.text_fields["speech_text"].toPlainText()
    editor.text_fields["speech_text"].setPlainText("Исправленная реплика")
    click(qtbot, editor.buttons["save"])
    assert editor.store.load(SCENARIO)["scenes"]["introduction"]["speech_text"] == "Исправленная реплика"


def test_stale_source_requires_review_acceptance_and_never_loses_draft(qtbot, tmp_path):
    store = ScriptStore(tmp_path)
    document = empty_script(SCENARIO)
    scene = default_scene(scene_cards(SCENARIO)[0])
    scene.update(source_hash="0" * 64, agent_notes="Сохранённая правка старой версии")
    document["scenes"]["introduction"] = scene
    store.path_for(SCENARIO).write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    editor = editor_for(qtbot, tmp_path, store=store)
    assert not editor.buttons["accept"].isHidden()
    editor.notes.setPlainText("Правка после проверки")
    click(qtbot, editor.buttons["save"])
    draft = store.load(SCENARIO)["scenes"]["introduction"]
    assert draft["source_hash"] == "0" * 64
    assert draft["agent_notes"] == "Правка после проверки"
    with pytest.raises(ValueError, match="Исходная сцена"):
        editor.document_for(SCENARIO)
    editor.close()
    editor = editor_for(qtbot, tmp_path, store=store)
    assert editor.notes.toPlainText() == "Правка после проверки"
    click(qtbot, editor.buttons["accept"])
    checked = store.load(SCENARIO)["scenes"]["introduction"]
    assert checked["source_hash"] == scene_cards(SCENARIO)[0].source_hash
    assert checked["agent_notes"] == "Правка после проверки"


def test_undo_reset_export_and_clipboard_are_local(qtbot, tmp_path):
    from PySide6.QtWidgets import QApplication

    editor = editor_for(qtbot, tmp_path)
    editor.notes.setPlainText("Исправить расположение подписи")
    click(qtbot, editor.buttons["save"])
    editor.notes.setPlainText("Дополненная заметка")
    click(qtbot, editor.buttons["undo"])
    assert editor.notes.toPlainText() == "Исправить расположение подписи"
    output = tmp_path / "exported.json"
    editor.export_json(output)
    assert json.loads(output.read_text(encoding="utf-8"))["scenes"]["introduction"]["agent_notes"] == editor.notes.toPlainText()
    click(qtbot, editor.buttons["copy"])
    assert "Исправить расположение подписи" in QApplication.clipboard().text()
    click(qtbot, editor.buttons["reset"])
    assert editor.document_for(SCENARIO)["scenes"] == {}
    assert editor.notes.toPlainText() == ""
    click(qtbot, editor.buttons["undo"])
    assert editor.notes.toPlainText() == "Исправить расположение подписи"


def test_embedded_scenes_disable_unsupported_timing_and_commands(qtbot, tmp_path):
    scenario = "demo.cv-practice-color"
    editor = editor_for(qtbot, tmp_path, scenario)
    row = next(index for index, card in enumerate(scene_cards(scenario)) if not card.commands_supported)
    editor.scenes.setCurrentRow(row)
    assert not editor.command_page.isEnabled()
    assert not editor.timing_page.isEnabled()
    assert editor.text_fields["speech_text"].isEnabled()
    editor.notes.setPlainText("Проверить реплику практики")
    click(qtbot, editor.buttons["save"])
    assert editor.store.load(scenario)["scenes"]


def test_panel_plan_owns_snapshot_and_active_run_allows_next_run_edits(qtbot, tmp_path):
    panel = DemonstrationsPanel(script_store=ScriptStore(tmp_path))
    qtbot.addWidget(panel)
    panel.editor.notes.setPlainText("Первая версия")
    with qtbot.waitSignal(panel.plan_requested) as emitted:
        click(qtbot, panel.run_selected)
    plan = emitted.args[0]
    scenario = panel.current_id()
    snapshot = json.loads(plan.parameters[scenario]["demo_script"])
    assert snapshot["scenes"]["introduction"]["agent_notes"] == "Первая версия"
    panel.set_running(True)
    assert panel.editor.notes.isEnabled()
    panel.editor.notes.setPlainText("Версия для следующего запуска")
    panel.editor.save()
    assert json.loads(plan.parameters[scenario]["demo_script"]) == snapshot
    assert panel.editor.document_for(scenario)["scenes"]["introduction"]["agent_notes"] == "Версия для следующего запуска"
    panel.set_running(False)
    panel.editor.scenarios.setCurrentIndex(1)
    assert panel.current_id() == panel.editor.scenarios.currentData()


def test_bad_saved_file_is_not_overwritten_by_browsing_or_debounce(qtbot, tmp_path):
    store = ScriptStore(tmp_path)
    path = store.path_for(SCENARIO)
    path.write_text("invalid JSON", encoding="utf-8")
    editor = editor_for(qtbot, tmp_path, store=store)
    editor.notes.setPlainText("Новый черновик")
    assert not editor.save()
    assert "Не удалось" in editor.status.text()
    editor.scenes.setCurrentRow(1)
    assert path.read_text(encoding="utf-8") == "invalid JSON"
    editor.scenes.setCurrentRow(0)
    assert editor.notes.toPlainText() == "Новый черновик"


def test_removed_scene_is_readonly_exportable_and_reset_can_be_undone(qtbot, tmp_path):
    from PySide6.QtWidgets import QApplication

    store = ScriptStore(tmp_path)
    document = empty_script(SCENARIO)
    orphan = default_scene(scene_cards(SCENARIO)[0])
    orphan.update(title="Удалённая авторская сцена", visual_text="Нужная старая подпись",
                  agent_notes="Не потерять примечание к удалённой сцене")
    document["scenes"]["obsolete.scene"] = orphan
    store.path_for(SCENARIO).write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    editor = editor_for(qtbot, tmp_path, store=store)
    row = next(row for row in range(editor.scenes.count())
               if editor.scenes.item(row).data(Qt.ItemDataRole.UserRole) == "obsolete.scene")
    editor.scenes.setCurrentRow(row)
    assert editor.text_fields["visual_text"].toPlainText() == orphan["visual_text"]
    assert editor.text_fields["visual_text"].isReadOnly()
    assert editor.notes.toPlainText() == orphan["agent_notes"]
    assert editor.notes.isReadOnly()
    assert editor.buttons["accept"].isHidden()
    output = tmp_path / "orphan-export.json"
    editor.export_json(output)
    assert json.loads(output.read_text(encoding="utf-8"))["scenes"]["obsolete.scene"] == orphan
    click(qtbot, editor.buttons["copy"])
    assert orphan["agent_notes"] in QApplication.clipboard().text()
    click(qtbot, editor.buttons["reset"])
    assert "obsolete.scene" not in editor.document_for(SCENARIO)["scenes"]
    editor.set_scenario("demo.setup-models-accounts")
    editor.set_scenario(SCENARIO)
    editor.scenes.setCurrentRow(row)
    click(qtbot, editor.buttons["undo"])
    assert editor.notes.toPlainText() == orphan["agent_notes"]
    editor.export_json(output)
    assert json.loads(output.read_text(encoding="utf-8"))["scenes"]["obsolete.scene"] == orphan


def test_old_result_remains_visible_until_explicit_accept_and_undo_restores_it(qtbot, tmp_path):
    store = ScriptStore(tmp_path)
    document = empty_script(SCENARIO)
    scene = default_scene(scene_cards(SCENARIO)[0])
    scene.update(source_hash="0" * 64, result_text="Старый результат", result_speech="Старая речь результата")
    document["scenes"]["introduction"] = scene
    store.path_for(SCENARIO).write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    editor = editor_for(qtbot, tmp_path, store=store)
    assert not editor.text_fields["result_text"].isHidden()
    assert editor.text_fields["result_text"].isReadOnly()
    assert editor.text_fields["result_speech"].toPlainText() == "Старая речь результата"
    assert "удалить старый результат" in editor.buttons["accept"].text()
    output = tmp_path / "result-export.json"
    editor.export_json(output)
    assert json.loads(output.read_text(encoding="utf-8"))["scenes"]["introduction"]["result_text"] == "Старый результат"
    click(qtbot, editor.buttons["accept"])
    assert editor.text_fields["result_text"].isHidden()
    assert not editor.document_for(SCENARIO)["scenes"]
    click(qtbot, editor.buttons["undo"])
    assert editor.text_fields["result_text"].toPlainText() == "Старый результат"
    assert not editor.text_fields["result_text"].isHidden()


def test_json_import_validates_and_saves_before_replacing_draft(qtbot, tmp_path):
    class Store(ScriptStore):
        failing = False

        def save(self, document):
            if self.failing:
                raise OSError("запись невозможна")
            return super().save(document)

    store = Store(tmp_path / "storage")
    editor = editor_for(qtbot, tmp_path, store=store)
    editor.notes.setPlainText("Текущий черновик")
    incoming = empty_script(SCENARIO)
    scene = default_scene(scene_cards(SCENARIO)[0])
    scene["agent_notes"] = "Импортированная заметка"
    incoming["scenes"]["introduction"] = scene
    path = tmp_path / "incoming.json"
    path.write_text("invalid json", encoding="utf-8")
    assert not editor.import_json(path)
    assert editor.notes.toPlainText() == "Текущий черновик"
    path.write_text(json.dumps(incoming, ensure_ascii=False), encoding="utf-8")
    store.failing = True
    assert not editor.import_json(path)
    assert editor.notes.toPlainText() == "Текущий черновик"
    assert not store.path_for(SCENARIO).exists()
    store.failing = False
    assert editor.import_json(path)
    assert editor.notes.toPlainText() == "Импортированная заметка"
    assert store.load(SCENARIO) == incoming
