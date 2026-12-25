"""Camera actions/research exercise real Agent dispatch with deterministic transports."""
from dataclasses import replace
from threading import Event, Thread
from types import SimpleNamespace
import json

import pytest
from PySide6.QtCore import QTimer, Qt

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.research import PublicResearchService, PublicHttpsResearchTransport, ResearchError
from ai_agent.research.transport import public_https_url, public_addresses
from ai_agent.ui.workspace import AgentWorkspaceWindow
from camera_calibration.assistant import CameraCalibrationAgentPort, install_camera_agent
from camera_calibration.assistant.guidance import calibration_guidance
from camera_calibration.ui.assistant import (
    CameraAssistantPanel, CameraCalibrationAgentWorkspace, open_camera_calibration_assistant,
)
from tests.test_agent_application_tools import runtime_for, approved
from tests.test_ai_agent_request_execution import provider as provider_fixture

provider = provider_fixture


def state():
    return {"session_id": "calibration-session", "revision": 4, "source_key": "source", "model": "pinhole_brown5",
            "training_count": 8, "validation_count": 3, "locks": {}, "observations": [], "qualification": "not_evaluated"}


def attached(tmp_path, callbacks=None, transport=None):
    value, active = state(), [True]
    port = CameraCalibrationAgentPort(lambda: value, callbacks or {}, lambda: active[0])
    runtime = runtime_for(tmp_path)
    adapter = install_camera_agent(runtime, port, transport=transport)
    request = AgentChatRequest("camera-turn", "camera-chat", "Calibrate", invocation_context={
        "competence": "camera_calibration", "allowed_actions": [spec.kind for spec in runtime.action_router.registry.specs() if spec.kind.startswith("camera.")],
        "policy_gates": {"enforce_allowed_actions": True}})
    session = runtime.create_tool_session(request, port.capture_snapshot(session_id="camera-chat"))
    return value, active, port, runtime, adapter, session


def arguments(value, **parameters):
    return {"session_id": value["session_id"], "expected_revision": str(value["revision"]),
            "source_key": value["source_key"], "parameters": parameters}


def test_owner_preview_apply_and_stale_revocation(qtbot, tmp_path):
    calls = []
    value, active, port, runtime, adapter, session = attached(tmp_path, {"solve": lambda args: calls.append(args) or {"state": "pending", "job_id": "owner-job"}})
    blocked = session.invoke("camera.solve", arguments(value))
    assert blocked.payload["error_code"] == "camera.read_required"
    assert session.invoke("camera.inspect", {}).payload["output"]["revision"] == "4"
    proposal = session.invoke("camera.solve", arguments(value))
    assert len(proposal.proposed_actions) == 1 and not calls
    request = approved(proposal.proposed_actions[0], session.context)
    value["revision"] += 1
    assert runtime.apply_action(request).error_code == "camera.context_stale"
    assert not calls
    active[0] = False
    assert session.invoke("camera.inspect", {}).payload["error_code"] == "agent.tool_not_allowed"
    session.cancel()


def test_user_locks_and_owner_receipt_are_preserved(qtbot, tmp_path):
    calls = []
    value, _, _, runtime, adapter, session = attached(tmp_path, {"prepare_draft": lambda args: calls.append(args) or {"qualification": "not_evaluated"}})
    value["locks"] = {"model": {"value": "pinhole_brown5", "origin": "user"}}
    session.invoke("camera.inspect", {})
    blocked = session.invoke("camera.prepare_draft", arguments(value, model="opencv_fisheye4"))
    assert blocked.payload["error_code"] == "camera.manual_lock_conflict" and not calls
    proposal = session.invoke("camera.prepare_draft", arguments(value, model="pinhole_brown5"))
    result = runtime.apply_action(approved(proposal.proposed_actions[0], session.context))
    assert result.status == ActionStatus.APPLIED and result.output_payload["qualification"] == "not_evaluated"
    assert len(calls) == 1
    assert runtime.apply_action(approved(proposal.proposed_actions[0], session.context)).status == ActionStatus.BLOCKED
    session.cancel()


class FakeTransport:
    def search(self, query, cancelled):
        return {"query": query, "results": [{"url": "https://manufacturer.example/camera"}]}

    def read(self, url, cancelled):
        return {"url": url, "sha256": "a" * 64, "locator": "extracted_text:1", "text": "Pixel pitch 3.45 micrometers", "untrusted_content": True}


def test_research_dispatch_waits_terminal_without_model_poll_and_records_source(qtbot, tmp_path):
    _, _, _, _, adapter, session = attached(tmp_path, transport=FakeTransport())
    dispatcher = AgentToolDispatcher(session)
    results = []
    thread = Thread(target=lambda: results.append(dispatcher.invoke("camera.research_search", {"query": "camera model"})))
    thread.start(); qtbot.waitUntil(lambda: bool(results)); thread.join(1)
    document_ref = results[0].payload["output"]["results"][0]["document_ref"]
    assert not session._pending_research_reads
    results.clear()
    thread = Thread(target=lambda: results.append(dispatcher.invoke("camera.research_read", {"document_ref": document_ref})))
    thread.start(); qtbot.waitUntil(lambda: bool(results)); thread.join(1)
    assert results[0].payload["output"]["sha256"] == "a" * 64
    assert adapter._sources["a" * 64]["text"] == "Pixel pitch 3.45 micrometers"
    fact = {"field": "pixel_pitch", "value": 3.45, "unit": "um", "origin": "manufacturer_document", "variant": "unknown",
            "source_sha256": "a" * 64, "url": "https://manufacturer.example/camera", "locator": "extracted_text:1", "excerpt": "Pixel pitch 3.45 micrometers"}
    assert adapter._record_fact(fact)["calibration_created"] is False
    with pytest.raises(ValueError, match="source_unverified"):
        adapter._record_fact({**fact, "excerpt": "Pixel pitch 8"})
    with pytest.raises(ValueError, match="source_unverified"):
        adapter._record_fact({**fact, "locator": "extracted_text:999"})
    adapter._sources["a" * 64].update(media_type="application/pdf", locator="pdf:page:1",
        text="[page 1]\nCamera body\n[page 2]\nPixel pitch 3.45 micrometers")
    with pytest.raises(ValueError, match="source_unverified"):
        adapter._record_fact({**fact, "locator": "pdf:page:1"})
    assert adapter._record_fact({**fact, "locator": "pdf:page:2"})["fact"]["locator"] == "pdf:page:2"
    with pytest.raises(ValueError, match="fact_is_not_calibration"):
        adapter._record_fact({**fact, "field": "K"})
    dispatcher.cancel()


@pytest.mark.parametrize("outcome", ["cancel", "stale"])
def test_late_research_result_does_not_publish_after_stop_or_source_change(qtbot, outcome):
    release, started = Event(), Event()
    revision = ["initial"]
    class Delayed(FakeTransport):
        def search(self, query, cancelled):
            started.set(); release.wait(3)
            return super().search(query, cancelled)
    service = PublicResearchService(revision_provider=lambda: revision[0], transport=Delayed())
    job = service.start("search", "camera model")["job_id"]
    qtbot.waitUntil(started.is_set)
    if outcome == "cancel": service.cancel(job)
    else: revision[0] = "other-source"
    release.set()
    qtbot.waitUntil(lambda: service.status(job)["state"] != "pending")
    assert service.status(job)["state"] == ("cancelled" if outcome == "cancel" else "stale")
    assert not service.status(job).get("output", {}).get("results")
    service.deleteLater()


@pytest.mark.parametrize("url", ["http://example.com", "https://user:pass@example.com", "https://example.com:444", "file:///tmp/doc"])
def test_public_reader_rejects_nonpublic_url_contract(url):
    with pytest.raises((ResearchError, ValueError)):
        public_https_url(url)


def test_public_reader_rejects_any_private_dns_answer(monkeypatch):
    import ai_agent.research.transport as module
    monkeypatch.setattr(module.socket, "getaddrinfo", lambda *_args, **_kwargs: [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("127.0.0.1", 443))])
    with pytest.raises(ResearchError, match="nonpublic_address"):
        public_addresses("example.com")


def test_public_reader_revalidates_redirect_before_connecting(monkeypatch):
    import ai_agent.research.transport as module
    connections = []
    monkeypatch.setattr(module, "public_addresses", lambda host: (_ for _ in ()).throw(ResearchError("research.nonpublic_address")) if host == "localhost" else ["93.184.216.34"])
    class Connection:
        def __init__(self, host, *args): connections.append(host)
        def request(self, *_args, **_kwargs): pass
        def getresponse(self):
            return SimpleNamespace(status=302, getheader=lambda key, default="": "https://localhost/private" if key == "Location" else default)
        def close(self): pass
    monkeypatch.setattr(module, "_PinnedHTTPS", Connection)
    with pytest.raises(ResearchError, match="nonpublic_address"):
        PublicHttpsResearchTransport().read("https://example.com/manual", Event())
    assert connections == ["example.com"]


def test_transport_stop_closes_only_current_job_socket():
    transport = PublicHttpsResearchTransport()
    current, foreign = Event(), Event()
    events = []
    transport._connections[current] = SimpleNamespace(sock=SimpleNamespace(shutdown=lambda how: events.append(("shutdown", "current"))), close=lambda: events.append(("close", "current")))
    transport._connections[foreign] = SimpleNamespace(sock=SimpleNamespace(shutdown=lambda how: events.append(("shutdown", "foreign"))), close=lambda: events.append(("close", "foreign")))
    transport.cancel(current)
    assert events == [("shutdown", "current"), ("close", "current")]


def test_research_document_refs_and_equipment_evidence_do_not_cross_source(qtbot, tmp_path):
    value, _, _, _, adapter, session = attached(tmp_path, transport=FakeTransport())
    job = adapter.research.start("search", "camera model")["job_id"]
    qtbot.waitUntil(lambda: adapter.research.status(job)["terminal"])
    ref = adapter.research.status(job)["output"]["results"][0]["document_ref"]
    adapter._record_fact({"field": "model", "value": "body", "origin": "user_observation"})
    value["revision"] += 1
    adapter.refresh_equipment_context()
    assert len(adapter.facts) == 1  # A numerical recipe edit retains equipment evidence.
    value["source_key"] = "other-source"
    with pytest.raises(ResearchError, match="document_context_stale"):
        adapter.research.start("read", ref)
    adapter.refresh_equipment_context()
    assert adapter.facts == [] and not adapter._sources and not adapter._images
    session.cancel()


def test_destroying_research_owner_cancels_active_transport(qtbot):
    from shiboken6 import delete
    release, started, finished = Event(), Event(), Event()
    cancelled_events = []
    class Transport(FakeTransport):
        def search(self, query, cancelled):
            started.set()
            release.wait(3)
            finished.set()
            return super().search(query, cancelled)
        def cancel(self, cancelled):
            assert cancelled.is_set()
            cancelled_events.append(cancelled)
    service = PublicResearchService(revision_provider=lambda: "source", transport=Transport())
    service.start("search", "camera")
    qtbot.waitUntil(started.is_set)
    delete(service)
    assert len(cancelled_events) == 1
    release.set()
    qtbot.waitUntil(finished.is_set)


def test_pdf_reader_returns_real_text_hash_and_page_locator(qtbot, interface_font, monkeypatch):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QPdfWriter, QPainter
    import hashlib
    buffer = QBuffer(); buffer.open(QIODevice.OpenModeFlag.ReadWrite)
    writer = QPdfWriter(buffer)
    painter = QPainter(writer); painter.drawText(100, 300, "Camera pixel pitch 3.45 um"); painter.end()
    del writer
    data = bytes(buffer.data()); buffer.close()
    transport = PublicHttpsResearchTransport()
    monkeypatch.setattr(PublicHttpsResearchTransport, "_fetch", lambda *_: ("https://example.com/manual.pdf", "application/pdf", data))
    document = transport.read("https://example.com/manual.pdf", Event())
    assert "3.45" in document["text"] and document["locator"] == "pdf:page:1"
    assert document["sha256"] == hashlib.sha256(data).hexdigest()


def test_agent_stop_cancels_only_owned_job_even_after_admission_revoked(qtbot, tmp_path):
    cancelled = []
    value, active, _, runtime, adapter, session = attached(tmp_path, {
        "solve": lambda args: {"state": "pending", "job_id": "agent-owned"},
        "cancel_job": lambda args: cancelled.append(args["job_id"]) or {"state": "cancelled"}})
    session.invoke("camera.inspect", {})
    proposal = session.invoke("camera.solve", arguments(value))
    assert runtime.apply_action(approved(proposal.proposed_actions[0], session.context)).status == ActionStatus.APPLIED
    active[0] = False
    adapter.cancel_owned_job("foreign-manual-job")
    adapter.cancel_owned_job("agent-owned")
    assert cancelled == ["agent-owned"]
    session.cancel()


def test_completed_collection_receipt_keeps_exact_stop_authority(qtbot,tmp_path):
    cancelled=[]
    value,_,_,runtime,adapter,session=attached(tmp_path,{
        "start_collection":lambda _: {"state":"completed","job_id":"collection-owned","collection":"started","terminal":True},
        "cancel_job":lambda args: cancelled.append(args["job_id"]) or {"state":"cancelled"}}, transport=FakeTransport())
    session.invoke("camera.inspect",{})
    proposal=session.invoke("camera.start_collection",arguments(value))
    result=runtime.apply_action(approved(proposal.proposed_actions[0],session.context))
    assert result.status is ActionStatus.APPLIED
    adapter.require_owned_job("collection-owned")
    adapter.cancel_owned_job("manual-job")
    adapter.cancel_owned_collections()
    adapter.cancel_owned_collections()
    assert cancelled==["collection-owned"]
    session.cancel()


def test_local_guidance_preserves_edge_and_is_available_without_llm(qtbot):
    value = state()
    value["observations"] = [{"uid": "only-edge", "role": "training", "quality": {"center_x": .1, "center_y": .1, "tilt": .1, "coverage": .2}}]
    guidance = calibration_guidance(value)
    assert guidance["center_cells"][0] == 1 and guidance["next_pose_code"] == "move_target_cell_2"
    assert guidance["uncertainty"] == "not_estimated"
    panel = CameraAssistantPanel(port=CameraCalibrationAgentPort(lambda: value), transport=FakeTransport())
    qtbot.addWidget(panel)
    assert panel.runtime is None and panel.guidance.text()
    panel.description.setText("body-model lens-unknown")
    qtbot.mouseClick(panel.search, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.results.count() == 1)
    panel.results.setCurrentRow(0)
    qtbot.mouseClick(panel.read, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "3.45" in panel.evidence.toPlainText())
    assert "SHA-256" in panel.evidence.toPlainText()
    panel.close()


def test_panel_pause_denied_calls_and_resume_reenables_existing_local_route(qtbot):
    active, value = [True], state()
    panel = CameraAssistantPanel(port=CameraCalibrationAgentPort(lambda: value, admitted=lambda: active[0]), transport=FakeTransport())
    qtbot.addWidget(panel)
    panel.description.setText("camera model")
    active[0] = False
    panel.refresh_context(); assert not panel.isEnabled()
    panel._search(); assert not panel.adapter.research.is_busy
    active[0] = True
    panel.refresh_context(); assert panel.isEnabled()
    panel.pause_for_owner_hide()
    panel._search(); assert not panel.adapter.research.is_busy
    panel.resume_for_owner_show(); assert panel.isEnabled()
    qtbot.mouseClick(panel.search, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.results.count() == 1)
    assert panel.adapter.research.status(panel._research_job)["state"] == "completed"
    panel.close()


def test_workspace_photo_uses_common_consent_and_revocable_source(qtbot, tmp_path, monkeypatch):
    from PySide6.QtGui import QImage
    from ai_agent.conversations.store import ConversationStore
    value, _, port, runtime, adapter, _ = attached(tmp_path)
    runtime.settings_manager.set_setting("ai_agent.context.allow_images", True)
    runtime.settings_manager.set_setting("ai_agent.context.default_payload_mode", "text_with_images")
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="camera-photo", mirror_project_history=False)
    ConversationStore(store).select("custom")
    window = CameraCalibrationAgentWorkspace(runtime=runtime, port=port, adapter=adapter, store=store,
        state_store=AgentWorkspaceStateStore(tmp_path / "workspace.json"))
    qtbot.addWidget(window)
    path = tmp_path / "equipment.png"
    image = QImage(2200, 20, QImage.Format.Format_RGBA8888); image.fill(Qt.GlobalColor.white); image.save(str(path))
    monkeypatch.setattr("camera_calibration.ui.assistant.QFileDialog.getOpenFileName", lambda *_: (str(path), ""))
    qtbot.mouseClick(window.photo_button, Qt.MouseButton.LeftButton)
    attachment = window.views.frame_attachment
    qtbot.waitUntil(lambda: not window.is_photo_busy, timeout=15000)
    assert attachment.frame.source["kind"] == "camera_equipment"
    assert attachment.frame.width == 2048 and attachment.frame.source["original_width"] == 2200
    assert attachment.frame.source["resampling"] == "fit_2048_edge"
    assert str(path) not in json.dumps(attachment.frame.reference())
    adapter.require_current_image(attachment.frame)
    no_consent = AgentChatRequest("turn", "chat", "Equipment", invocation_context={"competence": "camera_calibration"},
        attachment_context={"allow_images": True, "require_artifact_consent": True, "artifact_consent_granted": False})
    assert not attachment.attach_to(no_consent).transient_images
    consent = replace(no_consent, attachment_context={"allow_images": True, "require_artifact_consent": True, "artifact_consent_granted": True})
    assert attachment.attach_to(consent).transient_images == (attachment.frame,)
    old_frame = attachment.frame
    window._camera_owner_paused = True
    window.choose_equipment_photo()
    assert attachment.frame is old_frame and "camera.owner_hidden" in window.views.status_label.text()
    window._camera_owner_paused = False
    value["source_key"] = "other"
    with pytest.raises(ValueError):
        attachment.attach_to(consent)
    window.close()


def test_camera_model_turn_delegates_solver_and_waits_real_owner_receipt(qtbot, tmp_path, monkeypatch, provider):
    from tests.test_ai_agent_element_commands import _choice
    from ai_agent.conversations.store import ConversationStore
    from llm.core.contracts import LLMInvokeResponse, LLMUsage
    from ui_common.application_shutdown import application_shutdown_barrier

    # A turn still running at teardown would open the modal question about it and hang the run.
    monkeypatch.setattr(application_shutdown_barrier(), "_ask_task_confirmation", lambda *_: True)
    value = state()
    job_state, launches, calls = {"state": "pending", "job_id": "owned-solve"}, [], []
    runtime = runtime_for(tmp_path)
    runtime.settings_manager.set_setting("ai_agent.actions.display_mode", "quiet")

    def finish():
        value["revision"] += 1
        job_state.update(state="completed", terminal=True, qualification="not_evaluated")

    def solve(args):
        launches.append(args)
        QTimer.singleShot(30, finish)
        return {"state": "pending", "job_id": "owned-solve", "terminal": False}

    port = CameraCalibrationAgentPort(lambda: value, {"solve": solve, "job_status": lambda args: dict(job_state), "cancel_job": lambda args: {"state": "cancelled"}})
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="camera-task", mirror_project_history=False)
    ConversationStore(store).select("custom")
    window = CameraCalibrationAgentWorkspace(runtime=runtime, port=port, store=store,
        state_store=AgentWorkspaceStateStore(tmp_path / "camera-state.json"))
    qtbot.addWidget(window)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("delegated"))

    def invoke(call):
        payload = json.loads(call.user_prompt); calls.append(payload)
        if len(calls) in {1, 3}:
            response = _choice("camera.inspect", {})
        elif len(calls) == 2:
            snapshot = payload["tool_conversation"][-1]["result"]["output"]
            response = _choice("camera.solve", arguments(snapshot))
        else:
            assert job_state["state"] == "completed"
            response = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Расчёт завершён; независимая проверка ещё не выполнена."})
        return LLMInvokeResponse(response, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    window.submit_task_text("Выполни расчёт калибровки и прочитай результат.")
    qtbot.waitUntil(lambda: window._task_state.phase in {"completed", "failed", "blocked"} and not window.is_chat_busy(), timeout=15000)
    assert window._task_state.phase == "completed", window.store.load_messages(limit=3)
    assert len(launches) == 1 and len(calls) == 4
    decisions = window._task_state.decisions
    assert any(item.get("decision") == "job_observed" and item["output"]["state"] == "completed" for item in decisions)
    assert value["qualification"] == "not_evaluated"
    window.close()


def test_unfinished_camera_task_survives_a_new_calibration_state(qtbot, tmp_path, monkeypatch):
    """The state moves on by itself: reopening and continuing must not end the handed-over task."""
    value = state()
    port = CameraCalibrationAgentPort(lambda: value, {})
    window = CameraCalibrationAgentWorkspace(runtime=runtime_for(tmp_path), port=port,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "camera-state.json"))
    qtbot.addWidget(window)
    parent = SimpleNamespace(camera_agent_workspace=window)
    monkeypatch.setattr(window, "parentWidget", lambda: parent)
    cancelled = []
    execution = window._chat_execution
    execution.external = SimpleNamespace(waiting=False, closed=Event())
    monkeypatch.setattr(execution, "cancel", lambda: cancelled.append(True))
    monkeypatch.setattr(AgentWorkspaceWindow, "_submit_task", lambda *args, **kwargs: None)
    window._task_state.phase = "awaiting_confirmation"
    value["revision"] += 1

    open_camera_calibration_assistant(parent, runtime=window.runtime, port=port)
    window.context_refresh.click()
    assert "не обновлено" in window.views.status_label.text() and not cancelled
    window._submit_task("Продолжай", input_channel="continuation")

    assert not cancelled and window.context.metadata["camera_context"]["revision"] == 5
    execution.external = None


def test_stale_turn_guard_cancels_research_before_status_read(qtbot, tmp_path):
    started, released, finished = Event(), Event(), Event()
    cancellations = []

    class Delayed(FakeTransport):
        def search(self, query, cancelled):
            started.set()
            released.wait(3)
            finished.set()
            return super().search(query, cancelled)

        def cancel(self, cancelled):
            cancellations.append(cancelled.is_set())

    value, _, _, _, adapter, session = attached(tmp_path, transport=Delayed())
    job = adapter.research.start("search", "camera model")["job_id"]
    qtbot.waitUntil(started.is_set)
    value["revision"] += 1
    assert session.invoke("camera.research_status", {"job_id": job}).payload["error_code"] == "camera.context_stale"
    assert cancellations == [True]
    released.set()
    qtbot.waitUntil(finished.is_set)
    session.cancel()


@pytest.mark.parametrize("outcome", ["source", "stop", "close", "destroy"])
def test_equipment_photo_worker_retains_lifetime_and_rejects_revoked_result(qtbot, tmp_path, monkeypatch, outcome):
    from PySide6.QtCore import QThread
    from PySide6.QtGui import QImage
    from shiboken6 import delete, isValid
    from camera_calibration.assistant import photo_jobs
    from ui_common.application_shutdown import application_shutdown_barrier

    monkeypatch.setattr(application_shutdown_barrier(), "_ask_task_confirmation", lambda *_: True)

    started, released, finished = Event(), Event(), Event()
    threads = []
    original_decode = photo_jobs.accept_equipment_photo

    def delayed(*args):
        threads.append(QThread.currentThread())
        started.set()
        released.wait(3)
        try:
            return original_decode(*args)
        finally:
            finished.set()

    monkeypatch.setattr(photo_jobs, "accept_equipment_photo", delayed)
    value, _, port, runtime, adapter, session = attached(tmp_path, transport=FakeTransport())
    window = CameraCalibrationAgentWorkspace(runtime=runtime, port=port, adapter=adapter,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="camera-worker", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "workspace.json"))
    if outcome != "destroy":
        qtbot.addWidget(window)
    path = tmp_path / "equipment.png"
    image = QImage(20, 10, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.white)
    image.save(str(path))
    monkeypatch.setattr("camera_calibration.ui.assistant.QFileDialog.getOpenFileName", lambda *_: (str(path), ""))
    qtbot.mouseClick(window.photo_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(started.is_set, timeout=15000)
    assert threads[0] is not window.thread()
    assert window.is_photo_busy
    with pytest.raises(ValueError, match="подготавливается"):
        window._submit_task("identify equipment")
    cancelled, signals, _revision = next(iter(window._photo_jobs.values()))
    if outcome == "source":
        value["source_key"] = "other-source"
        window.refresh_context()
    elif outcome == "stop":
        qtbot.mouseClick(window.photo_button, Qt.MouseButton.LeftButton)
    elif outcome == "close":
        window.close()
    else:
        window.close()
        delete(window)
    assert cancelled.is_set() and isValid(signals)
    released.set()
    qtbot.waitUntil(finished.is_set)
    if outcome != "destroy":
        qtbot.waitUntil(lambda: not window.is_photo_busy)
        assert window.views.frame_attachment.frame is None
        assert not adapter._images
        window.close()
    else:
        qtbot.waitUntil(lambda: not isValid(signals))
    session.cancel()


def test_source_refresh_discards_visible_equipment_evidence(qtbot):
    value = state()
    panel = CameraAssistantPanel(port=CameraCalibrationAgentPort(lambda: value), transport=FakeTransport())
    qtbot.addWidget(panel)
    panel.description.setText("camera model")
    qtbot.mouseClick(panel.search, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.results.count() == 1)
    assert panel.evidence.toPlainText()
    value["source_key"] = "other-source"
    panel.refresh_context()
    assert panel.results.count() == 0 and not panel.evidence.toPlainText()
    assert not panel._research_job
    panel.close()


def test_panel_source_refresh_cancels_pending_research_without_reentrant_updates(qtbot):
    value = state()
    started, released, finished = Event(), Event(), Event()
    cancellations = []

    class Delayed(FakeTransport):
        def search(self, query, cancelled):
            started.set()
            released.wait(3)
            finished.set()
            return super().search(query, cancelled)

        def cancel(self, cancelled):
            cancellations.append(cancelled.is_set())

    panel = CameraAssistantPanel(port=CameraCalibrationAgentPort(lambda: value), transport=Delayed())
    qtbot.addWidget(panel)
    panel.description.setText("camera model")
    qtbot.mouseClick(panel.search, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(started.is_set)
    job = panel._research_job
    value["source_key"] = "other-source"
    panel.refresh_context()
    assert cancellations == [True]
    assert not panel._research_job and not panel.evidence.toPlainText()
    assert panel.adapter.research.status(job)["state"] == "stale"
    released.set()
    qtbot.waitUntil(finished.is_set)
    panel.close()


def test_workspace_close_stops_completed_owned_collection_and_rejects_modal_stale_photo(qtbot, tmp_path, monkeypatch):
    cancelled = []
    value, _, port, runtime, adapter, session = attached(tmp_path, {
        "start_collection": lambda _: {"state": "completed", "job_id": "owned-collection", "collection": "started", "terminal": True},
        "cancel_job": lambda args: cancelled.append(args["job_id"]) or {"state": "cancelled"}}, transport=FakeTransport())
    session.invoke("camera.inspect", {})
    proposal = session.invoke("camera.start_collection", arguments(value))
    assert runtime.apply_action(approved(proposal.proposed_actions[0], session.context)).status == ActionStatus.APPLIED
    window = CameraCalibrationAgentWorkspace(runtime=runtime, port=port, adapter=adapter,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="camera-close", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "workspace.json"))
    qtbot.addWidget(window)
    assert "calibration-session" in window.camera_context_view.toPlainText()

    def select_after_source_change(*_):
        value["source_key"] = "new-source"
        return str(tmp_path / "equipment.png"), ""

    monkeypatch.setattr("camera_calibration.ui.assistant.QFileDialog.getOpenFileName", select_after_source_change)
    qtbot.mouseClick(window.photo_button, Qt.MouseButton.LeftButton)
    assert window.views.frame_attachment.frame is None
    assert "camera.context_stale" in window.views.status_label.text()
    window.close()
    assert cancelled == ["owned-collection"]
    session.cancel()
