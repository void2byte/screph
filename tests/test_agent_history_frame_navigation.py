from threading import Event, get_ident
from types import SimpleNamespace

from PySide6.QtCore import QUrl

from ai_agent.chat.history_frame_link import frame_url
from ai_agent.chat.history_publication import BackgroundHistoryPublication
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.ui.history_frames import action_frame, open_history_frame, placed_history_frame, turn_frames
from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from tests.test_agent_step_cost import step_window


def _mapping(timeline="T", clips=("original",)):
    return TimelineMappingService(timeline_id=timeline, timeline_revision=2, clips=[
        {"clip_id": clip, "asset_id": "still", "asset_revision_id": "r1", "source_start_frame": 0,
         "frame_count": 1, "start_frame": index, "end_frame": index}
        for index, clip in enumerate(clips)])


def test_request_history_links_follow_clip_and_detect_missing_source(step_window):
    window, *_ = step_window
    mapping = _mapping()
    sought = []
    manager = SimpleNamespace(timeline_mapping_service=lambda: mapping,
        get_frame_count=lambda: 1, get_current_frame_number=lambda: 0)
    capture = SimpleNamespace(controller=SimpleNamespace(model=SimpleNamespace(frame_manager=manager),
        seek_frame=lambda index, **_: sought.append(index)),
        temporal_source_service=SimpleNamespace(revision_snapshot=lambda: {"timeline_id": mapping.timeline_id}))
    source = {"kind": "canvas", "pixel_input": {"frame_ref": "still@r1:0"}}
    router = SimpleNamespace(adapters={"capture": SimpleNamespace(capture_widget=capture)})
    window.runtime.action_router = router
    request = SimpleNamespace(transient_images=[SimpleNamespace(image_id="image-1", source=source)])
    frames = turn_frames(window.runtime, request)
    receipt = {"frame_ref": "still@r1:0", "clip_id": "original", "frame_index": 0}
    assert placed_history_frame(window.runtime, receipt) == frames["image-1"]
    frame = action_frame(window.runtime, SimpleNamespace(kind="canvas.create_regions",
        input_payload={"image_id": "image-1"}), frames)
    url = frame_url(frame)
    assert url.startswith("screph://timeline/")
    message = {"role": "assistant", "id": "m", "content": "OK", "metadata": {"history_frames": [frame]}}
    window.views.set_messages([message])
    assert url in window.views.transcript_view.toHtml()
    mapping = _mapping(clips=("copy", "original"))
    window.views.transcript_view.anchorClicked.emit(QUrl(url))
    assert sought == [1] and "кадр 2" in window.views.status_label.text()

    window.views.actions_list.set_records([{"id": "a", "metadata": {"history_frame": frame}}])
    window.views.actions_list.card_at(0).frame_link.linkActivated.emit(url)
    assert sought == [1, 1]
    mapping = _mapping(clips=("copy",))
    assert placed_history_frame(window.runtime, receipt) is None
    window.views.actions_list.card_at(0).frame_link.linkActivated.emit(url)
    assert "удалён" in window.views.status_label.text() and sought == [1, 1]
    mapping = _mapping(timeline="other")
    assert "другой таймлайн" in open_history_frame(window.runtime, frame)

    # Older retained receipts contain the immutable image reference but no clip.
    event = {"kind": "agent_response", "metadata": {"diagnostics": {"delivered_images": {
        "items": [{"id": "image-1", "source": source}]}}}}
    window.views.set_timeline([event], [])
    source_url, = window.views._timeline_links
    assert source_url in window.views.timeline_view.toHtml()
    mapping = _mapping(clips=("copy", "original"))
    window.views.timeline_view.anchorClicked.emit(QUrl(source_url))
    assert "нескольких клипах" in window.views.status_label.text() and sought == [1, 1]
    mapping = _mapping()
    window.views.timeline_view.anchorClicked.emit(QUrl(source_url))
    assert sought == [1, 1, 0]


def test_slow_index_never_holds_the_audit_writer_and_burst_is_coalesced(tmp_path, monkeypatch):
    store = AgentWorkspaceStore(sessions_root=tmp_path, mirror_project_history=False)
    store.ensure_session()
    idle, entered, release = Event(), Event(), Event()
    writer = BackgroundHistoryPublication(store.paths, idle.set)
    store.background_publication = writer
    threads = []
    refresh = writer.store.refresh_session_index

    def blocked_refresh():
        threads.append(get_ident())
        entered.set()
        assert release.wait(5)
        return refresh()

    monkeypatch.setattr(writer.store, "refresh_session_index", blocked_refresh)
    try:
        store.append_timeline_event(kind="first")
        assert entered.wait(5)
        for _ in range(8):
            store.append_timeline_event(kind="mcp_request")
        for turn_id in ("first_read", "second_read"):
            store.publish_turn_documents(turn_id=turn_id, title=turn_id)
            assert not store.paths.turn_dir(turn_id).exists()
        assert len(store.load_timeline()) == 9
    finally:
        release.set()
    assert idle.wait(10)
    assert len(threads) == 2 and get_ident() not in threads
    assert store.load_session_index()["timeline_count"] == 9
    assert {row["turn_id"] for row in store.load_turn_process_records()} == {"first_read", "second_read"}


def test_artifact_history_projection_follows_own_and_other_writers(tmp_path):
    store = AgentWorkspaceStore(sessions_root=tmp_path)
    other = AgentWorkspaceStore(sessions_root=tmp_path, session_id=store.session_id)
    def append(writer, image):
        writer.append_message(role="assistant", content=image,
            metadata={"artifact_refs": [{"id": image, "uri": f"artifact://{image}"}]})

    append(store, "first")
    store.load_artifact_refs()[0]["id"] = "modified-by-caller"
    append(store, "second")
    assert [ref["id"] for ref in store.load_artifact_refs()] == ["first", "second"]
    append(other, "third")
    assert [ref["id"] for ref in store.load_artifact_refs(limit=2)] == ["second", "third"]
