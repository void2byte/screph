"""Scoped chat keeps original pixels/authority and ordinary durable conversations."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from dataclasses import replace
from types import SimpleNamespace
import numpy as np
import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.adapters.cv_roi import CVROIChatAdapter, roi_specs
from ai_agent.ui.cv_workspace import open_roi_agent_workspace
from tests.test_ai_agent_cv_workspace_ui import _SettingsManager
from tests.test_ai_agent_request_execution import provider


class Target:
    def __init__(self, name="A"):
        self.identity = {"project_key": "project", "element_id": name, "element_uuid": "uuid-"+name}
        self.image = np.full((8, 12, 3), 41 if name == "A" else 92, dtype=np.uint8)
        self.closed = False
        self.stale = False
        self.jobs = {}
        self.previews = {}
        self.applied = []
    def validate(self):
        if self.stale or self.closed:
            raise ValueError("stale")
    refresh = validate
    def begin_turn(self):
        self.validate()
        key = "job-"+str(len(self.jobs)+1)
        self.jobs[key] = "awaiting_description"
        return key
    def describe(self, key, *, method=None):
        return {"job_id":key, "target":self.identity, "operations":[]}
    def status(self, key):
        return {"job_id":key,"state":self.jobs[key],"element_id":self.identity["element_id"]}
    def prepare(self, key, method, params):
        token = "token-"+self.identity["element_id"]+str(len(self.previews))
        self.previews[token] = key
        return token, {"job_id":key,"method":method,"params":params}
    def apply(self, token):
        key = self.previews.pop(token)
        self.jobs[key] = "processing"
        self.applied.append(self.identity["element_id"])
        return self.status(key)
    def discard(self, token):
        self.previews.pop(token, None)
    def cancel(self, key):
        self.jobs[key] = "cancelled"
    def close(self):
        self.closed = True
        for key in self.jobs:
            self.cancel(key)


@pytest.fixture
def host(qtbot, tmp_path, monkeypatch):
    from ai_agent.chat import workspace_state, workspace_store
    monkeypatch.setattr(workspace_state, "default_workspace_state_path", lambda: tmp_path / "workspace.json")
    monkeypatch.setattr(workspace_store, "default_sessions_root", lambda: tmp_path / "sessions")
    parent = QWidget()
    qtbot.addWidget(parent)
    settings = _SettingsManager({"ai_agent.enabled":True,
        "ai_agent.context.allow_images":True,"ai_agent.context.default_payload_mode":"text_with_images",
        "ai_agent.agent.default_backend":"custom"})
    panel = SimpleNamespace(mw=parent)
    def open_target(target):
        return open_roi_agent_workspace(parent, settings_manager=settings, target=target, panel=panel)
    yield parent, settings, open_target
    for window in tuple(getattr(parent,"ai_agent_roi_workspaces",{}).values()):
        window.close()


def test_adapter_cross_scope_token_and_original_owner():
    a,b = Target(),Target("B")
    aa,bb = CVROIChatAdapter(a),CVROIChatAdapter(b)
    aa.begin_turn(); bb.begin_turn()
    spec = next(s for s in roi_specs() if s.kind == "cv.roi.propose")
    request = ActionRequest(kind=spec.kind,input_payload={"method":"Contours","params":{}})
    preview = aa.preview(request,spec)
    apply = ActionRequest(kind=spec.kind,input_payload=request.input_payload,preview_token=preview.preview_token,confirmed=True)
    assert bb.apply(apply,spec).status == ActionStatus.BLOCKED
    assert aa.apply(apply,spec).output_payload["element_id"] == "A"
    assert a.applied == ["A"] and b.applied == []


def test_open_chat_takes_an_earlier_refusal_from_under_its_button(host):
    _parent, _settings, opener = host
    window, said = opener(Target()), []
    window._roi_panel.processing_agent_controls = SimpleNamespace(
        set_quick_status=lambda text, busy=False: said.append(text))
    assert opener(Target()) is window
    assert said and said[-1] == ""


def test_open_reopen_new_history_bound_to_roi(host):
    parent,settings,opener = host
    a,b=Target(),Target("B")
    wa,wb=opener(a),opener(b)
    assert not a.jobs and not b.jobs
    first = wa.store.session_id
    wa.conversations.new()
    second = wa.store.session_id
    assert second != first
    wa.conversations.open(first)
    assert wa.store.session_id == first
    fresh = Target()
    assert opener(fresh) is wa and fresh.closed
    assert wb is not wa and wb.store.session_id != first
    assert all(row["metadata"]["roi_target"]["element_uuid"] == "uuid-A" for row in wa.conversations.rows())
    assert all(row["category"] == "image_processing" for row in wa.conversations.history_rows())
    from ai_agent.conversations.coordination import conversation_coordinator
    wb.close()
    assert not conversation_coordinator().can_open_history(wb.store.session_id,requester=wa)
    wa.close()
    reopened=opener(Target())
    assert reopened.store.session_id == first
    # The first save gives the project a path; the ROI and its older dialogues stay the same.
    reopened.context=replace(reopened.context,project_path="saved.json")
    reopened.conversations.open(second)
    assert reopened.store.session_id == second


def test_unsent_words_of_a_closed_roi_chat_wait_for_the_next_one(host):
    opener, left = host[2], []
    window = opener(Target())
    window.views.task_edit.insertPlainText("Найди отверстия")
    window.views.dictation = SimpleNamespace(leave=left.append, recording=True)
    window.close()
    left[0]("на втором кадре")  # recognized after the chat has closed
    opener(Target("B"))
    again = opener(Target())
    assert again is not window
    assert again.views.task_edit.toPlainText() == "Найди отверстия\n\nна втором кадре"
    left[0]("и пазы")
    assert again.views.task_edit.toPlainText().endswith("кадре\n\nи пазы")
    again.views.task_edit.clear()
    again.close()
    assert not opener(Target()).views.task_edit.toPlainText()


def test_stale_cached_target_replaced_not_rebound(host):
    parent,settings,opener=host
    old=Target(); window=opener(old)
    old.stale=True
    new=Target(); replacement=opener(new)
    assert replacement is not window and old.closed and not new.closed
    assert replacement.runtime.roi_target is new


def test_diagnostics_window_leaves_roi_chats_and_their_slots_alone(host, tmp_path):
    """The diagnostics buttons used to take over the last ROI chat; the fifth chat then never opened."""
    from ai_agent.chat.workspace_state import AgentWorkspaceState, AgentWorkspaceStateStore
    from ai_agent.runtime import AIAgentRuntime
    from ai_agent.ui.cv_workspace import open_cv_agent_workspace_window
    from ai_agent.ui.workspace import open_agent_workspace
    parent,settings,opener=host
    runtime=AIAgentRuntime(settings_manager=settings)
    general=open_agent_workspace(parent,runtime=runtime)
    general._save_workspace_state()
    target=Target(); chat=opener(target)
    chat.views.task_edit.setPlainText("draft")
    # The saved choice may be open in another window by now: diagnostics starts a dialogue of its own.
    AgentWorkspaceStateStore(tmp_path / "cv_diagnostics_workspace_state.json").save(
        AgentWorkspaceState(selected_session_id=general.store.session_id))
    diagnostics=open_cv_agent_workspace_window(parent,runtime=runtime,initial_task="explain")
    assert diagnostics is not chat
    assert open_cv_agent_workspace_window(parent,runtime=runtime) is diagnostics
    # A dialogue has one window: a shared choice would refuse the second one.
    assert len({window.store.session_id for window in (general,chat,diagnostics)}) == 3
    assert opener(Target()) is chat and chat.runtime.roi_target is target
    assert chat.views.task_edit.toPlainText() == "draft"
    others=[opener(Target(name)) for name in "BCDE"]
    assert target.closed
    assert list(parent.ai_agent_roi_workspaces.values()) == others
    # The chat that gave up its place returns with the same dialogue.
    assert opener(Target()).store.session_id == chat.store.session_id


class KeepsOpen(QObject):
    """Refuses to close a window, as the program does while it asks about unfinished tasks."""
    def __init__(self, window):
        super().__init__(window)
        self.asked = 0
        window.installEventFilter(self)
    def eventFilter(self, _watched, event):
        if event.type() != QEvent.Type.Close:
            return False
        self.asked += 1
        event.ignore()
        return self.asked < 5  # An endless request must fail the test, not hang the run.


def test_roi_chat_that_stays_open_does_not_block_the_next_one(host):
    parent,_,opener=host
    a,b,c,d=(opener(Target(name)) for name in "ABCD")
    first=KeepsOpen(a)
    e=opener(Target("E"))
    assert first.asked == 1
    assert list(parent.ai_agent_roi_workspaces.values()) == [a,c,d,e]
    kept=[first,*(KeepsOpen(window) for window in (c,d,e))]
    refused=Target("F")
    with pytest.raises(ValueError):
        opener(refused)
    assert refused.closed and [row.asked for row in kept] == [2,1,1,1]
    for window,row in zip((a,c,d,e),kept):
        window.removeEventFilter(row)


def test_chat_waiting_for_its_plugins_keeps_its_dialogue(host):
    """Plugins may postpone the close; until it happens the window still writes to the dialogue."""
    from ai_agent.conversations.coordination import conversation_coordinator
    _,_,opener=host
    chat=opener(Target()); plugins=getattr(chat,"workspace_plugin_host",None)
    def owner():
        return conversation_coordinator()._window(chat.store.session_id,chat.store.sessions_root)
    chat.workspace_plugin_host=SimpleNamespace(_drained=False,shutdown=lambda done:None)
    assert not chat.close() and owner() is chat
    chat.workspace_plugin_host=plugins
    assert chat.close() and owner() is None


def test_bound_runtime_denies_live_panel_tools(host):
    _,_,opener=host
    window=opener(Target())
    blocked=window.runtime.preview_action(ActionRequest(kind="cv.run_current", context=window.context))
    assert blocked.status == ActionStatus.BLOCKED
    assert blocked.error_code == "agent.cv.unbound_action"
    allowed=window._invocation_context_payload(window._context_payload())
    assert "cv.roi.propose" in allowed.allowed_actions and "cv.run_current" not in allowed.allowed_actions


def test_image_only_send_uses_original_pixels_and_consent(host, monkeypatch):
    _,_,opener=host
    target=Target(); window=opener(target)
    dispatched=[]
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    monkeypatch.setattr(window._chat_execution, "start", lambda request,context: dispatched.append(request))
    assert window.views.task_edit.toPlainText() == ""
    assert window.views.send_btn.isEnabled()
    window.views.send_btn.click()
    assert len(dispatched) == 1
    request=dispatched[0]
    assert request.text == "" and len(request.transient_images) == 1
    image=request.transient_images[0]
    assert image.source["element_id"] == "A" and image.rgba[:4] == bytes([41,41,41,255])
    assert window.store.load_messages(limit=5)[0]["content"] == ""


def test_general_history_focuses_live_owner_then_is_readonly_after_close(host, tmp_path, monkeypatch):
    from ai_agent.runtime import AIAgentRuntime
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
    from ai_agent.chat.workspace_store import AgentWorkspaceStore
    parent,settings,opener=host
    roi=opener(Target()); session=roi.store.session_id
    general=AgentWorkspaceWindow(runtime=AIAgentRuntime(settings_manager=settings),
        store=AgentWorkspaceStore(sessions_root=roi.store.sessions_root),
        state_store=AgentWorkspaceStateStore(tmp_path / "general.json"),parent=parent)
    try:
        initial=general.store.session_id
        assert any(row["category"] == "image_processing" for row in general.conversations.history_rows())
        general.conversations.open(session)
        assert general.store.session_id == initial
        roi.close()
        session_dir=roi.store.paths.session_dir
        # Reading leaves its time in ``last_opened`` for the archive of old dialogues, and nothing else.
        def saved():
            return {str(p.relative_to(session_dir)):p.read_bytes() for p in session_dir.rglob("*")
                    if p.is_file() and p.name != "last_opened"}
        before=saved()
        general.conversations.open(session)
        assert general.store.session_id == session and general._processing_history_read_only
        assert general.views.llm_model_selector.isHidden() and general.views.conversation_controls.backend.isHidden()
        monkeypatch.setattr(general, "_submit_task", lambda *a,**kw: pytest.fail("unbound dispatch"))
        general.submit_task_text("change current ROI")
        assert "исходную рамку" in general.views.status_label.text()
        general._append_context_snapshot(reason="invocation_context")
        general._persist_task_state()
        hint=SimpleNamespace()
        for press in (lambda:general._accept_hint(hint),lambda:general._open_hint_in_chat(hint),
                      lambda:general._dismiss_hint(hint),general._clear_pending_hints,general.open_in_codex):
            general.views.status_label.clear(); press()
            assert "исходную рамку" in general.views.status_label.text()
        general._append_pruned_hints_timeline((hint,))
        general.close()
        assert saved() == before
        # The next start opens the window's own dialogue, which accepts requests.
        assert general.state_store.load().selected_session_id == initial
        # Reading takes nothing from the ROI: its chat opens again and stays the only owner.
        from ai_agent.conversations.coordination import conversation_coordinator, _Operation
        coordinator=conversation_coordinator(); root=roi.store.sessions_root
        assert not coordinator.can_open_history(session,requester=general)
        again=opener(Target())
        assert again.store.session_id == session
        started=_Operation("child",session,"task",0,session,"child",again,again.store,
            parent_root=str(root.resolve()),parent_window=again)
        coordinator._operations[started.operation_id]=started
        try:
            general.conversations.open(initial)
        finally:
            coordinator._operations.pop(started.operation_id)
        assert general.store.session_id == initial and coordinator._window(initial,root) is general
        assert not general.views.llm_model_selector.isHidden() and not general.views.conversation_controls.backend.isHidden()
        assert not started.cancelled
        # A person may read next to the live chat. An agent of this window gets no access from it.
        general.conversations._switch(AgentWorkspaceStore(sessions_root=root,session_id=session),read_only=True)
        assert general._processing_history_read_only
        with pytest.raises(ValueError,match="chat.scope_mismatch"):
            coordinator._store(general,session)
        # A task from another part of the program starts a dialogue of its own.
        general.set_initial_task("Another task")
        assert not general._processing_history_read_only and general.store.session_id not in (initial,session)
        assert general.views.task_edit.toPlainText() == "Another task"
        assert coordinator._window(session,root) is again
    finally:
        general.close()


def test_real_chat_dispatcher_describes_frozen_roi_after_navigation(host, provider, qtbot, monkeypatch):
    import json
    from llm.core.contracts import LLMInvokeResponse, LLMUsage
    _,_,opener=host
    target=Target(); window=opener(target)
    calls=[]
    def invoke(request):
        calls.append(request)
        if len(calls)==1:
            payload={"type":"tool", "tool":"cv.roi.describe", "arguments":"{}", "answer":""}
        else:
            tool=json.loads(request.user_prompt)["tool_conversation"][-1]
            assert tool["result"]["output"]["target"]["element_id"] == "A"
            payload={"type":"answer", "tool":"", "arguments":"{}", "answer":"Вижу исходную рамку A."}
        return LLMInvokeResponse(json.dumps(payload),request.profile_id,request.model_id,usage=LLMUsage(3,2,5))
    provider[0].invoke=invoke
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state:True)
    window.submit_task_text("")
    opener(Target("B"))
    qtbot.waitUntil(lambda:not window.is_chat_busy(),timeout=15000)
    assert len(calls)==2
    assert window.store.load_messages(limit=5)[-1]["content"] == "Вижу исходную рамку A."
    assert target.jobs and set(target.jobs.values()) == {"cancelled"}


def test_messages_of_roi_chat_keep_the_pinned_tuning_request(host, provider, qtbot, monkeypatch):
    _, _, opener = host
    window = opener(Target())
    panel = window._roi_panel
    panel._auto_tune_prompt_mode, panel._auto_tune_prompt_text = "pinned", "Tune the threshold"
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    from llm.core.contracts import LLMInvokeResponse
    provider[0].invoke = lambda request: LLMInvokeResponse(
        '{"type":"answer","tool":"","arguments":"{}","answer":"done"}', request.profile_id, request.model_id)
    sent = []
    window.task_submitted.connect(sent.append)
    window.submit_task_text("What is in this region?")
    assert sent == ["What is in this region?"]
    assert (panel._auto_tune_prompt_mode, panel._auto_tune_prompt_text) == ("pinned", "Tune the threshold")
    qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=60000)


def test_repeated_message_follows_only_the_text_the_person_sends(host):
    from screen_selector.cv.auto_tune.new_region_workflow import RepeatedMessage
    window = host[2](Target())
    refreshed = []
    window._roi_panel.processing_agent_controls = SimpleNamespace(
        refresh=lambda: refreshed.append(True), set_quick_status=lambda *_args, **_state: None)
    message = window._roi_panel.new_region_message = RepeatedMessage(False, "Measure plates")
    window.task_submitted.emit("Not repeated")
    assert message.text == "Measure plates"
    message.enabled = True
    window.task_submitted.emit("")  # The quick request sends the image alone.
    window._coordination_managed = True
    window.task_submitted.emit("A message of another agent")
    window._coordination_managed = False
    assert message.text == "Measure plates" and not refreshed
    window.task_submitted.emit("Find  the\nholes")
    assert message == RepeatedMessage(True, "Find the holes") and refreshed


def test_message_a_region_sends_by_itself_does_not_undo_a_correction(host, monkeypatch):
    from screen_selector.cv.auto_tune.new_region_workflow import RepeatedMessage
    parent, settings, opener = host
    window = opener(Target())
    message = window._roi_panel.new_region_message = RepeatedMessage(True, "Measure only the plates")
    monkeypatch.setattr(window, "submit_initial_task", window.task_submitted.emit)
    assert open_roi_agent_workspace(parent, settings_manager=settings, target=Target(), panel=window._roi_panel,
                                    initial_task="Measure plates", submit=True) is window
    assert message.text == "Measure only the plates"
    window.task_submitted.emit("Find the holes")
    assert message.text == "Find the holes"


def test_close_during_provider_call_drains_without_destroying_chat_worker(host, provider, qtbot, monkeypatch):
    from threading import Event
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
    from llm.core.contracts import LLMInvokeResponse
    _,_,opener=host
    target=Target(); window=opener(target)
    entered,release=Event(),Event()
    def invoke(request):
        entered.set()
        release.wait(60)
        return LLMInvokeResponse('{"type":"answer","tool":"","arguments":"{}","answer":"done"}',request.profile_id,request.model_id)
    provider[0].invoke=invoke
    monkeypatch.setattr(window,"_ask_artifact_consent",lambda state:True)
    shown=[]
    window._roi_panel.processing_agent_controls=SimpleNamespace(
        set_quick_status=lambda text,**_:shown.append(text))
    accepted=[]
    def accept_owned_close():
        prompt=QApplication.activeModalWidget()
        if not isinstance(prompt,QMessageBox) or prompt.parentWidget() is not window:
            return
        try:
            if prompt.objectName() == "applicationShutdownTasks":
                button=next(b for b in prompt.buttons() if prompt.buttonRole(b)==QMessageBox.ButtonRole.AcceptRole)
                button.click()
                accepted.append(True)
        finally:
            if not accepted:
                prompt.reject()
    try:
        window.submit_task_text("inspect")
        qtbot.waitUntil(entered.is_set,timeout=30000)  # The start alone takes 4 s on a busy computer.
        QTimer.singleShot(0,window,accept_owned_close)
        window.close()
        assert accepted and target.closed and window.is_chat_busy()
        refused=Target()
        with pytest.raises(ValueError,match="останавливается"):
            opener(refused)
        assert refused.closed and "останавливается" in shown[-1]
    finally:
        release.set()
        qtbot.waitUntil(lambda:not window.is_chat_busy(),timeout=30000)
    assert not target.applied and shown[-1] == ""
    # The stopped request no longer writes, so the ROI opens again with its dialogue.
    assert opener(Target()).store.session_id == window.store.session_id


def test_image_only_enter_and_clear_follow_attachment_state(qtbot):
    from PySide6.QtCore import Qt
    from ui_common.agent_chat.composer import ChatComposer, ChatSubmitButton
    composer=ChatComposer(); button=ChatSubmitButton()
    qtbot.addWidget(composer); qtbot.addWidget(button)
    button.bind_composer(composer)
    sent=[]; button.send_requested.connect(lambda:sent.append(True))
    assert not button.isEnabled()
    button.set_has_attachment(True)
    assert button.isEnabled()
    qtbot.keyClick(composer,Qt.Key.Key_Return)
    assert sent == [True]
    button.set_has_attachment(False)
    qtbot.keyClick(composer,Qt.Key.Key_Return)
    assert not button.isEnabled() and sent == [True]


def test_standard_image_only_chat_proposal_autoapply_waits_for_owned_receipt(host, provider, qtbot, monkeypatch):
    import json
    from llm.core.contracts import LLMInvokeResponse, LLMUsage
    _,_,opener=host
    target=Target(); window=opener(target)
    mode=window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("delegated"))
    calls=[]
    def invoke(request):
        calls.append(request)
        if len(calls)==1:
            payload={"type":"tool","tool":"cv.roi.describe","arguments":"{}","answer":""}
        elif len(calls)==2:
            payload={"type":"tool","tool":"cv.roi.propose","arguments":json.dumps({"method":"Contours","params":{}}),"answer":""}
        else:
            assert 'accepted' in request.user_prompt and 'completed' in request.user_prompt
            payload={"type":"answer","tool":"","arguments":"{}","answer":"Обработка A сохранена."}
        return LLMInvokeResponse(json.dumps(payload),request.profile_id,request.model_id,usage=LLMUsage(3,2,5))
    provider[0].invoke=invoke
    monkeypatch.setattr(window,"_ask_artifact_consent",lambda state:True)
    original_status=target.status
    def status(key):
        value=original_status(key)
        if value["state"] == "completed":
            value["receipt"]={"accepted":True,"run_id":"owned-A-run"}
        return value
    target.status=status
    try:
        window.views.send_btn.click()
        qtbot.waitUntil(lambda:window._delegated_execution.waiter.active,timeout=15000)
        assert len(calls)==2 and target.applied == ["A"]
        assert window._task_state.phase == "awaiting_job"
        window.conversations.refresh()
        dialogues = window.views.history_panel.list
        assert not dialogues.new_button.isEnabled()
        assert dialogues.tree.isEnabled()  # another dialogue may be read meanwhile
        for key in target.jobs:
            target.jobs[key]="completed"
        window._delegated_execution.waiter._poll()
        qtbot.waitUntil(lambda:len(calls)==3 and not window.is_chat_busy(),timeout=15000)
        assert window.store.load_messages(limit=10)[-1]["content"] == "Обработка A сохранена."
        assert not window._delegated_execution.waiter.active
    finally:
        window.stop_task()
        qtbot.waitUntil(lambda:not window.is_chat_busy(),timeout=10000)
