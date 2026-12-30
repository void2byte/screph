"""The chat says whether the Screph agent can answer, and shows the models which the account has."""

from dataclasses import replace
import sys
from types import SimpleNamespace

import pytest

from ai_agent.conversations.store import ConversationStore
from ai_agent.ui import model_access_watch
from llm.core.chatgpt import ChatGPTModel, ChatGPTState
from tests.test_agent_conversation_subject import chat  # noqa: F401
from tests.test_ai_agent_element_commands import commands  # noqa: F401
from tests.test_ai_agent_request_execution import provider  # noqa: F401

MODELS = (ChatGPTModel("gpt-a", "GPT A", ("text",), default=True), ChatGPTModel("gpt-b", "GPT B", ("text",)))


class Account:
    """The ChatGPT account of the program; no Codex process and no request."""

    runtime_error = ""
    executable = sys.executable

    def __init__(self):
        self.snapshot, self.answer, self.checks = ChatGPTState(), ChatGPTState("ready", models=MODELS), 0

    def become(self, state):
        self.snapshot = replace(state, revision=self.snapshot.revision + 1)

    def refresh(self, *, cancelled=None):
        self.checks += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        self.become(self.answer)
        return self.snapshot


@pytest.fixture
def account(monkeypatch):
    service = Account()
    monkeypatch.setattr("llm.core.chatgpt.get_chatgpt_service", lambda settings: service)
    monkeypatch.setattr(model_access_watch, "LOOK_AGAIN_MS", 50)
    return service


@pytest.fixture
def codex(account, chat):  # noqa: F811
    """The dialogue on the screen goes to Codex with a model named in the settings."""

    def show(model="gpt-b"):
        window = chat.window
        ConversationStore(window.store).select("codex", model, profile_id="chatgpt")
        window.conversations.refresh()
        views = window.views
        combo = views.conversation_controls.model
        return SimpleNamespace(window=window, gear=views.settings_button, combo=combo, status=views.status_label,
                               titles=lambda: [combo.itemText(row) for row in range(combo.count())])

    return show


def test_the_models_come_from_the_account_without_a_visit_to_the_settings(codex, account, qtbot):
    shown = codex()
    qtbot.waitUntil(lambda: shown.status.isHidden())
    assert shown.titles()[1:] == ["GPT A", "GPT B"] and shown.combo.currentText() == "GPT B"
    assert "недоступен" not in shown.gear.toolTip() and account.checks == 1


def test_a_model_which_the_account_has_not_is_marked(codex, account, qtbot):
    account.become(account.answer)
    shown = codex("gpt-old")
    assert shown.combo.currentText() == "gpt-old · нет в аккаунте"
    assert not shown.combo.model().item(shown.combo.currentIndex()).isEnabled()
    assert shown.combo.currentData() == "gpt-old" and shown.combo.isEnabled()


def test_without_a_connection_the_button_of_the_settings_says_so(codex, account, qtbot, monkeypatch):
    opened = []
    monkeypatch.setattr("ai_agent.ui.workspace.open_agent_settings", lambda: opened.append(True))
    account.executable = "C:/not-installed/codex.exe"
    shown = codex()
    assert "Компонент Codex для аккаунта ChatGPT не установлен" in shown.gear.toolTip()
    assert shown.titles() == ["Нет доступных моделей"] and not shown.combo.isEnabled()
    assert account.checks == 0
    shown.gear.click()
    assert opened == [True]
    account.executable = sys.executable  # installed and signed in on the settings page meanwhile
    qtbot.waitUntil(lambda: "недоступен" not in shown.gear.toolTip())
    assert shown.combo.isEnabled() and shown.combo.currentText() == "GPT B"


def test_a_check_without_an_answer_is_not_repeated_by_itself(codex, account, qtbot):
    account.answer = RuntimeError("broken")
    codex()
    qtbot.waitUntil(lambda: account.checks == 1)
    qtbot.wait(400)
    assert account.checks == 1


def test_another_executor_is_judged_by_its_own_connection(codex, account, qtbot):
    account.become(ChatGPTState("signed_out"))
    shown = codex()
    assert "Вход в ChatGPT не выполнен" in shown.gear.toolTip()
    shown.window.conversations.select_backend("openhands")
    assert "Подключение к модели" in shown.gear.toolTip() and "ключ API" in shown.gear.toolTip()
