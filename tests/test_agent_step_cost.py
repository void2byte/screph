"""An agent step costs its own records, not the history of the session."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from ai_agent.chat import workspace_store as store_module
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.ui.action_card import AgentActionRecordCard, AgentActionRecordList
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_workspace_actions_ui import (
    _FakeWorkspaceActionRuntime,
    _build_context_snapshot,
)


def _record(index, status="applied"):
    return {"id": f"act_{index}", "action_kind": "canvas.rename_elements", "status": status,
            "summary": f"step {index}", "metadata": {}}


def test_action_list_builds_a_card_only_for_a_new_record(qtbot, monkeypatch):
    built, shown = [], []
    init, show = AgentActionRecordCard.__init__, AgentActionRecordCard.show_record

    def counted_init(card, *args, **kwargs):
        built.append(card)
        init(card, *args, **kwargs)

    def counted_show(card, record):
        shown.append(record["id"])
        show(card, record)

    monkeypatch.setattr(AgentActionRecordCard, "__init__", counted_init)
    monkeypatch.setattr(AgentActionRecordCard, "show_record", counted_show)
    view = AgentActionRecordList()
    qtbot.addWidget(view)
    history = []
    for step in range(30):
        history.append(_record(step))
        built.clear()
        shown.clear()
        view.set_records(history)
        view.set_records(history)  # the workspace refreshes the list several times per step
        assert len(built) == 1 and shown == [f"act_{step}"]
    assert [view.card_at(index).record()["id"] for index in range(view.card_count())] == [
        row["id"] for row in history
    ]


def test_action_list_follows_changed_dropped_and_reordered_records(qtbot):
    view = AgentActionRecordList()
    qtbot.addWidget(view)
    view.set_records([_record(0, "blocked"), _record(1), _record(2)])
    first, second, third = (view.card_at(index) for index in range(3))

    view.set_records([_record(2), _record(0, "approved"), _record(3)])

    assert view.card_count() == 3
    assert view.card_at(0) is third and view.card_at(1) is first
    assert first.record()["status"] == "approved"
    assert view.card_at(2).record()["id"] == "act_3"
    layout = view.layout()
    assert [layout.itemAt(index + 1).widget() for index in range(3)] == [view.card_at(index) for index in range(3)]
    assert layout.indexOf(second) == -1

    view.set_records([])
    assert view.card_count() == 0 and layout.count() == 2


def _count_json_reads(monkeypatch):
    read = []
    load = store_module._load_json_object

    def counted(path):
        read.append(f"{path.parent.name}/{path.name}")
        return load(path)

    monkeypatch.setattr(store_module, "_load_json_object", counted)
    return read


def test_session_list_reads_only_changed_indexes(tmp_path, monkeypatch):
    stores = [AgentWorkspaceStore(sessions_root=tmp_path, session_id=f"session-{index}") for index in range(5)]
    for store in stores:
        store.ensure_session({"competence": "canvas"})
        store.append_message(role="user", content=f"marker {store.session_id}")
    stores[0].list_sessions()[0]["metadata"]["caller_edit"] = True
    read = _count_json_reads(monkeypatch)

    rows = stores[0].list_sessions()

    assert read == []
    assert {row["session_id"] for row in rows} == {store.session_id for store in stores}
    assert all("search_text" not in row and "caller_edit" not in row["metadata"] for row in rows)

    stores[3].append_message(role="assistant", content="changed")
    read.clear()
    rows = stores[0].list_sessions()

    assert read == ["session-3/session_index.json"]
    assert next(row for row in rows if row["session_id"] == "session-3")["message_count"] == 2
    assert [row["session_id"] for row in stores[0].search_sessions("marker session-4")] == ["session-4"]


@pytest.mark.parametrize("distinct_write_times", [True, False])
def test_recent_context_snapshots_do_not_read_the_whole_session(tmp_path, monkeypatch, distinct_write_times):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="snapshots")
    ids = []
    for index in range(12):
        snapshot = store.append_context_snapshot({"source": "selector", "subject_id": f"node_{index}"})
        ids.append(snapshot["id"])
        written = 1_800_000_000 + (index if distinct_write_times else 0)
        os.utime(store.paths.context_snapshots_dir / f"{snapshot['id']}.json", (written, written))
    read = _count_json_reads(monkeypatch)

    recent = store.load_context_snapshots(limit=3)

    assert [row["id"] for row in recent] == ids[-3:]
    # Files written at the same instant cannot be told apart without reading them.
    assert len(read) == (3 if distinct_write_times else 12)
    assert [row["id"] for row in store.load_context_snapshots(limit=50)] == ids


@pytest.fixture
def step_window(tmp_path, qtbot, monkeypatch):
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="step")
    window = AgentWorkspaceWindow(runtime=_FakeWorkspaceActionRuntime(), context=_build_context_snapshot(), store=store)
    qtbot.addWidget(window)
    published, listed = [], []
    refresh, list_sessions = store.refresh_session_index, store.list_sessions

    def counted_refresh():
        published.append(True)
        return refresh()

    def counted_list(**kwargs):
        listed.append(kwargs["limit"])
        return list_sessions(**kwargs)

    monkeypatch.setattr(store, "refresh_session_index", counted_refresh)
    monkeypatch.setattr(store, "list_sessions", counted_list)
    return window, store, published, listed


def _save_step_records(window, store, count):
    for index in range(count):
        store.append_timeline_event(kind="step-audit", metadata={"index": index})
        window._write_session_summary()
        window._refresh_context_view()
        window._refresh_sessions_view()


@pytest.mark.parametrize("records", [1, 8])
def test_history_is_published_once_however_many_records_a_step_saves(step_window, records):
    window, store, published, listed = step_window

    with window._one_history_publication():
        _save_step_records(window, store, records)
        assert len(store.load_timeline()) == records  # the audit itself is immediate
        assert published == [] and listed == []

    assert published == [True] and listed.count(100) == 1
    assert store.load_session_index()["timeline_count"] == records
    assert store.load_session_summary()["session_id"] == store.session_id


def test_finished_agent_turn_is_one_history_publication(step_window, monkeypatch):
    window, store, published, listed = step_window
    monkeypatch.setattr(window._delegated_execution, "apply_pending",
                        lambda: _save_step_records(window, store, 3))

    window._on_chat_worker_finished("turn")

    assert published == [True] and listed.count(100) == 1
    assert store.load_session_index()["timeline_count"] == 3


def test_failed_step_still_publishes_what_was_saved(step_window):
    window, store, published, listed = step_window

    with pytest.raises(ValueError, match="owner failure"):
        with window._one_history_publication():
            _save_step_records(window, store, 2)
            raise ValueError("owner failure")

    assert published == [True] and listed.count(100) == 1
    assert store.load_session_index()["timeline_count"] == 2
    window._refresh_sessions_view()
    assert listed.count(100) == 2  # later refreshes are not left deferred


def test_passive_hint_readers_do_not_start_the_pro_agent_every_step(monkeypatch):
    """A panel repaint reads the hint queue; listing requests starts a process."""
    from types import SimpleNamespace

    from ai_agent import runtime as runtime_module

    started, now = [], [1000.0]
    monkeypatch.setattr(runtime_module, "load_pending_codegen_requests", lambda **_: started.append(now[0]) or ())
    monkeypatch.setattr(runtime_module, "monotonic", lambda: now[0])
    runtime = object.__new__(runtime_module.AIAgentRuntime)
    runtime.settings_access = SimpleNamespace(load=lambda: SimpleNamespace(enabled=True))
    runtime._last_codegen_action_request_sync = 0.0
    runtime._hint_queue = []
    runtime._hint_queue_errors = []
    monkeypatch.setattr(runtime, "_remove_terminal_codegen_request_hints", lambda _ids: None, raising=False)

    for _step in range(6):  # six agent steps, three seconds apart
        runtime.pending_hints(limit=100)
        runtime.pending_hints(limit=100)
        now[0] += 3.0

    assert started == [1000.0, 1012.0]
    runtime.sync_codegen_action_requests(force=True)
    assert started[-1] == now[0]  # an explicit sync is never delayed


# --- the Canvas revision restates the whole project: hash it once per read ---

from screen_selector.selector.application import element_commands as commands_module  # noqa: E402
from tests.test_ai_agent_canvas_relations import relations  # noqa: E402,F401


def _count_element_serializations(monkeypatch):
    seen = []
    serialize = commands_module.screen_element_data

    def counted(element, *args, **kwargs):
        seen.append(element.id)
        return serialize(element, *args, **kwargs)

    monkeypatch.setattr(commands_module, "screen_element_data", counted)
    return seen


def test_canvas_revision_serializes_each_object_once(relations, monkeypatch):  # noqa: F811
    canvas, _history, elements, *_ = relations
    seen = _count_element_serializations(monkeypatch)

    first = elements.capture_turn_revision()

    assert sorted(seen) == sorted(canvas.elements_cache)
    assert first.matches(elements.capture_turn_revision())
    element = next(iter(canvas.elements_cache.values()))
    element.name = "renamed"
    renamed = elements.capture_turn_revision()
    assert renamed.digest != first.digest and renamed.markup_digest != first.markup_digest
    changed = {key for key, value in renamed.state_parts if dict(first.state_parts)[key] != value}
    assert changed == {"objects"}


def test_canvas_revision_separates_the_source_from_the_markup(relations, monkeypatch):  # noqa: F811
    canvas, _history, elements, *_ = relations
    before = elements.capture_turn_revision()
    monkeypatch.setattr(canvas, "geometry_source_revision_token", lambda: "another-source")

    after = elements.capture_turn_revision()

    assert after.digest != before.digest
    assert after.markup_digest == before.markup_digest


def test_readers_of_one_scope_share_one_canvas_revision(relations, monkeypatch):  # noqa: F811
    from screen_selector.selector.application.element_commands import ElementCommandService

    canvas, _history, elements, *_ = relations
    other_owner = ElementCommandService(canvas)
    seen = _count_element_serializations(monkeypatch)

    with commands_module.unchanged_canvas():
        revisions = [service.capture_turn_revision() for service in (elements, other_owner, elements)]
        with commands_module.unchanged_canvas():
            revisions.append(other_owner.capture_turn_revision())

    assert len(seen) == len(canvas.elements_cache)
    assert all(revision is revisions[0] for revision in revisions)
    seen.clear()
    outside = elements.capture_turn_revision()
    assert len(seen) == len(canvas.elements_cache)  # nothing is kept after the scope
    assert outside.matches(revisions[0]) and outside is not revisions[0]


def test_revision_restates_the_saved_fields_without_the_checks_of_saving(relations):  # noqa: F811
    """The revision skips only the checks: its fields are those of a save."""
    import pytest
    from screen_selector.cv.deferred_binding import PROPERTY_KEY
    from screen_selector.selector.persistence.serializers import (
        edge_data, edge_to_dict, screen_element_data, screen_element_to_dict,
    )

    canvas, *_ = relations
    assert canvas.elements_cache and all(
        screen_element_data(element) == screen_element_to_dict(element)
        for element in canvas.elements_cache.values())
    assert all(edge_data(edge) == edge_to_dict(edge) for edge in canvas.edges_map.values())
    element = next(iter(canvas.elements_cache.values()))
    element.properties[PROPERTY_KEY] = {"format": "broken"}
    with pytest.raises(ValueError):
        screen_element_to_dict(element)  # saving still refuses it
    assert screen_element_data(element)["properties"][PROPERTY_KEY] == {"format": "broken"}


def test_revision_rehashes_only_changed_objects_and_sees_nested_changes(relations):  # noqa: F811
    canvas, _history, elements, *_ = relations
    first = elements.capture_turn_revision()
    known = dict(commands_module._OBJECT_DIGESTS[canvas])
    identity, element = next(iter(canvas.elements_cache.items()))
    element.name = "renamed"
    second = elements.capture_turn_revision()
    current = commands_module._OBJECT_DIGESTS[canvas]
    assert {key for key, value in current.items() if known.get(key) is not value} == {(0, identity)}
    assert second.digest != first.digest
    element.children_ids.append("child-added-in-place")  # inside a nested value
    third = elements.capture_turn_revision()
    assert third.digest != second.digest
    element.children_ids.pop()
    element.name = known[(0, identity)][0]["name"]
    assert elements.capture_turn_revision().digest == first.digest

