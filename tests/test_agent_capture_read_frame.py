"""The agent reads any timeline frame by its address; the user's timeline and Canvas stay as they are."""

from base64 import b64decode
from dataclasses import replace
from io import BytesIO
import json
from threading import Event, Thread, get_ident
from types import SimpleNamespace

import numpy as np
from PIL import Image
from PySide6.QtGui import QColor, QImage, QPixmap
import pytest

from ai_agent.chat.contracts import AgentAttachmentContext, AgentChatRequest
from ai_agent.chat.llm_handoff import handoff_policy_for_request
from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
from ai_agent.chat.tool_session import ToolCallCancelled
from ai_agent.chat.transient_images import AgentTransientImage
from ai_agent.tools.service import AgentApplicationToolService
from screen_selector.capture.application import temporal_source_service as source_module
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.capture.domain.frame_manager import FrameManager
from tests.capture_series import begin_test_series
from screen_selector.capture.domain.temporal_identity import new_timeline_clip_id
from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import CanvasPixelSourceResolver
from screen_selector.selector.domain.models import ScreenElement
from tests.test_agent_capture_timeline_commands import (
    _agent, isolated_capture_settings_runtime, timeline as timeline_fixture,
)
from tests.test_ai_agent_capture_seek_transition import publish
from tests.test_ai_agent_element_commands import commands as commands_fixture

commands = commands_fixture
timeline = timeline_fixture

COLORS = [(200, 10, 20), (30, 180, 40), (50, 60, 170), (90, 100, 110)]


def _save(path, color, size=(40, 30)):
    Image.new("RGB", size, color).save(path)
    return str(path)


def _binding(manager):
    """The Capture surface the adapter reads: the real frame owner without a widget."""
    return SimpleNamespace(controller=SimpleNamespace(model=SimpleNamespace(frame_manager=manager)),
                           temporal_source_service=CaptureTemporalSourceService(manager))


def _allow_images(commands):
    commands.settings.values.update({
        "ai_agent.context.allow_images": True,
        "ai_agent.context.default_payload_mode": "text_with_images",
    })


ATTACHED = AgentTransientImage("canvas-frame", 2, 2, bytes(16), source={"kind": "canvas"})


def _request(*, consent, images):
    """What the window builds: only the consent of a connected agent's task covers more than the attachments."""
    return AgentChatRequest("read-turn", "read-session", "Look at another frame",
        invocation_context={"competence": "capture"}, transient_images=tuple(images),
        attachment_context=AgentAttachmentContext(mode="text_with_images", allow_images=True,
            artifact_consent_granted=consent != "none", consent_covers_reads=consent == "task",
            image_refs=tuple(image.reference() for image in images)))


@pytest.fixture
def reader(commands, qtbot):
    """Call the tool the way every agent engine does: from a worker, through the GUI dispatcher."""
    _allow_images(commands)
    opened = []

    def open_turn(binding=None, *, connected=True, consent="task", images=()):
        if binding is not None:
            commands.runtime.attach("capture", binding)
        request = _request(consent=consent, images=images)
        context = replace(commands.context, competence="capture", connected_agent=connected)
        dispatcher = AgentToolDispatcher(commands.runtime.create_tool_session(request, context),
                                         start_within=120.0, finish_within=120.0)  # A busy machine is no failure.
        opened.append(dispatcher)
        service = AgentApplicationToolService(dispatcher, policy=handoff_policy_for_request(request))

        def start(arguments, kind="capture.read_frame"):
            outcome = []

            def call():
                try:
                    outcome.append(service.call_content(kind, arguments))
                except Exception as exc:
                    outcome.append(exc)

            Thread(target=call, daemon=True).start()
            return outcome

        def read(arguments):
            outcome = start(arguments)
            qtbot.waitUntil(lambda: bool(outcome), timeout=240000)
            if isinstance(outcome[0], Exception):
                raise outcome[0]
            content = outcome[0].content
            images = [Image.open(BytesIO(b64decode(row["data"]))) for row in content[1:]]
            return json.loads(content[0]["text"]), images

        read.places = []
        dispatcher.frame_read.connect(lambda key, event: read.places.append((key, event)))
        read.start, read.dispatcher = start, dispatcher
        return read

    yield open_turn
    for dispatcher in opened:
        dispatcher.cancel()


@pytest.fixture
def folder_manager(qapp, tmp_path):
    """One single image, then a three-image clip from a folder with a non-ASCII name."""
    folder = tmp_path / "кадры съёмки"
    folder.mkdir()
    single = _save(folder / "один.png", COLORS[0])
    members = tuple(_save(folder / f"кадр {n}.png", COLORS[n]) for n in (1, 2, 3))
    manager = FrameManager()
    assert manager.set_external_media_sources([
        MediaSourceSpec(kind="image_file", path=single, frame_count=1),
        MediaSourceSpec(kind="image_folder", path=str(folder), frame_count=3, resolved_frame_paths=members),
    ], 16, False, 0.8)
    yield manager
    manager.clear_external_source()


def _user_state(commands, controller, capture):
    """Everything a person would notice, read from the real owners."""
    manager = controller.model.frame_manager
    source = commands.canvas.image_source
    return {
        "current_frame": manager.current_frame,
        "timeline": CaptureTemporalSourceService(manager).revision_snapshot(),
        "playback": (controller.playback_controller.playback_state,
                     controller.playback_controller._playback_timer.isActive()),
        "clip_groups": manager.get_clip_groups(),
        "timeline_selection": repr(capture.get_timeline_selection_snapshot()),
        "canvas_image": (id(source), source.frame_ref, source.source_ref),
        "canvas_document": commands.service.capture_turn_revision().digest,
        "canvas_selection": tuple(item.id for item in commands.canvas.selection_set),
        "project_history": [(stack.count(), stack.index(), stack.isClean()) for stack in (
            commands.history.stack, controller.project_service.stack)],
    }


def test_reading_another_frame_leaves_the_users_timeline_and_canvas_alone(commands, timeline, reader, tmp_path):
    controller, paths = timeline
    manager = controller.model.frame_manager
    for path, color in zip(paths, COLORS):
        _save(path, color)
    capture = _agent(controller, tmp_path / "capture").action_router.adapters["capture"].capture_widget
    commands.canvas.main_window_logic.screen_capture_widget = capture
    controller.go_to_frame(1)
    publish(commands, manager, 1)
    commands.canvas.set_selection_set(element_ids=["4"], reason="test")
    moved = []
    for signal in (manager.current_frame_changed, manager.timeline_revision_changed, manager.frame_count_changed,
                   controller.frame_selected, controller.playback_controller.frame_changed,
                   controller.active_clip_group_changed):
        signal.connect(lambda *args: moved.append(args))
    before = _user_state(commands, controller, capture)
    read = reader(capture)

    payload, images = read({"frame_index": 0})

    assert payload["status"] == "applied", payload
    assert images[0].getpixel((5, 5))[:3] == COLORS[0]
    assert payload["output"]["frame_index"] == 0
    (request_id, started), (finished_id, finished) = read.places
    assert request_id == finished_id == "read-turn"
    assert started.phase == "running" and started.image_delivered is None
    assert started.operation_id == finished.operation_id
    assert started.target == finished.target == manager.timeline_mapping_service().resolve_placement(0)
    assert finished.phase == "done" and finished.image_delivered is True
    assert finished.finished_at >= started.started_at
    assert "operation_id" not in payload["output"] and "frame_placement" not in payload["output"]
    assert _user_state(commands, controller, capture) == before
    assert moved == []


def test_a_frame_is_named_by_number_clip_or_exact_source(folder_manager, reader):
    read = reader(_binding(folder_manager))

    by_number, images = read({"frame_index": 2})

    output = by_number["output"]
    assert images[0].getpixel((5, 5))[:3] == COLORS[2] and images[0].size == (40, 30)
    clip = folder_manager.get_timeline_media_clips()[1]
    assert (output["frame_index"], output["clip_id"], output["clip_frame"]) == (2, clip["clip_id"], 1)
    assert output["frame_ref"] == f"{clip['asset_id']}@{clip['asset_revision_id']}:1"
    assert output["source_kind"] == "image_folder" and output["source_size"] == [40, 30]
    assert output["timeline_id"] == folder_manager.timeline_id
    item, = output["delivered_images"]["items"]
    assert item["source"]["timeline_placement"]["timeline_frame_index"] == 2
    for address in ({"clip_id": clip["clip_id"], "clip_frame": 1}, {"frame_ref": output["frame_ref"]},
                    {"frame_ref": item["source"]["source_frame_ref"]}):
        payload, images = read(address)
        same = {key: value for key, value in payload["output"].items() if key != "delivered_images"}
        assert same == {key: value for key, value in output.items() if key != "delivered_images"}
        assert images[0].getpixel((5, 5))[:3] == COLORS[2]


def test_a_source_frame_standing_twice_is_answered_at_its_first_place(folder_manager, reader):
    source = folder_manager.get_timeline_media_source_specs()[1]
    folder_manager.insert_media_clip(replace(source, clip_id=new_timeline_clip_id()), 2)
    read = reader(_binding(folder_manager))
    second, images = read({"frame_index": 5})
    assert images[0].getpixel((5, 5))[:3] == COLORS[2] and "other_frame_indices" not in second["output"]
    payload, images = read({"frame_ref": second["output"]["frame_ref"]})
    assert payload["output"]["frame_index"] == 2 and payload["output"]["other_frame_indices"] == [5]
    assert images[0].getpixel((5, 5))[:3] == COLORS[2]


@pytest.mark.parametrize("address, code", [
    ({"frame_index": 4}, "agent.capture.frame_out_of_range"),
    ({"clip_id": "clip_gone", "clip_frame": 0}, "agent.capture.clip_not_found"),
    ({"clip_id": "", "clip_frame": 3}, "agent.capture.frame_out_of_range"),
    ({"frame_ref": "asset@older_revision:0"}, "agent.capture.frame_not_on_timeline"),
    ({}, "agent.invalid_tool_arguments"),
    ({"frame_index": 0, "clip_id": "clip"}, "agent.invalid_tool_arguments"),
])
def test_an_address_without_a_frame_is_refused_by_name(folder_manager, reader, address, code):
    if address.get("clip_id") == "":
        address = {**address, "clip_id": folder_manager.get_timeline_media_clips()[1]["clip_id"]}
    read = reader(_binding(folder_manager))
    payload, images = read(address)
    assert payload["status"] in {"blocked", "failed"} and payload["error_code"] == code, payload
    if read.places:  # A malformed call may be rejected before reaching the GUI.
        (_, place), = read.places
        assert place.target is None and place.image_delivered is None
        assert place.phase in {"failed", "refused"}
    assert not images


@pytest.fixture
def recording(qapp, tmp_path):
    manager = FrameManager()
    begin_test_series(manager, tmp_path / "запись")
    for color in COLORS[:3]:
        image = QImage(40, 30, QImage.Format.Format_RGB32)
        image.fill(QColor(*color))
        manager.add_frame(QPixmap.fromImage(image))
    manager.flush_storage()
    yield manager
    manager.cleanup_storage()


def test_a_recorded_frame_is_decoded_in_a_worker_from_its_saved_file(recording, reader, monkeypatch):
    threads = []
    original = source_module.read_image_file
    monkeypatch.setattr(source_module, "read_image_file",
                        lambda *args: threads.append(get_ident()) or original(*args))
    read = reader(_binding(recording))
    payload, images = read({"frame_index": 1})
    output = payload["output"]
    assert images[0].getpixel((5, 5))[:3] == COLORS[1]
    assert output["source_kind"] == "recording" and output["clip_frame"] == 1
    assert output["time"]["captured_at"] == recording.get_frame_timestamp(1).isoformat()
    assert threads and get_ident() not in threads
    exact = output["delivered_images"]["items"][0]["source"]["source_frame_ref"]
    assert read({"frame_ref": exact})[0]["output"]["frame_index"] == 1


def test_a_frame_still_being_saved_is_refused_until_it_is_written(recording, reader, qtbot, monkeypatch):
    entered, release = Event(), Event()
    store = recording._frame_store
    write = store._write

    def slow(entry):
        entered.set()
        assert release.wait(240)
        return write(entry)

    monkeypatch.setattr(store, "_write", slow)
    image = QImage(40, 30, QImage.Format.Format_RGB32)
    image.fill(QColor(*COLORS[3]))
    read = reader(_binding(recording))
    try:
        recording.add_frame(QPixmap.fromImage(image))
        qtbot.waitUntil(entered.is_set, timeout=60000)
        payload, images = read({"frame_index": 3})
        assert payload["error_code"] == "agent.capture.frame_saving" and not images
    finally:
        release.set()
        recording.flush_storage()
    payload, images = read({"frame_index": 3})
    assert payload["status"] == "applied" and images[0].getpixel((5, 5))[:3] == COLORS[3]


def test_lost_damaged_and_unsaved_frames_have_their_own_codes(recording, reader):
    from pathlib import Path

    paths = [Path(recording.get_frame_storage_state(index)["path"]) for index in range(3)]
    paths[0].unlink()
    paths[1].write_bytes(b"not an image")
    unsaved = recording._frame_store._entries[recording._captured_frames[2]]
    unsaved.state, unsaved.error = "failed", f"Cannot create capture image {paths[2]}: disk full"
    read = reader(_binding(recording))
    codes = []
    for index in range(3):
        payload, images = read({"frame_index": index})
        assert payload["status"] == "blocked" and payload["message"] and not images
        assert str(paths[index].parent) not in json.dumps(payload, ensure_ascii=False)
        codes.append(payload["error_code"])
    assert "disk full" in payload["output"]["reason"]
    assert codes == ["agent.capture.frame_missing", "agent.capture.frame_unreadable", "agent.capture.frame_not_saved"]


@pytest.mark.parametrize("options, setting, code, reason", [
    ({"consent": "none"}, {}, "agent.image_consent_required", "artifact_consent"),
    # The person let one attached picture go to the model of the chat, not the whole timeline.
    ({"consent": "attachments", "images": (ATTACHED,), "connected": False}, {}, "agent.image_consent_required",
     "приложенные"),
    ({"consent": "attachments", "images": (ATTACHED,)}, {}, "agent.image_consent_required", "приложенные"),
    ({}, {"ai_agent.context.allow_images": False}, "agent.images_disabled", "выключена"),
    ({}, {"ai_agent.connected_agents.enabled": False}, "agent.connected_agents_disabled", "закрыт"),
], ids=["no consent", "chat attachment", "chat given to Codex", "images off", "access closed"])
def test_without_image_consent_the_agent_gets_facts_and_the_missing_permission(
        commands, folder_manager, reader, options, setting, code, reason):
    commands.settings.values.update(setting)
    read = reader(_binding(folder_manager), **options)
    payload, images = read({"frame_index": 3})
    output = payload["output"]
    assert payload["status"] == "applied" and not images and "delivered_images" not in output
    assert output["source_size"] == [40, 30] and output["frame_index"] == 3
    assert output["image_delivery"]["delivered"] is False
    _, place = read.places[-1]
    assert place.phase == "done" and place.image_delivered is False
    assert place.source_size == (40, 30)
    assert place.target.timeline_frame_index == 3 and reason in place.reason
    assert output["image_delivery"]["error_code"] == code and reason in output["image_delivery"]["message"]


def test_a_large_frame_keeps_the_attachment_limits(qapp, tmp_path, reader):
    manager = FrameManager()
    assert manager.set_external_media_sources(
        [_save(tmp_path / "wide.png", COLORS[0], (2000, 500))], 16, False, 0.8)
    read = reader(_binding(manager))
    payload, images = read({"frame_index": 0})
    assert images[0].size == (1024, 256) and payload["output"]["source_size"] == [2000, 500]
    assert read.places[-1][1].source_size == (2000, 500)


def test_the_person_may_leave_the_frame_and_mark_objects_between_two_reads(commands, folder_manager, reader):
    """A frame is read by its own address: only another project ends these reads."""
    publish(commands, folder_manager, 0)
    commands.canvas.canvas_pixel_source_resolver = CanvasPixelSourceResolver(
        source_provider=lambda: commands.canvas.image_source,
        revision_provider=lambda: (commands.canvas.source_revision, commands.canvas._context_revision))
    commands.settings.values["ai_agent.enabled"] = False  # Screph's own agent is off; the connected one goes on.
    read = reader(_binding(folder_manager), images=(commands.runtime.capture_canvas_frame(),))
    assert read({"frame_index": 1})[1]

    publish(commands, folder_manager, 1)
    commands.canvas.graph_manager.add_element(ScreenElement(1, 1, 9, 9, id="9", name="Drawn meanwhile"))
    commands.canvas.hidden_element_ids.add("4")
    payload, images = read({"frame_index": 2})
    assert payload["output"]["image_delivery"] == {"delivered": True}
    assert images[0].getpixel((5, 5))[:3] == COLORS[2]
    other = read.dispatcher.session.invoke("capture.inspect_timeline", {}).payload
    assert other["error_code"] == "agent.canvas.turn_stale"  # Other reads still belong to the state they began in.

    commands.history.reset_for_document(1, initially_clean=True)
    payload, images = read({"frame_index": 2})
    assert payload["error_code"] == "agent.canvas.turn_stale" and not images


def test_the_agent_gets_the_pixels_which_capture_shows(qapp, tmp_path, reader):
    """A camera's turn mark is not applied, and a place cut out of a picture is empty."""
    photo = Image.new("RGB", (40, 30), COLORS[0])
    photo.paste(COLORS[1], (0, 0, 16, 16))
    turned = Image.Exif()
    turned[0x0112] = 6
    photo.save(tmp_path / "photo.jpg", exif=turned, quality=100, subsampling=0)
    cut = Image.new("RGBA", (40, 30), (*COLORS[2], 255))
    cut.paste((*COLORS[3], 0), (0, 0, 16, 16))
    cut.save(tmp_path / "cut.png")
    manager = FrameManager()
    assert manager.set_external_media_sources(
        [str(tmp_path / "photo.jpg"), str(tmp_path / "cut.png")], 16, False, 0.8)
    read = reader(_binding(manager))
    for index, name in enumerate(("photo.jpg", "cut.png")):
        payload, images = read({"frame_index": index})
        shown = QPixmap(str(tmp_path / name)).toImage().convertToFormat(QImage.Format.Format_RGB888)
        assert images[0].size == (shown.width(), shown.height()) == (40, 30)
        assert payload["output"]["source_size"] == [40, 30]
        for point in ((5, 5), (30, 25)):
            seen, expected = images[0].getpixel(point)[:3], shown.pixelColor(*point).getRgb()[:3]
            assert max(abs(a - b) for a, b in zip(seen, expected)) <= 3, (name, point, seen, expected)
    assert images[0].getpixel((5, 5))[:3] == (0, 0, 0)


def _gate_reads(monkeypatch, closed):
    """Hold the decode in its worker and record how each reader was closed."""
    entered, release = Event(), Event()
    original = source_module.ImageSequenceTemporalFrameReader

    class Gated(original):
        def read_next(self):
            entered.set()
            assert release.wait(240)
            return super().read_next()

        def close(self, reason):
            closed.append(reason)
            super().close(reason)

    monkeypatch.setattr(source_module, "ImageSequenceTemporalFrameReader", Gated)
    return entered, release


def test_cancelling_the_call_stops_the_read_and_closes_its_reader(folder_manager, reader, qtbot, monkeypatch):
    closed = []
    entered, release = _gate_reads(monkeypatch, closed)
    read = reader(_binding(folder_manager))
    outcome = read.start({"frame_index": 1})
    try:
        qtbot.waitUntil(entered.is_set, timeout=240000)
        adapter = read.dispatcher.session._adapters["capture"]
        job, = adapter._frame_reads.values()
        read.dispatcher.cancel()
        qtbot.waitUntil(lambda: bool(outcome), timeout=60000)
        assert isinstance(outcome[0], ToolCallCancelled)
        assert job.cancelled.is_set() and not adapter._frame_reads
        assert [place.phase for _, place in read.places] == ["running", "cancelled"]
        assert read.places[-1][1].image_delivered is None
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(closed), timeout=60000)
    assert len(closed) == 1


def test_a_read_that_takes_too_long_is_refused_without_ending_the_turn(folder_manager, reader, monkeypatch):
    from ai_agent.adapters import capture_frame_reads

    entered, release = _gate_reads(monkeypatch, [])
    monkeypatch.setattr(capture_frame_reads, "FRAME_READ_SECONDS", 0.1)
    read = reader(_binding(folder_manager))
    try:
        payload, images = read({"frame_index": 1})
        assert payload["error_code"] == "agent.capture.frame_read_timeout" and not images
        assert read.places[-1][1].phase == "failed"
    finally:
        release.set()
    monkeypatch.setattr(capture_frame_reads, "FRAME_READ_SECONDS", 200.0)
    assert read({"frame_index": 1})[0]["status"] == "applied"


def test_repeated_reads_keep_no_pixels(folder_manager, reader):
    read = reader(_binding(folder_manager))
    for index in (0, 1, 2, 3, 1):
        assert read({"frame_index": index})[1]
    session = read.dispatcher.session
    assert not session._pending_frame_reads and not session._adapters["capture"]._frame_reads
    assert folder_manager.get_cached_external_frame_image(1) is None


def test_a_video_frame_is_exact_and_far_frames_do_not_decode_the_whole_file(qapp, tmp_path, reader):
    from screen_selector.capture.application.media_timing_scan import scan_video_timing

    path = write_video(tmp_path / "ролик.mp4", frames=90, keyframe_every=15)
    timing = scan_video_timing(path, expected_frames=90)
    manager = FrameManager()
    assert manager.set_external_media_sources([MediaSourceSpec(kind="video_file", path=str(path), frame_count=90,
        fps=30.0, width=64, height=48, frame_timing=timing)], 16, False, 0.8)
    payload, images = reader(_binding(manager))({"frame_index": 77})
    output = payload["output"]
    assert output["source_kind"] == "video_file"
    assert output["time"]["source_pts_ns"] == timing.pts_ns[77]
    assert abs(images[0].getpixel((30, 20))[0] - shade(77)) <= 4


def shade(index):
    """Neighbouring frames differ far more than the codec error."""
    return 20 + (index * 37) % 200


def write_video(path, *, frames, keyframe_every, start_pts=0):
    import av

    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("mpeg4", rate=30)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        stream.gop_size = keyframe_every
        stream.bit_rate = 4_000_000
        for index in range(frames):
            frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), shade(index), np.uint8), format="rgb24")
            frame.pts = start_pts + index
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return path
