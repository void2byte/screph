"""Ageing of agent dialogues: images, then the archive; nothing is deleted without the person's plan."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ai_agent.chat import session_retention, session_storage
from ai_agent.chat.session_retention import (AgentSessionStoreChangedError, execute_agent_session_prune,
                                             preview_agent_session_prune)
from ai_agent.chat.workspace_store import AgentWorkspaceStore, list_workspace_sessions, search_workspace_sessions
from ai_agent.conversations import ageing, cleanup_offer
from ai_agent.conversations.ageing import AgeingPeriods, age_dialogues
from ai_agent.conversations.message_log import MessageRefused
from ai_agent.conversations.service import ConversationService
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from ai_agent.conversations.store import ConversationStore
from ai_agent.history import AgentHistoryStore
from runtime.agent_hosts.mcp_server import McpClient
from screph_storage import archive, engine, space, trash
from screph_storage.policy import StoragePolicy
from screph_storage.walk import long_path

DAY = 86400.0
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp()
GIB = 2 ** 30
POLICY = StoragePolicy(min_free_gb=0)
PERIODS = AgeingPeriods(compress_images_days=30, archive_days=90)


@pytest.fixture(autouse=True)
def machine(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "machine"))


@pytest.fixture
def root(tmp_path):
    return tmp_path / "sessions"


def age(store, days):
    for path in (store.paths.session_dir, *store.paths.session_dir.rglob("*")):
        os.utime(path, (NOW - days * DAY,) * 2)
    return store


def dialogue(root, session_id, *, days=100.0, text="Найди пороги для кнопки", backend="custom", thread=""):
    store = AgentWorkspaceStore(sessions_root=root, session_id=session_id, mirror_project_history=False)
    store.ensure_session({"competence": "canvas", "project_path": "C:/p/a.json"})
    if backend != "custom":
        binding = ConversationStore(store)
        binding.select(backend, "model", profile_id="profile" if backend == "openhands" else "")
        if thread:
            binding.bind_native(thread, "scope", project_path="C:/p/a.json")
    store.append_message(role="user", content=text)
    store.append_message(role="assistant", content="Готово: " + text)
    return age(store, days)


def attachment(store, name="frame.png"):
    folder = store.paths.attachment_files_dir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    noise = np.random.default_rng(3).integers(0, 255, (60, 80, 3), np.uint8)
    path.write_bytes(cv2.imencode(".png", noise)[1].tobytes())
    with store.paths.attachments_index_jsonl.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(dict(
            id=name, artifact_id=name, session_id=store.session_id, stored_path=str(path), mime_type="image/png",
            media_kind="image", status="stored", retention_mode="full_copy")) + "\n")
    return path


def files(folder):
    return {path.relative_to(folder).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None
            for path in folder.rglob("*")}


def one_pass(root, now=NOW, periods=PERIODS, **values):
    receipt = age_dialogues(root, periods, POLICY, now=now, **values)
    assert receipt["status"] == "done" and not receipt["issues"], receipt
    return receipt


def archived(root):
    return [row["path"] for row in archive.records(session_storage.dialogue_storage(root))]


@pytest.mark.parametrize("backend", ["custom", "openhands", "codex"])
def test_every_executor_ages_the_same_way_and_returns_whole(root, backend):
    store = dialogue(root, "old", backend=backend, thread="native-1" if backend != "custom" else "")
    native = store.paths.session_dir / "openhands/history/native1/events"
    native.mkdir(parents=True)
    (native / "event-00000.json").write_text('{"kind": "MessageEvent"}', encoding="utf-8")
    (store.paths.session_dir / "openhands/work").mkdir()
    age(store, 100)
    dialogue(root, "recent", days=89, backend=backend)
    before = files(store.paths.session_dir)
    assert one_pass(root)["archived_folders"] == 1
    assert archived(root) == ["old"] and not store.paths.session_dir.exists()
    assert session_storage.is_archived(root, "old") and not session_storage.is_archived(root, "recent")
    session_storage.restore_dialogue(root, "old")
    after = files(store.paths.session_dir)
    assert after.pop(session_storage.OPENED) and after == before
    # The executor finds its binding and its own history where they were.
    assert ConversationStore(store).read()["native_thread_id"] == ("native-1" if backend != "custom" else "")
    store.append_message(role="user", content="Продолжай")
    assert len(store.load_messages()) == 3 and not archived(root)
    assert one_pass(root)["archived_folders"] == 0  # just opened


def test_no_age_deletes_a_dialogue(root):
    dialogue(root, "old")
    now = NOW
    for _ in range(3):
        one_pass(root, now)
        now += 4000 * DAY
    assert archived(root) == ["old"]
    assert not trash.batches(session_storage.dialogue_storage(root))
    session_storage.restore_dialogue(root, "old")
    assert (root / "old/messages.jsonl").is_file()


def test_unfinished_and_open_dialogues_do_not_age(root):
    waiting = dialogue(root, "waiting")
    waiting.append_action_record(dict(action_kind="canvas.rename", status="blocked",
                                      error_code="agent.confirmation_required", metadata={}))
    age(waiting, 100)
    parent = dialogue(root, "parent")
    child = AgentWorkspaceStore(sessions_root=parent.paths.session_dir / "subagents", session_id="child",
                                mirror_project_history=False)
    child.append_action_record(dict(action_kind="canvas.rename", status="blocked",
                                    error_code="agent.confirmation_required", metadata={}))
    broken = dialogue(root, "broken")
    broken.paths.actions_jsonl.write_text("{not json\n", encoding="utf-8")
    for store in (parent, broken):
        attachment(store)
        age(store, 100)
    dialogue(root, "in_window")
    other = dialogue(root, "in_other_process")
    assert session_storage.mark_opened(root, "in_other_process")
    owner = dialogue(root, "child_in_window")
    assert session_storage.mark_opened(owner.paths.session_dir / "subagents", "any")
    os.utime(other.paths.session_dir / session_storage.OPENED, (NOW, NOW))
    receipt = one_pass(root, in_use={"in_window"})
    assert receipt["archived_folders"] == receipt["compressed_files"] == 0 and not archived(root)
    assert session_storage.unfinished_reason(parent.paths.session_dir) == "unresolved_action"
    assert session_storage.unfinished_reason(broken.paths.session_dir) == "invalid_actions"
    assert not session_storage.mark_opened(root, "missing") and not (root / "missing").exists()


def test_a_dialogue_opened_while_the_pass_runs_stays(root, monkeypatch):
    dialogue(root, "first"), dialogue(root, "second")
    pack = archive.pack

    def pack_and_open(project, folder, *args, **kwargs):
        session_storage.mark_opened(root, "second")
        return pack(project, folder, *args, **kwargs)

    monkeypatch.setattr(archive, "pack", pack_and_open)
    receipt = age_dialogues(root, PERIODS, POLICY, now=NOW)
    assert receipt["archived_folders"] == 1 and [row["error"] for row in receipt["issues"]] == ["needed"]
    assert archived(root) == ["first"]


def test_actions_without_a_dialogue_are_written_after_any_number_of_passes(root):
    history = AgentHistoryStore(history_path=root.parent / "history.jsonl", sessions_root=root,
                                mirror_project_history=False, auto_save_turn_docs=True)

    def act(request_id):
        request = ActionRequest(kind="settings.open_page", confirmed=True, request_id=request_id)
        history.append_action(phase="apply", request=request, result=ActionResult(
            status=ActionStatus.APPLIED, kind=request.kind, competence="settings"))

    act("first")
    now = datetime.now(timezone.utc).timestamp() + 400 * DAY
    assert one_pass(root, now)["archived_folders"] == 0
    act("second")
    assert len(list((root / "runtime_actions/turns").glob("action_*"))) == 2


@pytest.mark.parametrize("change", ["open", "action"])
def test_images_of_a_dialogue_needed_after_the_plan_stay(root, monkeypatch, change):
    first, second = dialogue(root, "first", days=40), dialogue(root, "second", days=39)
    frames = [attachment(first), attachment(second)]
    age(first, 40), age(second, 39)
    compress = engine.compress_frame

    def compress_and_change(path, *args):
        if change == "open":
            session_storage.mark_opened(root, "second")
        else:  # in a subagent's own dialogue: the files at the top of the folder do not change
            AgentWorkspaceStore(sessions_root=second.paths.session_dir / "subagents", session_id="child",
                                mirror_project_history=False).append_action_record(dict(
                action_kind="canvas.rename", status="blocked", error_code="agent.confirmation_required", metadata={}))
        return compress(path, *args)

    monkeypatch.setattr(engine, "compress_frame", compress_and_change)
    receipt = age_dialogues(root, PERIODS, POLICY, now=NOW)
    assert receipt["compressed_files"] == 1 and receipt["skipped_files"] == 1
    assert not frames[0].exists() and frames[1].is_file()


def test_images_become_smaller_first_and_the_journal_still_finds_them(root):
    store = dialogue(root, "old", days=40)
    frame = attachment(store)
    size = frame.stat().st_size
    age(store, 40)
    receipt = one_pass(root)
    assert receipt["compressed_files"] == 1 and receipt["archived_folders"] == 0
    assert not frame.exists()
    row = next(row for row in store.load_attachment_records() if row["id"] == "frame.png")
    assert Path(row["stored_path"]) == frame.with_suffix(".jpg") and Path(row["stored_path"]).is_file()
    assert row["mime_type"] == "image/jpeg" and row["byte_size"] < size
    # The original waits in the trash; the same dialogue does not look recently used.
    assert trash.recorded_bytes(session_storage.dialogue_storage(root)) == size
    assert one_pass(root, NOW + 51 * DAY)["archived_folders"] == 1


def test_lists_and_search_show_archived_dialogues_without_opening_archives(root, monkeypatch):
    dialogue(root, "old", text="Настрой порог Кнопки"), dialogue(root, "recent", days=1, text="Другой вопрос")
    live = {row["session_id"]: row for row in list_workspace_sessions(root, search_text=False)}
    one_pass(root)
    monkeypatch.setattr(archive, "_members", lambda *_: pytest.fail("an archive is opened for a list"))
    assert [row["session_id"] for row in list_workspace_sessions(root)] == ["recent"]
    rows = list_workspace_sessions(root, search_text=False, archived=True)
    assert [(row["session_id"], bool(row.get("archived"))) for row in rows] == [("recent", False), ("old", True)]
    old = rows[1]
    assert old["title"] == "Настрой порог Кнопки" and old["backend_id"] == "custom"
    assert {key: old[key] for key in ("metadata", "updated_at", "message_count")} == {
        key: live["old"][key] for key in ("metadata", "updated_at", "message_count")}
    found = search_workspace_sessions("порог кнопки", sessions_root=root)
    assert [(row["session_id"], row["archived"]) for row in found] == [("old", True)]
    assert "порог" in found[0]["match_excerpt"]
    # Unchanged records are not read again.
    monkeypatch.setattr(archive, "record", lambda *_: pytest.fail("an unchanged record is read again"))
    assert len(list_workspace_sessions(root, search_text=False, archived=True)) == 2


def age_connected(service, code, days, qtbot):
    # An MCP reply commits the message before its derived index. Set the test timestamps only once
    # the writer is idle, otherwise the new index makes an artificially aged folder recent again.
    store = service._conversations[code].store
    qtbot.waitUntil(lambda: not store.background_publication.busy, timeout=10000)
    return age(store, days)


def test_a_dialogue_of_a_connected_agent_ages_once_nobody_waits_in_it(root, qtbot):
    service = ConversationService(root)
    client = McpClient("Claude Code", "a" * 32)
    code = service.create(session=client.session, agent=client.name)
    message = service.send(code, "Подвинь рамку")
    service.edit(code, message, "Подвинь рамку кнопки")
    folder = root / service.session_id(code)

    def reply(outcome, **about):
        service.inbox(client, conversation_id=code)
        service.reply(client, key=outcome, outcome=outcome, conversation_id=code, text="Какой кнопки?", **about)

    def deletable():
        plan = preview_agent_session_prune(root, max_age_days=1, minimum_retained=0, now=NOW)
        return [item.session_id for item in plan.candidates]

    assert session_storage.unfinished_reason(folder) == "unanswered_message"
    reply("question", message_id=message)
    assert session_storage.unfinished_reason(folder) == "unanswered_message"
    age_connected(service, code, 100, qtbot)
    one_pass(root)
    assert not archived(root) and not deletable()
    service.dismiss_question(code, f"{code}-2")
    assert not session_storage.unfinished_reason(folder)
    age_connected(service, code, 100, qtbot)
    assert deletable() == [folder.name]
    one_pass(root)
    row, = list_workspace_sessions(root, search_text=False, archived=True)
    assert (row["archived"], row["title"], row["backend_id"], row["agent"]) == (
        True, "Подвинь рамку кнопки", "external", "Claude Code")
    assert search_workspace_sessions("рамку кнопки", sessions_root=root)
    with pytest.raises(MessageRefused, match="conversation_unknown"):
        service.state(code)

    session_storage.restore_dialogue(root, folder.name)
    assert service.state(code)["agent"] == "Claude Code"
    service.close()


def test_a_dialogue_with_unreadable_messages_stays(root):
    store = dialogue(root, "old")
    with store.paths.messages_jsonl.open("a", encoding="utf-8") as stream:
        stream.write('{"log": {"event": "sent"}}\n')
    age(store, 100)
    assert session_storage.unfinished_reason(store.paths.session_dir) == "unanswered_message"
    one_pass(root)
    assert not archived(root)


def test_an_archived_dialogue_is_not_started_anew(root):
    dialogue(root, "old")
    one_pass(root)
    store = AgentWorkspaceStore(sessions_root=root, session_id="old", mirror_project_history=False)
    with pytest.raises(ValueError, match="agent.session_archived"):
        store.append_message(role="user", content="?")
    assert not store.paths.session_dir.exists()


def test_the_person_deletes_archived_dialogues_by_a_plan(root):
    dialogue(root, "old"), dialogue(root, "older", days=300)
    dialogue(root, "codex", days=300, backend="codex", thread="t")
    one_pass(root)
    live = dialogue(root, "live", days=200)
    attachment(live), age(live, 200)
    dialogue(root, "new", days=1)
    plan = preview_agent_session_prune(root, max_age_days=150, now=NOW)
    assert [(item.session_id, item.archived) for item in plan.candidates] == [("older", True), ("live", False)]
    assert plan.protected_session_ids("native_history_owner") == ("codex",)
    assert plan.candidates[0].byte_count == archive.record(
        session_storage.dialogue_storage(root), "older")["archive_bytes"]
    receipt = execute_agent_session_prune(plan, root, now=NOW)
    assert set(receipt.removed_session_ids) == {"older", "live"} and not receipt.issues
    assert sorted(archived(root)) == ["codex", "old"] and not (root / "live").exists()
    assert not [path for path in root.rglob("*") if path.name in {"live", "older"} or path.stem == "older"]
    plan = preview_agent_session_prune(root, max_age_days=90, now=NOW)
    session_storage.restore_dialogue(root, "old")
    with pytest.raises(AgentSessionStoreChangedError):
        execute_agent_session_prune(plan, root, now=NOW)


def test_a_dialogue_with_long_paths_is_deleted(root):
    store = dialogue(root, "own", backend="openhands", thread="t")
    dialogue(root, "recent", days=0)
    deep = store.paths.session_dir / "openhands" / "/".join(["a" * 60] * 5)
    os.makedirs(long_path(deep))
    with open(long_path(deep / "event.json"), "w", encoding="utf-8") as stream:
        stream.write("{}")
    read_only = store.paths.session_dir / "openhands/object"
    read_only.write_text("git", encoding="utf-8")
    read_only.chmod(0o444)
    asked = []

    def without_long_paths(name):
        # As on a machine where Windows keeps its 260 character limit.
        real = getattr(os, name)

        def call(path, *args, **kwargs):
            text = os.fspath(path) if not isinstance(path, int) else ""
            if isinstance(text, str) and len(text) > 259 and not text.startswith("\\\\?\\"):
                asked.append(text)
                raise FileNotFoundError(3, "The system cannot find the path specified", text)
            return real(path, *args, **kwargs)
        return call

    with pytest.MonkeyPatch.context() as limited:
        for name in ("scandir", "unlink", "rmdir", "lstat", "stat"):
            limited.setattr(os, name, without_long_paths(name))
        plan = preview_agent_session_prune(root, max_age_days=30, now=NOW)
        assert [item.session_id for item in plan.candidates] == ["own"] and not plan.issues, plan
        receipt = execute_agent_session_prune(plan, root, now=NOW)
    assert receipt.removed_session_ids == ("own",) and not receipt.issues and not asked
    assert sorted(path.name for path in root.iterdir() if path.name != session_storage.STATE_DIR) == ["recent"]


def test_what_a_deletion_left_goes_with_the_next_pass(root, monkeypatch):
    store = dialogue(root, "old", days=40)
    attachment(store), age(store, 40)
    one_pass(root)
    age(store, 40)
    project = session_storage.dialogue_storage(root)
    assert trash.recorded_bytes(project) > 0
    plan = preview_agent_session_prune(root, max_age_days=30, minimum_retained=0, now=NOW)
    with monkeypatch.context() as blocked:
        def in_use(_folder):
            raise PermissionError(32, "The process cannot access the file")
        blocked.setattr(session_retention, "remove_tree", in_use)
        receipt = execute_agent_session_prune(plan, root, now=NOW)
    assert receipt.quarantined_session_ids == ("old",) and not store.paths.session_dir.exists()
    assert not trash.recorded_bytes(project)  # no copy of the images waits either
    one_pass(root)
    assert not (root / ".retention_quarantine").exists()


def test_openhands_dialogue_can_be_deleted_with_its_history_inside(root):
    dialogue(root, "own", backend="openhands", thread="t"), dialogue(root, "recent", days=0)
    plan = preview_agent_session_prune(root, max_age_days=30, now=NOW)
    assert [item.session_id for item in plan.candidates] == ["own"]


# The offer to clean up.

def saved_space(root, monkeypatch, *, free, live=0, archived=0, trash=0, now=NOW):
    root.mkdir(exist_ok=True)
    monkeypatch.setattr(space.shutil, "disk_usage", lambda _: SimpleNamespace(free=free, total=0, used=0))
    space.report(session_storage.dialogue_storage(root), live=live, archive=archived, trash=trash, now=now)


@pytest.mark.parametrize("free, live, archived, trashed, offered", [
    (10 * GIB - 1, GIB, GIB, 0, True),
    (10 * GIB, GIB, GIB, 0, False),
    (10 * GIB - 1, GIB, GIB - 1, 0, False),
    (500 * GIB, 10 * GIB, 5 * GIB, 5 * GIB + 1, True),
    (500 * GIB, 10 * GIB, 5 * GIB, 5 * GIB, False),
    (0, 0, 0, 0, False),
])
def test_offer_needs_little_space_or_much_history(root, monkeypatch, free, live, archived, trashed, offered):
    saved_space(root, monkeypatch, free=free, live=live, archived=archived, trash=trashed)
    assert (cleanup_offer.claim_offer(root, now=NOW) is not None) is offered


@pytest.mark.parametrize("free, dialogues, trashed, opens_trash", [
    (500 * GIB, 21 * GIB, GIB, False),
    (500 * GIB, GIB // 100, 25 * GIB, True),
    (5 * GIB, 3 * GIB, 25 * GIB, False),  # there the passes empty the trash themselves
])
def test_offer_leads_to_what_frees_the_space(root, monkeypatch, free, dialogues, trashed, opens_trash):
    saved_space(root, monkeypatch, free=free, live=dialogues, trash=trashed)
    assert cleanup_offer.trash_is_the_reason(cleanup_offer.claim_offer(root, now=NOW)) is opens_trash


def test_offer_stays_silent_when_the_clock_goes_back(root, monkeypatch):
    saved_space(root, monkeypatch, free=GIB, live=3 * GIB)
    assert cleanup_offer.claim_offer(root, now=NOW) is not None
    assert cleanup_offer.claim_offer(root, now=NOW - DAY) is None
    assert cleanup_offer.claim_offer(root, now=NOW - 8 * DAY) is not None  # the date was wrong by weeks


def test_offer_returns_once_a_week_for_all_windows_and_starts(root, monkeypatch):
    saved_space(root, monkeypatch, free=GIB, live=3 * GIB)
    assert cleanup_offer.claim_offer(root, now=NOW).free_bytes == GIB
    # Another condition, window or start of the program reads the same date.
    saved_space(root, monkeypatch, free=GIB, live=30 * GIB)
    assert cleanup_offer.claim_offer(root, now=NOW + 7 * DAY - 1) is None
    assert cleanup_offer.claim_offer(root, now=NOW + 7 * DAY) is not None


def test_offer_walks_no_files(root, monkeypatch):
    dialogue(root, "one")
    saved_space(root, monkeypatch, free=GIB, live=3 * GIB)
    for module, name in ((os, "scandir"), (os, "walk"), (os, "listdir")):
        monkeypatch.setattr(module, name, lambda *_, **__: pytest.fail("the check walks files"))
    assert cleanup_offer.claim_offer(root, now=NOW + 7200) is not None


def test_pass_leaves_the_numbers_the_offer_reads_and_walks_only_changes(root, monkeypatch):
    dialogue(root, "old"), dialogue(root, "recent", days=1)
    size = lambda name: sum(path.stat().st_size for path in (root / name).rglob("*") if path.is_file())
    old, recent = size("old"), size("recent")
    one_pass(root)
    project = session_storage.dialogue_storage(root)
    estimate = space.saved(project)
    assert estimate.live_bytes == recent and estimate.project_trash_bytes == old
    assert estimate.archive_bytes == archive.archived_bytes(project) > 0
    monkeypatch.setattr(ageing, "folder_bytes", lambda _: pytest.fail("an unchanged dialogue is measured again"))
    one_pass(root)
    assert engine.last_receipt(project)["plan"]["managed_files"] == 1
