"""Agent evidence preserves actual measurements and bounds whole rows."""

from types import SimpleNamespace

from project_core.serialization import thaw_json_value

from ai_agent.adapters.cv_payloads import canonical_json
from ai_agent.contracts import ActionRequest, ActionStatus
from tests.test_ai_agent_cv_sequence import _apply, _spec, _owners
from tests.test_ai_agent_cv_sequence_experiments import _experiment_owners


def test_agent_reads_actual_flow_scalars_units_and_pair_alignment(qtbot, tmp_path):
    adapter, workspace, video, _source, _owner = _experiment_owners(qtbot, tmp_path)
    try:
        started = _apply(adapter, "run").output_payload
        qtbot.waitUntil(lambda: not video.controller.is_running, timeout=15000)
        result = adapter.apply(ActionRequest("cv.sequence.read_observations", {
            "job_id": started["job_id"], "start_frame": 0, "end_frame": 7}), _spec("read_observations"))
        assert result.status is ActionStatus.APPLIED, result
        rows = result.output_payload["observations"]
        actual = workspace.read_observation_window(started["runtime_run_id"], start_frame=0, end_frame=7, output_kind="")
        projected = [thaw_json_value(observation.typed_values) for sample in actual for observation in sample.observations]
        assert [row["typed_values"] for row in rows] == projected
        fields = [field for row in rows for field in row["typed_values"]["fields"]]
        assert any(field["path"] == "max_magnitude" and field["value"] > 0 and field["unit"] == "px/frame"
                   for field in fields)
        assert all(row["typed_values"]["alignment"] == "pair" for row in rows)
        assert not result.output_payload["truncated"]
    finally:
        video.shutdown()


def test_agent_observation_byte_limit_keeps_whole_exact_rows(qtbot, monkeypatch):
    panel, workspace, video, _source = _owners(qtbot)
    from ai_agent.adapters.cv import CVAgentAdapter
    adapter = CVAgentAdapter(panel)
    sequence = adapter.sequence
    job = "a" * 32
    sequence._runs[job] = SimpleNamespace(run_id="run", request=SimpleNamespace(
        scope=SimpleNamespace(start_frame=0, end_frame=63)))
    monkeypatch.setattr(sequence, "_status", lambda *_: {"job_id": job, "state": "completed"})
    fields = [{"path": "field-" + str(index) + "x" * 80, "value": "v" * 128,
               "unit": "u" * 10, "role": "r" * 10, "value_kind": "text"} for index in range(16)]
    evidence = {"fields": fields, "alignment": "frame", "issue_codes": [], "truncated": False}
    observation = SimpleNamespace(source_frame_ref=SimpleNamespace(to_dict=lambda: {"source_frame_ordinal": 0}),
        observation_ref="obs", output_kind="text", entity_ref="", state="", confidence=None,
        empty=False, spatial_geometry={}, typed_values=evidence)
    samples = tuple(SimpleNamespace(timeline_frame_index=index, sequence_number=index,
        observations=(observation,), issue_codes=()) for index in range(64))
    monkeypatch.setattr(workspace, "read_observation_window", lambda *_args, **_kwargs: samples)
    result = adapter.apply(ActionRequest("cv.sequence.read_observations", {
        "job_id": job, "start_frame": 0, "end_frame": 63}), _spec("read_observations"))
    assert result.status is ActionStatus.APPLIED, result
    payload = result.output_payload
    assert payload["truncated"] and 0 < len(payload["observations"]) < 64
    assert len(canonical_json(payload).encode()) < 131072
    assert all(row["typed_values"] == evidence for row in payload["observations"])
    video.shutdown()
