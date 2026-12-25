"""Quick Code UI selection stays bound to the Selector draft and session."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QMainWindow

from feedback.draft import FeedbackDraft
from ide_interaction.codegen.feedback.integration import (
    CodeFeedbackBinding, accept_observation, accept_ui_observations,
)
from ide_interaction.codegen.feedback.transport import (
    FeedbackPublisher, FeedbackReceiver, lease_identity,
)
from test_codegen_navigation_transport import _bound_pair, session_paths
from test_codegen_feedback_capture import observation as code_observation
from ui_common.context_picker.contracts import Observation, Rect, TargetRef, canonical_bytes


@pytest.fixture(autouse=True)
def qt_application(qapp):
    return qapp


def ui_observation(identity="a" * 32):
    surface = "codegen-ui:" + "b" * 32
    return Observation(identity, TargetRef("ui", surface, "session:" + "c" * 32 + ":1"),
        surface, "2026-09-26T12:00:00+00:00", "Button", Rect(1, 2, 80, 20),
        canonical_bytes({"kind": "button", "enabled": True}).decode("utf-8"))


def workspace():
    class Owner:
        _closed = False
        draft = FeedbackDraft()
        presented = ()

        def present_observations(self, identities):
            self.presented = tuple(identities)
            return True

    return Owner()


def test_ui_batch_is_atomic_and_uses_the_one_bound_draft(tmp_path, session_paths):
    window, binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    owner = workspace()
    shown = []
    receiver = FeedbackReceiver(binding, lambda *_: pytest.fail("Code route was used"),
        accept_ui=lambda items, context: accept_ui_observations(owner, items, context),
        open_chat=lambda context: shown.append(context) or "opened")
    publisher = FeedbackPublisher(client, client)
    completed = []
    publisher.completed.connect(completed.append)
    try:
        context = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
        item = ui_observation()
        publisher.publish_ui((item,), context)
        receiver.poll()
        publisher.poll()
        assert completed == ["accepted"]
        assert owner.draft.observations == (item,)
        assert owner.presented == (item.id,)
        publisher.publish_ui((item,), context)
        receiver.poll()
        publisher.poll()
        assert completed == ["accepted", "accepted"]
        assert owner.draft.observations == (item,)

        context = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
        publisher.open_chat(context)
        receiver.poll()
        publisher.poll()
        assert completed[-1] == "accepted" and shown == [context]
        assert owner.draft.observations == (item,)
        assert not adapter.revealed and not opened
    finally:
        receiver.close()
        client.close()
        binding.close()


def test_ui_batch_rejects_changed_draft_and_malformed_metadata(tmp_path, session_paths):
    window, binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    owner = workspace()
    receiver = FeedbackReceiver(binding, lambda *_: pytest.fail("Code route was used"),
        accept_ui=lambda items, context: accept_ui_observations(owner, items, context))
    publisher = FeedbackPublisher(client, client)
    try:
        stale = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
        publisher.publish_ui((ui_observation(),), stale)
        owner.draft.set_text("Changed")
        receiver.poll()
        publisher.poll()
        assert not owner.draft.observations

        fresh = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
        for invalid in (
            replace(ui_observation(), target=TargetRef("ui", "another", "session:" + "c" * 32 + ":1")),
            replace(ui_observation(), target=TargetRef("ui", ui_observation().surface_id, "C:/private/file")),
            replace(ui_observation(), properties_json=json.dumps({"kind": "button", "enabled": True,
                                                                  "secret": "value"})),
            replace(ui_observation(), label="C:/private/file"),
            replace(ui_observation(), target=TargetRef("ui", ui_observation().surface_id,
                                                       "session:" + "c" * 32 + ":1", project_id="other")),
        ):
            with pytest.raises(ValueError):
                publisher.publish_ui((invalid,), fresh)
            assert publisher.pending is None
        assert not owner.draft.observations
    finally:
        receiver.close()
        client.close()
        binding.close()


@pytest.mark.parametrize("kind", ["code", "ui"])
@pytest.mark.parametrize("failure", ["false", "exception"])
def test_failed_chat_insertion_rolls_back_only_new_observations_and_allows_retry(kind, failure):
    owner = workspace()
    prior = ui_observation("d" * 32)
    prior = replace(prior, target=replace(prior.target, key="session:" + "c" * 32 + ":2"))
    owner.draft.add_observations((prior,))
    item = code_observation() if kind == "code" else ui_observation()
    accept = (lambda context: accept_observation(owner, item, context) if kind == "code"
              else accept_ui_observations(owner, (item,), context))

    def unavailable(_identities):
        if failure == "exception":
            raise RuntimeError("Composer unavailable")
        return False

    owner.present_observations = unavailable
    context = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
    with pytest.raises((RuntimeError, ValueError)):
        accept(context)
    assert owner.draft.observations == (prior,)

    owner.present_observations = lambda _identities: True
    context = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
    assert accept(context) == "accepted"
    assert owner.draft.observations == (prior, item)

    again = replace(item, id="e" * 32)
    owner.present_observations = unavailable
    context = {"draft_id": owner.draft.draft_id, "revision": owner.draft.revision}
    with pytest.raises((RuntimeError, ValueError)):
        (accept_observation(owner, again, context) if kind == "code"
         else accept_ui_observations(owner, (again,), context))
    assert owner.draft.observations == (prior, again)  # it had been attached before this failure


def test_code_quick_click_uses_the_shared_workspace_without_creating_a_draft(monkeypatch):
    window, main = QMainWindow(), QObject()
    calls = []
    shared = SimpleNamespace(draft=FeedbackDraft(),
                             register_surface=lambda surface, name: calls.append(("register", surface, name)),
                             quick_feedback=lambda surface: calls.append(("begin", surface)) or True)
    main._feedback_binding = SimpleNamespace(workspace=shared)
    main.canvas_controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id="project"))
    adapter = SimpleNamespace(main_window=main)
    from ide_interaction.codegen.navigation import registry
    monkeypatch.setattr(registry, "selector_for_project", lambda project_id: adapter if project_id == "project" else None)
    navigation = SimpleNamespace(adapter=None, index=SimpleNamespace(catalog=SimpleNamespace(project_id="project")),
                                 client=None, root="root", project_path="project")
    host = SimpleNamespace(selection_captures=SimpleNamespace(cancel=lambda: None))
    window.codegen_widget = SimpleNamespace(editor_session_controller=SimpleNamespace(host=host),
                                            code_navigation_controller=navigation)
    binding = CodeFeedbackBinding(window)
    try:
        binding._begin_quick_feedback(window)
        assert [entry[0] for entry in calls] == ["register", "begin"]
        assert calls[0][1] is window and calls[0][2].startswith("codegen-ui:")
        assert calls[1][1] is window
        assert binding.quick_context is None
    finally:
        window.close()


def test_separate_code_quick_picker_publishes_ui_or_opens_bound_chat(monkeypatch, tmp_path, session_paths):
    selector_window, selector_binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    window = QMainWindow()
    host = SimpleNamespace(selection_captures=SimpleNamespace(cancel=lambda: None))
    navigation = SimpleNamespace(adapter=None, index=None, client=client,
                                 root="root", project_path="project")
    window.codegen_widget = SimpleNamespace(editor_session_controller=SimpleNamespace(host=host),
                                            code_navigation_controller=navigation)
    binding = CodeFeedbackBinding(window)
    selector, code = client._live_controls()
    destination = (client.project_id, None, client, {"draft_id": "draft", "revision": 0},
                   lease_identity(selector, code))
    monkeypatch.setattr(binding, "_destination", lambda: destination)
    monkeypatch.setattr(binding.picker, "start", lambda **_kwargs: True)
    try:
        binding._begin_quick_feedback(window)
        assert binding.quick_context is not None
        binding._quick_finished((replace(ui_observation(), label="Кнопка"),))
        assert binding.publisher.pending.action_kind == "feedback.attach_ui"
        assert len(binding.publisher.pending.payload["observations"]) == 1
        assert binding.publisher.pending.payload["observations"][0]["label"] == "Button"
        binding.publisher.cancel()
        binding._begin_quick_feedback(window)
        binding._quick_cancelled()
        assert binding.publisher.pending.action_kind == "feedback.open_chat"
        assert "observations" not in binding.publisher.pending.payload
    finally:
        window.close()
        client.close()
        selector_binding.close()
