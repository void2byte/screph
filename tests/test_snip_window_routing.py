"""One Selector window takes a hotkey snip when several Screph instances are running."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QWidget

from ai_agent.external.activity import ExternalAgentActivity, ExternalTaskSummary
from ai_agent.external.client import CLIENT_NAME_HEADER, client_label
from runtime.agent_hosts.mcp_server import McpClient
from screen_selector.tray.peer_channel import PeerEndpoint, PeerRequest, peer_endpoint_names
from screen_selector.tray.snip_router import ScreenSnipRouter, SelectorUseTracker, selector_window_state
from screen_selector.tray.snip_routing import (
    CHOOSE, DIRECT, OPEN, RECENT_USE_SECONDS, SnipWindowState, choose_snip_route,
)
from screen_selector.tray.snip_window_chooser import SnipWindowChooser, window_detail_lines, window_title_text


def _window(pid, **fields):
    return SnipWindowState(pid=pid, endpoint=f"screph-peer-{pid}", selector_open=True, **fields)


def test_recently_used_window_with_frames_takes_the_snip_otherwise_the_user_is_asked():
    assert RECENT_USE_SECONDS == 15.0
    idle = _window(10, project="A", frame_count=4, current_frame=1, seconds_since_use=400.0)
    used = _window(20, project="B", frame_count=7, current_frame=2, seconds_since_use=6.0)
    closed = SnipWindowState(pid=30)

    route = choose_snip_route([idle, used, closed])
    assert (route.kind, route.target) == (DIRECT, used)
    # The window in front now is the most recent of all.
    front = _window(40, project="C", frame_count=1, current_frame=0, active=True)
    assert choose_snip_route([idle, used, front]).target is front

    # Used a moment ago but with an empty timeline: no place is chosen there, so ask.
    empty = _window(50, project="D", seconds_since_use=3.0)
    route = choose_snip_route([idle, empty])
    assert (route.kind, route.target, route.preferred) == (CHOOSE, None, empty)
    assert route.candidates == (empty, idle)  # the most recently used window comes first
    # Sixteen seconds are not recent any more.
    late = _window(60, project="E", frame_count=2, current_frame=0, seconds_since_use=RECENT_USE_SECONDS + 1)
    assert choose_snip_route([idle, late]).kind == CHOOSE
    never = _window(70, project="F", frame_count=2, current_frame=0)
    assert choose_snip_route([never, idle]).preferred is idle

    # A running action recording takes the snip: any window can pass it on.
    assert choose_snip_route([idle, late], recording=True).target is late
    recorder = _window(65, project="R", records_actions=True)
    assert choose_snip_route([used, recorder]).target is recorder
    assert SnipWindowState.from_dict(recorder.to_dict()).records_actions

    # One open window needs no question; no open window opens one.
    assert choose_snip_route([closed, empty]).target is empty
    assert choose_snip_route([closed]).kind == OPEN and choose_snip_route([]).kind == OPEN
    # A pick that is already on the screen keeps the keys.
    picking = _window(80, project="G", snip_active=True)
    assert choose_snip_route([used, picking]).target is picking


def test_a_window_is_described_to_peers_and_read_back_defensively():
    state = _window(5, project="  Проект  бота ", project_location="agent2/game", frame_count=9,
                    current_frame=3, cursor_accent="gap", cursor_gap=4, seconds_since_use=2.5,
                    agent_in_use=True, agent_clients=("claude-code",), agent_objectives=("Разметка Overview",))
    copy = SnipWindowState.from_dict(state.to_dict(), endpoint="screph-peer-5")
    assert copy == SnipWindowState(**{**state.__dict__, "project": "Проект бота"})
    assert SnipWindowState.from_dict({"pid": "5"}) is None and SnipWindowState.from_dict([]) is None
    odd = SnipWindowState.from_dict({"pid": 7, "selector_open": 1, "frame_count": 2, "current_frame": 9,
                                     "cursor_accent": "middle", "cursor_gap": -1, "seconds_since_use": -4,
                                     "project": "x" * 900, "agent_clients": ["a"] * 40})
    assert odd is not None and not odd.selector_open and odd.current_frame is None and odd.cursor_gap is None
    assert odd.cursor_accent == "" and odd.seconds_since_use is None
    assert len(odd.project) == 200 and len(odd.agent_clients) == 5


def test_peers_answer_one_bounded_line_and_a_silent_peer_does_not_hold_the_question(qtbot):
    asked = []

    def handler(request):
        asked.append(request)
        return {"echo": request.get("op")}

    name = f"screph-peer-{os.getpid()}"
    endpoint = PeerEndpoint(handler, name=name)
    assert endpoint.listen() and endpoint.listen()
    if os.name == "nt":
        assert peer_endpoint_names("") == sorted({name, *peer_endpoint_names(name)})
        assert name not in peer_endpoint_names(name)
    answers = []
    request = PeerRequest([name, "screph-peer-999999999"], {"op": "describe"}, timeout_ms=1500)
    request.finished.connect(answers.append)
    request.start()
    qtbot.waitUntil(lambda: bool(answers), timeout=4000)
    assert answers == [{name: {"echo": "describe"}, "screph-peer-999999999": None}]
    assert asked == [{"op": "describe"}]

    # A handler that fails answers a refusal instead of leaving the peer waiting.
    broken = PeerEndpoint(lambda _request: 1 / 0, name=name + "1")
    assert broken.listen()
    answers.clear()
    request = PeerRequest([name + "1"], {"op": "snip"}, timeout_ms=1500)
    request.finished.connect(answers.append)
    request.start()
    qtbot.waitUntil(lambda: bool(answers), timeout=4000)
    assert answers == [{name + "1": {"error": "rejected"}}]
    endpoint.close()
    broken.close()
    empty = []
    request = PeerRequest([], {"op": "describe"})
    request.finished.connect(empty.append)
    request.start()
    qtbot.waitUntil(lambda: empty == [{}], timeout=2000)


class _Instance:
    """A Screph instance reduced to its router: a state, a local snip and a clock."""

    def __init__(self, pid, registry, **state):
        self.pid, self.state, self.taken, self.clock = pid, state, 0, [100.0]
        self.yields, self.routes, self.choosers, self.unavailable = [], [], [], []
        self.router = ScreenSnipRouter(
            local_state=lambda: SnipWindowState(pid=pid, selector_open=True, **self.state),
            take_local=self._take, notify=self.unavailable.append, pid=pid,
            endpoint_name=f"screph-peer-{9000000 + pid}",
            peer_names=lambda own: sorted(name for name in registry if name != own),
            chooser_factory=self._chooser, clock=lambda: self.clock[0])
        self.router.yielded.connect(self.yields.append)
        self.router.routed.connect(self.routes.append)
        assert self.router.start()
        registry.add(self.router.endpoint.name)

    def _take(self):
        self.taken += 1

    def _chooser(self, candidates, preferred):
        chooser = SnipWindowChooser(candidates, preferred)
        self.choosers.append(chooser)
        return chooser


@pytest.fixture
def instances(qtbot):
    registry, made = set(), []

    def make(pid, **state):
        instance = _Instance(pid, registry, **state)
        made.append(instance)
        return instance

    yield make
    for instance in made:
        instance.router.stop()


def test_every_instance_sees_the_press_and_exactly_one_window_takes_the_snip(instances, qtbot):
    first = instances(11, project="A", frame_count=3, current_frame=0, seconds_since_use=300.0)
    second = instances(22, project="B", frame_count=5, current_frame=1, seconds_since_use=4.0)
    third = instances(33, project="C", frame_count=2, current_frame=0)

    # The passive shortcut reaches all three at once.
    for instance in (third, first, second):
        instance.router.request()
    qtbot.waitUntil(lambda: second.taken == 1, timeout=5000)
    qtbot.wait(150)
    # The lowest process decided; the window used four seconds ago took the snip.
    assert (first.taken, second.taken, third.taken) == (0, 1, 0)
    assert [route.kind for route in first.routes] == [DIRECT] and first.routes[0].target.pid == 22
    assert second.routes == [] and third.routes == []
    assert second.yields == ["lower_pid"] and third.yields == ["lower_pid"]

    # Pressed again when the deciding instance is itself the recent one.
    for instance in (first, second, third):
        instance.clock[0] += 60
    first.state["seconds_since_use"], second.state["seconds_since_use"] = 2.0, 70.0
    for instance in (second, third, first):
        instance.router.request()
    qtbot.waitUntil(lambda: first.taken == 1, timeout=5000)
    qtbot.wait(150)
    assert (first.taken, second.taken, third.taken) == (1, 1, 0)


def test_an_instance_that_gets_its_copy_of_the_press_late_leaves_it_to_the_one_that_decided(instances, qtbot):
    first = instances(11, project="A", frame_count=3, current_frame=0, active=True)
    second = instances(22, project="B", frame_count=5, current_frame=1)
    # The higher process handles its copy before the lower one has seen the press.
    second.router.request()
    qtbot.waitUntil(lambda: first.taken == 1, timeout=5000)
    assert second.routes[0].target.pid == 11 and second.taken == 0
    first.router.request()  # the late copy of the same press
    qtbot.wait(200)
    assert first.yields == ["peer_first"] and first.routes == [] and first.taken == 1

    # A later press is a new one for everybody.
    for instance in (first, second):
        instance.clock[0] += 30
    first.router.request()
    second.router.request()
    qtbot.waitUntil(lambda: first.taken == 2, timeout=5000)
    qtbot.wait(150)
    assert (first.taken, second.taken) == (2, 0) and second.yields == ["lower_pid"]


def test_without_a_recent_window_the_user_picks_one_and_only_that_window_takes_the_snip(instances, qtbot):
    first = instances(11, project="Линия упаковки", project_location="packing/line", frame_count=3,
                      current_frame=0, seconds_since_use=900.0, agent_in_use=True,
                      agent_clients=("claude-code",), agent_objectives=("Панель пресса при масштабе 100 %",))
    second = instances(22, frame_count=5, current_frame=1, cursor_accent="gap", cursor_gap=2,
                       seconds_since_use=120.0)
    first.router.request()
    second.router.request()
    qtbot.waitUntil(lambda: bool(first.choosers), timeout=5000)
    chooser = first.choosers[0]
    qtbot.waitExposed(chooser)
    assert second.choosers == [] and first.taken == second.taken == 0
    rows = [chooser.list.item(index).text().split("\n") for index in range(chooser.list.count())]
    # The window used more recently comes first and is the one under the cursor.
    assert rows[0] == ["1. Несохранённый проект",
                       "Кадров: 5, выбрана граница перед кадром 3; использовалось 2 мин назад", "Процесс 22"]
    assert rows[1] == ["2. Линия упаковки — packing/line", "Кадров: 3, выбран кадр 1; использовалось 15 мин назад",
                       "Агент через MCP: claude-code — Панель пресса при масштабе 100 %", "Процесс 11"]
    assert chooser.list.currentRow() == 0 and chooser.windowTitle() == "Куда отправить снимок экрана"
    assert chooser.findChild(QLabel, "snipWindowPrompt").text().startswith("Открыто несколько окон Screph.")
    # Picking a window is the whole answer: there is no confirming button, only Cancel.
    assert [button.objectName() for button in chooser.findChildren(QPushButton)] == ["snipWindowCancel"]
    assert not chooser.cancel_button.isDefault() and not chooser.cancel_button.autoDefault()

    # While the question is open, another press belongs to it.
    second.router.request()
    qtbot.wait(450)
    assert second.yields[-1] == "already_routed" and len(first.choosers) == 1
    QTest.keyClick(chooser.list, Qt.Key.Key_2)  # the digit picks the window at once, from the list too
    qtbot.waitUntil(lambda: first.taken == 1, timeout=5000)
    assert second.taken == 0 and first.router.chooser is None

    # Esc cancels: nobody takes a snip.
    for instance in (first, second):
        instance.clock[0] += 30
    first.router.request()
    qtbot.waitUntil(lambda: len(first.choosers) == 2, timeout=5000)
    QTest.keyClick(first.choosers[1], Qt.Key.Key_Escape)
    qtbot.wait(300)
    assert (first.taken, second.taken) == (1, 0)

    # One click on a row picks that window: the other instance takes the snip.
    for instance in (first, second):
        instance.clock[0] += 30
    first.router.request()
    qtbot.waitUntil(lambda: len(first.choosers) == 3, timeout=5000)
    clicked = first.choosers[2]
    qtbot.waitExposed(clicked)
    assert clicked.list.currentRow() == 0
    # Arrows only move the highlight; nothing is taken until the click.
    QTest.keyClick(clicked.list, Qt.Key.Key_Down)
    QTest.keyClick(clicked.list, Qt.Key.Key_Up)
    qtbot.wait(250)
    assert (first.taken, second.taken) == (1, 0) and first.router.chooser is clicked
    row = clicked.list.visualItemRect(clicked.list.item(0)).center()
    QTest.mouseClick(clicked.list.viewport(), Qt.MouseButton.LeftButton, pos=row)
    qtbot.waitUntil(lambda: second.taken == 1, timeout=5000)
    assert first.taken == 1 and first.router.chooser is None

    # The chosen window may be gone by the time it is asked: the user is told.
    for instance in (first, second):
        instance.clock[0] += 30
    first.router.request()
    qtbot.waitUntil(lambda: len(first.choosers) == 4, timeout=5000)
    second.router.stop()
    QTest.keyClick(first.choosers[3].list, Qt.Key.Key_Return)  # Enter takes the highlighted window
    qtbot.waitUntil(lambda: bool(first.unavailable), timeout=6000)
    assert first.unavailable[0].pid == 22 and (first.taken, second.taken) == (1, 1)


def test_window_rows_name_the_place_on_the_timeline_and_the_agent():
    assert window_title_text(SnipWindowState(pid=1, project="game", project_location="hub/game")) == "game — hub/game"
    assert window_detail_lines(_window(3)) == [
        "Таймлайн пуст: снимок станет первым кадром; окно не использовалось", "Процесс 3"]
    assert window_detail_lines(_window(4, frame_count=6, cursor_accent="gap", cursor_gap=6, active=True))[0] == (
        "Кадров: 6, выбрана граница после последнего кадра; окно в работе сейчас")
    assert window_detail_lines(_window(5, frame_count=2, seconds_since_use=12.9, agent_in_use=True))[:2] == [
        "Кадров: 2; использовалось 12 с назад", "Агент через MCP: имя не сообщено"]


def test_the_application_learns_the_name_an_mcp_client_gave_itself(qapp):
    assert CLIENT_NAME_HEADER == "Mcp-Client-Name"
    assert client_label("  claude-code\n") == "claude-code" and client_label({"name": 1}) == ""
    assert client_label("Агент Ж" + "x" * 100) == "x" * 63  # printable ASCII only, bounded
    activity = ExternalAgentActivity()
    assert activity.snapshot()["clients"] == ()
    for name in ("codex-cli", "claude-code", "codex-cli", ""):
        activity.record_call("screph_app_status", McpClient(name))
    assert activity.snapshot()["clients"] == ("codex-cli", "claude-code")  # the latest caller first
    activity.update_tasks((ExternalTaskSummary("t", "Разметка", "external", "delegated", "running"),))
    snapshot = activity.snapshot()
    assert snapshot["in_use"] and snapshot["tasks"][0].objective == "Разметка"


def test_a_window_counts_as_used_while_it_or_its_dialog_is_in_front(qtbot):
    clock = [50.0]
    tracker = SelectorUseTracker(clock=lambda: clock[0])
    assert tracker.state() == (False, None)
    selector, other = QWidget(), QWidget()
    dialog = QDialog(selector)
    for widget in (selector, other, dialog):
        qtbot.addWidget(widget)
        widget.show()
    tracker.set_window(selector)
    tracker._focus_changed(selector.windowHandle())
    assert tracker.state() == (True, 0.0)
    tracker._focus_changed(dialog.windowHandle())  # a dialog of the window is still the window
    assert tracker.state() == (True, 0.0)
    clock[0] = 60.0
    tracker._focus_changed(other.windowHandle())  # the user went to another program or window
    clock[0] = 72.5
    assert tracker.state() == (False, 12.5)
    tracker._focus_changed(None)
    assert tracker.state() == (False, 12.5)
    tracker._focus_changed(selector.windowHandle())
    assert tracker.state() == (True, 0.0)
    tracker.set_window(None)
    assert tracker.state() == (False, None)

    # A window that is not there is not a destination; its agent is still named.
    state = selector_window_state(None, tracker, pid=77)
    assert (state.pid, state.selector_open, state.frame_count) == (77, False, 0)


def test_the_question_about_windows_is_translated_in_the_contexts_the_code_uses(qtbot, qapp):
    from pathlib import Path

    from PySide6.QtCore import QTranslator

    from screen_selector.tray.app import ScreenSelectorTrayApp

    def cyrillic(text):
        return any("а" <= letter.lower() <= "я" for letter in text)

    assert SnipWindowChooser.staticMetaObject.className() == "SnipWindowChooser"
    assert ScreenSelectorTrayApp.staticMetaObject.className() == "ScreenSelectorTrayApp"
    states = [
        _window(11, frame_count=0),
        _window(12, project="bot", frame_count=4, cursor_accent="gap", cursor_gap=4, active=True),
        _window(13, frame_count=4, cursor_accent="gap", cursor_gap=1, seconds_since_use=30.0, agent_in_use=True),
        _window(14, frame_count=4, current_frame=2, seconds_since_use=400.0, agent_in_use=True,
                agent_clients=("claude-code",)),
        SnipWindowState(pid=15, selector_open=True, frame_count=3),
    ]
    root = Path(__file__).resolve().parents[1] / "i18n"
    for locale in ("en_US", "zh_CN"):
        translator = QTranslator()
        assert translator.load(str(root / f"{locale}_auto.qm"))
        qapp.installTranslator(translator)
        try:
            chooser = SnipWindowChooser(states, states[1])
            qtbot.addWidget(chooser)
            shown = [chooser.windowTitle(), chooser.prompt.text(), chooser.cancel_button.text(),
                     *(chooser.list.item(row).text() for row in range(len(states)))]
            assert all(shown) and not any(cyrillic(text) for text in shown), (locale, shown)
            # Every row keeps its numbers: frames, the chosen place, the process.
            assert "4" in shown[4] and "12" in shown[4] and "claude-code" in shown[6]
            refusal = qapp.translate(
                "ScreenSelectorTrayApp",
                "Выбранное окно Screph (процесс {pid}) не приняло снимок. Повторите сочетание.")
            assert "{pid}" in refusal and not cyrillic(refusal), (locale, refusal)
        finally:
            qapp.removeTranslator(translator)
