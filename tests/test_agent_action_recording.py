"""Agent/MCP route to recordings: start, end, read the steps, put on the timeline, trim and describe."""

import shutil
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters import action_recording as tools
from ai_agent.contracts import ActionRequest, ActionStatus
from tests.test_agent_capture_timeline_commands import _agent, timeline  # noqa: F401
from tests.test_capture_source_settings import isolated_capture_settings_runtime  # noqa: F401
from tests.test_folder_recordings import _done, owner, recorder  # noqa: F401
from tests.test_recording_clip import capture, recording  # noqa: F401


@pytest.fixture
def call(owner, tmp_path):  # noqa: F811
    timeline_commands = _agent(owner._capture, tmp_path).action_router.adapters["capture"]
    window = SimpleNamespace(action_recording_workspace=SimpleNamespace(recordings=owner),
                             screen_capture_widget=timeline_commands.capture_widget)
    router = AgentActionRouter(registry=build_default_action_registry(), adapters={
        tools.ADAPTER_KEY: tools.ActionRecordingAgentAdapter(window), "capture": timeline_commands})

    def run(kind, **payload):
        preview = router.preview(ActionRequest(kind=kind, input_payload=payload))
        if preview.status != ActionStatus.PREVIEW:
            return preview
        return router.apply(ActionRequest(kind=kind, input_payload=payload, confirmed=True,
                                          preview_token=preview.preview_token))
    return run


def test_the_contracts_are_registered_and_take_no_free_command():
    registry = build_default_action_registry()
    specs = {spec.kind: registry.get(spec.kind) for spec in tools.action_recording_specs()}
    for kind, spec in specs.items():
        Draft202012Validator.check_schema(spec.input_schema)
        assert spec.permission_required == (kind not in {tools.STATUS, tools.STEPS}), kind
    start = Draft202012Validator(specs[tools.START].input_schema)
    window = {"process": "game"}
    assert start.is_valid({"window": window}) and start.is_valid(
        {"window": window, "machine": {"kind": "ssh", "name": "pc"}, "add_to_timeline": True, "notice_seconds": 0})
    for machine in ({"kind": "command", "command": ["cmd", "/c", "x"]}, {"kind": "ssh", "name": "-oProxyCommand=x"},
                    {"kind": "ssh", "name": "pc", "python": "x.exe"}, {"kind": "ssh"}):
        assert not start.is_valid({"window": window, "machine": machine}), machine
    assert not start.is_valid({"window": {}})
    add = Draft202012Validator(specs[tools.ADD].input_schema)
    assert add.is_valid({"folder": "D:/x"}) and not add.is_valid({"folder": "D:/x", "frame_gap": 0})
    assert add.is_valid({"recording": "1"}) and not add.is_valid({"label": "x"})
    assert not add.is_valid({"folder": "D:/x", "recording": "1"})
    for kind in ("capture.remove_frames", "capture.edit_clip_text"):
        Draft202012Validator.check_schema(registry.get(kind).input_schema)


def test_an_agent_records_adds_trims_and_describes(call, owner, recorder, qtbot):  # noqa: F811
    def result(answer):
        assert answer.status == ActionStatus.APPLIED, answer
        job = _done(qtbot, owner, answer.output_payload)
        seen = call(tools.STATUS, job_id=job["job_id"]).output_payload
        assert (seen["job_id"], seen["state"]) == (job["job_id"], job["state"])
        return seen

    windows = result(call(tools.WINDOWS, machine={"kind": "ssh", "name": "pc-1"}))["result"]["windows"]
    assert windows[0]["process"] == "game.exe"
    started = result(call(tools.START, machine={"kind": "ssh", "name": "pc-1"}, window={"process": "game.exe"},
                          description="Mark the button"))["result"]
    assert call(tools.STATUS).output_payload["recordings"][0]["id"] == started["id"]
    # Paths are hidden from the model, so a recording is named by its id.
    assert call(tools.ADD, recording="nothing").error_code == "agent.capture.no_recording"
    early = result(call(tools.ADD, recording=started["id"]))
    assert (early["state"], early["error_code"]) == ("failed", "recording_running")
    assert result(call(tools.CONTROL, operation="snapshot"))["result"]["frames"] == 2
    assert call(tools.CONTROL, operation="describe").status == ActionStatus.BLOCKED
    assert result(call(tools.CONTROL, operation="stop"))["result"]["state"] == "finished"

    before = call(tools.STATUS).output_payload["timeline"]
    stale = call(tools.ADD, folder=started["folder"], frame_gap=1, expected_revision="0" * 64)
    assert stale.error_code == "agent.capture.stale_capture_source"
    added = result(call(tools.ADD, recording=started["id"], label="Login", frame_gap=1,
                        expected_revision=before["revision"]))["result"]
    after = call(tools.STATUS).output_payload["timeline"]
    clip = next(row for row in after["clips"] if row["clip_id"] == added["clip_id"])
    assert (clip["label"], clip["description"], clip["start_frame"], clip["end_frame"]) == (
        "Login", "Mark the button", 1, 5)

    page = call(tools.STEPS, clip_id=clip["clip_id"], limit=2).output_payload
    assert page["step_count"] == 4 and page["next_offset"] == 2 and len(page["steps"]) == 2
    # One revision serves every command of the timeline.
    for kind, changes in (("capture.edit_clip_text", {"clip_id": clip["clip_id"], "description": "Done"}),
                          ("capture.remove_frames", {"frame_indices": [2, 3]})):
        revision = call(tools.STATUS).output_payload["timeline"]["revision"]
        changed = call(kind, expected_revision=revision, **changes)
        assert changed.status == ActionStatus.APPLIED, changed
    clip, = (row for row in call(tools.STATUS).output_payload["timeline"]["clips"] if row["clip_id"] == clip["clip_id"])
    assert (clip["description"], clip["start_frame"], clip["end_frame"]) == ("Done", 1, 3)
    steps = [step for offset in (0, 2) for step in
             call(tools.STEPS, clip_id=clip["clip_id"], offset=offset, limit=2).output_payload["steps"]]
    click = next(step for step in steps if step["type"] == "mouse_click")
    assert [frame["frame_index"] for frame in click["frames"]] == [None, 2, 3]
    assert call(tools.STEPS, clip_id="nothing").error_code == "agent.capture.clip_missing"


def test_a_recording_of_an_earlier_run_is_added_by_its_name(call, owner, recording, tmp_path, qtbot):  # noqa: F811
    folder = tmp_path / "records"
    for name in ("actions_1", "actions_2", "other"):
        shutil.copytree(recording, folder / name)
    (folder / "actions_3").mkdir()  # being written, or not a recording at all
    owner._capture.model.capture_settings.update_action_sequence_settings(folder_path=str(folder))
    saved = call(tools.STATUS).output_payload["saved_recordings"]
    assert [row["id"] for row in saved] == ["actions_2", "actions_1"]
    assert (saved[1]["description"], saved[1]["window"]["title"]) == ("Mark the button", "Program")
    job = _done(qtbot, owner, call(tools.ADD, recording="actions_1").output_payload)
    assert job["state"] == "completed" and job["result"]["clip_id"], job


def test_starting_belongs_to_the_mode_and_stopping_does_not(call, owner, recorder, qtbot):  # noqa: F811
    _done(qtbot, owner, call(tools.START, window={"process": "game"}).output_payload)
    owner.state.allowed = False
    assert call(tools.START, window={"process": "game"}).status != ActionStatus.APPLIED
    assert call(tools.STATUS).output_payload["blocker"] == "mode_not_allowed"
    assert _done(qtbot, owner, call(tools.CONTROL, operation="stop").output_payload)["state"] == "completed"
