"""Injected fixtures check admission/output contracts, never execute model code."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from application_test_lab.intro_film.agent_code import contracts as c
from application_test_lab.intro_film.agent_code.evidence import verify_outputs, verify_terminal


def fixture(tmp_path, monkeypatch):
    from ai_agent.chat.contracts import AgentChatResult
    from application_test_lab.intro_film.inputs import PartsInput
    from application_test_lab.recorded_agent_demo.authoring import export_result
    from application_test_lab.recorded_agent_demo.contracts import digest_text
    from application_test_lab.intro_film.agent_recordings.code import publish_code_for_review
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    from application_test_lab.journeys import delegated_workflow_fixture as binding_owner
    originals = tmp_path / "originals"
    originals.mkdir()
    inputs = []
    for number, count in enumerate((6, 6, 5), 1):
        path = originals / f"parts-0{number}.png"
        Image.new("RGB", (7, 5), (number * 20, 42, 100)).save(path)
        inputs.append(PartsInput(path, sha256(path.read_bytes()).hexdigest(), 7, 5, count))
    project_dir = tmp_path / "original-project"
    project_dir.mkdir()
    canonical = project_dir / "project.json"
    canonical.write_bytes(b'{"unit-fixture":true}')
    artifacts = project_dir / "artifacts"
    artifacts.mkdir()
    (artifacts / "unit.png").write_bytes(inputs[0].path.read_bytes())
    context = {"format": "unit-cv-context", "source_sha256": inputs[0].sha256,
        "project_path": str(canonical), "project_id": "unit-project", "project_sha256": c.digest_file(canonical),
        "subject_id": "1", "binding_sha256": "b" * 64}
    native_receipt = {"unit_only": True, "run_report_sha256": "c" * 64}
    source_receipt = {"paths_file": "injected-unit-paths", "source_sha256": [item.sha256 for item in inputs]}
    report = tmp_path / "unit-native-report.json"
    report.write_text(json.dumps({"results": [{"scenario_id": "experimental.intro-film-parts", "evidence": {
        "parts_input_receipt": source_receipt,
        "parts_batch": {"exit_code": 0, "owned_process_stopped": True, "counts": [6, 6, 5]}}}]}))
    source = '\nprint("unexecuted unit source")\n'
    answer = "Fixture answer\n```python\n" + source + "```"
    context_data = json.dumps(context).encode()
    rows = [{"file": "inputs/parts-01.png", "kind": "image", "sha256": inputs[0].sha256,
             "size_bytes": inputs[0].path.stat().st_size},
            {"file": "inputs/cv_context.json", "kind": "cv_context", "sha256": sha256(context_data).hexdigest(),
             "size_bytes": len(context_data)}]
    entry = {"prompt": "Unit prompt", "prompt_sha256": digest_text("Unit prompt"), "inputs": rows}
    result = AgentChatResult(request_id="unit-request", session_id="unit-session", status="completed",
        answer=answer, created_at="2026-10-07T00:00:00Z", metadata={"backend": "codex",
            "connection": "unit-profile", "model_id": "unit-model", "native_thread_id": "unit-thread",
            "native_turn_id": "unit-turn"}, usage={"turn": {"total_tokens": 1, "usage_complete": True}})
    root = tmp_path / "unit-recording"
    export_result(result, recording_id="film-parts-code", entry=entry, output=root, backend="codex")
    (root / "inputs").mkdir()
    (root / rows[0]["file"]).write_bytes(inputs[0].path.read_bytes())
    (root / rows[1]["file"]).write_bytes(context_data)
    review = publish_code_for_review(answer, root)
    monkeypatch.setattr(c, "native_context", lambda *_: (inputs[0].path, context, native_receipt))
    monkeypatch.setattr(c, "load_inputs", lambda *_: (inputs, source_receipt))
    monkeypatch.setattr(ProjectPackageReader, "read", lambda _self, path: SimpleNamespace(ok=True,
        canonical_project_path=str(path), canonical_content_sha256=c.digest_file(path), artifact_root_rel="artifacts"))
    monkeypatch.setattr(binding_owner, "freeze_saved_cv_bindings", lambda path: {
        "project_sha256": c.digest_file(path), "project_id": context["project_id"], "bindings": [
            {"subject_id": "1", "mode": "Contours", "binding_sha256": context["binding_sha256"]}]})
    return root, review["sha256"], report, inputs, context


def package_fixture(tmp_path, monkeypatch):
    root, reviewed, report, inputs, context = fixture(tmp_path, monkeypatch)
    admission = c.admit(root, reviewed, report)
    package = c.materialize(admission, tmp_path / "owned-workspace")
    return package, inputs, context


@pytest.mark.parametrize("reviewed", ["", "b" * 63, "B" * 64, None, "sha256:" + "a" * 64])
def test_missing_or_invalid_review_denies_before_discovery(tmp_path, monkeypatch, reviewed):
    monkeypatch.setattr(c, "load_recording", lambda *_args, **_kwargs: pytest.fail("invalid review reached recording"))
    with pytest.raises(ValueError, match="reviewed_source_sha256"):
        c.admit(tmp_path / "missing", reviewed, tmp_path / "missing-report")


@pytest.mark.parametrize("damage", ["wrong_review", "source", "input", "context", "batch", "duplicate_fence"])
def test_admission_denies_changed_recording_or_unqualified_native_context(tmp_path, monkeypatch, damage):
    root, reviewed, report, inputs, context = fixture(tmp_path, monkeypatch)
    if damage == "wrong_review": reviewed = "0" * 64
    elif damage == "source": (root / "agent-program.py").write_bytes(b"changed")
    elif damage == "input": (root / "inputs/parts-01.png").write_bytes(b"changed")
    elif damage == "context": context["binding_sha256"] = "0" * 64
    elif damage == "batch":
        document = json.loads(report.read_text())
        document["results"][0]["evidence"]["parts_batch"]["counts"] = [6, 6, 6]
        report.write_text(json.dumps(document))
    else:
        reply = c.load_recording("film-parts-code", root=root)
        monkeypatch.setattr(c, "load_recording", lambda *_a, **_k: SimpleNamespace(
            answer=reply.answer + "\n```python\nprint(1)\n```", inputs=reply.inputs))
    with pytest.raises(ValueError):
        c.admit(root, reviewed, report)


def test_exact_source_canonical_binding_and_three_images_copy_unchanged(tmp_path, monkeypatch):
    package, inputs, context = package_fixture(tmp_path, monkeypatch)
    assert not package["output"].exists()  # Actual recorded CLI requires a new output folder.
    assert set(c.inventory(package["images"])) == {item.path.name for item in inputs}
    assert package["project"].read_bytes() == Path(context["project_path"]).read_bytes()
    assert package["script"].read_bytes() == Path(package["proof"]["script_source"]).read_bytes()
    assert c.assert_unchanged(package)["binding_sha256"] == context["binding_sha256"]


def test_cancelled_copy_denies_before_creating_owned_workspace(tmp_path, monkeypatch):
    root, reviewed, report, _, _ = fixture(tmp_path, monkeypatch)
    admitted = c.admit(root, reviewed, report)
    target = tmp_path / "cancelled"
    with pytest.raises(InterruptedError, match="cancelled"):
        c.materialize(admitted, target, should_stop=lambda: True)
    assert not target.exists()


@pytest.mark.parametrize("damage", ["source", "owned_script", "original_image", "owned_image", "extra_image",
    "original_project", "original_artifact", "owned_project", "owned_artifact", "extra_artifact"])
def test_postflight_detects_mutated_sources_inputs_project_and_membership(tmp_path, monkeypatch, damage):
    package, inputs, context = package_fixture(tmp_path, monkeypatch)
    mapping = {"source": Path(package["proof"]["script_source"]), "owned_script": package["script"],
        "original_image": inputs[0].path, "owned_image": package["images"] / inputs[0].path.name,
        "extra_image": package["images"] / "extra.png", "original_project": Path(context["project_path"]),
        "original_artifact": Path(context["project_path"]).parent / "artifacts/unit.png",
        "owned_project": package["project"], "owned_artifact": package["project"].parent / "artifacts/unit.png",
        "extra_artifact": package["project"].parent / "artifacts/extra.png"}
    mapping[damage].write_bytes(b"changed")
    with pytest.raises(ValueError): c.assert_unchanged(package)


def output_fixture(tmp_path, monkeypatch):
    package, inputs, context = package_fixture(tmp_path, monkeypatch)
    package["output"].mkdir()
    csv = package["output"] / "batchcounts.csv"
    csv.write_text("file,count,status\nparts-01.png,6,ok\nparts-02.png,6,ok\nparts-03.png,5,ok\n", encoding="utf-8")
    Image.new("RGB", (80, 60), (43, 56, 78)).save(package["output"] / "contact-sheet.png")
    def evaluate(project, subject, frame):
        assert Path(project) == package["project"] and subject == "1"
        item = next(item for item in inputs if item.path.name == Path(frame).name)
        return SimpleNamespace(to_dict=lambda: {"status": "ok", "method": "Contours", "subject_id": "1",
            "project_sha256": context["project_sha256"], "binding_sha256": context["binding_sha256"],
            "metrics": {"contours_count": item.expected_count}})
    return package, inputs, evaluate


@pytest.mark.parametrize("damage", [None, "count", "status", "order", "duplicate", "header", "extra", "png", "owner"])
def test_csv_png_and_independent_owner_proof(tmp_path, monkeypatch, damage):
    package, inputs, evaluate = output_fixture(tmp_path, monkeypatch)
    csv = package["output"] / "batchcounts.csv"
    text = csv.read_text()
    if damage == "count": text = text.replace("parts-03.png,5", "parts-03.png,6")
    elif damage == "status": text = text.replace(",ok", ",error", 1)
    elif damage == "order": text = text.replace("parts-01.png", "parts-04.png")
    elif damage == "duplicate": text = text.replace("parts-02.png", "parts-01.png")
    elif damage == "header": text = text.replace("file,count,status", "file,status,count")
    elif damage == "extra": text += "parts-04.png,0,ok\n"
    elif damage == "png": (package["output"] / "contact-sheet.png").write_bytes(b"not PNG")
    elif damage == "owner":
        evaluate = lambda *_: SimpleNamespace(to_dict=lambda: {"status": "error"})
    csv.write_text(text, encoding="utf-8")
    if damage is None:
        result = verify_outputs(package, inputs, evaluate=evaluate)
        assert result["counts"] == [6, 6, 5] and result["contact_sheet_size"] == [80, 60]
        assert len(result["independent_owner_observations"]) == 3
    else:
        with pytest.raises((ValueError, OSError)): verify_outputs(package, inputs, evaluate=evaluate)


def terminal_fixture():
    from datetime import datetime, UTC
    from runtime.process_host import ProcessTerminalReceipt, ProcessTerminalState
    from ide_interaction.codegen.runtime_target import _receipt_payload
    typed = ProcessTerminalReceipt(launch_id="unit:run:1", subject_id="unit", subject_revision="rev",
        subject_digest="sha256:" + "a" * 64, state=ProcessTerminalState.COMPLETED, exit_code=0,
        started_at=datetime(2026, 10, 7, tzinfo=UTC), completed_at=datetime(2026, 10, 7, tzinfo=UTC),
        duration_ms=0, stdout_tail="unit summary", stderr_tail="", stdout_total_bytes=12, stderr_total_bytes=0,
        stdout_truncated=False, stderr_truncated=False, containment="windows_job",
        process_tree_cleanup="job_terminated_and_closed")
    # Use the actual FinalCode owner projection, including its removed tails.
    return {"state": {"terminal_state": "completed", "exit_code": 0, "forced_termination": False},
        "receipt": _receipt_payload(typed)["receipt"],
        "output": {"final_code.stdout": {"stream": "stdout", "tail": typed.stdout_tail,
            "total_bytes": typed.stdout_total_bytes, "truncated": typed.stdout_truncated},
            "final_code.stderr": {"stream": "stderr", "tail": typed.stderr_tail,
                "total_bytes": typed.stderr_total_bytes, "truncated": typed.stderr_truncated}}}


@pytest.mark.parametrize("damage", [None, "exit", "receipt_exit", "cleanup", "boolean_cleanup", "containment",
    "cleanup_error", "forced", "receipt_forced", "stop", "protocol", "truncated", "empty", "missing",
    "contract", "duration", "channel", "shape"])
def test_terminal_evidence_cannot_claim_incomplete_success(damage):
    runtime = terminal_fixture()
    if damage == "exit": runtime["state"]["exit_code"] = 1
    elif damage == "receipt_exit": runtime["receipt"]["exit_code"] = 1
    elif damage == "cleanup": runtime["receipt"]["process_tree_cleanup"] = "job_termination_failed"
    elif damage == "boolean_cleanup": runtime["receipt"]["process_tree_cleanup"] = True
    elif damage == "containment": runtime["receipt"]["containment"] = "uncontained"
    elif damage == "cleanup_error": runtime["receipt"]["process_tree_cleanup_error"] = "failed"
    elif damage == "forced": runtime["state"]["forced_termination"] = True
    elif damage == "receipt_forced": runtime["receipt"]["forced_termination"] = True
    elif damage == "stop": runtime["receipt"]["stop_requested"] = True
    elif damage == "protocol": runtime["receipt"]["protocol_error"] = "bad protocol"
    elif damage == "truncated": runtime["output"]["final_code.stdout"]["truncated"] = True
    elif damage == "empty": runtime["output"]["final_code.stdout"]["tail"] = ""
    elif damage == "missing": runtime["output"].pop("final_code.stderr")
    elif damage == "contract": runtime["receipt"]["contract_version"] = "unknown"
    elif damage == "duration": runtime["receipt"]["duration_ms"] = -1
    elif damage == "channel": runtime["output"]["final_code.stderr"]["total_bytes"] = 1
    elif damage == "shape": runtime["receipt"].pop("containment")
    if damage is None:
        result = verify_terminal(runtime)
        assert result["exit_code"] == 0 and result["owner_receipt_validated"]
        assert result["process_tree_cleanup"] == "job_terminated_and_closed"
    else:
        with pytest.raises(ValueError): verify_terminal(runtime)


def test_owned_linux_session_requires_observed_empty_session():
    runtime = terminal_fixture()
    runtime["receipt"].update(containment="linux_owned_session", process_tree_cleanup="session_empty")
    assert verify_terminal(runtime)["process_tree_cleanup"] == "session_empty"
    runtime["receipt"]["process_tree_cleanup"] = "process_group_kill_sent"
    with pytest.raises(ValueError): verify_terminal(runtime)


def test_definition_requires_review_without_dispatching_models():
    from application_test_lab.intro_film.agent_code import definition, SCENARIO_ID
    defined = definition()
    defaults = {row.name: row.default for row in defined.parameters}
    assert defined.scenario_id == SCENARIO_ID and not defined.default_selected
    assert defaults["reviewed_source_sha256"] == defaults["recording_directory"] == defaults["native_run_report"] == ""


@pytest.mark.parametrize("surface", ["csv", "photo"])
def test_changed_output_is_denied_before_editor_or_capture(tmp_path, monkeypatch, surface):
    from application_test_lab.intro_film.agent_code.navigation import FilmAgentCodeNavigation
    package, inputs, evaluate = output_fixture(tmp_path, monkeypatch)
    nav = object.__new__(FilmAgentCodeNavigation)
    nav.package = package
    nav.outputs = verify_outputs(package, inputs, evaluate=evaluate)
    changed = nav.outputs["csv_path" if surface == "csv" else "annotated_path"]
    Path(changed).write_bytes(b"changed after verification")
    with pytest.raises(ValueError, match="changed after independent verification"):
        next(getattr(nav, surface)())


def test_runtime_denied_before_preflight_until_exact_monaco_source_shown(monkeypatch):
    from application_test_lab.intro_film.agent_code.navigation import FilmAgentCodeNavigation
    from application_test_lab.journeys.base import PrerequisiteUnavailable
    from application_test_lab.journeys import explorer_items_runtime
    nav = object.__new__(FilmAgentCodeNavigation)
    nav.source_shown = False
    monkeypatch.setattr(explorer_items_runtime, "prepare_cv_runtime", lambda *_: pytest.fail("input not admitted"))
    with pytest.raises(PrerequisiteUnavailable, match="Monaco"):
        next(nav.runtime())


def test_runtime_keeps_recording_host_visible_during_preflight_and_close(tmp_path, monkeypatch):
    from application_test_lab.intro_film.agent_code import navigation as n
    from application_test_lab.journeys import explorer_items_runtime, generated_code_runtime
    events = []
    class Window:
        def __init__(self, name, visible=True): self.name, self.visible = name, visible
        def hide(self):
            assert ex.host is selector  # Host has moved before hide's own events.
            events.append(("hide", self.name))
            self.visible = False
        def showMaximized(self):
            events.append(("show", self.name))
            self.visible = True
        def close(self):
            assert ex.host is selector
            events.append(("close", self.name))
            self.visible = False
    selector, code, runtime = Window("selector"), Window("code"), Window("runtime", False)
    ex = SimpleNamespace(host=code, selector=selector, output=tmp_path, final_evidence={})
    def bind(host):
        assert host.visible
        events.append(("bind", host.name))
        ex.host = host
    ex.set_host = bind
    def point(_button):
        yield "point"
    ex.presentation = SimpleNamespace(point=point)
    script = tmp_path / "unexecuted-unit.py"
    script.write_text("unit only")
    code.codegen_widget = SimpleNamespace(editor_session_controller=SimpleNamespace(host=SimpleNamespace(
        snapshot=lambda: SimpleNamespace(current_text=script.read_text()))))
    nav = object.__new__(n.FilmAgentCodeNavigation)
    nav.ex, nav.window, nav.source_shown = ex, code, True
    nav.package = {"script": script, "project": tmp_path / "unit.json", "subject_id": "1",
        "images": tmp_path / "images", "output": tmp_path / "results", "script_sha256": "a" * 64}
    nav.admission = {"context": {"project_id": "unit", "project_sha256": "b" * 64}, "inputs": []}
    nav.revalidate = lambda: {"status": "unchanged"}
    def worker(_ex, callback, **_kwargs):
        yield "worker"
        return callback()
    def preflight(_ex): yield "cv-preflight"
    def run(_ex, _script, **kwargs):
        # The real shared helper yields its preflight before on_ready.
        assert ex.host is selector
        yield "final-code-preflight"
        session = SimpleNamespace(window=runtime)
        runtime.start_button = object()
        yield from kwargs["on_ready"](session)
        yield "running"
        kwargs["on_close"](session)
        runtime.close()
        yield "cleanup"
        return {}
    monkeypatch.setattr(n, "worker", worker)
    monkeypatch.setattr(explorer_items_runtime, "prepare_cv_runtime", preflight)
    monkeypatch.setattr(generated_code_runtime, "run_generated_code", run)
    monkeypatch.setattr(n, "verify_terminal", lambda _: {})
    monkeypatch.setattr(n, "verify_outputs", lambda *_: {})
    for _yielded in nav.runtime():
        assert ex.host.visible  # TourRecording may sample at every yield.
    assert events.index(("bind", "selector")) < events.index(("hide", "code"))
    assert events.index(("show", "runtime")) < events.index(("bind", "runtime"))
    assert events[-2:] == [("bind", "selector"), ("close", "runtime")]


def test_photo_rebinds_before_shared_capture_hides_editor(tmp_path, monkeypatch):
    from application_test_lab.intro_film.agent_code.navigation import FilmAgentCodeNavigation
    from application_test_lab.applied_code_demo.navigation import AppliedCodeNavigation
    package, inputs, evaluate = output_fixture(tmp_path, monkeypatch)
    events = []
    nav = object.__new__(FilmAgentCodeNavigation)
    nav.package = package
    nav.outputs = verify_outputs(package, inputs, evaluate=evaluate)
    nav.ex = SimpleNamespace(selector="visible selector", set_host=lambda host: events.append(("bind", host)))
    def shared_photo(_nav):
        assert events == [("bind", "visible selector")]
        events.append(("hide", "code"))
        yield "capture"
        return []
    monkeypatch.setattr(AppliedCodeNavigation, "photo", shared_photo)
    assert list(nav.photo()) == ["capture"]
