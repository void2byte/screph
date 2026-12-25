"""Images that a person adds: clean pixels, an honest origin and a place among the objects."""

import json
from random import Random
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QColorSpace, QImage
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from feedback.draft import FeedbackDraft
from feedback.media_contract import MediaDescriptor, validate_png
from feedback.media_store import MediaBlobStore
from feedback.media_submission import MediaSubmission, validate_media_wire
from feedback.text_references import reference_ids
from gui.feedback.media_jobs import opaque_png
from ui_common.context_picker.contracts import Observation, Rect, TargetRef, canonical_bytes
from test_feedback_media import media_draft, png
from test_feedback_ui_selection import MEDIA_SUPPORT, backend, resign, ui

NEW = {**MEDIA_SUPPORT, "additional_schemas": ["feedback-runtime.v2", "ui-feedback.v3", "user-image.v1"]}
PROPERTIES = {"schema": "user-image.v1", "capture_kind": "user-image", "privacy_policy": "user-selected.v1"}


def picture(width=40, height=30, color="teal"):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    return image


def user_image(number, tmp_path):
    identity = f"{number:032x}"
    descriptor = MediaBlobStore(tmp_path / "media").put_png(
        png(), identity, capture_kind="user-image", privacy_policy="user-selected.v1")
    return Observation(identity, TargetRef("visual", "user-image", "region:" + identity), "user-image",
                       "2026-12-24T10:00:00+00:00", f"Изображение {number}", Rect(0, 0, 3, 2),
                       canonical_bytes(PROPERTIES).decode(), level="visual"), descriptor


def test_only_visible_pixels_survive(qapp):
    source = picture()
    source.setText("Comment", "C:/Users/private")
    source.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.DisplayP3))
    source.setDevicePixelRatio(2)
    source.setPixelColor(0, 0, QColor(10, 20, 30, 0))
    data = opaque_png(source, 10 ** 6, 10 ** 6)
    assert validate_png(data) == (40, 30)
    assert b"private" not in data and b"iCCP" not in data
    result = QImage.fromData(data)
    # A transparent pixel can hide a color; only the white behind it remains.
    assert not result.hasAlphaChannel() and result.pixelColor(0, 0) == QColor("white")


def test_a_large_image_is_reduced_to_every_limit(qapp):
    noise = QImage(Random(1).randbytes(300 * 200 * 3), 300, 200, 900, QImage.Format.Format_RGB888).copy()
    data = opaque_png(noise, 10 ** 6, 20_000)
    assert len(data) <= 20_000 and validate_png(data)[0] < 300
    width, height = validate_png(opaque_png(picture(6000, 20), 10 ** 6, 10 ** 6))
    assert width == 4096 and height == 13
    width, height = validate_png(opaque_png(picture(1000, 1000), 90_000, 10 ** 6))
    assert width == height == 300
    with pytest.raises(ValueError):
        opaque_png(picture(), 0, 100)


def test_several_images_travel_with_objects_and_a_masked_region(monkeypatch, tmp_path):
    first, one = user_image(1, tmp_path)
    second, two = user_image(2, tmp_path)
    region_draft, _ = media_draft(tmp_path)
    draft = FeedbackDraft("Look", observations=(ui("button"), first, second, *region_draft.observations),
                          media=(one, two, *region_draft.media))
    assert FeedbackDraft.from_dict(draft.to_dict()).media == draft.media
    wire = MediaSubmission.freeze(draft, NEW, "https://example.invalid").wire
    server = backend(monkeypatch, "context_media_contract.py")["validate_media_submission"]
    assert [item["capture_kind"] for item in server(wire).payload["media"]] == [
        "user-image", "user-image", "widget-render"]
    # A server that did not announce such images never receives one.
    with pytest.raises(ValueError):
        MediaSubmission.freeze(draft, MEDIA_SUPPORT, "https://example.invalid")


@pytest.mark.parametrize("change", [
    lambda wire: wire["media"][0].update(capture_kind="widget-render", privacy_policy="qt-fields-masked.v1"),
    lambda wire: wire["media"][0].update(privacy_policy="qt-fields-masked.v1"),
    lambda wire: wire["context"]["observations"][0].update(properties_json=canonical_bytes(
        {**PROPERTIES, "privacy_policy": "qt-fields-masked.v1"}).decode()),
    lambda wire: wire["context"]["observations"][0].update(properties_json=canonical_bytes(
        {**PROPERTIES, "mask_count": 3}).decode()),
    lambda wire: wire["context"]["observations"][0].update(properties_json=canonical_bytes(
        {**PROPERTIES, "file_name": "private.png"}).decode()),
    lambda wire: wire["context"]["observations"][0].update(properties_json=canonical_bytes(
        {"schema": "qt-visual.v1", "capture_kind": "widget-render", "privacy_policy": "qt-fields-masked.v1",
         "device_pixel_ratio": 1, "mask_count": 1}).decode()),
])
def test_an_own_image_cannot_claim_masking_or_carry_a_name(monkeypatch, tmp_path, change):
    observation, descriptor = user_image(1, tmp_path)
    wire = MediaSubmission.freeze(FeedbackDraft(observations=(observation,), media=(descriptor,)),
                                  NEW, "https://example.invalid").wire
    change(wire)
    resign(wire)
    for validate in (validate_media_wire, backend(monkeypatch, "context_media_contract.py")["validate_media_submission"]):
        with pytest.raises(ValueError):
            validate(wire)


@pytest.fixture
def chat(qtbot, monkeypatch, tmp_path):
    """The real chat with its feedback binding; the controller never starts a process."""
    from auth.chat.widget import DeveloperSupportChatWidget
    from gui.feedback.composition import bind_chat_context
    from gui.feedback.workspace import FeedbackWorkspace

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    settings = SimpleNamespace(get_setting=lambda _key, default=None, **_: default, set_setting=lambda *_: True)
    workspace = FeedbackWorkspace(settings)
    workspace.configure_support(None, available=True)
    session = workspace.support_session()
    for name in ("start_polling", "stop_polling", "submit_context"):
        monkeypatch.setattr(session.controller, name, lambda *_: None)
    monkeypatch.setattr(session.controller, "refresh", lambda **_: None)
    window = QWidget()
    view = DeveloperSupportChatWidget(auth_manager=None, settings_manager=settings, session=session, parent=window)
    QVBoxLayout(window).addWidget(view)
    qtbot.addWidget(window)
    review = bind_chat_context(view, workspace)
    window.show()
    qtbot.waitExposed(window)

    def server(support):
        session._on_thread_loaded({"messages": [], "context_media_support": support, "context_support": {
            **{key: value for key, value in support.items() if key not in {"observation_policies"}},
            "schema": "feedback-submission.v1", "media": False, "policy_revision": "metadata.v6",
            "supported_policy_revisions": ["ui-metadata.v2", "metadata.v6"]}})

    yield SimpleNamespace(workspace=workspace, session=session, view=view, review=review, server=server,
                          images=workspace.media_capture.user_images, draft=workspace.draft)
    view.cleanup()
    workspace.cleanup()


def settle(qtbot, chat):
    qtbot.waitUntil(lambda: not chat.images.busy, timeout=8000)


def test_pasted_and_chosen_images_join_the_objects_of_the_message(qtbot, chat, tmp_path):
    chat.server(NEW)
    chat.workspace.draft.add_observations((ui("button"),))
    chat.view.insert_context_references(("button",))
    photo = tmp_path / "photo.jpg"
    assert picture(64, 48, "red").save(str(photo), "JPG")
    busy = []
    chat.review.images_busy_changed.connect(busy.append)
    assert chat.review.attach_images([picture(), str(photo), picture(20, 10, "blue")])
    settle(qtbot, chat)
    assert busy == [True, False]
    images = [item for item in chat.draft.observations if item.target.kind == "visual"]
    assert [item.label for item in chat.draft.objects][1:] == ["2: Изображение", "3: Изображение", "4: Изображение"]
    assert reference_ids(chat.draft.text) == {item.id for item in chat.draft.observations}
    assert chat.view.message_edit.toPlainText().endswith(" 2: Изображение 3: Изображение 4: Изображение")
    assert "photo" not in json.dumps(chat.draft.to_dict())
    assert [(item.width, item.height) for item in chat.draft.media] == [(40, 30), (64, 48), (20, 10)]
    assert chat.session.context_status == ""
    assert len(MediaSubmission.freeze(chat.draft, NEW, "https://screph.com").wire["media"]) == 3
    # A removed image frees its place; its number stands for nothing else.
    chat.draft.remove(images[1].id)
    chat.review.attach_images([picture()])
    settle(qtbot, chat)
    assert [item.number for item in chat.draft.objects] == [1, 2, 4, 5]


def test_a_draft_prepared_for_an_agent_leaves_places_for_images(qtbot, chat):
    """An agent takes more objects than support, which gets only those in the text."""
    chat.server(NEW)
    chat.workspace.draft.add_observations(tuple(ui(f"button-{number}") for number in range(20)))
    chat.review.attach_images([picture()])
    settle(qtbot, chat)
    assert len(chat.draft.media) == 1 and chat.session.context_status == ""
    assert len(MediaSubmission.freeze(chat.draft, NEW, "https://screph.com").wire["context"]["observations"]) == 1


def test_the_composer_names_the_facts_about_the_computer_that_leave_with_an_object(qtbot, chat):
    chat.server(NEW)
    chat.view.message_edit.setPlainText("What is this?")
    facts = chat.view.findChild(QLabel, "supportChatComputerFacts")
    assert facts.isHidden()  # Only the words leave.
    chat.review.attach_images([picture()])
    settle(qtbot, chat)
    runtime = MediaSubmission.freeze(chat.draft, NEW, "https://screph.com").wire["context"]["runtime"]
    assert facts.isVisible() and runtime["os_name"] in facts.text() and runtime["os_name"] in facts.toolTip()
    chat.server({**NEW, "additional_schemas": ["user-image.v1"]})
    assert facts.isHidden()  # This server does not take them.
    chat.server(NEW)
    chat.draft.clear()
    assert facts.isHidden()


def test_a_refused_message_with_images_goes_back_to_the_draft(qtbot, chat):
    chat.server(NEW)
    chat.review.attach_images([picture()])
    settle(qtbot, chat)
    before = chat.draft.to_dict()
    assert chat.session.send_draft()
    assert chat.session.pending_context_submission is not None
    chat.session.controller.error_occurred.emit("chat.submit-context-media", {"code": "context_refused"})
    assert chat.session.pending_context_submission is None
    assert chat.draft.to_dict() == before and chat.session.context_status == ""


def test_a_plain_file_becomes_an_object_only_where_the_server_takes_it(qtbot, chat, tmp_path):
    first, second = tmp_path / "one.png", tmp_path / "two.png"
    assert picture().save(str(first)) and picture(50, 50).save(str(second))
    chat.server(MEDIA_SUPPORT)
    chat.session.set_attachment(str(first))
    assert not chat.images.busy and chat.draft.image_file_path == str(first)
    assert not chat.review.attach_images([picture()])
    chat.draft.add_observations((ui("button"),))
    chat.view.insert_context_references(("button",))
    assert "только без объектов" in chat.session.context_status and not chat.session.send_draft()

    chat.server(NEW)
    settle(qtbot, chat)
    assert chat.draft.image_file_path == "" and len(chat.draft.media) == 1
    assert chat.session.context_status == ""
    chat.session.set_attachment(str(second))
    settle(qtbot, chat)
    assert chat.draft.image_file_path == "" and len(chat.draft.media) == 2


def test_a_file_that_is_leaving_with_its_message_is_not_taken(qtbot, chat, tmp_path, monkeypatch):
    path = tmp_path / "one.png"
    assert picture().save(str(path))
    sent = []
    monkeypatch.setattr(chat.session.controller, "send_message", lambda body, **kwargs: sent.append(kwargs))
    chat.server(NEW)
    chat.session.set_attachment(str(path))
    assert chat.images.busy
    assert chat.session.send_draft()
    chat.session.controller.busy_changed.emit(True)
    settle(qtbot, chat)
    assert sent[0]["file_path"] == chat.draft.image_file_path == str(path) and not chat.draft.media
    chat.session.controller.message_sent.emit({"messages": []})
    chat.session.controller.busy_changed.emit(False)
    assert chat.draft.image_file_path == "" and not chat.images.busy


def test_refusals_keep_the_message_and_say_why(qtbot, chat, tmp_path):
    chat.server(NEW)
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    messages = []
    chat.workspace.status_changed.connect(messages.append)
    chat.review.attach_images([str(broken), picture()])
    settle(qtbot, chat)
    assert "Не удалось добавить изображение" in messages[0] and len(chat.draft.media) == 1
    chat.review.attach_images([picture(10 + number, 10) for number in range(9)])
    settle(qtbot, chat)
    assert "лимит" in messages[-1] and len(chat.draft.media) == 8
    # A file that does not fit stays visible in the message and is not tried again and again.
    path = tmp_path / "late.png"
    assert picture().save(str(path))
    chat.session.set_attachment(str(path))
    settle(qtbot, chat)
    count = len(messages)
    chat.server(NEW)
    settle(qtbot, chat)
    assert chat.draft.image_file_path == str(path) and len(messages) == count
    chat.draft.remove(chat.draft.media[0].observation_id)
    settle(qtbot, chat)
    assert chat.draft.image_file_path == "" and len(chat.draft.media) == 8


def test_clearing_the_draft_stops_the_images_on_their_way(qtbot, chat):
    chat.server(NEW)
    chat.review.attach_images([picture(), picture()])
    chat.workspace.clear_draft()
    settle(qtbot, chat)
    assert not chat.draft.media and not chat.draft.text


def test_every_place_gets_a_share_of_the_limits(qtbot, chat, monkeypatch):
    import gui.feedback.user_images as module

    shares = []

    class Recorder:
        def __init__(self, image, observation_id, max_pixels, max_bytes):
            shares.append((max_pixels, max_bytes))
            self.identity = observation_id

        def __call__(self):
            return MediaDescriptor("1" * 32, self.identity, "a" * 64, 2 * 1024 ** 2, 2048, 2048)

    monkeypatch.setattr(module, "StoreUserImage", Recorder)
    chat.server(NEW)
    chat.review.attach_images([picture()])
    settle(qtbot, chat)
    chat.review.attach_images([picture()])
    settle(qtbot, chat)
    total = 16 * 1024 ** 2
    assert shares == [(total // 2, 4 * 1024 ** 2), ((total - 2048 ** 2) // 2, 3 * 1024 ** 2)]
