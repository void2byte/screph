"""Explicit pixel consent and revision checks through the real GUI/worker path."""

from dataclasses import replace
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from PIL import Image
import pytest
from PySide6.QtCore import QEvent, QTranslator
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from ai_agent.chat import llm_bridge
from ai_agent.chat.contracts import AgentAttachmentContext, AgentChatResult
from ai_agent.chat.image_payload import prepare_image_payload
from ai_agent.chat.task_state import AgentTaskState
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.contracts import ActionResult, ActionStatus
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import CanvasPixelSourceResolver
from screen_selector.selector.domain.image_source import CanvasImageSource
from tests.test_agent_handoff_v2 import _canonical_payload
from tests.test_ai_agent_element_commands import commands as commands_fixture, _choice
from tests.test_ai_agent_request_execution import provider as provider_fixture
from tests.test_ai_agent_task_lifecycle import window_for
from ui_common.application_shutdown import ApplicationShutdownBarrier


commands = commands_fixture
provider = provider_fixture


def _source(red=120, frame_ref="timeline-frame-1"):
    image = QImage(7, 5, QImage.Format.Format_RGBA8888)
    image.fill(QColor(red, 30, 40, 255))
    return CanvasImageSource.from_qimage(image, source_ref="timeline-1", frame_ref=frame_ref)


@pytest.fixture(autouse=True)
def _close_without_question(monkeypatch):
    """A failed wait closes the window of a running task; nobody answers its question."""
    monkeypatch.setattr(ApplicationShutdownBarrier, "_ask_task_confirmation", lambda *_: True)


@pytest.fixture
def frame_owner(commands):
    owner = SimpleNamespace(source=_source(), source_revision=1, context_revision=1)
    commands.canvas.set_image_source(owner.source)
    commands.canvas.canvas_pixel_source_resolver = CanvasPixelSourceResolver(
        source_provider=lambda: owner.source,
        revision_provider=lambda: (owner.source_revision, owner.context_revision),
    )
    commands.settings.values.update({
        "ai_agent.context.allow_images": True,
        "ai_agent.context.default_payload_mode": "text_with_images",
    })
    commands.runtime.settings = commands.runtime.settings_access.load()
    return owner


def _request(commands, image, **kwargs):
    return replace(commands.request, transient_images=(image,), attachment_context=AgentAttachmentContext(
        mode="text_with_images", allow_images=True, artifact_consent_granted=True,
        image_refs=(image.reference(),), **kwargs,
    ))


def test_freeze_owns_pixels_and_distinguishes_source_frame_from_context(commands, frame_owner):
    frame = commands.runtime.capture_canvas_frame()
    assert frame.rgba[:4] == bytes((120, 30, 40, 255))
    assert (frame.width, frame.height) == (7, 5)
    assert frame.source["pixel_input"]["frame_ref"] == "timeline-frame-1"
    with pytest.raises(TypeError):
        frame.source["pixel_input"]["frame_ref"] = "forged"
    reference = frame.reference()
    reference["source"]["pixel_input"]["frame_ref"] = "forged"
    assert replace(frame).reference() == frame.reference()
    frame_owner.context_revision += 1
    commands.runtime.require_current_canvas_frame(frame)
    frame_owner.source.image.fill(QColor(3, 4, 5))
    assert frame.rgba[:4] == bytes((120, 30, 40, 255))
    with pytest.raises(AgentImageError, match="canvas.frame_changed"):
        commands.runtime.require_current_canvas_frame(frame)


def test_a_frame_is_the_same_when_it_is_shown_again(commands, frame_owner):
    frame = commands.runtime.capture_canvas_frame()

    def show(source):
        frame_owner.source = source
        frame_owner.source_revision += 1
        commands.canvas.set_image_source(source)

    show(_source(red=20, frame_ref="timeline-frame-2"))
    with pytest.raises(AgentImageError, match="canvas.frame_changed"):
        commands.runtime.require_current_canvas_frame(frame)
    commands.runtime.require_delivered_image(frame)
    show(_source())
    commands.runtime.require_current_canvas_frame(frame)


def test_save_reference_remap_preserves_delivered_bytes_and_frame_id(commands, frame_owner):
    frame = commands.runtime.capture_canvas_frame()
    frame_owner.source = replace(frame_owner.source, source_ref="project/artifacts/source.png")
    frame_owner.context_revision += 1
    # A changed reference is never accepted by the ordinary stale check.
    with pytest.raises(AgentImageError, match="canvas.frame_changed"):
        commands.runtime.require_current_canvas_frame(frame)
    updated = commands.runtime.canvas_frame_after_project_save(frame)
    assert updated.image_id == frame.image_id and updated.rgba is frame.rgba
    assert updated.reference()["sha256"] == frame.reference()["sha256"]
    assert updated.source["pixel_input"]["source_ref"] == "project/artifacts/source.png"
    assert updated.source["revision"] != frame.source["revision"]
    commands.runtime.require_current_canvas_frame(updated)
    assert commands.runtime.canvas_frame_attachment.reference(frame.image_id) == updated.reference()


@pytest.mark.parametrize("change", ["pixels", "identical_copy", "frame", "generation", "owner", "policy"])
def test_save_reference_remap_does_not_accept_replaced_origin(commands, frame_owner, change):
    frame = commands.runtime.capture_canvas_frame()
    frame_owner.source = replace(frame_owner.source, source_ref="project/artifacts/source.png")
    if change == "pixels":
        frame_owner.source.image.fill(QColor(1, 2, 3))
    elif change == "identical_copy":
        frame_owner.source = replace(frame_owner.source, image=frame_owner.source.image.copy())
    elif change == "frame":
        frame_owner.source = replace(frame_owner.source, frame_ref="other-frame")
    elif change == "generation":
        frame_owner.source_revision += 1
    elif change == "owner":
        from ai_agent.adapters.canvas_frames import CanvasFrameAttachmentPort
        commands.runtime.canvas_frame_attachment = CanvasFrameAttachmentPort(commands.canvas)
    else:
        commands.settings.values["ai_agent.context.allow_images"] = False
    with pytest.raises(AgentImageError, match="canvas.frame_changed|agent.images_disabled"):
        commands.runtime.canvas_frame_after_project_save(frame)


@pytest.mark.parametrize("replace_pixels", [False, True])
def test_saved_project_continuation_rebinds_only_unchanged_frame(
    commands, frame_owner, provider, tmp_path, qtbot, monkeypatch, replace_pixels,
):
    window = window_for(commands, tmp_path, qtbot)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("delegated"))
    window.views.frame_attachment.capture()
    frame = window.views.frame_attachment.frame
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda _: True)
    holder = SimpleNamespace(canvas_controller=commands.canvas, action_handler=object())
    commands.canvas.main_window_ref = holder
    saves, calls = [], []

    def save(_handler, **kwargs):
        saves.append(kwargs)
        # The continued turn reads the skills of the saved project, so it has to exist.
        project = Path(kwargs["destination"][2])
        project.parent.mkdir(parents=True, exist_ok=True)
        project.write_text(json.dumps(_canonical_payload()), encoding="utf-8")
        commands.canvas.current_project_file_path = str(project)
        frame_owner.source = replace(frame_owner.source, source_ref="saved/source.png")
        if replace_pixels:
            frame_owner.source.image.fill(QColor(5, 6, 7))
        return True

    monkeypatch.setattr("screen_selector.selector.application.project_save_flow_service.save_with_current_profile", save)

    def invoke(call):
        payload = json.loads(call.user_prompt)
        calls.append(payload)
        if len(calls) == 1:
            text = _choice("canvas.inspect_objects", {})
        elif len(calls) == 2:
            text = _choice("agent.use_competence", {"competence": "project_data"})
        elif len(calls) == 3:
            output = calls[1]["tool_conversation"][-1]["result"]["output"]
            text = _choice("project.save_current", {"name": "source_test", "expected_revision": output["revision"]})
        else:
            assert len(calls) == 4
            current = window._task_state.request.transient_images[0]
            assert current.rgba == frame.rgba and current.image_id == frame.image_id
            assert current.source["pixel_input"]["source_ref"] == "saved/source.png"
            assert current.reference()["sha256"] == frame.reference()["sha256"]
            assert window._task_state.request.as_dict()["attachment_context"]["image_refs"][0]["source"] == current.reference()["source"]
            text = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Saved."})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    try:
        window.submit_task_text("Сохрани проект и продолжи работу с исходным изображением.")
        qtbot.waitUntil(lambda: window._task_state.phase in {"completed", "blocked", "failed"}
                        and not window.is_chat_busy(), timeout=60000)
        assert window._task_state.phase == ("blocked" if replace_pixels else "completed"), (
            window._delegated_execution.grant.revoked_reason, window.views.status_label.text(),
            [message["content"] for message in window.store.load_messages(limit=2)])
        assert len(saves) == 1 and len(calls) == (3 if replace_pixels else 4)
        if replace_pixels:
            assert window._delegated_execution.grant.revoked_reason == "canvas.frame_changed"
    finally:
        window.close()


@pytest.mark.parametrize("change", ["frame", "missing", "policy"])
def test_only_the_policy_keeps_a_given_frame_from_the_provider(commands, frame_owner, provider, change):
    frame = commands.runtime.capture_canvas_frame()
    request = _request(commands, frame)
    session = commands.runtime.create_tool_session(request, commands.context)
    if change == "frame":
        frame_owner.source = _source(frame_ref="timeline-frame-2")
        frame_owner.source_revision += 1
    elif change == "missing":
        frame_owner.source = None
    else:
        commands.settings.values["ai_agent.context.allow_images"] = False
    seen = []

    def invoke(call):
        with Image.open(call.image_path) as image:
            seen.append(image.getpixel((0, 0)))
        return LLMInvokeResponse(json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Seen."}),
                                 call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    result = llm_bridge.run_agent_llm_chat_request(request, settings_manager=None, tool_dispatcher=session)
    if change == "policy":
        assert result.status == "blocked" and not seen, result
    else:
        assert seen == [(120, 30, 40, 255)], result  # the pixels it was given, not those shown now


@pytest.mark.parametrize("consented", [True, False])
def test_canvas_attachment_consent_pixels_and_history_through_worker(
    commands, frame_owner, provider, tmp_path, qtbot, monkeypatch, consented,
):
    window = window_for(commands, tmp_path, qtbot)
    window.views.frame_attachment.capture()
    assert window.views.frame_attachment.frame is not None
    prompts, paths = [], []
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: prompts.append(state) or consented)

    def invoke(call):
        if consented:
            with Image.open(call.image_path) as image:
                assert image.size == (7, 5)
                assert image.getpixel((0, 0)) == (120, 30, 40, 255)
            manifest = json.loads(call.user_prompt)["task_context"]["delivered_images"]
            assert manifest["items"][0]["original_size"] == [7, 5]
            assert manifest["format"] == "single_source_image"
            assert manifest["items"][0]["delivered_size"] == [7, 5]
            paths.append(Path(call.image_path))
        else:
            assert call.image_path is None
        return LLMInvokeResponse(json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Готово"}), "p", "m")

    provider[0].invoke = invoke
    window.submit_task_text("Опиши приложенный кадр")
    qtbot.waitUntil(lambda: not window.is_chat_busy() and not window._pending_chat_turns, timeout=60000)
    assert window._task_state.phase == "completed", window.store.load_messages(limit=1)
    assert len(prompts) == 1 and prompts[0].context_artifact_ref_count == 1
    assert window.views.frame_attachment.frame is None
    assert window._task_state.request.transient_images == ()
    assert all(not path.exists() for path in paths)
    history = json.dumps(window.store.load_timeline(limit=20))
    assert "rgba" not in history.replace("rgba_pixels", "").replace('"pixel_format": "rgba"', "")
    assert "transient_images" not in history
    consent = next(row["metadata"]["artifact_consent"] for row in window.store.load_timeline(limit=20) if row["kind"] == "user_message")
    assert consent["included_artifact_ref_count"] == int(consented)
    window.close()


def test_the_work_goes_on_when_the_person_looks_at_another_frame(
    commands, frame_owner, provider, tmp_path, qtbot, monkeypatch,
):
    window = window_for(commands, tmp_path, qtbot)
    window.views.frame_attachment.capture()
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda _: True)
    entered, release = Event(), Event()
    paths = []

    def invoke(call):
        paths.append(Path(call.image_path))
        with Image.open(call.image_path) as image:
            assert image.getpixel((0, 0)) == (120, 30, 40, 255)
        entered.set()
        assert release.wait(60)
        return LLMInvokeResponse(_choice("canvas.query_elements", {}) if len(paths) == 1 else json.dumps(
            {"type": "answer", "tool": "", "arguments": "{}", "answer": "Found."}), "p", "m")

    provider[0].invoke = invoke
    window.submit_task_text("Найди рамки")
    qtbot.waitUntil(entered.is_set, timeout=60000)
    frame_owner.source = _source(80, "timeline-frame-2")
    frame_owner.source_revision += 1
    release.set()
    qtbot.waitUntil(lambda: not window.is_chat_busy() and not window._pending_chat_turns, timeout=60000)
    assert window._task_state.phase == "completed"
    assert len(paths) == 2 and not any(path.exists() for path in paths)
    assert commands.history.stack.count() == 0
    assert not window._task_state.request.transient_images
    window.close()


def test_frozen_frame_survives_confirmation_then_releases_at_terminal_result(commands, frame_owner):
    frame = commands.runtime.capture_canvas_frame()
    request = _request(commands, frame)
    state = AgentTaskState()
    state.begin(request, {})
    state.observe(AgentChatResult(request.request_id, request.session_id, "awaiting_confirmation",
        proposed_actions=({"action_id": "action-1"},), diagnostics={"code": "agent.tool_action_prepared"}))
    assert state.decide("action-1", decision="approved", result=ActionResult(
        kind="canvas.delete_elements", competence="canvas", status=ActionStatus.APPLIED,
    ))
    resumed = state.resume(replace(request, request_id="next", transient_images=()))
    assert resumed.transient_images[0] is frame
    with prepare_image_payload(resumed) as (path, manifest):
        assert Path(path).is_file() and manifest["items"][0]["sha256"] == frame.reference()["sha256"]
    state.observe(AgentChatResult("next", request.session_id, "completed"))
    assert not state.request.transient_images
    assert "transient_images" not in json.dumps(resumed.as_dict())


def test_training_context_clears_staged_frame(commands, frame_owner, tmp_path, qtbot):
    window = window_for(commands, tmp_path, qtbot)
    window.views.frame_attachment.capture()
    window.set_invocation_context(replace(commands.context, competence="model_training"))
    assert window.views.frame_attachment.frame is None and window.views.frame_attachment.isHidden()
    window.close()


def test_cancellation_releases_frame_and_temporary_provider_image(
    commands, frame_owner, provider, tmp_path, qtbot, monkeypatch,
):
    window = window_for(commands, tmp_path, qtbot)
    window.views.frame_attachment.capture()
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda _: True)
    entered = Event()
    paths = []

    def invoke(call):
        paths.append(Path(call.image_path))
        entered.set()
        pause = Event()
        while not call.cancel_requested():
            pause.wait(0.01)
        return LLMInvokeResponse("", "p", "m")

    provider[0].invoke = invoke
    window.submit_task_text("Опиши кадр")
    qtbot.waitUntil(entered.is_set, timeout=60000)
    window.stop_task()
    qtbot.waitUntil(lambda: not window.is_chat_busy() and not window._pending_chat_turns, timeout=60000)
    assert window._task_state.phase == "cancelled"
    assert not window._task_state.request.transient_images
    assert paths and all(not path.exists() for path in paths)
    window.close()


@pytest.mark.parametrize("locale,caption", [
    ("ru_RU", "Прикрепить кадр Canvas"),
    ("en_US", "Attach Canvas frame"),
    ("zh_CN", "附加 画布 帧"),
])
def test_frame_widget_retranslates_without_replacing_pixels(
    commands, frame_owner, tmp_path, qtbot, locale, caption,
):
    window = window_for(commands, tmp_path, qtbot)
    widget = window.views.frame_attachment
    widget.capture()
    frame = widget.frame
    translator = QTranslator()
    assert translator.load(str(Path(__file__).resolve().parents[1] / f"i18n/{locale}_auto.qm"))
    QApplication.installTranslator(translator)
    try:
        QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
        assert widget.capture_button.text() == caption
        assert widget.frame is frame
    finally:
        QApplication.removeTranslator(translator)
        window.close()
