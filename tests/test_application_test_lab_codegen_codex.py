import hashlib
import json
from types import SimpleNamespace

import pytest

from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.journeys.registry import create
from application_test_lab.plans import RunPlan


def test_codegen_codex_agent_is_a_registered_external_journey(tmp_path):
    plan = RunPlan(("code.codex-agent.external",)).validated()
    execution = create("code.codex-agent.external", SimpleNamespace(workspace_root=tmp_path),
                       {"step_delay_ms": 80, "screenshots": True, "profile_id": ""}, parent=None)
    assert isinstance(execution, LiveJourneyExecution)
    assert execution.journey.__name__ == "codegen_codex_agent"


def test_video_editor_authoring_uses_finite_plan_and_leaves_canvas_unmanaged(tmp_path):
    identity = "code.video-editor-cv.external"
    plan = RunPlan((identity,), {identity: {"preflight_only": True}}).validated()
    execution = create(identity, SimpleNamespace(workspace_root=tmp_path),
                       plan.parameters[identity], parent=None)
    assert isinstance(execution, LiveJourneyExecution)
    assert execution.journey.__name__ == "video_editor_cv"
    assert not execution.manage_canvas
    assert plan.parameters[identity]["asset_directory"] == ""
    with pytest.raises(ValueError):
        RunPlan((identity,), {identity: {"task_python": "print('arbitrary')"}}).validated()


def test_video_editor_assets_are_copied_with_exact_input_digests(tmp_path):
    from hashlib import sha256
    from application_test_lab.journeys.video_editor_cv import copy_assets

    source = tmp_path / "assets"
    source.mkdir()
    (source / "AGENT_INSTRUCTIONS.md").write_text("Read the saved runtime contracts.", encoding="utf-8")
    (source / "task.md").write_text("Author the Shotcut program without actuation.", encoding="utf-8")
    (source / "context").mkdir()
    image = b"prepared screenshot bytes"
    (source / "context" / "source.png").write_bytes(image)
    destination = tmp_path / "owned" / "workspace"
    manifest = copy_assets(str(source), destination)
    entry = next(row for row in manifest if row["path"] == "context/source.png")
    assert entry == {"path": "context/source.png", "size": len(image), "sha256": sha256(image).hexdigest()}
    assert (destination / entry["path"]).read_bytes() == image
    assert not (destination / "automation.py").exists()


@pytest.mark.parametrize("name", ["automation.py", "README.md"])
def test_video_editor_rejects_prepared_outputs_instead_of_claiming_native_authorship(tmp_path, name):
    from application_test_lab.journeys.video_editor_cv import copy_assets

    (tmp_path / "AGENT_INSTRUCTIONS.md").write_text("Instructions", encoding="utf-8")
    (tmp_path / "task.md").write_text("Task", encoding="utf-8")
    (tmp_path / name).write_text("Previously authored output", encoding="utf-8")
    with pytest.raises(ValueError, match="authored by the native Code turn"):
        copy_assets(str(tmp_path), tmp_path / "workspace")


def _native_fixture(tmp_path):
    from hashlib import sha256
    import json

    workspace = tmp_path / "native-workspace"
    workspace.mkdir()
    files = {}
    for name, data in (("automation.py", b"pass\n"), ("README.md", b"Native unit-test fixture\n")):
        path = workspace / name
        path.write_bytes(data)
        files[name] = {"path": str(path), "size": len(data), "sha256": sha256(data).hexdigest()}
    receipt = tmp_path / "native-receipt.json"
    receipt.write_text(json.dumps({"format": "screph.video-editor-code-authoring.v1",
        "scenario_id": "code.video-editor-cv.external", "runtime_backend": "codex",
        "native_thread_id": "fixture-thread", "native_turn_id": "fixture-turn",
        "usage": {"usage_complete": True, "total_tokens": 1},
        "workspace": str(workspace), "authored_files": files}), encoding="utf-8")
    return workspace, receipt, files


def test_video_editor_revision_copies_only_receipt_verified_native_outputs(tmp_path):
    from application_test_lab.journeys.video_editor_artifacts import copy_revision, verified_authoring

    workspace, receipt, files = _native_fixture(tmp_path)
    prior = verified_authoring(receipt, directory=workspace, expected_sha256=files["automation.py"]["sha256"])
    revision = tmp_path / "revision"
    revision.mkdir()
    copy_revision(prior, revision)
    assert sorted(path.name for path in revision.iterdir()) == ["README.md", "automation.py"]
    assert (revision / "automation.py").read_bytes() == (workspace / "automation.py").read_bytes()
    (workspace / "automation.py").write_text("# changed outside native receipt\n", encoding="utf-8")
    with pytest.raises(ValueError, match="identity changed|digest changed"):
        verified_authoring(receipt)


def test_video_editor_runtime_requires_the_reviewed_script_digest(tmp_path):
    from application_test_lab.journeys.video_editor_artifacts import verified_authoring

    _, receipt, _ = _native_fixture(tmp_path)
    with pytest.raises(ValueError, match="Reviewed script SHA-256"):
        verified_authoring(receipt, expected_sha256="0" * 64)


def test_video_editor_runtime_plan_and_literal_launch_manifest(tmp_path):
    import json
    from application_test_lab.journeys.video_editor_runtime import load_launch

    identity = "code.video-editor-cv.run"
    plan = RunPlan((identity,), {identity: {"timeout_seconds": 30}}).validated()
    execution = create(identity, SimpleNamespace(workspace_root=tmp_path), plan.parameters[identity], parent=None)
    assert execution.journey.__name__ == "video_editor_run"
    assert not execution.manage_canvas
    path = tmp_path / "launch.json"
    path.write_text(json.dumps({"arguments": ["--config", "a path/config.json"], "environment": {}}), encoding="utf-8")
    arguments, environment, digest = load_launch(path)
    assert arguments == ("--config", "a path/config.json")
    assert environment == {} and len(digest) == 64
    path.write_text(json.dumps({"arguments": [], "environment": {"PYTHONPATH": "unowned"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="Final Code allowlist"):
        load_launch(path)


@pytest.mark.parametrize("current,console,remote", [(2, 1, True), (2, 1, False), (1, 1, True), (1, 0xFFFFFFFF, False)])
def test_video_editor_live_blocks_unqualified_desktop_before_hid_input(current, console, remote):
    from application_test_lab.journeys.base import PrerequisiteUnavailable
    from application_test_lab.journeys.video_editor_runtime import require_live_console

    with pytest.raises(PrerequisiteUnavailable, match=f"process_session_id={current}, active_console_session_id={console}"):
        require_live_console(("--live",), probe=lambda: {
            "process_session_id": current, "active_console_session_id": console, "remote_session": remote})


def test_video_editor_live_accepts_only_matching_local_console_and_passive_needs_no_probe():
    from application_test_lab.journeys.video_editor_runtime import require_live_console

    state = {"process_session_id": 1, "active_console_session_id": 1, "remote_session": False}
    assert require_live_console(("--live",), probe=lambda: state) == {"required": True, **state}

    def forbidden_probe():
        raise AssertionError("Passive checks must not require a physical console")

    for arguments in (("--preflight",), ("--analyze",), ("--live=false",), ()):
        assert require_live_console(arguments, probe=forbidden_probe) == {"required": False}


def test_video_editor_explicit_pyautogui_profile_does_not_require_physical_console():
    from application_test_lab.journeys.video_editor_runtime import require_live_console

    def forbidden_probe():
        raise AssertionError("An explicitly selected PyAutoGUI profile may use the RDP desktop")

    assert require_live_console(("--live", "--input-profile", "pyautogui"),
        input_profile="pyautogui", probe=forbidden_probe) == {
            "required": False, "input_profile": "pyautogui"}


@pytest.mark.parametrize("arguments", [
    ("--live",),
    ("--live", "--input-profile", "faker_input"),
    ("--live", "--input-profile", "pyautogui", "--input-profile", "pyautogui"),
    ("--live", "--input-profile=pyautogui"),
])
def test_video_editor_pyautogui_profile_must_match_explicit_single_launch_choice(arguments):
    from application_test_lab.journeys.base import PrerequisiteUnavailable
    from application_test_lab.journeys.video_editor_runtime import require_live_console

    with pytest.raises(PrerequisiteUnavailable, match="input.profile"):
        require_live_console(arguments, input_profile="pyautogui")


@pytest.mark.parametrize("activation_fails", [False, True])
def test_video_editor_target_focus_releases_only_its_activation_modifier(tmp_path, monkeypatch, activation_fails):
    import sys
    from application_test_lab.journeys.video_editor_runtime import focus_reviewed_target

    executable = tmp_path / "shotcut.exe"
    executable.touch()
    state = {"foreground": 30, "attempts": 0}
    events = []

    def foreground(hwnd):
        state["attempts"] += 1
        if state["attempts"] == 1 or activation_fails:
            raise RuntimeError("foreground denied")
        state["foreground"] = hwnd

    gui = SimpleNamespace(IsWindow=lambda h: True, IsWindowVisible=lambda h: True,
        IsIconic=lambda h: False, GetForegroundWindow=lambda: state["foreground"],
        SetForegroundWindow=foreground, GetWindowRect=lambda h: (0, 0, 100, 100))
    pg = SimpleNamespace(FAILSAFE=True, keyDown=lambda k: events.append(("down", k)),
                         keyUp=lambda k: events.append(("up", k)), position=lambda: (50, 16))
    process = SimpleNamespace(exe=lambda: str(executable), create_time=lambda: 1.0)
    for name, module in {
        "win32gui": gui, "win32process": SimpleNamespace(GetWindowThreadProcessId=lambda h: (11, 7)),
        "win32api": SimpleNamespace(GetAsyncKeyState=lambda key: 0), "pyautogui": pg,
        "psutil": SimpleNamespace(Process=lambda pid: process),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    arguments = ("--hwnd", "20", "--pid", "7", "--created", "1.0", "--exe", str(executable))
    if activation_fails:
        with pytest.raises(RuntimeError, match="foreground denied"):
            focus_reviewed_target(arguments)
    else:
        assert focus_reviewed_target(arguments)["activation_key_events"] == 2
    assert events == [("down", "alt"), ("up", "alt")]
    assert pg.FAILSAFE is True


@pytest.mark.parametrize("cursor_start", [(1800, 120), (950, 400)])
def test_video_editor_fixture_chooses_a_recorded_path_that_stays_on_screen(tmp_path, monkeypatch, cursor_start):
    import sys
    from application_test_lab.journeys.video_editor_runtime import focus_reviewed_target
    from screph_input.input_devices import motion

    executable = tmp_path / "shotcut.exe"
    executable.touch()
    position = list(cursor_start)
    moves, waits = [], []
    monkeypatch.setattr("time.sleep", waits.append)
    gui = SimpleNamespace(IsWindow=lambda h: True, IsWindowVisible=lambda h: True,
        IsIconic=lambda h: False, GetForegroundWindow=lambda: 20,
        GetWindowRect=lambda h: (300, 200, 1600, 900), GetAncestor=lambda *_: 20,
        WindowFromPoint=lambda p: 20)
    def move(x, y, **_):
        assert 0 <= x < 1920 and 0 <= y < 1080
        position[:] = [x, y]
        moves.append((x, y))
    pg = SimpleNamespace(position=lambda: tuple(position), size=lambda: (1920, 1080), moveTo=move)
    process = SimpleNamespace(exe=lambda: str(executable), create_time=lambda: 1.0)
    for name, module in {"win32gui": gui, "win32process": SimpleNamespace(GetWindowThreadProcessId=lambda h: (11, 7)),
                         "pyautogui": pg, "psutil": SimpleNamespace(Process=lambda pid: process)}.items():
        monkeypatch.setitem(sys.modules, name, module)
    tracks = [SimpleNamespace(points=((0, 0), (50, -10000), (100, 0)), times=(0, 40, 80), direct_distance=100),
              SimpleNamespace(points=((0, 0), (50, 0), (100, 0)), times=(0, 40, 80), direct_distance=100)]
    monkeypatch.setattr(motion, "_load_tracks", lambda: tracks)
    result = focus_reviewed_target(("--hwnd", "20", "--pid", "7", "--created", "1.0", "--exe", str(executable)))
    assert moves and tuple(position) == (950, 216)
    prepared = result["cursor_preparation"]
    assert prepared["clicks"] == 0 and prepared["movement_reports"] == len(moves) == len(waits)
    # Sparse recorded edges are interpolated: every report is a bounded step that
    # waits its own delay, and the receipt identifies the dispatched positions.
    path = [tuple(cursor_start), *moves]
    assert all(max(abs(b[0] - a[0]), abs(b[1] - a[1])) <= motion.MOTION_MAX_STEP for a, b in zip(path, path[1:]))
    assert all(delay >= motion.MOTION_MIN_INTERVAL_SECONDS - 1e-9 for delay in waits) and sum(waits) >= .08 - 1e-9
    assert prepared["path_sha256"] == hashlib.sha256(json.dumps(path).encode()).hexdigest()
