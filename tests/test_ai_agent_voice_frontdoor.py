from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QLabel

from ai_agent.ui import selector_integration as selector_ui
from ai_agent.ui.action_card import AgentActionRecordCard
from ai_agent.ui.voice_settings import AgentVoiceSettingsTab
from tests.test_ai_agent_element_commands import commands


class _Workspace:
    """An agent window that has no way to send: dictation must not need one."""

    def __init__(self, runtime):
        self.runtime = runtime
        self.busy = False
        self.locked = False
        self.draft = []
        self.kept = []
        self.sent = []
        self.status = ""
        self.views = SimpleNamespace(status_label=SimpleNamespace(
            setText=lambda text: setattr(self, "status", text)
        ))
    def has_live_task(self):
        return self.busy
    def conversation_navigation_locked(self):
        return self.locked
    def set_initial_task(self, text, *, repeat):
        assert repeat
        self.draft.append(text)
    def submit_initial_task(self, text):
        self.sent.append(text)
    def keep_for_later(self, text, *, repeat):
        assert repeat
        self.kept.append(text)


@pytest.fixture
def voice_host(commands, monkeypatch):
    host = SimpleNamespace(canvas_controller=commands.canvas, project_undo_service=commands.history,
                           workspace=_Workspace(commands.runtime), contexts=[], shown=[])
    monkeypatch.setattr(selector_ui, "ensure_selector_agent_runtime", lambda _: commands.runtime)

    def open_workspace(parent, **kwargs):
        assert parent is host and kwargs["runtime"] is commands.runtime
        host.contexts.append(kwargs["context"])
        host.ai_agent_workspace = host.workspace
        return host.workspace

    monkeypatch.setattr(selector_ui, "open_agent_workspace", open_workspace)
    monkeypatch.setattr(selector_ui, "show_agent_workspace", host.shown.append)
    commands.canvas.set_selection_set(element_ids=["2"], reason="before_voice")
    return host


def test_dictated_task_waits_in_the_draft_with_the_selection_of_its_recording(commands, voice_host):
    captured = selector_ui.prepare_selector_voice_task(voice_host)
    commands.canvas.set_selection_set(element_ids=["4"], reason="during_voice")

    assert selector_ui.stage_selector_voice_task(
        voice_host, "Удали выбранные рамки", voice_context=captured) is voice_host.workspace

    assert voice_host.workspace.draft == ["Удали выбранные рамки"] and not voice_host.workspace.status
    context = voice_host.contexts[0]
    assert context.competence == "canvas" and context.source == "selector"
    session = commands.runtime.create_tool_session(commands.request, context)
    query = session.invoke("canvas.query_elements", {"selected_only": True})
    assert [item["id"] for item in query.payload["output"]["elements"]] == ["2"]


def test_checkmark_sends_once_and_a_project_change_keeps_the_words(voice_host):
    captured = selector_ui.prepare_selector_voice_task(voice_host)
    selector_ui.stage_selector_voice_task(voice_host, "Проверь", voice_context=captured, send=True)
    voice_host.canvas_controller._source_revision += 1
    selector_ui.stage_selector_voice_task(voice_host, "Старый кадр", voice_context=captured, send=True)
    assert voice_host.workspace.sent == ["Проверь"]
    assert voice_host.workspace.draft == ["Старый кадр"]


@pytest.mark.parametrize("busy", ["task", "navigation"])
def test_dictation_leaves_the_running_task_alone(commands, voice_host, busy):
    window = voice_host.ai_agent_workspace = voice_host.workspace
    captured = selector_ui.prepare_selector_voice_task(voice_host)
    window.busy = busy == "task"
    window.locked = busy == "navigation"

    selector_ui.stage_selector_voice_task(voice_host, "Следующая задача", voice_context=captured)

    assert window.kept == ["Следующая задача"] and voice_host.shown == [window]
    assert not voice_host.contexts  # A new context would cancel the running task.
    assert not window.status  # The window itself says when the words can be sent.


@pytest.mark.parametrize("change,notice", [("frame", "Проект изменился"), ("project", "другой проект")])
def test_dictation_outlives_a_project_change_without_the_old_subject(commands, voice_host, change, notice):
    captured = selector_ui.prepare_selector_voice_task(voice_host)
    if change == "frame":
        commands.canvas._source_revision += 1
    else:
        voice_host.project_undo_service = SimpleNamespace(project_generation=7, current_entry_id=lambda: None)
    commands.canvas.set_selection_set(element_ids=["4"], reason="after_change")

    selector_ui.stage_selector_voice_task(voice_host, "Проверь рамку", voice_context=captured)

    assert voice_host.workspace.draft == ["Проверь рамку"]
    assert notice in voice_host.workspace.status
    assert voice_host.contexts[0].metadata["selected_element_ids"] == ["4"]


def test_dictation_needs_an_enabled_agent(commands, voice_host):
    commands.settings.values["ai_agent.enabled"] = False
    with pytest.raises(RuntimeError, match="Агент Screph выключен"):
        selector_ui.prepare_selector_voice_task(voice_host)


def test_voice_settings_project_common_role_and_common_switch(commands, qtbot):
    widget = AgentVoiceSettingsTab(commands.settings)
    qtbot.addWidget(widget)
    assert widget.model_selector._role == "agent"
    assert widget.model_label.text() == "Модель по умолчанию для агента:"
    assert "для текста и голоса" in widget.enabled_checkbox.text()
    changed = []
    widget.settings_changed.connect(changed.append)
    widget.enabled_checkbox.setChecked(False)
    assert changed == [{"ai_agent": {"enabled": False}}]
    commands.settings.values["ai_agent.enabled"] = True
    widget.load_config()
    assert widget.enabled_checkbox.isChecked()
    assert len(changed) == 1


def test_review_card_displays_full_ids_and_literal_names(commands, qtbot):
    commands.service.DISPLAY_LIMIT = 1
    query = commands.service.query({})
    _, preview = commands.service.prepare(query["query_ref"], "delete", {})
    card = AgentActionRecordCard()
    qtbot.addWidget(card)
    card.show_record({"action_kind": "canvas.delete_elements", "title": "<b>untrusted name</b>",
                      "metadata": {"preview_payload": preview}})
    card.details_toggle.click()
    assert card.command_details.isReadOnly()
    assert "1, 2, 3, 4" in card.command_details.toPlainText()
    assert card.title_label.textFormat() == Qt.TextFormat.PlainText
