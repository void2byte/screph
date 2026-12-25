"""Execute agent-owned application bytes; never implement its detector or GUI."""
from hashlib import sha256
import json
from pathlib import Path

from application_test_lab.journeys.generated_code_runtime import run_generated_code


def verify_camera(ex):
    """Universal optical workflow: no generated CNC application or authorship input."""
    from . import CAMERA_DEMO_ID
    from .calibration import workflow
    root = Path(__file__).resolve().parents[2]
    files = list((root / "camera_calibration").rglob("*.py")) + list((root / "vision/calibration").rglob("*.py"))
    files += [Path(__file__).with_name(name) for name in ("calibration.py", "table_calibration.py", "presentation.py")]
    sources = {str(p.relative_to(root)): sha256(p.read_bytes()).hexdigest() for p in files}
    ex.final_evidence.update(source_hashes=sources, qualification="verification_running")
    if ex.scenario_id == CAMERA_DEMO_ID:
        from .demo import setup
        yield from setup(ex, sources)
    yield from workflow(ex)
    ex.final_evidence["embedded_agent_requests"] = 0
    ex.final_evidence["qualification"] = ("screph_table_calibration_synthetic_workflow" if ex.parameters.get("table_only")
                                         else "screph_camera_calibration_synthetic_workflow")


def verify(ex):
    from runtime.dependencies import RuntimeDependencyService

    workspace = Path(ex.parameters["workspace"]).resolve(strict=True)
    if not workspace.is_relative_to(ex.context.workspace_root.resolve()):
        raise ValueError("Application must belong to the Lab workspace")
    recording_path = Path(ex.parameters["recording"]).resolve(strict=True)
    recording = json.loads(recording_path.read_text(encoding="utf-8"))
    if not recording.get("success") or not recording.get("native_turn_id"):
        raise ValueError("Successful native agent authorship is required")
    from .managed_authoring import inventory
    sources = {name: digest for name, digest in inventory(workspace).items() if name.endswith(".py")}
    if not sources or any(recording["files"].get(name) != digest for name, digest in sources.items()):
        raise ValueError("Application source differs from the recorded agent output")
    components = RuntimeDependencyService(settings_manager=ex.selector.settings_manager).load_policy()
    components["script.runtime"].update(enabled=True, selected_source="custom",
        custom_path=str(ex.context.python_executable))
    ex.preserve_setting("runtime_dependencies.components", components)
    ex.final_evidence.update(workspace=str(workspace), authoring_recording=str(recording_path),
        source_hashes=sources, qualification="verification_running")
    ex.final_evidence["workflow_flags"] = {key: bool(ex.parameters.get(key)) for key in
                                         ("automatic_cycle", "batch_cycle", "industrial_runtime")}
    host_sources = {}
    if ex.parameters.get("industrial_runtime"):
        host_recording_path = ex.parameters.get("host_recording") or recording["host_recording"]
        host_recording = json.loads(Path(host_recording_path).read_text(encoding="utf-8"))
        if not host_recording.get("success") or host_recording.get("scope") != "industrial_host_integration":
            raise ValueError("Industrial host must have genuine successful embedded-agent authorship")
        root = Path(__file__).resolve().parents[2]
        host_sources = {name: digest for name, digest in host_recording["files"].items()
                        if name.endswith(".py")}
        if not host_sources or any(sha256((root / name).read_bytes()).hexdigest() != digest
                                   for name, digest in host_sources.items()):
            raise ValueError("Industrial host source differs from the recorded agent output")
        ex.final_evidence.update(host_recording=str(host_recording_path), host_source_hashes=host_sources)
    from . import DEMO_ID
    from .demo import setup, code_reply, export_view
    if ex.scenario_id == DEMO_ID:
        yield from setup(ex, sources)
        if ex.parameters.get("focus_screph"):
            from .integration import import_application, verify_gui
            prior = json.loads(Path(ex.parameters["verified_report"]).read_text(encoding="utf-8"))
            import_application(ex, workspace)
            yield from verify_gui(ex, workspace, prior["results"][0]["evidence"]["screph_processing"])
            ex.final_evidence["qualification"] = "presentation_fragment_only"
            return
    if ex.parameters.get("calibration_only") or ex.parameters.get("table_only"):
        from .calibration import workflow
        yield from workflow(ex)
        ex.final_evidence["qualification"] = ("screph_table_calibration_synthetic_workflow" if ex.parameters.get("table_only")
                                               else "screph_camera_calibration_synthetic_workflow")
        return
    processing = None
    if ex.parameters.get("processing_image"):
        from .screph_source import publish_processing
        processing = yield from publish_processing(ex, Path(ex.parameters["processing_image"]).resolve(strict=True),
            {"h_min": 5, "h_max": 40, "s_min": 10, "s_max": 145, "v_min": 165, "v_max": 255})
    yield from code_reply(ex, workspace, recording)
    results = {}
    automatic = ex.parameters.get("automatic_cycle")
    commands = [("self-test", "--self-test"), ("gui-smoke", "--smoke-auto" if automatic else "--smoke-gui")]
    if ex.parameters.get("batch_cycle"):
        commands.append(("batch-smoke", "--smoke-batch"))
    for name, flag in commands:
        report = ex.output / (name + ".json")
        evidence = yield from run_generated_code(ex, workspace / "main.py",
            expected_digest=sources["main.py"], script_arguments=(flag, "--output", str(report)),
            project_id="cnc-vision-experiment", project_revision=recording["native_turn_id"],
            output=ex.output / (name + "-runtime"), timeout_seconds=90)
        document = json.loads(report.read_text(encoding="utf-8"))
        checks = document.get("checks", [])
        passed = document.get("passed") is True and bool(checks) and all(c.get("passed") is True for c in checks)
        results[name] = {"report": str(report), "runtime": evidence, "passed": passed}
        ex.final_evidence["executions"] = results
        ex.check(name + " actually passed", True, passed, matches=passed)
        if name in {"gui-smoke", "batch-smoke"}:
            screenshots = ([c["screenshot"] for c in checks if c.get("screenshot")]
                           if automatic else [document["screenshot"]])
            screenshots.extend(document.get("screenshots", []))
            visible = document.get("qt_platform") == "windows" and bool(screenshots) and all(Path(p).is_file() for p in screenshots)
            ex.check("Native Windows GUI evidence", True, visible, matches=visible)
    from .integration import import_application, verify_processing, verify_gui
    import_application(ex, workspace)
    if ex.parameters.get("industrial_runtime"):
        from .industrial_workflow import workflow as industrial_workflow
        yield from industrial_workflow(ex, workspace, recording)
    if processing:
        yield from verify_processing(ex, workspace, sources, recording, processing)
    if automatic:
        from .automatic_workflow import workflow
        yield from workflow(ex, workspace, processing)
    else:
        yield from verify_gui(ex, workspace, processing)
        yield from export_view(ex)
    if ex.parameters.get("batch_cycle"):
        from .batch_workflow import workflow as batch_workflow
        yield from batch_workflow(ex, workspace)
    if ex.parameters.get("industrial_runtime"):
        script = root / "experiments/cnc_vision/verify_standalone.py"
        report = ex.output / "standalone-without-screph.json"
        runtime = yield from run_generated_code(ex, script,
            expected_digest=sha256(script.read_bytes()).hexdigest(),
            script_arguments=(str(workspace), str(report)), project_id="cnc-standalone-verification",
            project_revision=recording["native_turn_id"], output=ex.output / "standalone-runtime",
            timeout_seconds=130)
        standalone = json.loads(report.read_text(encoding="utf-8"))
        ex.check("Authored batch GUI runs when Screph cannot be imported", True, standalone["passed"])
        ex.final_evidence["standalone"] = {"report": str(report), "runtime": runtime, **standalone}
    unchanged = all(sha256((workspace / name).read_bytes()).hexdigest() == digest for name, digest in sources.items())
    ex.check("Agent source remained unchanged", True, unchanged, matches=unchanged)
    if host_sources:
        same = all(sha256((root / name).read_bytes()).hexdigest() == digest
                   for name, digest in host_sources.items())
        ex.check("Industrial host source remained unchanged", True, same, matches=same)
    from .screenshots import flush
    yield from flush(ex)
    ex.final_evidence["qualification"] = "windows_runtime_verified_hardware_and_linux_unverified"
