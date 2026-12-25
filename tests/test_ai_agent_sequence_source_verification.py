"""Explicit Agent hashing through the real Capture worker and commit owner."""

from dataclasses import replace
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import cv2
import pytest

from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.application.source_controller import SourceController
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService, SourceFingerprintJob
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.temporal.service import TemporalRunService
from tests.test_ai_agent_cv_sequence import _ExecutionSource, _apply, _owners, _spec
from tests.test_ai_agent_cv_sequence_replay import _read, _terminal
from tests.test_capture_media_import_lifecycle import _Settings


class _CommittedSettings(_Settings):
    def update_source_settings(self, **changes):
        super().update_source_settings(**changes)
        return True


class _CaptureSource(CaptureTemporalSourceService):
    @property
    def current(self):
        return self._frame_manager.current_frame

    def get_frame_count(self):
        return self._frame_manager.get_frame_count()

    def get_project_timeline_state(self):
        return {"timeline_id": self._frame_manager.timeline_id,
                "timeline_revision": self._frame_manager.timeline_revision,
                "current_frame": self.current, "frame_count": self.get_frame_count()}

    def go_to_frame(self, index):
        self._frame_manager.set_current_frame(index)


@pytest.fixture
def owned(qtbot, tmp_path):
    folder = tmp_path / "frames"
    folder.mkdir()
    for index, image in enumerate(_ExecutionSource().frames):
        assert cv2.imwrite(str(folder / f"frame_{index}.png"), image)
    manager = FrameManager()
    settings = _CommittedSettings()
    capture = SourceController(manager, settings)
    assert capture.replace_media_sources([str(folder)])
    qtbot.waitUntil(lambda: not capture.is_media_update_pending, timeout=5000)
    source = _CaptureSource(manager)
    source.controller = SimpleNamespace(source_controller=capture)
    store = TemporalRunStoreService(tmp_path / "runs")
    panel, workspace, video, _ = _owners(qtbot, source=source,
        run_service=TemporalRunService(store), query=store.query_service())
    state = SimpleNamespace(capture=capture, manager=manager, source=source, store=store,
                            panel=panel, workspace=workspace, video=video, adapter=CVAgentAdapter(panel))
    try:
        yield state
    finally:
        video.shutdown()
        capture.cleanup()
        qtbot.waitUntil(lambda: not capture._fingerprint_controller._jobs.is_running, timeout=5000)
        manager.deleteLater()
        settings.deleteLater()


def _asset(owned):
    return owned.adapter.sequence.snapshot()[1]["source_assets"][0]["asset_id"]


def _wait_hash(qtbot, capture, job_id):
    qtbot.waitUntil(lambda: capture.source_fingerprint_status(job_id)["state"] != "running", timeout=5000)
    return capture.source_fingerprint_status(job_id)


def _gate(monkeypatch):
    original = SourceFingerprintJob.run
    entered, release = Event(), Event()

    def gated(job, progress=None):
        entered.set()
        assert release.wait(5), "fingerprint gate was not released"
        return original(job, progress)

    monkeypatch.setattr(SourceFingerprintJob, "run", gated)
    return entered, release


@pytest.mark.parametrize("surface", ["selector", "cv"])
def test_workspace_context_refresh_redeems_real_sequence_tool_preview(owned, qtbot, surface):
    from ai_agent import AIAgentRuntime, AgentContextSnapshot
    from ai_agent.chat.contracts import AgentChatRequest
    from ai_agent.ui.workspace_records import _action_request_from_record
    from tests.test_ai_agent_cv_sequence import _ImageSettings

    runtime = AIAgentRuntime(settings_manager=_ImageSettings())
    runtime.attach("cv", owned.panel)
    original = AgentContextSnapshot(source=surface, competence="cv", session_id="sequence-session",
                                    metadata={"delegated_output_root": "unchanged-owner-scope"})
    context = runtime.refresh_chat_context(original)
    assert "sequence_context" not in original.metadata
    assert context.metadata["delegated_output_root"] == "unchanged-owner-scope"
    chat = AgentChatRequest("verify-turn", "sequence-session", "Verify the selected local source.")
    session = runtime.create_tool_session(chat, context)
    try:
        inspected = session.invoke("cv.sequence.inspect", {})
        assert inspected.payload["status"] == "applied"
        assert context.metadata["sequence_context"] == inspected.payload["output"]["sequence_context"]
        args = {"asset_id": _asset(owned), "expected_revision": inspected.payload["output"]["revision"]}
        planned = session.invoke("cv.sequence.verify_source", args)
        assert len(planned.proposed_actions) == 1, planned.payload
        proposal = planned.proposed_actions[0]
        # Workspace reconstructs confirmation from its own GUI-side context,
        # not from a model-supplied context or a relaxed preview hash.
        record = {"metadata": {"action_request": {"kind": proposal["kind"],
            "input_payload": proposal["input_payload"], "request_id": proposal["action_id"]}}}
        confirmed = _action_request_from_record(record, context=context, preview_token=proposal["preview_token"])
        applied = runtime.apply_action(confirmed)
        assert applied.status is ActionStatus.APPLIED, (applied.error_code, applied.message)
        assert _wait_hash(qtbot, owned.capture, applied.output_payload["job_id"])["state"] == "completed"
    finally:
        session.cancel()


@pytest.mark.parametrize("changed", ["session", "scope", "owner_selection"])
def test_context_refresh_does_not_authorize_changed_host_or_sequence(owned, changed):
    from ai_agent import AIAgentRuntime, AgentContextSnapshot
    from ai_agent.chat.contracts import AgentChatRequest
    from tests.test_ai_agent_cv_sequence import _ImageSettings

    runtime = AIAgentRuntime(settings_manager=_ImageSettings())
    runtime.attach("cv", owned.panel)
    context = runtime.refresh_chat_context(AgentContextSnapshot(source="selector", competence="cv",
        session_id="same-session", metadata={"delegated_output_root": "same-scope"}))
    session = runtime.create_tool_session(AgentChatRequest("turn", "same-session", "Verify source."), context)
    try:
        inspected = session.invoke("cv.sequence.inspect", {})
        planned = session.invoke("cv.sequence.verify_source", {
            "asset_id": _asset(owned), "expected_revision": inspected.payload["output"]["revision"]})
        proposal = planned.proposed_actions[0]
        if changed == "session":
            context = replace(context, session_id="foreign-session")
        elif changed == "scope":
            context = replace(context, metadata={**context.metadata, "delegated_output_root": "foreign-scope"})
        else:
            owned.workspace.select_timeline_range(0, 1, 0)
        applied = runtime.apply_action(ActionRequest(proposal["kind"], proposal["input_payload"], context=context,
            confirmed=True, request_id=proposal["action_id"], preview_token=proposal["preview_token"]))
        assert applied.status is ActionStatus.BLOCKED
        assert not owned.capture.source_fingerprint_busy
        if changed != "owner_selection":
            assert applied.error_code == "agent.cv.preview_token_context_mismatch"
    finally:
        session.cancel()


def test_inactive_sequence_read_keeps_workspace_confirmation_context(owned):
    from ai_agent import AIAgentRuntime, AgentContextSnapshot
    from ai_agent.chat.contracts import AgentChatRequest
    from screen_selector.cv.sequences.adapters.agent_context import SequenceAgentContextAdapter
    from tests.test_ai_agent_cv_sequence import _ImageSettings

    owned.panel.mw.sequence_agent_context_adapter = SequenceAgentContextAdapter(
        lambda: owned.workspace.snapshot, active_provider=lambda: False)
    runtime = AIAgentRuntime(settings_manager=_ImageSettings())
    runtime.attach("cv", owned.panel)
    original = AgentContextSnapshot(source="cv", competence="cv", session_id="inactive-session",
        metadata={"sequence_context": {"active": True},
                  "cv_state": {"workspace": {"sequence": {"active": True}, "mode": "general"}}})
    context = runtime.refresh_chat_context(original)
    assert "sequence_context" not in context.metadata
    assert context.metadata["cv_state"]["workspace"] == {"mode": "general"}
    assert original.metadata["sequence_context"] == {"active": True}
    session = runtime.create_tool_session(AgentChatRequest("inactive-turn", "inactive-session", "Inspect CV."), context)
    try:
        inspected = session.invoke("cv.sequence.inspect", {})
        assert inspected.payload["status"] == "applied"
        assert inspected.payload["output"]["sequence_context"]["active"] is False
        assert session.context == context
    finally:
        session.cancel()


def test_verify_preview_requires_confirmation_revision_and_exact_owner(owned, qtbot, monkeypatch):
    adapter, capture = owned.adapter, owned.capture
    inputs = {"asset_id": _asset(owned), "expected_revision": adapter.sequence.snapshot()[1]["revision"]}
    request = ActionRequest("cv.sequence.verify_source", inputs)
    unconfirmed = adapter.apply(request, _spec("verify_source"))
    assert unconfirmed.status is not ActionStatus.APPLIED and not capture.source_fingerprint_busy
    preview = adapter.preview(request, _spec("verify_source"))
    assert preview.status is ActionStatus.PREVIEW
    _apply(adapter, "select_range", start_frame=0, end_frame=2, anchor_frame=0)
    stale = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), _spec("verify_source"))
    assert stale.status is ActionStatus.BLOCKED and not capture.source_fingerprint_busy

    entered, release = _gate(monkeypatch)
    foreign = capture.start_source_fingerprint(owned.manager.get_timeline_media_source_specs()[0])
    try:
        qtbot.waitUntil(entered.is_set)
        inputs["expected_revision"] = adapter.sequence.snapshot()[1]["revision"]
        busy = adapter.preview(ActionRequest(request.kind, inputs), _spec("verify_source"))
        assert busy.status is ActionStatus.BLOCKED and busy.error_code == "agent.sequence.source_verification_busy"
        denied = adapter.preview(ActionRequest("cv.sequence.cancel_source_verification", {"job_id": foreign}),
                                 _spec("cancel_source_verification"))
        assert denied.status is ActionStatus.BLOCKED
        assert not adapter.sequence.source_verification.cancel_owned(foreign)
        assert not capture.cancel_source_fingerprint("another-job")
        assert not capture.source_fingerprint_status(foreign)["cancellation_requested"]
    finally:
        release.set()
        assert _wait_hash(qtbot, capture, foreign)["state"] == "completed"


@pytest.mark.parametrize("outcome", ["cancel", "close", "commit_failed", "close_during_commit", "source_replaced"])
def test_capture_terminal_receipt_never_completes_cancelled_or_failed_commit(owned, qtbot, monkeypatch, outcome):
    capture = owned.capture
    previous = owned.manager.get_timeline_media_source_specs()
    entered, release = _gate(monkeypatch)
    completed = []
    capture.source_fingerprint_completed.connect(completed.append)
    job_id = capture.start_source_fingerprint(owned.manager.get_timeline_media_source_specs()[0])
    try:
        qtbot.waitUntil(entered.is_set)
        if outcome == "cancel":
            assert capture.cancel_source_fingerprint(job_id)
        elif outcome == "close":
            capture.cleanup()
        elif outcome in {"commit_failed", "close_during_commit"}:
            def fail(_specs):
                if outcome == "close_during_commit":
                    capture.cleanup()
                raise OSError("commit fixture failure")
            monkeypatch.setattr(capture, "_commit_media_source_settings", fail)
        else:
            owned.manager.clear_external_source()
    finally:
        release.set()
    receipt = _wait_hash(qtbot, capture, job_id)
    assert receipt["state"] == ("cancelled" if outcome in {"cancel", "close", "close_during_commit"} else "failed")
    assert not completed
    assert "verification" not in receipt
    if outcome in {"commit_failed", "close_during_commit"}:
        assert owned.manager.get_timeline_media_source_specs() == previous


def test_stale_agent_status_and_old_cancel_do_not_touch_new_foreign_job(owned, qtbot, monkeypatch):
    started = _apply(owned.adapter, "verify_source", asset_id=_asset(owned)).output_payload
    assert _wait_hash(qtbot, owned.capture, started["job_id"])["state"] == "completed"
    entered, release = _gate(monkeypatch)
    foreign = owned.capture.start_source_fingerprint(owned.manager.get_timeline_media_source_specs()[0])
    try:
        qtbot.waitUntil(entered.is_set)
        owned.manager.restore_timeline_identity(owned.manager.timeline_id, owned.manager.timeline_revision + 1)
        status = _read(owned.adapter, "source_verification_status", started["job_id"])
        assert status.status is ActionStatus.APPLIED and status.output_payload["state"] == "stale"
        assert not owned.adapter.sequence.source_verification.cancel_owned(started["job_id"])
        assert not owned.capture.source_fingerprint_status(foreign)["cancellation_requested"]
    finally:
        release.set()
        assert _wait_hash(qtbot, owned.capture, foreign)["state"] == "completed"


def test_unresolved_folder_cannot_be_verified(owned):
    spec = owned.manager.get_timeline_media_source_specs()[0]
    assert owned.manager.set_external_media_sources([replace(spec, resolved_frame_paths=())], 10, False, 0.8)
    row = owned.adapter.sequence.snapshot()[1]["source_assets"][0]
    assert row["member_count"] == 0 and not row["locally_supported"]
    request = ActionRequest("cv.sequence.verify_source", {
        "asset_id": row["asset_id"], "expected_revision": owned.adapter.sequence.snapshot()[1]["revision"],
    })
    result = owned.adapter.preview(request, _spec("verify_source"))
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.sequence.source_members_unverified"
    assert not owned.capture.source_fingerprint_busy


def test_agent_cancel_is_confirmed_and_scoped_to_its_job(owned, qtbot, monkeypatch):
    entered, release = _gate(monkeypatch)
    started = _apply(owned.adapter, "verify_source", asset_id=_asset(owned)).output_payload
    try:
        qtbot.waitUntil(entered.is_set)
        request = ActionRequest("cv.sequence.cancel_source_verification", {"job_id": started["job_id"]})
        denied = owned.adapter.apply(request, _spec("cancel_source_verification"))
        assert denied.status is not ActionStatus.APPLIED
        assert not owned.capture.source_fingerprint_status(started["job_id"])["cancellation_requested"]
        preview = owned.adapter.preview(request, _spec("cancel_source_verification"))
        assert preview.status is ActionStatus.PREVIEW
        cancelled = owned.adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token),
                                       _spec("cancel_source_verification"))
        assert cancelled.status is ActionStatus.APPLIED
        assert owned.capture.source_fingerprint_status(started["job_id"])["cancellation_requested"]
    finally:
        release.set()
    assert _wait_hash(qtbot, owned.capture, started["job_id"])["state"] == "cancelled"


def test_replaced_controller_status_is_stale_and_cleanup_cancels_only_original(owned, qtbot, monkeypatch):
    entered, release = _gate(monkeypatch)
    started = _apply(owned.adapter, "verify_source", asset_id=_asset(owned)).output_payload
    other_manager = FrameManager()
    other_settings = _CommittedSettings()
    replacement = SourceController(other_manager, other_settings)
    try:
        qtbot.waitUntil(entered.is_set)
        owned.source.controller.source_controller = replacement
        status = _read(owned.adapter, "source_verification_status", started["job_id"])
        assert status.output_payload["state"] == "stale"
        assert not owned.capture.source_fingerprint_status(started["job_id"])["cancellation_requested"]
        assert owned.adapter.cancel_owned_sequence_source_verification(started["job_id"])
        assert not replacement.source_fingerprint_busy
    finally:
        release.set()
        assert _wait_hash(qtbot, owned.capture, started["job_id"])["state"] == "cancelled"
        replacement.cleanup()
        other_manager.deleteLater()
        other_settings.deleteLater()


def test_settings_store_failure_is_not_a_completed_verification(owned, qtbot, tmp_path, monkeypatch):
    from screen_selector.capture.domain import capture_settings as settings_module
    from tests.test_capture_source_settings import _FakeSettingsManager

    monkeypatch.setattr(settings_module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    backend = _FakeSettingsManager()
    settings = CaptureSettings(settings_manager=backend)
    owned.capture.capture_settings = settings
    completed = []
    owned.capture.source_fingerprint_completed.connect(completed.append)
    monkeypatch.setattr(backend, "set_setting", lambda key, value: False)
    previous = owned.manager.get_timeline_media_source_specs()
    try:
        job_id = owned.capture.start_source_fingerprint(owned.manager.get_timeline_media_source_specs()[0])
        receipt = _wait_hash(qtbot, owned.capture, job_id)
        assert receipt["state"] == "failed"
        assert receipt["error_code"] == "capture.source_fingerprint_commit_failed"
        assert "verification" not in receipt and not completed
        assert settings._pending_persistence_keys
        assert owned.manager.get_timeline_media_source_specs() == previous
        assert owned.adapter.sequence.snapshot()[1]["source_assets"][0]["verification_level"] == "revision_identity_only"
        assert not settings.source_settings.source_paths[0].get("fingerprint")
        with pytest.raises(ValueError, match="replay_source_unverified"):
            owned.source.freeze_replay_sources(owned.source.freeze_range(0, 7), None)
        # Retrying equal source settings must persist the pending failed write.
        monkeypatch.setattr(backend, "set_setting", _FakeSettingsManager.set_setting.__get__(backend))
        assert owned.capture._commit_media_source_settings(owned.manager.get_timeline_media_source_specs()) is True
        assert not settings._pending_persistence_keys
    finally:
        settings.deleteLater()


def test_failed_commit_does_not_rollback_a_foreign_reentrant_proof(owned, qtbot, monkeypatch):
    foreign = None

    def changed_then_failed(_specs):
        nonlocal foreign
        current = owned.manager.get_timeline_media_source_specs()[0]
        foreign = replace(current, fingerprint_digest="a" * 64)
        owned.manager.update_timeline_source_verification(foreign)
        raise OSError("reentrant fixture failure")

    monkeypatch.setattr(owned.capture, "_commit_media_source_settings", changed_then_failed)
    job_id = owned.capture.start_source_fingerprint(owned.manager.get_timeline_media_source_specs()[0])
    assert _wait_hash(qtbot, owned.capture, job_id)["state"] == "failed"
    assert owned.manager.get_timeline_media_source_specs() == (foreign,)


def test_capture_terminal_receipts_are_bounded_and_opaque(owned, qtbot):
    jobs = []
    for _ in range(17):
        job_id = owned.capture.start_source_fingerprint(owned.manager.get_timeline_media_source_specs()[0])
        jobs.append(job_id)
        assert len(job_id) == 32 and int(job_id, 16) >= 0
        assert _wait_hash(qtbot, owned.capture, job_id)["state"] == "completed"
    assert len(set(jobs)) == 17
    assert len(owned.capture._source_fingerprint_jobs) == 16
    with pytest.raises(LookupError, match="source_fingerprint_job_unknown"):
        owned.capture.source_fingerprint_status(jobs[0])
    assert not owned.capture.cancel_source_fingerprint(jobs[0])


def test_real_import_verify_run_and_replay_keep_original_source_closure(owned, qtbot, tmp_path):
    from screen_selector.cv.temporal.replay import replay_temporal_artifact

    assets = owned.adapter.sequence.snapshot()[1]["source_assets"]
    assert assets == [{"asset_id": _asset(owned), "kind": "image_folder", "member_count": 8,
                       "verification_level": "revision_identity_only", "locally_supported": True}]
    assert str(tmp_path) not in json.dumps(owned.adapter.sequence.snapshot()[1])
    verified = _apply(owned.adapter, "verify_source", asset_id=assets[0]["asset_id"]).output_payload
    capture_receipt = _wait_hash(qtbot, owned.capture, verified["job_id"])
    assert capture_receipt["state"] == "completed"
    status = _read(owned.adapter, "source_verification_status", verified["job_id"])
    assert status.output_payload["verification"]["verification_level"] == "content_sha256"
    assert str(tmp_path) not in json.dumps(status.output_payload)
    _apply(owned.adapter, "select_method", provider_id="screph.opencv.activity_event.v1")
    _apply(owned.adapter, "configure", patch={"minimum_frames": 1})
    original = _apply(owned.adapter, "run").output_payload
    qtbot.waitUntil(lambda: not owned.video.controller.is_running, timeout=15000)
    config = owned.store.query_service().get_run_config(original["runtime_run_id"])
    catalog = config["execution_recipe"]["source"]["source_catalog"]
    assert len(catalog["assets"][0]["members"]) == 8
    assert catalog["assets"][0]["fingerprint"]["digest"] == capture_receipt["verification"]["digest"]
    # Only this test's mutable originals change; replay uses pre-run objects.
    Path(owned.manager.get_timeline_media_source_specs()[0].resolved_frame_paths[0]).write_bytes(b"changed original")
    prepared = _apply(owned.adapter, "prepare_replay_program", job_id=original["job_id"]).output_payload
    publication = _terminal(qtbot, owned, prepared["job_id"])
    assert publication["state"] == "completed"
    replay = owned.adapter.sequence.replay
    owner_job = replay._jobs[prepared["job_id"]]["owner_job"]
    manifest = replay._controller.status(owner_job)["receipt"]["manifest_path"]
    result = replay_temporal_artifact(manifest, result_store=tmp_path / "fresh-replay")
    assert result.status == "completed" and result.coverage["visited_count"] == 8
    assert result.source_catalog_digest == catalog["catalog_sha256"]
