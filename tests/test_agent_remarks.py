"""An explicit note on a pinned picture reaches only its dialogue, without sending the picture."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMainWindow

from ai_agent.chat.frame_read import AgentPlace, AgentSpot
from ai_agent.conversations.message_queue import _model_text
from ai_agent.ui.agent_places import AgentPlaces
from ai_agent.ui.agent_roster import FREE, AgentRow
from tests.test_agent_messages_port import CLAUDE, CODEX, program
from tests.test_agent_places import commands, folder_manager, selector

POINT = AgentSpot("point", ((39, 29),))
AREA = AgentSpot("rect", ((1, 2), (40, 30)))


@pytest.fixture
def scene(qtbot, monkeypatch, program, selector, folder_manager):
    main = QMainWindow()
    qtbot.addWidget(main)
    main.settings_manager = selector.settings_manager
    main.screen_capture_widget = selector.screen_capture_widget
    main.project_undo_service = selector.project_undo_service
    main.canvas_controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id="project-1"))
    notices = []
    main.update_status_bar = notices.append
    service = program.service
    code = service.create(session=CLAUDE.session, agent=CLAUDE.name)
    session = service.session_id(code)
    key = f"agent:{code}"
    program.rows()
    monkeypatch.setattr("ai_agent.ui.agent_remarks.agent_messages", lambda: program.messages)
    monkeypatch.setattr("ai_agent.ui.agent_conversation.agent_messages", lambda: program.messages)
    selector.roster.rows = (AgentRow(key, FREE, "Claude", "Claude", "Читает кадр"),)
    places = AgentPlaces(main)
    main.agent_places = places
    target = folder_manager.timeline_mapping_service().resolve_placement(2)
    publish = places.begin_turn(key, continuation=False)
    publish(AgentPlace(target=target, session_id=session))
    place = places.current(key)
    snapshot = []
    places.open_snapshot(target, lambda image, reason: snapshot.append(image))
    qtbot.waitUntil(lambda: bool(snapshot), timeout=60000)
    assert snapshot[0].width() == 40
    return SimpleNamespace(places=places, place=place, publish=publish, main=main, code=code,
                           notices=notices, roster=selector.roster, notes=places._remarks)


def test_pinned_comment_moves_with_clip_and_keeps_recipient(scene, program, folder_manager, qtbot):
    original = scene.place
    other = folder_manager.timeline_mapping_service().resolve_placement(0)
    scene.publish(AgentPlace(target=other, session_id=original.session_id))
    assert scene.places.compose_remark(original, (POINT, AREA)) == (True, "")
    dialog = scene.notes.dialog
    assert not dialog.submit.isEnabled()
    dialog.field.setPlainText("Здесь нужен край")
    assert not scene.places.compose_remark(original, (POINT,))[0]
    assert not program.service.state(scene.code)["messages"]
    folder_manager.reorder_media_clip(original.target.clip_id, 0)
    current = folder_manager.get_current_frame_number()
    dialog.submit.click()
    dialog.submit.click()
    qtbot.waitUntil(lambda: bool(scene.notices), timeout=60000)
    state = program.service.state(scene.code)
    assert len(state["messages"]) == 1
    row, = [r for r in state["rows"] if r["role"] == "user"]
    first, second = row["metadata"]["objects"]
    assert row["content"] == "Здесь нужен край" and not row["metadata"]["images"]
    assert first["facts"]["x"] == 39 and first["facts"]["y"] == 29
    assert first["annotation"]["source_size"] == [40, 30]
    assert first["annotation"]["operation_id"] == original.operation_id
    assert first["annotation"]["placement"]["timeline_frame_index"] == 1
    assert first["annotation"]["placement"]["clip_id"] == original.target.clip_id
    assert first["call"]["action"] == "capture.read_frame"
    assert (second["facts"]["width"], second["facts"]["height"]) == (39, 28)
    assert original.operation_id in _model_text(row)
    assert "project-1" not in _model_text(row)
    assert folder_manager.get_current_frame_number() == current
    assert scene.notes.dialog is None


def test_removal_before_submission_preserves_text_and_never_redirects(scene, program, folder_manager):
    assert scene.places.compose_remark(scene.place, (AREA,))[0]
    dialog = scene.notes.dialog
    dialog.field.setPlainText("Сравни")
    folder_manager.delete_frame_ranges([(1, 3)], whole_clips=(scene.place.target.clip_id,))
    dialog.submit.click()
    assert "удалён" in dialog.status.text()
    assert dialog.field.toPlainText() == "Сравни" and not dialog.ticket
    assert not program.service.state(scene.code)["messages"]
    scene.main.project_undo_service.reset_for_document(3, initially_clean=True)
    assert scene.notes.dialog is None


def test_spots_checked_together_and_mask_follows_its_grid(scene, monkeypatch):
    ok = scene.places.compose_remark
    for bad in (AgentSpot("point", ((40, 29),)), AgentSpot("point", ((3.5, 2),)),
                AgentSpot("rect", ((9, 3), (9, 4))), replace(POINT, intent="keep"),
                replace(POINT, material="mask"), AgentSpot("rect", ((1, 2), (40, 31)))):
        assert not ok(scene.place, (POINT, bad))[0]
    assert not ok(scene.place, (POINT,) * 17)[0]
    assert not ok(scene.place, ())[0]
    mask = replace(scene.place, pixel_kind="mask", run_id="run")
    monkeypatch.setattr(scene.places._pixels, "source_bounds", lambda place: (11, 12, 40, 30))
    assert not ok(mask, (replace(AREA, material="mask"),))[0]
    spot = replace(POINT, material="mask", intent="exclude")
    assert ok(mask, (spot,))[0]
    dialog = scene.notes.dialog
    assert dialog.submit.isEnabled() and "исключить" in dialog.listing.item(0).text()
    monkeypatch.setattr(scene.places._pixels, "source_bounds", lambda place: None)
    dialog.submit.click()
    assert not dialog.ticket and "изменился" in dialog.status.text()
    scene.roster.rows = ()
    assert not scene.places.can_remark(scene.place)[0]


def test_mask_only_message_acknowledges_original_spots_after_close(scene, program, monkeypatch, qtbot):
    place = replace(scene.place, pixel_kind="mask", run_id="cv123")
    monkeypatch.setattr(scene.places._pixels, "source_bounds", lambda p: (0, 0, 40, 30))
    marks = (replace(POINT, material="mask", intent="keep"),)
    cleared = []
    scene.places.remark_sent.connect(lambda *args: cleared.append(args))
    assert scene.places.compose_remark(place, marks)[0]
    dialog = scene.notes.dialog
    expected = dialog.field.placeholderText()
    assert "оставить" in expected
    dialog.submit.click()
    dialog.close()
    assert not scene.places.compose_remark(place, marks)[0]
    qtbot.waitUntil(lambda: bool(cleared), timeout=60000)
    assert cleared == [(place, marks)]
    row, = [r for r in program.service.state(scene.code)["rows"] if r["role"] == "user"]
    assert row["content"] == expected
    annotation = row["metadata"]["objects"][0]["annotation"]
    assert (annotation["run_id"], annotation["intent"]) == ("cv123", "keep")


def test_wrong_store_or_holder_refuses_before_write(scene, program):
    messages = program.messages
    recipient = messages.recipient(scene.place.agent_key, scene.place.session_id)
    for row, expected in ((recipient, "other-store"), (replace(recipient, session=CODEX.session), scene.place.session_id)):
        reason = program.answer(messages.send(row, "не отправлять", expected_session=expected))
        assert "получатель" in reason
    assert not program.service.state(scene.code)["messages"]


def test_conversation_shows_only_public_words_and_stays_with_its_agent(scene, program, qtbot):
    chat = scene.places.companion_conversation()
    service = program.service
    message = service.send(scene.code, "Проверишь?")
    service.inbox(CLAUDE)
    service.reply(CLAUDE, key="1", outcome="question", message_id=message, text="Проверить рамку?")
    chat.open(scene.place.agent_key)
    qtbot.waitUntil(lambda: chat.last_answer is not None, timeout=30000)
    assert chat.last_answer.text == "Проверить рамку?" and not chat.asks_last
    scene.roster.rows = tuple(replace(row, detail="спрашивает: Проверить рамку?") for row in scene.roster.rows)
    program.rows()
    scene.roster.changed.emit()
    assert chat.asks_last  # the bubble shows the question once
    asked = chat.question
    assert service.state(scene.code)["questions"] == {asked: True}
    other = service.create(session=CODEX.session, agent=CODEX.name)
    program.rows()
    scene.roster.rows += (AgentRow(f"agent:{other}", FREE, "Codex", "Codex", "Работает"),)
    scene.places.begin_turn(f"agent:{other}", continuation=False)(
        AgentPlace(session_id=service.session_id(other), target=scene.place.target))
    answers = []
    chat.answered.connect(lambda *args: answers.append(args))
    assert chat.send("Да, справа")[0]
    assert not chat.send("Да, справа")[0]
    key = chat.draft_key
    chat.close()
    chat.open(f"agent:{other}")
    qtbot.waitUntil(lambda: bool(answers) and chat._ticket is None, timeout=30000)
    assert answers[0][:3] == (key, "Да, справа", True) and answers[0][3].startswith("Отправлено · ")
    assert chat.last_answer is None and not service.state(other)["messages"]
    assert len(service.state(scene.code)["messages"]) == 2
    assert service.state(scene.code)["questions"] == {asked: False}  # answered, as from the chat
    scene.main.settings_manager.values["ai_agent.connected_agents.enabled"] = False
    scene.places.apply_settings()
    assert not chat.send("Не отправлять")[0]
    chat.open(f"agent:{other}")
    assert chat.refusal and not chat.recipient and not chat.nobody


def test_the_last_answer_is_public_words_only():
    from ai_agent.ui.agent_conversation import last_answer

    rows = [{"id": str(i), "role": role, "content": str(i), "metadata": {"secret": "not for speech"}}
            for i, role in enumerate(["assistant", "tool", "user", "system", "user"])]
    assert last_answer(rows).text == "0" and last_answer(rows[1:]) is None
    stopped = {"id": "9", "role": "assistant", "content": "Запрос агенту отменён.",
               "metadata": {"chat_result_status": "cancelled"}}
    assert last_answer([*rows, stopped]).text == "0"
    offer = {**rows[0], "id": "offer", "content": "Rename?", "metadata": {"chat_result_status": "awaiting_confirmation"}}
    receipt = {**rows[0], "id": "done", "content": "Applied.", "metadata": {"action_kind": "canvas.create_regions"}}
    assert last_answer([*rows, offer, receipt]).text == "0"


def test_nobody_to_write_to_and_a_failed_read_does_not_redirect_text(scene, program, monkeypatch):
    chat = scene.places.companion_conversation()
    opened, notices = [], []
    monkeypatch.setattr(scene.places, "open_agents", lambda: opened.append(True))
    scene.roster.rows += (AgentRow("screph:other", FREE, "Другой", "", ""),)
    chat.open("")
    assert chat.nobody and chat.refusal and not chat.send("Чей это диалог?")[0]
    assert chat.show()[0] and opened == [True]
    chat.open(scene.place.agent_key)
    bound = chat.recipient
    chat.notice.connect(notices.append)
    chat._refused(chat._ticket, "Сейчас нельзя прочитать")
    assert notices and chat.recipient is bound and not chat.refusal
    chat.close()
