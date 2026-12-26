"""The agent window and old dialogues: nothing disappears by age, an archived one comes back by a click."""
from datetime import datetime, timedelta, timezone
import errno
import json
import os
import threading
import time

import pytest
from PySide6.QtCore import Qt

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.chat.session_storage import dialogue_storage
from ai_agent.chat.workspace_state import AgentWorkspaceState, AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.ageing import AgeingPeriods, age_dialogues
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.history import AgentHistoryStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from llm.core.connections import LLMConnectionService
from screph_storage import archive
from screph_storage.policy import StoragePolicy
from tests.test_ai_agent_chat_session_runtime import _FakeSettingsManager


@pytest.fixture(autouse=True)
def machine(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "machine"))


@pytest.fixture
def root(tmp_path):
    return tmp_path / "sessions"


def dialogue(root, session_id, *, age_days=0.0, text="Старый вопрос", metadata=None):
    """A finished dialogue whose files and timestamps are ``age_days`` old."""
    store = AgentWorkspaceStore(sessions_root=root, session_id=session_id, mirror_project_history=False)
    store.ensure_session(metadata or {"competence": "canvas"})
    store.append_message(role="user", content=text)
    store.append_message(role="assistant", content="Ответ: " + text)
    then = datetime.now(timezone.utc) - timedelta(days=age_days)
    for path in (store.paths.session_json, store.paths.messages_jsonl):
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if (
            path.suffix == ".jsonl") else [json.loads(path.read_text(encoding="utf-8"))]
        for row in rows:
            row["created_at"] = then.isoformat(timespec="microseconds")
        path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    store.refresh_session_index()
    for path in store.paths.session_dir.rglob("*"):
        os.utime(path, (then.timestamp(),) * 2)
    return store


@pytest.fixture
def open_window(qtbot, tmp_path, root, monkeypatch):
    monkeypatch.setattr(LLMConnectionService, "list_available_models", lambda *a, **kw: [])
    windows = []

    def create(store=None, state=None):
        runtime = AIAgentRuntime(
            settings_manager=_FakeSettingsManager({"ai_agent.agent.default_backend": "custom"}),
            history_store=AgentHistoryStore(history_path=tmp_path / "history.jsonl", mirror_project_history=False))
        states = AgentWorkspaceStateStore(path=tmp_path / "ui.json")
        if state is not None:
            states.save(state)
        window = AgentWorkspaceWindow(runtime=runtime, store=store, state_store=states,
                                      context=AgentContextSnapshot("workspace", competence="canvas"))
        qtbot.addWidget(window, before_close_func=lambda item: item._task_state.cancel())
        conversation_coordinator().register(window)
        windows.append(window)
        return window

    yield create
    for window in reversed(windows):
        conversation_coordinator().unregister(window)
        window.close()


def test_opening_the_window_deletes_no_old_dialogue(root, open_window):
    old = dialogue(root, "old", age_days=4000)
    window = open_window(AgentWorkspaceStore(sessions_root=root, mirror_project_history=False))
    assert old.paths.messages_jsonl.is_file()
    assert "old" in {row["id"] for row in window.views.history_panel._rows}


def archive_old(root):
    policy = StoragePolicy(min_free_gb=0)
    receipt = age_dialogues(root, AgeingPeriods(30, 90), policy)
    assert receipt["status"] == "done" and not receipt["issues"], receipt


def click(panel, identity, qtbot):
    item = next(panel.entries.item(index) for index in range(panel.entries.count())
                if panel.entries.item(index).data(Qt.ItemDataRole.UserRole) == identity)
    panel.entries.scrollToItem(item)
    # The history queues the selection until the click has left the old list item.
    with qtbot.waitSignal(panel.conversation_selected, check_params_cb=lambda code: code == identity):
        qtbot.mouseClick(panel.entries.viewport(), Qt.MouseButton.LeftButton,
                         pos=panel.entries.visualItemRect(item).center())


@pytest.fixture
def with_archive(root, open_window):
    """A window over one archived dialogue."""
    dialogue(root, "old", age_days=100, text="Настрой порог")
    window = open_window(AgentWorkspaceStore(sessions_root=root, mirror_project_history=False))
    archive_old(root)
    window.show()
    window.conversations.refresh()
    return window


def test_archived_dialogue_stays_in_history_and_opens_by_a_click(root, with_archive, qtbot):
    window = with_archive
    row = next(row for row in window.views.history_panel._rows if row["id"] == "old")
    assert row["title"] == "Настрой порог" and row["subtitle"] == "Screph · в архиве"
    window.views.history_panel.search.setText("в архиве")
    assert window.views.history_panel.entries.count() == 1
    window.views.history_panel.search.clear()
    entries = window.views.history_panel.entries
    shown = [entries.item(index) for index in range(entries.count())]
    entries.setCurrentRow(next(index for index, item in enumerate(shown) if item is not entries.currentItem()))
    window.conversations.refresh()  # the same rows: nothing is rebuilt, the selection returns to the open dialogue
    assert [entries.item(index) for index in range(entries.count())] == shown
    assert entries.currentItem().data(Qt.ItemDataRole.UserRole) == window.store.session_id
    panel = window.views.history_panel
    panel.archive_button.click()
    assert entries.count() == 1 and entries.item(0).data(Qt.ItemDataRole.UserRole) == "old"
    panel.search.setText("ответ настрой")
    qtbot.waitUntil(lambda: entries.count() == 1 and "Ответ" in entries.item(0).text(), timeout=10000)
    assert not (root / "old").exists() and panel.details.isHidden()
    panel.details_button.click()
    qtbot.waitUntil(lambda: "В архиве" in panel.details.toPlainText(), timeout=10000)
    first = window.store
    click(window.views.history_panel, "old", qtbot)
    # The window works while the dialogue is unpacked in a worker thread.
    assert window.store is first and "возвращается из архива" in window.views.status_label.text()
    qtbot.waitUntil(lambda: window.store.session_id == "old", timeout=30000)
    assert [message["content"] for message in window.store.load_messages()] == ["Настрой порог", "Ответ: Настрой порог"]
    assert not next(row for row in window.views.history_panel._rows if row["id"] == "old")["subtitle"].endswith("архиве")
    window.store.append_message(role="user", content="Дальше")
    archive_old(root)
    assert window.store.paths.session_dir.is_dir()


def test_slow_search_cannot_replace_a_new_query_and_uses_no_gui_thread(root, open_window, qtbot, monkeypatch):
    from ai_agent.ui import dialogue_history

    first = dialogue(root, "first", text="Первая задача")
    second = dialogue(root, "second", text="Вторая задача")
    first.append_message(role="assistant", content="Быстрый способ расчёта")
    second.append_message(role="assistant", content="Сравнил все пути. Уникальный результат")
    second.append_message(role="user", content="Следующая задача")
    window = open_window(first)
    window.show()
    panel = window.views.history_panel
    entered, release = threading.Event(), threading.Event()
    real_search = dialogue_history.search_history
    main_thread = threading.get_ident()

    def delayed(*args, **kwargs):
        assert threading.get_ident() != main_thread
        result = real_search(*args, **kwargs)
        if args[3] == "быстрый":
            entered.set()
            release.wait(10)
        return result

    monkeypatch.setattr(dialogue_history, "search_history", delayed)
    try:
        panel.search.setText("быстрый")
        qtbot.keyClick(panel.search, Qt.Key.Key_Return)
        qtbot.waitUntil(entered.is_set, timeout=10000)
        panel.search.setText("уникальный")
        assert panel.entries.count() == 0
    finally:
        release.set()
    qtbot.waitUntil(lambda: panel.entries.count() == 1, timeout=10000)
    item = panel.entries.item(0)
    assert item.data(Qt.ItemDataRole.UserRole) == "second" and item.text().endswith("…Уникальный результат")
    assert window.store is first
    panel.search.clear()
    assert panel.entries.count() == 2


@pytest.mark.parametrize("damage, text", [("damaged", "повреждён"), ("conflict", "другая папка"), ("disk", "не хватает места")])
def test_a_dialogue_that_cannot_return_says_why_and_the_window_stays(root, with_archive, qtbot, monkeypatch, damage, text):
    window = with_archive
    path = archive.archive_path(dialogue_storage(root), "old")
    if damage == "damaged":
        path.write_bytes(path.read_bytes()[:200])
    elif damage == "conflict":
        original = archive.restore

        def restore(*args, **kwargs):
            (root / "old").mkdir()
            return original(*args, **kwargs)

        monkeypatch.setattr(archive, "restore", restore)
    else:
        def full(*_args):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(archive, "_extract", full)
    first = window.store
    click(window.views.history_panel, "old", qtbot)
    qtbot.waitUntil(lambda: text in window.views.status_label.text(), timeout=30000)
    assert window.store is first and path.is_file()


def test_another_choice_wins_over_a_slow_return(root, with_archive, qtbot, monkeypatch):
    window = with_archive
    other = dialogue(root, "other", text="Другой")
    window.conversations.refresh()
    release = threading.Event()
    restore = archive.restore
    monkeypatch.setattr(archive, "restore", lambda *args, **kwargs: (release.wait(30), restore(*args, **kwargs))[1])
    click(window.views.history_panel, "old", qtbot)
    click(window.views.history_panel, "other", qtbot)
    assert window.store.session_id == "other"
    release.set()
    qtbot.waitUntil(lambda: not window.conversations._return_job.is_running, timeout=30000)
    assert window.store.session_id == "other" and (root / "old").is_dir() and other.paths.session_dir.is_dir()


def test_start_with_an_archived_last_dialogue_opens_a_new_one(root, open_window, monkeypatch):
    dialogue(root, "last", age_days=100)
    archive_old(root)
    monkeypatch.setattr("ai_agent.chat.workspace_store.default_sessions_root", lambda: root)
    window = open_window(state=AgentWorkspaceState(selected_session_id="last"))
    assert window.store.session_id != "last" and "убран в архив" in window.views.status_label.text()
    assert not (root / "last").exists()


def test_dialogue_in_a_window_is_in_use(root, open_window):
    store = dialogue(root, "shown", age_days=300)
    window = open_window(store)
    assert "shown" in conversation_coordinator().sessions_in_use(root)
    assert store.paths.session_dir.joinpath("last_opened").is_file()
    os.utime(store.paths.session_dir / "last_opened", (0, 0))
    window._every_hour()
    assert time.time() - (store.paths.session_dir / "last_opened").stat().st_mtime < 60


def test_the_window_looks_for_a_cleanup_offer_after_it_opened(root, open_window):
    window = open_window(AgentWorkspaceStore(sessions_root=root, mirror_project_history=False))
    line = window.cleanup_line
    assert not line._first.isActive()
    window.show()
    assert line._first.isActive() and line.isHidden()
