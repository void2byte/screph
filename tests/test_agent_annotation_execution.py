from types import SimpleNamespace

from application_test_lab.journeys.annotation_fixture import proposals_by_frame
from application_test_lab.journeys.agent_annotation_execution import AgentAnnotationExecution
from application_test_lab.journeys.base import LiveJourneyExecution
from learning_data.source_evidence import encode_source_evidence_link


def test_review_uses_source_frame_identity_when_results_finish_out_of_order():
    digest = "sha256:" + "a" * 64
    ref = "datasets/demo/imports/manifest.json"
    samples = [SimpleNamespace(sample_id=f"sample:{index}", source_ref=encode_source_evidence_link(
        ref, digest, f"entry:{index}", f"group:{index}")) for index in (1, 0)]
    first, second = object(), object()
    owner = SimpleNamespace(_plan=SimpleNamespace(samples=samples),
                            _results={"sample:1": second, "sample:0": first})
    artifacts = SimpleNamespace(current_digest=lambda _: digest, load_json=lambda _: {
        "frames": [{"entry_id": f"entry:{index}", "timeline_placement": {"timeline_frame_index": index}}
                   for index in (1, 0)]})
    assert proposals_by_frame(owner, artifacts, frame_count=2) == (first, second)


def _execution(tmp_path, monkeypatch):
    restored = []
    monkeypatch.setattr(LiveJourneyExecution, "_finish",
                        lambda self, error="", details="", **_: restored.append(error))
    ex = AgentAnnotationExecution(SimpleNamespace(workspace_root=tmp_path, session_tainted=False),
                                     scenario_id="demo", parameters={}, journey=lambda _: None)
    job = SimpleNamespace(is_running=True, cancel=lambda: None)
    ex.annotation_owner = SimpleNamespace(
        jobs=job, preview_jobs=SimpleNamespace(is_running=False),
        catalog_jobs=SimpleNamespace(is_running=False, cancel=lambda: None),
        close=lambda: None, dialog=None)
    return ex, job, restored


def test_annotation_cleanup_waits_for_terminal_worker_ack(qtbot, tmp_path, monkeypatch):
    ex, job, restored = _execution(tmp_path, monkeypatch)
    ex._finish("cancelled")
    assert restored == []
    job.is_running = False
    qtbot.waitUntil(lambda: bool(restored))
    assert restored == ["cancelled"]
    assert not ex.context.session_tainted


def test_annotation_cleanup_does_not_restore_shared_state_after_drain_timeout(qtbot, tmp_path, monkeypatch):
    ex, _, restored = _execution(tmp_path, monkeypatch)
    unsafe_callbacks = []
    ex.defer(lambda: unsafe_callbacks.append("restored"))
    ex._finish("cancelled")
    ex._annotation_deadline = 0
    qtbot.waitUntil(lambda: bool(restored))
    ex.cleanup.close()
    assert unsafe_callbacks == []
    assert ex.context.session_tainted and ex.retain_project
    assert "worker did not stop" in restored[0]
