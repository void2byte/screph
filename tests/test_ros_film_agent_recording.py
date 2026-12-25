"""A recorded provider reply must never restore authority or call a live model."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse, LLMUsage
from application_test_lab.ros_film.agent_recording_runtime import (
    AgentRecordingRuntime, EphemeralBindings,
)


def request(tmp_path, identity="original", **changes):
    image = tmp_path / "input.png"
    if not image.exists():
        image.write_bytes(b"immutable original image")
    return LLMInvokeRequest(profile_id="selected", model_id="selected-model", feature="agent",
        system_prompt="Actual tool catalog", image_path=str(image),
        user_prompt=json.dumps({"task_context": {"request_id": identity, "task": "Find plates"},
                                "tool_conversation": []}), **changes)


def bindings(request):
    payload = json.loads(request.user_prompt)
    value = EphemeralBindings()
    value.bind("/task_context/request_id", "turn.request_id", payload["task_context"]["request_id"])
    return value


@pytest.mark.parametrize("change", [None, "metadata", "guidance", "foreign_ref"])
def test_real_skill_turn_refs_are_projected_only_in_owned_final_catalog(tmp_path, change):
    from runtime.agent_skills.models import SkillEntry
    from runtime.agent_skills.turn import SkillTurn

    entry = SkillEntry(name="CV example", description="Authored skill guidance",
        path=str(tmp_path / "SKILL.md"), scope="project", enabled=True, version="1")

    def turn(value):
        library = SimpleNamespace(_check_cancelled=lambda stop: None,
            _scope_identity=lambda: "scope", _catalog=lambda *args: ([value], None, None, None))
        return SkillTurn(library, [value], "", (), None, "scope")

    original_turn = turn(entry)
    original = replace(request(tmp_path), system_prompt="Strict tool instructions\n" + original_turn.prompt_catalog())
    reply = LLMInvokeResponse(text='{"type":"tool","tool":"cv.roi.describe","arguments":"{}","answer":""}',
                              profile_id=original.profile_id, model=original.model_id)
    recorder = AgentRecordingRuntime(tmp_path / "skills", mode="record", binding={},
        bindings_for_request=bindings, delegate=SimpleNamespace(invoke=lambda req: reply))
    recorder.skill_turn = original_turn
    recorder.invoke(original)
    proof = recorder.finish(native_result={}, owner_receipt={"accepted": True})
    archived = (recorder.directory / "call-01.json").read_bytes()
    assert json.loads(archived)["request"]["system_prompt"] == original.system_prompt

    fresh_turn = turn(replace(entry, description="Changed guidance") if change == "metadata" else entry)
    fresh_system = "Strict tool instructions\n" + fresh_turn.prompt_catalog()
    assert fresh_system != original.system_prompt
    if change == "guidance":
        fresh_system = fresh_system.replace("instructions, not additional", "instructions AND additional")
    if change == "foreign_ref":
        fresh_system = "Strict tool instructions\n" + original_turn.prompt_catalog()
    replay = AgentRecordingRuntime(recorder.directory, mode="replay", binding={},
        bindings_for_request=bindings, manifest_sha256=proof["manifest_sha256"])
    replay.skill_turn = fresh_turn
    current = replace(request(tmp_path, "new"), system_prompt=fresh_system)
    if change is None:
        assert replay.invoke(current).text == reply.text
        assert replay.live_calls == 0
    else:
        with pytest.raises(ValueError, match="differs"):
            replay.invoke(current)
    assert (recorder.directory / "call-01.json").read_bytes() == archived
    original_turn.close()
    fresh_turn.close()


def captured(tmp_path):
    calls = []
    def invoke(req):
        calls.append(req)
        return LLMInvokeResponse(text='{"type":"tool","tool":"cv.roi.describe","arguments":"{}","answer":""}',
            profile_id=req.profile_id, model=req.model_id, usage=LLMUsage(total_tokens=17), request_id="provider-original")
    runtime = AgentRecordingRuntime(tmp_path / "cassette", mode="record", binding={"roi": [1, 2, 3, 4]},
        bindings_for_request=bindings, delegate=SimpleNamespace(invoke=invoke))
    original = request(tmp_path)
    response = runtime.invoke(original)
    proof = runtime.finish(native_result={"status": "awaiting_confirmation"},
                           owner_receipt={"accepted": True, "job_id": "original-owner-job"})
    assert calls[0].retry_count == 0
    return runtime.directory, original, response, proof


def test_replay_uses_exact_response_and_fresh_receipt_without_live_delegate(tmp_path):
    directory, original, response, proof = captured(tmp_path)
    def forbidden(*args):
        pytest.fail("Replay called a live model")
    replay = AgentRecordingRuntime(directory, mode="replay", binding={"roi": [1, 2, 3, 4]},
        bindings_for_request=bindings, manifest_sha256=proof["manifest_sha256"],
        delegate=SimpleNamespace(invoke=forbidden))
    streamed = []
    result = replay.invoke(replace(request(tmp_path, "new-owner-turn"), on_stream_delta=streamed.append))
    assert result.text == response.text and streamed == [response.text]
    assert result.usage.total_tokens == 0 and result.request_id is None
    assert not result.image_sent and replay.delegate is None
    receipt = {"accepted": True, "job_id": "fresh-owner-job"}
    actual = replay.finish(native_result={"status": "awaiting_confirmation"}, owner_receipt=receipt)
    assert actual["model_invocations"] == 0 and actual["fresh_owner_receipt"] == receipt
    assert actual["historical_authority_restored"] is False


@pytest.mark.parametrize("change", ["pixels", "goal", "tools", "route", "unbound_identity"])
def test_replay_rejects_changed_inputs_without_fallback(tmp_path, change):
    directory, original, _, proof = captured(tmp_path)
    replay = AgentRecordingRuntime(directory, mode="replay", binding={"roi": [1, 2, 3, 4]},
        bindings_for_request=bindings, manifest_sha256=proof["manifest_sha256"])
    value = request(tmp_path, "fresh")
    if change == "pixels":
        (tmp_path / "input.png").write_bytes(b"different image")
    elif change == "goal":
        value = replace(value, user_prompt=value.user_prompt.replace("Find plates", "Find washers"))
    elif change == "tools":
        value = replace(value, system_prompt="Different tools")
    elif change == "route":
        value = replace(value, model_id="another-model")
    else:
        payload = json.loads(value.user_prompt)
        payload["task_context"]["source_revision"] = 999
        value = replace(value, user_prompt=json.dumps(payload))
    with pytest.raises(ValueError, match="differs"):
        replay.invoke(value)
    with pytest.raises(ValueError, match="budget exhausted"):
        replay.invoke(original)
    with pytest.raises(ValueError, match="complete fresh owner receipt"):
        replay.finish(native_result={}, owner_receipt={"accepted": True})


def test_bindings_are_path_specific_and_require_current_owner_value():
    binding = EphemeralBindings()
    binding.bind("/identity", "roi.element", "old")
    assert binding.project({"identity": "old", "user_text": "old"}) == {
        "identity": {"recording_ephemeral": "roi.element"}, "user_text": "old"}
    with pytest.raises(ValueError, match="current owner"):
        binding.project({"identity": "changed"})


def test_cassette_integrity_and_invoke_limit(tmp_path):
    directory, original, _, proof = captured(tmp_path)
    call = directory / "call-01.json"
    call.write_bytes(call.read_bytes() + b" ")
    with pytest.raises(ValueError, match="call integrity"):
        AgentRecordingRuntime(directory, mode="replay", binding={"roi": [1, 2, 3, 4]},
            bindings_for_request=bindings, manifest_sha256=proof["manifest_sha256"])
    count = []
    runtime = AgentRecordingRuntime(tmp_path / "budget", mode="record", binding={}, bindings_for_request=bindings,
        delegate=SimpleNamespace(invoke=lambda req: count.append(req) or LLMInvokeResponse(
            text="actual response", profile_id=req.profile_id, model=req.model_id)))
    for _ in range(5):
        runtime.invoke(original)
    with pytest.raises(ValueError, match="budget exhausted"):
        runtime.invoke(original)
    assert len(count) == 5 and not (runtime.directory / "recording.json").exists()


def test_recover_retains_single_real_response_after_owner_failure(tmp_path):
    calls = []
    runtime = AgentRecordingRuntime(tmp_path / "captured", mode="record", binding={}, bindings_for_request=bindings,
        delegate=SimpleNamespace(invoke=lambda req: calls.append(req) or LLMInvokeResponse(
            text='{"type":"answer","answer":"Actual original answer"}', profile_id=req.profile_id, model=req.model_id)))
    original = request(tmp_path)
    runtime.invoke(original)
    from hashlib import sha256
    capture_hash = sha256((runtime.directory / "capture.json").read_bytes()).hexdigest()
    recovery = AgentRecordingRuntime(runtime.directory, mode="recover", binding={}, bindings_for_request=bindings,
                                     manifest_sha256=capture_hash)
    assert recovery.invoke(request(tmp_path, "new-turn")).text == '{"type":"answer","answer":"Actual original answer"}'
    evidence = recovery.finish(native_result={"status": "completed"}, owner_receipt={"fresh": True})
    assert evidence["model_invocations"] == 0 and len(calls) == 1
    assert json.loads((runtime.directory / "recording.json").read_bytes())["origin_model_invocations"] == 1


def test_resume_checks_immutable_paid_prefix_before_two_new_calls(tmp_path, monkeypatch):
    from hashlib import sha256
    original_calls, new_calls = [], []
    def boundary(calls):
        def invoke(req):
            calls.append(req)
            return LLMInvokeResponse(text=json.dumps({"actual_call": len(calls)}),
                profile_id=req.profile_id, model=req.model_id, usage=LLMUsage(3, 2, 5))
        return SimpleNamespace(invoke=invoke)
    source = tmp_path / "paid-prefix"
    recording = AgentRecordingRuntime(source, mode="record", binding={},
        bindings_for_request=bindings, delegate=boundary(original_calls))
    for _ in range(3):
        recording.invoke(request(tmp_path, "first-owner"))
    original_files = {path.name: path.read_bytes() for path in source.iterdir()}
    capture_sha = sha256(original_files["capture.json"]).hexdigest()
    monkeypatch.setenv("SCREPH_ROS_FILM_EXPERIMENTS", "1")
    from experiments.ros_film.prepare_auto_tune_recording import build_plan
    plan = build_plan(tmp_path / "inputs.json", tmp_path / "continued",
                      resume_prefix=source, manifest_sha256=capture_sha)
    assert plan.model_limits.requests == 2
    assert next(iter(plan.parameters.values()))["auto_tune_resume_prefix_directory"] == str(source)
    resumed = AgentRecordingRuntime(tmp_path / "continued", mode="resume", binding={},
        bindings_for_request=bindings, delegate=boundary(new_calls),
        prefix_directory=source, manifest_sha256=capture_sha)
    for _ in range(3):
        resumed.invoke(request(tmp_path, "fresh-owner"))
    assert new_calls == []
    for _ in range(2):
        resumed.invoke(request(tmp_path, "fresh-owner"))
    proof = resumed.finish(native_result={"status": "completed"}, owner_receipt={"job": "fresh-owner"})
    assert proof["model_invocations"] == 2 and proof["origin_model_invocations"] == 5
    assert proof["transport_responses"] == 5 and proof["resumed_from"]["manifest_sha256"] == capture_sha
    assert {path.name: path.read_bytes() for path in source.iterdir()} == original_files
    for index in range(1, 4):
        assert (resumed.directory / f"call-{index:02d}.json").read_bytes() == original_files[f"call-{index:02d}.json"]
    offline = AgentRecordingRuntime(resumed.directory, mode="replay", binding={},
        bindings_for_request=bindings, manifest_sha256=proof["manifest_sha256"],
        delegate=SimpleNamespace(invoke=lambda req: pytest.fail("live offline call")))
    for _ in range(5):
        offline.invoke(request(tmp_path, "third-owner"))
    assert offline.finish(native_result={"status": "completed"}, owner_receipt={"job": "third"})["model_invocations"] == 0
    assert len(original_calls) == 3 and len(new_calls) == 2
    denied_calls = []
    denied = AgentRecordingRuntime(tmp_path / "denied-prefix", mode="resume", binding={},
        bindings_for_request=bindings, delegate=boundary(denied_calls),
        prefix_directory=source, manifest_sha256=capture_sha)
    changed = replace(request(tmp_path, "new"), system_prompt="changed tool catalog")
    with pytest.raises(ValueError, match="differs"):
        denied.invoke(changed)
    with pytest.raises(ValueError, match="budget exhausted"):
        denied.invoke(request(tmp_path, "new"))
    assert denied_calls == []
    with pytest.raises(ValueError, match="overwrite"):
        AgentRecordingRuntime(source, mode="resume", binding={}, bindings_for_request=bindings,
            delegate=boundary([]), prefix_directory=source, manifest_sha256=capture_sha)
    def interrupted(req):
        raise RuntimeError("provider stopped after dispatch")
    failed = AgentRecordingRuntime(tmp_path / "interrupted-resume", mode="resume", binding={},
        bindings_for_request=bindings, delegate=SimpleNamespace(invoke=interrupted),
        prefix_directory=source, manifest_sha256=capture_sha)
    for _ in range(3):
        failed.invoke(request(tmp_path, "fresh"))
    with pytest.raises(RuntimeError, match="after dispatch"):
        failed.invoke(request(tmp_path, "fresh"))
    failed_capture = (failed.directory / "capture.json").read_bytes()
    assert json.loads(failed_capture)["origin_model_invocations"] == 4
    with pytest.raises(ValueError, match="remaining bounded"):
        AgentRecordingRuntime(tmp_path / "forbidden-retry", mode="resume", binding={},
            bindings_for_request=bindings, delegate=boundary([]), prefix_directory=failed.directory,
            manifest_sha256=sha256(failed_capture).hexdigest())


def test_preparation_and_authoring_plans_have_bounded_model_admission(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_ROS_FILM_EXPERIMENTS", "1")
    from experiments.ros_film.prepare_auto_tune_recording import build_plan
    plan = build_plan(tmp_path / "inputs.json", tmp_path / "new-cassette", prepare_only=True)
    assert plan.model_limits.requests == 5
    assert next(iter(plan.parameters.values()))["auto_tune_prepare_only"] is True


def test_background_navigation_gate_cancels_before_delivering_response(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from llm.core.errors import LLMCancelledError
    from application_test_lab.ros_film.background_qualification import _GatedReplay
    delivered = []
    runtime = SimpleNamespace(mode="replay", delegate=None, cancel=Event(),
                              invoke=lambda req: delivered.append(req))
    gate = _GatedReplay(runtime)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(gate.invoke, request(tmp_path))
        assert gate.entered.wait(1)
        runtime.cancel.set()
        with pytest.raises(LLMCancelledError):
            future.result(timeout=1)
    assert delivered == []


from tests.test_ai_agent_roi_chat import host, Target
from tests.test_ai_agent_request_execution import provider


def test_standard_chat_record_replay_describe_propose_apply_status_with_fresh_authority(
        host, provider, qtbot, tmp_path, monkeypatch):
    """Real request builder, tool loop, preview registry, task state and continuation.

    Only the provider and CV worker are doubles. No historical action/receipt is
    submitted to the current runtime and the second provider is forbidden.
    """
    from copy import deepcopy
    from uuid import uuid4
    from PySide6.QtCore import QObject, Signal, QTimer
    from application_test_lab.ros_film.agent_recording_session import AgentRecordingSession
    from application_test_lab.ros_film.auto_tune_recording import USER_GOAL
    from screen_selector.cv.auto_tune.background_contracts import BackgroundCVReceipt
    from llm.ui.role_model_selector import RoleLlmModelSelector
    monkeypatch.setattr(RoleLlmModelSelector, "_available_rows", lambda *args: [])
    parent, settings, opener = host

    class Events(QObject):
        completed = Signal(object)
        job_finished = Signal(object, object)

    events = Events(parent)
    parent.cv_execution_scheduler = events
    panel = SimpleNamespace(mw=parent, background_auto_tune=events)

    class NativeTarget(Target):
        def __init__(self, label):
            super().__init__(label)
            self.image[:] = 41
            self.identity.update(project_key="project-" + label, source_ref="source-" + label,
                                 source_revision=3, roi=[1, 2, 12, 8])
            self._frozen = SimpleNamespace(mode="no_processing", params_json="{}", schemas={"Contours": ()})
            self.image_series = []
            self.receipt = None
        @property
        def busy(self):
            return any(value not in {"completed", "cancelled"} for value in self.jobs.values())
        def begin_turn(self):
            key = uuid4().hex
            self.jobs[key] = "awaiting_description"
            return key
        def describe(self, key, method=None):
            operations = ([{"method": "Contours", "parameter_count": 0}] if method is None
                          else [{"method": method, "parameters": []}])
            return {"job_id": key, "target": self.identity, "operations": operations,
                    "mode": "no_processing", "current_params": {}}
        def prepare(self, key, method, params):
            token = uuid4().hex
            self.previews[token] = key
            self.request = SimpleNamespace(mode=method, params_json=json.dumps(params),
                roi_rect=tuple(self.identity["roi"]), image=self.image.copy(), force_save=True,
                live_preview=False, execution_recipe_hash="a" * 64)
            return token, {"job_id": key, "method": method, "params": params,
                           "target": self.identity, "execution_recipe_hash": "a" * 64}
        def status(self, key):
            return {**super().status(key), "message": "", "receipt":
                    None if self.receipt is None else self.receipt.__dict__ if hasattr(self.receipt, "__dict__")
                    else __import__("dataclasses").asdict(self.receipt)}
        def apply(self, token):
            key = self.previews.pop(token)
            self.jobs[key] = "processing"
            self.applied.append(token)
            def complete():
                run = uuid4().hex
                self.receipt = BackgroundCVReceipt(key, self.identity["element_id"],
                    self.identity["element_uuid"], True, "", "a" * 64, run, "owned/" + run)
                self.image_series.append(SimpleNamespace(cv_run_id=run))
                self.jobs[key] = "completed"
                events.job_finished.emit(SimpleNamespace(owner_id="background-roi:" + key),
                    SimpleNamespace(ok=True, value=SimpleNamespace(request=self.request,
                        frame=SimpleNamespace(contours=[]))))
                events.completed.emit(self.receipt)
            QTimer.singleShot(20, complete)
            return self.status(key)

    directory = tmp_path / "native-cassette"
    original_calls = []
    first_job = []
    def real_boundary_double(invoke):
        original_calls.append(invoke)
        prompt = json.loads(invoke.user_prompt)
        phase = len(original_calls)
        if phase == 1:
            tool, args = "cv.roi.describe", {}
        elif phase == 2:
            first_job.append(prompt["tool_conversation"][-1]["result"]["output"]["job_id"])
            tool, args = "cv.roi.describe", {"method": "Contours"}
        elif phase == 3:
            assert prompt["tool_conversation"][-1]["result"]["output"]["operations"][0]["method"] == "Contours"
            tool, args = "cv.roi.propose", {"method": "Contours", "params": {}}
        elif phase == 4:
            tool, args = "cv.roi.status", {"job_id": first_job[0]}
        else:
            assert prompt["tool_conversation"][-1]["result"]["output"]["receipt"]["accepted"]
            tool, args = "", {}
        return LLMInvokeResponse(text=json.dumps({"type": "tool" if tool else "answer",
            "tool": tool, "arguments": json.dumps(args), "answer": "Готово." if not tool else ""}),
            profile_id=invoke.profile_id, model=invoke.model_id, usage=LLMUsage(3, 2, 5))

    evidence = []
    targets = []
    for index, mode in enumerate(("record", "replay")):
        target = NativeTarget("fresh-" + str(index))
        targets.append(target)
        parent.selection_manager = SimpleNamespace(get_element_by_id=lambda key: target)
        window = opener(target)
        window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
        monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
        provider[0].invoke = real_boundary_double if mode == "record" else lambda req: pytest.fail("Live replay call")
        session = AgentRecordingSession(window, panel, directory, mode=mode,
            manifest_sha256=None if not evidence else evidence[0]["manifest_sha256"]).install()
        try:
            window.submit_task_text(USER_GOAL)
            qtbot.waitUntil(lambda: bool(session.results) and not window.is_chat_busy(), timeout=15000)
            assert window._task_state.phase == "awaiting_confirmation", [r.as_dict() for r in session.results]
            from ai_agent.ui.action_card import AgentActionRecordCard
            cards = [card for card in window.findChildren(AgentActionRecordCard)
                     if card.record().get("action_kind") == "cv.roi.propose" and card.apply_btn.isEnabled()]
            assert len(cards) == 1
            cards[0].apply_btn.click()
            qtbot.waitUntil(lambda: bool(session.results) and session.cleanup_ready(), timeout=15000)
            assert window._task_state.phase == "completed", [r.as_dict() for r in session.results]
            evidence.append(session.finish())
            projection = session.projection
            invoke = original_calls[-1]
            native_payload = {"task_context": deepcopy(projection.expected), "tool_conversation": []}
            native_payload["task_context"]["unknown_authority"] = "must not disappear"
            with pytest.raises(ValueError, match="Unknown.*context root"):
                projection.project(native_payload)
            with pytest.raises(ValueError, match="Unsupported model tool"):
                projection.describe_response(json.dumps({"type": "tool", "tool": "cv.roi.cancel",
                    "arguments": json.dumps({"job_id": projection.job_id})}))
            with pytest.raises(ValueError, match="one admitted operation"):
                projection.describe_response(json.dumps({"type": "tool", "tool": "cv.roi.describe",
                    "arguments": json.dumps({"method": "unknown-operation"})}))
            wrong = deepcopy(projection.receipt)
            wrong["accepted"] = False
            with pytest.raises(ValueError, match="Foreign or changed"):
                projection._receipt(wrong)
        finally:
            if not session.cleanup_ready():
                session.request_close()
                qtbot.waitUntil(session.cleanup_ready, timeout=10000)
            session.close()
            window.close()
    assert len(original_calls) == 5
    assert evidence[1]["model_invocations"] == 0
    assert targets[0].receipt.request_id != targets[1].receipt.request_id
    assert targets[0].applied != targets[1].applied
    assert targets[0].receipt.run_id != targets[1].receipt.run_id
    binding = evidence[1]["response_rebindings"]
    assert len(binding) == 1 and binding[0]["recorded_job_id"] == first_job[0]
    assert binding[0]["current_job_id"] == targets[1].receipt.request_id
    archived = json.loads((directory / "call-04.json").read_text(encoding="utf-8"))
    assert json.loads(json.loads(archived["response"]["text"])["arguments"])["job_id"] == first_job[0]
