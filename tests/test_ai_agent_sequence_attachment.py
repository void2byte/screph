"""The explicit sequence attachment owns pending state and worker cleanup."""

from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from PIL import Image
import pytest
from PySide6.QtCore import Qt

from ai_agent.adapters.cv_sequence_images import prepare_sequence_images, require_current_sequence_image
from ai_agent.chat.contracts import AgentAttachmentContext, AgentChatRequest
from ai_agent.chat.image_payload import prepare_image_payload
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.ui.frame_attachment import AgentFrameAttachment
from ai_agent.ui.sequence_attachment_worker import SequenceAttachmentSignals
from screen_selector.cv.sequences.contracts import SequenceScope
from tests.test_ai_agent_cv_sequence import _Source, _context


def _widget(qtbot, scope=SequenceScope(0, 7, 0), *, compact=False):
    source = _Source()
    gate, entered = Event(), Event()
    create_reader = source.create_reader

    def reader(snapshot):
        result = create_reader(snapshot)
        original = result.read_next
        def read_next():
            entered.set()
            if not gate.wait(5):
                raise RuntimeError("fixture decode gate timeout")
            packet = original()
            packet.image = source.pixels.copy()
            packet.image[:, :, 0] = packet.source_frame_ref.source_frame_ordinal * 20
            return packet
        result.read_next = read_next
        return result

    source.create_reader = reader
    def require_current(image):
        require_current_sequence_image(image, _context(scope), source)

    def accept(images):
        for image in images:
            require_current(image)
        return tuple(images)

    runtime = SimpleNamespace(prepare_sequence_frames=lambda: prepare_sequence_images(_context(scope), source),
                              accept_sequence_frames=accept,
                              require_current_canvas_frame=require_current)
    widget = AgentFrameAttachment(runtime, compact=compact)
    qtbot.addWidget(widget)
    request = AgentChatRequest("attachment-turn", "attachment-session", "Inspect.",
        attachment_context=AgentAttachmentContext(mode="text_with_images", allow_images=True, artifact_consent_granted=True))
    return widget, source, entered, gate, request


def test_first_and_replacement_pending_decode_cannot_send_old_or_empty_images(qtbot):
    widget, source, entered, gate, request = _widget(qtbot)
    try:
        widget.capture_sequence()
        qtbot.waitUntil(entered.is_set)
        for action in (lambda: widget.consent_context({}), lambda: widget.attach_to(request)):
            with pytest.raises(ValueError, match="подготавливаются"):
                action()
        gate.set()
        qtbot.waitUntil(lambda: len(widget.frames) == 3 and not widget._sequence_jobs)
        first_ids = tuple(image.image_id for image in widget.attach_to(request).transient_images)
        qtbot.waitUntil(lambda: not widget.findChildren(SequenceAttachmentSignals))
        gate.clear()
        entered.clear()
        widget.capture_sequence()
        qtbot.waitUntil(entered.is_set)
        assert widget.frames == ()
        with pytest.raises(ValueError, match="подготавливаются"):
            widget.attach_to(request)
        gate.set()
        qtbot.waitUntil(lambda: len(widget.frames) == 3 and not widget._sequence_jobs)
        assert tuple(image.image_id for image in widget.attach_to(request).transient_images) != first_ids
        qtbot.waitUntil(lambda: not widget.findChildren(SequenceAttachmentSignals))
        assert all(reader.closed == ["completed"] for reader in source.readers)
    finally:
        gate.set()
        widget.close()


@pytest.mark.parametrize("bounds,indices", [
    ((4, 4), [4]), ((4, 5), [4, 5]), ((2, 6), [2, 4, 6]),
])
@pytest.mark.parametrize("consented", [False, True])
def test_sequence_menu_delivers_only_frozen_sample_refs_and_consented_pixels(
    qtbot, bounds, indices, consented,
):
    from PySide6.QtWidgets import QMenu

    widget, source, entered, gate, request = _widget(qtbot, SequenceScope(*bounds, bounds[0]), compact=True)
    widget.show()
    qtbot.waitExposed(widget)
    try:
        assert not widget.preview.isVisible()
        menu = QMenu(widget)
        menu.addAction(widget.sequence_action)
        menu.popup(widget.mapToGlobal(widget.rect().topLeft()))
        menu.setActiveAction(widget.sequence_action)
        qtbot.keyClick(menu, Qt.Key.Key_Return)
        qtbot.waitUntil(entered.is_set)
        assert widget.preview.isVisible()
        assert not widget.sequence_action.isEnabled()
        source.current = 1  # Moving the playhead must not change frozen samples.
        gate.set()
        qtbot.waitUntil(lambda: bool(widget.frames) and not widget._sequence_jobs)
        assert widget.sequence_action.isEnabled()
        assert [image.source["frame_index"] for image in widget.frames] == indices
        refs = [image.reference() for image in widget.frames]
        assert widget.consent_context({"context": "bounded"}) == {
            "context": "bounded", "agent_frame": {"artifact_refs": refs},
        }
        request = replace(request, attachment_context=AgentAttachmentContext(
            mode="text_with_images", allow_images=True, artifact_consent_granted=consented,
        ))
        delivered = widget.attach_to(request)
        attachment = delivered.as_dict()["attachment_context"]
        if consented:
            assert delivered.transient_images == widget.frames
            assert attachment["image_refs"] == refs
            assert [image.rgba[:4] for image in delivered.transient_images] == [
                bytes((index * 20, 123, 123, 255)) for index in indices
            ]
        else:
            assert not delivered.transient_images
            assert not attachment["image_refs"]
            assert attachment["blocked_image_ref_count"] == len(indices)
        with prepare_image_payload(delivered) as (path, manifest):
            if consented:
                assert [item["source"]["frame_index"] for item in manifest["items"]] == indices
                assert [item["id"] for item in manifest["items"]] == [image.image_id for image in widget.frames]
                with Image.open(path) as payload:
                    for item, index in zip(manifest["items"], indices):
                        x, y = item.get("sheet_rect", [0, 0])[:2]
                        assert payload.convert("RGB").getpixel((x, y)) == (index * 20, 123, 123)
            else:
                assert path is None and manifest == {}
        if consented:
            assert not Path(path).exists()
        assert source.readers[0].closed == ["completed"]
    finally:
        gate.set()
        widget.close()


def test_source_replaced_after_decode_blocks_sequence_attachment(qtbot):
    widget, source, entered, gate, request = _widget(qtbot)
    try:
        widget.capture_sequence()
        qtbot.waitUntil(entered.is_set)
        gate.set()
        qtbot.waitUntil(lambda: len(widget.frames) == 3 and not widget._sequence_jobs)
        source.revision += 1
        for action in (lambda: widget.consent_context({}), lambda: widget.attach_to(request)):
            with pytest.raises(ValueError):
                action()
        assert widget._error_code == "agent.sequence.source_stale"
    finally:
        gate.set()
        widget.close()


def test_failed_canvas_replacement_does_not_send_previous_sequence(qtbot):
    widget, _, entered, gate, request = _widget(qtbot)

    def unavailable():
        raise AgentImageError("canvas.frame_source_unavailable")

    widget.runtime.capture_canvas_frame = unavailable
    widget.show()
    qtbot.waitExposed(widget)
    try:
        qtbot.mouseClick(widget.sequence_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(entered.is_set)
        gate.set()
        qtbot.waitUntil(lambda: len(widget.frames) == 3 and not widget._sequence_jobs)
        qtbot.mouseClick(widget.capture_button, Qt.MouseButton.LeftButton)
        assert widget._error_code == "canvas.frame_source_unavailable"
        assert widget.frame is None and not widget.frames
        assert widget.thumbnail.isHidden()
        assert widget.consent_context({}) == {}
        assert widget.attach_to(request) is request
    finally:
        gate.set()
        widget.close()


def test_remove_button_cancels_pending_decode_without_late_attachment(qtbot):
    widget, source, entered, gate, request = _widget(qtbot)
    widget.show()
    qtbot.waitExposed(widget)
    try:
        qtbot.mouseClick(widget.sequence_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(entered.is_set)
        assert widget.remove_button.isVisible()
        qtbot.mouseClick(widget.remove_button, Qt.MouseButton.LeftButton)
        assert widget.attach_to(request) is request
        assert widget.sequence_button.isEnabled()
        gate.set()
        qtbot.waitUntil(lambda: not widget._sequence_jobs)
        qtbot.waitUntil(lambda: not widget.findChildren(SequenceAttachmentSignals))
        assert widget.frame is None and not widget.frames
        assert source.readers[0].closed == ["failed"]
    finally:
        gate.set()
        widget.close()


def test_cancelled_late_decode_closes_reader_and_signals_without_replacing_ui(qtbot):
    widget, source, entered, gate, request = _widget(qtbot)
    try:
        widget.capture_sequence()
        qtbot.waitUntil(entered.is_set)
        widget.clear()
        assert widget.attach_to(request) is request
        caption = widget.description.text()
        gate.set()
        qtbot.waitUntil(lambda: not widget._sequence_jobs)
        qtbot.waitUntil(lambda: not widget.findChildren(SequenceAttachmentSignals))
        assert widget.frames == () and widget.frame is None and widget.description.text() == caption
        assert source.readers[0].closed == ["failed"]
    finally:
        gate.set()
        widget.close()
