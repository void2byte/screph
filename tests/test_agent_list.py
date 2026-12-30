"""Who stands in the list of agents and in which words, what the button says, and what a row does."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ai_agent.backends.contracts import CHATGPT_ACCOUNT
from ai_agent.conversations.coordination import LiveDialogue
from ai_agent.external.activity import call_label
from ai_agent.ui.agent_list import AgentList
from ai_agent.ui.agent_messages import MessageRecipient
from ai_agent.ui.agent_roster import AgentFacts, AgentRow, agent_rows, agents_summary
from ui_common.agents_button import AgentsButton, AgentsSummary, CodeAgent, agents_port
from tests.agents_stop_test_support import stop, written


class Commands:
    """What the rows would do: the name of the command and its agent."""

    def __init__(self):
        self.done = []

    def __getattr__(self, name):
        return lambda *about: self.done.append((name, *about))


@pytest.fixture
def commands():
    return Commands()


def dialogue(key, **about):
    return LiveDialogue(key=key, window=about.pop("window", key), title=about.pop("title", key),
                        show=lambda: None, **about)


def test_check_the_model_before_writing_and_keep_stop_first(commands):
    issue = "Ключ не задан"
    facts = AgentFacts(model_issue=issue)
    idle, = agent_rows(facts, commands)
    live, = agent_rows(AgentFacts(dialogues=(dialogue("d", hint=issue, needs_model=True),),
                                 on_screen=frozenset({"d"})), commands)
    for row in (idle, live):
        assert (row.detail, row.command, row.group) == (issue, "settings", "away")
    stopped, = agent_rows(replace(facts, all_stopped=True), commands)
    assert stopped.detail != issue and not stopped.command


def connected(number, agent="Claude Code", **about):
    return MessageRecipient(number, f"session-{number}", agent, about.pop("title", "разметка меню"),
                            about.pop("hint", "прочитает сразу"), False, **about)


def ago(minutes):
    return datetime.now(timezone.utc) - timedelta(minutes=minutes)


def lines(rows):
    return [(row.group, row.title, row.detail, row.command) for row in rows]


def test_each_agent_is_in_the_group_of_what_it_does(commands):
    facts = AgentFacts(
        dialogues=(
            dialogue("d1", title="поля формы", state="decision", detail="Удалить рамку", payment=CHATGPT_ACCOUNT),
            dialogue("d2", title="цвета", state="working", detail="Проверяю кадр", acted_at=ago(2), stop=lambda: None),
            dialogue("d3", title="обрыв", state="failed", resume=lambda: None),
            dialogue("d4", title="без дела"),
        ),
        connected=(
            connected("c1", state="working", detail="cv.describe_operation", since=ago(5)),
            connected("c2", "Codex", title="кнопки", state="question", detail="Какая кнопка\nглавная?"),
            connected("c3", title="ждёт", state="free", stopped=True, waiting=2),
            connected("c4", title="ушёл", state="away", waiting=1, since=ago(0)),
            connected("c5", title="старое", state="away", since=ago(9000)),
            connected("c6", title="остановлен и ушёл", state="away", stopped=True, waiting=1, since=ago(0)),
            connected("c7", title="остановлен давно", state="away", stopped=True, since=ago(9000)),
            connected("", title="на связи с 13:40", state="free", hint="прочитает по вашей команде"),
        ),
        code={"s": CodeAgent("free")})
    rows = agent_rows(facts, commands)
    here = datetime.now().strftime("%H:%M")
    assert lines(rows) == [
        ("waits", "Агент Screph · аккаунт ChatGPT · поля формы", "ждёт разрешения: Удалить рамку", ""),
        ("waits", "Агент Screph · ключ API · обрыв", "работа прервалась, ответа нет", "resume"),
        ("waits", "Codex · своё приложение · кнопки", "спрашивает: Какая кнопка главная?", ""),
        ("works", "Агент Screph · ключ API · цвета", "Проверяю кадр, 2 мин", "stop"),
        ("works", "Claude Code · разметка меню", "Описать операцию обработки, 5 мин", "stop"),
        ("free", "Claude Code · ждёт", "остановлен, сообщений ждёт: 2", "resume"),
        ("free", "Claude Code · своё приложение", "прочитает по вашей команде", ""),
        ("free", "Screph Code", "свободен", ""),
        ("away", "Claude Code · ушёл", f"с {here}, сообщений ждёт: 1", ""),
        ("away", "Claude Code · остановлен и ушёл", f"с {here}, остановлен, сообщений ждёт: 1", "resume"),
    ]
    # A command of one row concerns this agent alone.
    next(row for row in rows if row.title.endswith("разметка меню")).act()
    assert commands.done == [("stop_connected", facts.connected[0])]


def test_the_agent_of_screph_always_has_a_row_and_closed_access_says_so(commands):
    (screph, access) = agent_rows(AgentFacts(access=False, connected=(connected("c1", state="working"),)), commands)
    assert (screph.title, screph.detail, screph.command) == ("Агент Screph · ключ API", "свободен", "")
    assert (access.title, access.detail, access.command) == ("Подключённые агенты", "доступ закрыт", "settings")
    (screph,) = agent_rows(AgentFacts(screph_enabled=False, dialogues=(dialogue("d1"),)), commands)
    assert (screph.group, screph.detail, screph.command) == ("away", "выключен", "settings")


def test_a_free_dialogue_stands_in_the_list_only_while_it_has_something_to_say(commands):
    quiet = dialogue("d1", hint="прочитает сразу")
    def keys(**facts):
        return [row.key for row in agent_rows(AgentFacts(dialogues=(quiet,), **facts), commands)]
    assert keys() == ["screph"]
    assert keys(on_screen=frozenset({"d1"})) == ["screph:d1"]

    answered = AgentFacts(dialogues=(replace(quiet, answered_at="2026-01-02"),), since="2026-01-01")
    (row,) = agent_rows(answered, commands)
    assert row.key == "screph:d1" and row.new_answer
    (row,) = agent_rows(replace(answered, seen={"d1": "2026-01-03"}), commands)
    assert row.key == "screph" and not row.new_answer


def test_a_subagent_stands_under_its_parent_and_lifts_it_to_those_who_wait(commands):
    main = dialogue("main", window="window")
    child = dialogue("child", window="child", title="Проверить кадры", state="working", parent="window")
    # The subagent has ordered a part of its work from another one.
    grandchild = dialogue("grandchild", title="Сверить один", state="decision", detail="", parent="child")
    rows = agent_rows(AgentFacts(dialogues=(grandchild, child, main), connected=(connected("c1", state="working"),)),
                      commands)
    assert [(row.group, row.title, row.parent) for row in rows] == [
        ("waits", "Агент Screph · ключ API · main", ""), ("works", "Проверить кадры", "screph:main"),
        ("waits", "Сверить один", "screph:child"), ("works", "Claude Code · разметка меню", "")]
    assert rows[2].detail == "ждёт вашего решения"


def test_the_task_window_of_a_connected_agent_belongs_to_the_row_of_that_agent(commands):
    task = dialogue("d1", state="decision", detail="Сохранить проект", conversation_id="c1")
    (row, idle) = agent_rows(AgentFacts(dialogues=(task,), connected=(connected("c1", state="working"),)), commands)
    assert (row.key, row.group, row.detail) == ("agent:c1", "waits", "ждёт разрешения: Сохранить проект")
    assert idle.key == "screph"


def test_the_stop_of_all_agents_leaves_no_command_in_the_rows(commands):
    facts = AgentFacts(dialogues=(dialogue("d1", state="stopped", waiting=1, resume=lambda: None),),
                       connected=(connected("c1", state="working"),), all_stopped=True)
    rows = agent_rows(facts, commands)
    assert [(row.detail, row.command) for row in rows] == [("остановлен, сообщений ждёт: 1", ""), ("остановлен", "")]
    assert agents_summary(rows, all_stopped=True).caption == "Агенты остановлены"


def test_the_button_says_the_most_urgent_thing(commands):
    def summary(*states, code=None):
        rows = agent_rows(AgentFacts(connected=[connected(f"c{number}", state=state, detail="Да?")
                                                for number, state in enumerate(states)], code=code or {}), commands)
        return agents_summary(rows, all_stopped=False)
    assert summary() == AgentsSummary("Агенты", "Открыть окно «Агенты»")
    assert summary("working").caption == "Claude Code работает"
    assert summary("working", code={"s": CodeAgent("working")}).caption == "Работают: 2"
    waits = summary("working", "question", "question")
    assert (waits.caption, waits.attention) == ("Ждут вас: 2", True)
    assert "спрашивает: Да?" in waits.hint and "работает" in waits.hint


def test_call_label_names_the_domain_operation_without_arguments():
    relay = {"task_id": "t", "tool": "screph_call", "arguments": {"name": "cv.run_current", "arguments": {"x": 1}}}
    assert call_label("screph_app_task_tool", relay) == "cv.run_current"
    assert call_label("screph_call", {"name": "canvas.inspect_objects"}) == "canvas.inspect_objects"
    assert call_label("screph_app_status", {}) == "screph_app_status"


class Roster(QObject):
    changed = Signal()
    display_mode_changed = Signal()

    def __init__(self):
        super().__init__()
        self.rows, self.asked = (), 0

    def show(self, *rows):
        self.rows = rows
        self.changed.emit()

    def schedule(self):
        self.asked += 1

    def watch(self, _shown_list):
        pass


class Settings:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


@pytest.fixture
def shown():
    app = QApplication.instance() or QApplication([])
    window = SimpleNamespace(is_general=True, conversations=SimpleNamespace(shown=("d1", "")))
    roster, opened, acted = Roster(), [], []

    def row(key, group="works", **about):
        return AgentRow(f"screph:{key}", group, key, key, about.pop("detail", "работает"),
                        command=about.pop("command", ""),
                        open=lambda place: opened.append((key, place)), act=lambda: acted.append(key), **about)
    agents = AgentList(window, Settings(), roster)
    agents.resize(240, 420)
    agents.show()
    yield SimpleNamespace(app=app, agents=agents, tree=agents.tree, roster=roster, window=window, row=row,
                          opened=opened, acted=acted)
    agents.close()
    agents.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def texts(tree):
    return [[tree.topLevelItem(group).text(0), *(tree.topLevelItem(group).child(index).text(0)
             for index in range(tree.topLevelItem(group).childCount()))] for group in range(tree.topLevelItemCount())]


def button(shown, key):
    return next(item for item in shown.agents._commands() if item.property("rowKey") == f"screph:{key}")


def test_a_refresh_keeps_the_selection_and_the_focus(shown):
    tree, row = shown.tree, shown.row
    shown.roster.show(row("a", "waits"), row("d1"), row("b", command="stop"))
    assert texts(tree) == [["Ждут вас", "a\nработает"], ["Работают", "d1\nработает", "b\nработает"]]
    assert tree.currentItem().text(0).startswith("d1")  # the dialogue on screen beside the list

    tree.setCurrentItem(shown.agents._items["screph:a"])
    shown.roster.show(row("a", detail="ещё работает"), row("d1", "free"), row("b", command="stop", new_answer=True))
    assert texts(tree) == [["Работают", "a\nещё работает", "b\nновый ответ · работает"], ["Раньше", "d1\nработает"]]
    assert tree.currentItem().text(0).startswith("a\n")


def test_the_keyboard_opens_a_dialogue_and_reaches_the_stop(shown):
    tree, row = shown.tree, shown.row
    shown.roster.show(row("d1", "waits"), row("a", command="stop"))
    tree.setCurrentItem(shown.agents._items["screph:d1"])
    QTest.keyClick(tree, Qt.Key.Key_Down)
    assert tree.currentItem().text(0).startswith("a\n") and not shown.opened
    QTest.keyClick(tree, Qt.Key.Key_Return)
    shown.app.processEvents()
    assert shown.opened == [("a", shown.window)]
    stop_one = button(shown, "a")
    assert stop_one.focusPolicy() & Qt.FocusPolicy.TabFocus and stop_one.accessibleName() == "Остановить: a"
    stop_one.click()
    assert shown.acted == ["a"] and len(shown.opened) == 1


def test_a_row_does_not_leave_from_under_the_pointer(shown):
    row = shown.row
    shown.roster.show(row("d1", "waits"), row("a", command="stop"))
    stop_one = button(shown, "a")
    stop_one.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, True)
    shown.roster.show(row("d1", "waits"), row("a", "free"))
    assert button(shown, "a") is stop_one
    stop_one.click()
    assert shown.acted == []  # the agent has finished meanwhile
    QApplication.sendEvent(stop_one, QEvent(QEvent.Type.Leave))
    stop_one.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
    shown.app.processEvents()
    assert texts(shown.tree)[1][0] == "Раньше" and not shown.agents._commands()


def test_the_menu_changes_the_display_mode_and_the_column_stops_everyone(shown, stop):  # noqa: F811
    agents = shown.agents
    agents.menu_button.menu().aboutToShow.emit()
    assert agents.mode_actions["optimized"].isChecked() and agents.practice_action.text().startswith("Схема")
    changes = []
    agents._roster.display_mode_changed.connect(lambda: changes.append(True))
    agents.mode_actions["quiet"].trigger()
    assert changes == [True]
    assert agents._settings.values == {"ai_agent.action_display_mode": "quiet"}

    assert agents.stop_all.isHidden()  # nobody works
    shown.roster.show(shown.row("a"))
    assert agents.stop_all.isVisible() and agents.stop_all.text() == "Остановить всех"
    agents.stop_all.click()
    written()
    assert stop.active()
    shown.roster.show()
    agents.stop_all.refresh()
    assert agents.stop_all.isVisible() and agents.stop_all.text() == "Разрешить продолжить"
    agents.stop_all.click()
    written()
    assert not stop.active()


def test_the_width_of_the_button_does_not_depend_on_its_words(shown):
    port, seen = agents_port(), []
    button = AgentsButton()
    width = button.sizeHint().width()
    try:
        for caption in ("Ждут вас: 2", "Очень длинное имя агента работает"):
            port.publish(AgentsSummary(caption, "подробно", True), lambda window: seen.append(window) or window)
            assert button.sizeHint().width() == width and button.toolTip() == f"{caption}\nподробно"
            assert button.accessibleName() == caption
        assert button.text().endswith("…")
        button.click()
        assert seen == [button]
    finally:
        port.publish(None, None)
        button.deleteLater()


def test_a_click_beside_the_rows_opens_nothing(shown):
    shown.roster.show(shown.row("d1", "waits"))
    group = shown.tree.visualItemRect(shown.tree.topLevelItem(0)).center()
    QTest.mouseClick(shown.tree.viewport(), Qt.MouseButton.LeftButton, pos=group)
    shown.app.processEvents()
    assert shown.opened == []
    item = shown.tree.visualItemRect(shown.agents._items["screph:d1"])
    QTest.mouseClick(shown.tree.viewport(), Qt.MouseButton.LeftButton, pos=item.topLeft() + QPoint(20, 10))
    shown.app.processEvents()
    assert [key for key, _window in shown.opened] == ["d1"]


def past(session, title, **about):
    return {"id": session, "title": title, "agent": about.pop("agent", "Агент Screph"), "subtitle": "Screph",
            "changed": "2025-03-04T10:00:00+00:00", **about}


def test_a_dialogue_has_one_row_whoever_leads_it(shown):
    row, tree = shown.row, shown.tree
    shown.agents.show_history((
        past("s1", "поля формы", agent="Claude Code", conversation_id="c1"), past("s2", "цвета"), past("d1", "меню"),
        past("s4", "кнопки", agent="Codex", conversation_id="c4"),
        past("s5", "Зрачок", category="image_processing"), past("s6", "старое", archived=True)))
    shown.roster.show(
        AgentRow("agent:c1", "waits", "Claude Code", "Claude Code · поля формы", "ждёт решения", subject="поля формы"),
        row("s2", command="stop", subject="цвета"),
        AgentRow("agent:c4", "away", "Codex", "Codex · кнопки", "сообщений ждёт: 1", subject="кнопки"),
        AgentRow("agent:new", "free", "Claude Code", "Claude Code · своё приложение", "прочтёт сразу"),
        AgentRow("access", "away", "Подключённые агенты", "Подключённые агенты", "доступ закрыт", command="settings"),
        AgentRow("screph", "free", "Агент Screph", "Агент Screph · ключ API", "свободен"))
    assert texts(tree) == [
        ["Ждут вас", "поля формы\nClaude Code · ждёт решения"],
        ["Работают", "цвета\ns2 · работает"],
        ["Раньше", "Claude Code · своё приложение\nпрочтёт сразу", "Подключённые агенты\nдоступ закрыт",
         "меню\nАгент Screph · 04.03.2025", "кнопки\nCodex · сообщений ждёт: 1"],
        ["▸ Обработка изображений: 1"], ["▸ Архив: 1"]]
    assert tree.currentItem().text(0).startswith("меню")  # the dialogue on screen

    shown.agents.show_history((past("d1", "меню"),))
    shown.roster.show(shown.roster.rows[4])
    assert texts(tree) == [["Раньше", "меню\nАгент Screph · 04.03.2025"]]  # no connected agent has worked here


def test_a_closed_group_opens_by_a_click_and_for_the_dialogue_on_screen(shown):
    tree = shown.tree
    old = (past("d1", "меню"), past("s6", "старое", archived=True), past("s7", "ещё", archived=True))
    shown.agents.show_history(old)
    heading = tree.topLevelItem(1)
    assert heading.data(0, Qt.ItemDataRole.AccessibleTextRole) == "Архив: 2, свёрнуто"
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(heading).center())
    shown.app.processEvents()
    assert texts(tree)[1][0] == "▾ Архив: 2" and len(texts(tree)[1]) == 3
    tree.setCurrentItem(tree.topLevelItem(1))
    QTest.keyClick(tree, Qt.Key.Key_Return)
    shown.app.processEvents()
    assert texts(tree)[1] == ["▸ Архив: 2"] and tree.currentItem().text(0) == "▸ Архив: 2"
    shown.window.conversations.shown = ("s7", "")
    shown.agents.refresh(at_once=True)
    assert tree.currentItem().text(0).startswith("ещё")


def test_the_list_of_one_subject_has_no_other_agents(shown):
    shown.window.is_general = False
    shown.roster.show(shown.row("a"))
    shown.agents.show_history((past("d1", "Зрачок", category="image_processing"),))
    assert texts(shown.tree) == [["Раньше", "Зрачок\n04.03.2025"]]
