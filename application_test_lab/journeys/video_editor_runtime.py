"""Explicit functional execution of one reviewed native-authored Shotcut script."""

from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path

from ide_interaction.codegen.runtime_launch import (
    build_python_final_code_launch_spec, snapshot_python_final_code_environment,
    snapshot_runtime_dependency_settings,
)

from .base import LiveJourneyExecution, PrerequisiteUnavailable
from .generated_code_runtime import GeneratedCodeRuntimeSession
from .local_tasks import worker
from .video_editor_artifacts import verified_authoring
from .video_editor_cv import initialize_empty_project
from ..runtime_cleanup import register_runtime_cleanup


SCENARIO_ID = "code.video-editor-cv.run"


def _windows_desktop_session():
    """Read only this process's session and the physical-console assignment."""
    if os.name != "nt":
        raise OSError("Windows desktop session inspection is unavailable")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
    kernel32.WTSGetActiveConsoleSessionId.argtypes = []
    kernel32.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    current = wintypes.DWORD()
    if not kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(current)):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"process_session_id": int(current.value),
            "active_console_session_id": int(kernel32.WTSGetActiveConsoleSessionId()),
            "remote_session": bool(user32.GetSystemMetrics(0x1000))}  # SM_REMOTESESSION


def require_live_console(arguments, *, input_profile="faker_input", probe=None):
    """Require the physical console for HID; admit explicitly selected PyAutoGUI."""
    if input_profile not in {"faker_input", "pyautogui"}:
        raise ValueError("Unsupported Shotcut input profile")
    if "--live" not in arguments:
        return {"required": False}
    if "--input-profile" in arguments:
        indexes = [i for i, argument in enumerate(arguments) if argument == "--input-profile"]
        if (len(indexes) != 1 or indexes[0] + 1 >= len(arguments)
                or arguments[indexes[0] + 1] != input_profile):
            raise PrerequisiteUnavailable("Shotcut input profile differs from the reviewed launch arguments")
    elif input_profile == "pyautogui":
        raise PrerequisiteUnavailable("PyAutoGUI requires an explicit --input-profile pyautogui launch argument")
    if any(argument.startswith("--input-profile=") for argument in arguments):
        raise PrerequisiteUnavailable("Use one literal --input-profile argument and its selected value")
    if input_profile == "pyautogui":
        # PyAutoGUI sends to this interactive desktop, including its RDP session.
        # This is a user-selected output profile, never a fallback for HID.
        return {"required": False, "input_profile": input_profile}
    try:
        state = (probe or _windows_desktop_session)()
    except OSError as error:
        raise PrerequisiteUnavailable("Shotcut --live requires a verified local physical-console session: "
                                      + str(error)) from error
    current, console = state["process_session_id"], state["active_console_session_id"]
    if console == 0xFFFFFFFF or current != console or state["remote_session"]:
        raise PrerequisiteUnavailable(
            "Shotcut --live is blocked before input: the process must run in the active physical-console "
            f"session with SM_REMOTESESSION=false; process_session_id={current}, "
            f"active_console_session_id={console}, remote_session={state['remote_session']}. "
            "HID input must not target the console while Shotcut is in a different/RDP session."
        )
    return {"required": True, **state}


def load_launch(path):
    path = Path(path).expanduser()
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64_000:
        raise ValueError("Shotcut launch manifest must be a bounded regular JSON file")
    data = path.read_bytes()
    value = json.loads(data)
    if not isinstance(value, dict) or set(value).difference({"arguments", "environment"}):
        raise ValueError("Shotcut launch manifest accepts only arguments and environment")
    arguments, environment = value.get("arguments", []), value.get("environment", {})
    if (not isinstance(arguments, list) or len(arguments) > 128
            or any(not isinstance(item, str) or "\0" in item for item in arguments)
            or sum(map(len, arguments)) > 16_000):
        raise ValueError("Shotcut launch arguments must be at most 128 bounded literal strings")
    if (not isinstance(environment, dict) or len(environment) > 32
            or any(not isinstance(key, str) or not isinstance(item, str) or "\0" in key + item
                   for key, item in environment.items())):
        raise ValueError("Shotcut launch environment must contain bounded text values")
    # Use precisely the production Final Code allowlist. Unknown keys, including
    # PYTHONPATH/SCREPH_CONFIG_DIR, must be explicit CLI configuration instead.
    admitted = snapshot_python_final_code_environment(environment)
    if any(key.casefold() not in {name.casefold() for name in admitted}
           or key.upper().startswith("PYTHON") for key in environment):
        raise ValueError("Shotcut launch environment contains a key outside the Final Code allowlist")
    return tuple(arguments), environment, sha256(data).hexdigest()


def focus_reviewed_target(arguments):
    """Activate the exact fixture; an owned Alt modifier may prepare foreground."""
    import psutil
    import win32gui
    import win32process

    values = {}
    for key in ("--hwnd", "--pid", "--created", "--exe"):
        indexes = [i for i, argument in enumerate(arguments) if argument == key]
        if len(indexes) != 1 or indexes[0] + 1 >= len(arguments):
            raise PrerequisiteUnavailable("Shotcut target preparation requires one explicit " + key)
        values[key] = arguments[indexes[0] + 1]
    hwnd, pid = int(values["--hwnd"], 0), int(values["--pid"])
    executable = Path(values["--exe"]).resolve(strict=True)
    process = psutil.Process(pid)
    if (not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd)
            or win32gui.IsIconic(hwnd) or win32process.GetWindowThreadProcessId(hwnd)[1] != pid
            or Path(process.exe()).resolve() != executable
            or abs(process.create_time() - float(values["--created"])) > .01):
        raise PrerequisiteUnavailable("Shotcut target identity changed before fixture preparation")
    activation_events = 0
    if win32gui.GetForegroundWindow() != hwnd:
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            if win32gui.GetForegroundWindow() != hwnd:
                # The user selected PyAutoGUI. A brief Alt modifier permits
                # Windows foreground activation; editing still belongs solely
                # to the reviewed generated program and its CV guards.
                import pyautogui
                import win32api
                if win32api.GetAsyncKeyState(0x12) & 0x8000:
                    raise PrerequisiteUnavailable("Release the held Alt key before target preparation")
                try:
                    activation_events += 1
                    pyautogui.keyDown("alt")
                    win32gui.SetForegroundWindow(hwnd)
                finally:
                    failsafe = pyautogui.FAILSAFE
                    try:
                        pyautogui.FAILSAFE = False
                        pyautogui.keyUp("alt")
                        activation_events += 1
                    finally:
                        pyautogui.FAILSAFE = failsafe
    if win32gui.GetForegroundWindow() != hwnd:
        raise PrerequisiteUnavailable("Windows did not activate the declared Shotcut target")
    import pyautogui
    cursor = tuple(pyautogui.position())
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    target = ((left + right) // 2, top + 16)
    cursor_preparation = {"required": False, "movement_reports": 0}
    if cursor != target:
        # Keep the first CV observation independent of prior control hovering.
        # Place the cursor on the owned title bar without clicking any control.
        import hashlib
        import math
        import time
        from screph_input.input_devices.motion import (
            _load_tracks, _transform_track_points, _commands_from_points,
        )
        delta = (target[0] - cursor[0], target[1] - cursor[1])
        width, height = pyautogui.size()
        corners = {(0, 0), (0, height-1), (width-1, 0), (width-1, height-1)}
        tracks = [track for track in _load_tracks() if track.direct_distance > 0 and len(track.points) > 1]
        for track in sorted(tracks, key=lambda item: abs(item.direct_distance - math.hypot(*delta))):
            relative = _transform_track_points(track, delta)
            relative[-1] = delta
            points = [(cursor[0] + x, cursor[1] + y) for x, y in relative]
            if all(0 <= x < width and 0 <= y < height and (x, y) not in corners for x, y in points):
                break
        else:
            raise PrerequisiteUnavailable(
                f"No recorded fixture cursor path fits the desktop: start={cursor}, target={target}, size={(width, height)}")
        # Pacing drops equal ticks and interpolates sparse edges, so the commands
        # do not pair with the recorded points. Dispatch their own positions.
        commands = _commands_from_points(relative, track.times)
        path = [cursor]
        for dx, dy, _delay_ms in commands:
            path.append((path[-1][0] + dx, path[-1][1] + dy))
        for point, (_, _, delay_ms) in zip(path[1:], commands, strict=True):
            if win32gui.GetForegroundWindow() != hwnd:
                raise PrerequisiteUnavailable("Shotcut lost foreground during fixture cursor preparation")
            time.sleep(delay_ms / 1000)
            pyautogui.moveTo(*point, duration=0)
        if win32gui.GetAncestor(win32gui.WindowFromPoint(target), 2) != hwnd:
            raise PrerequisiteUnavailable("Prepared Shotcut cursor point is occluded")
        cursor_preparation = {"required": True, "movement_reports": len(commands),
            "start": cursor, "end": target,
            "path_sha256": hashlib.sha256(json.dumps(path).encode()).hexdigest(),
            "method": "Screph recorded trajectory helpers; PyAutoGUI movement only", "clicks": 0}
    return {"hwnd": hwnd, "pid": pid, "executable": str(executable),
            "process_created": process.create_time(), "activation_key_events": activation_events,
            "cursor_preparation": cursor_preparation}


def video_editor_run(ex):
    initialize_empty_project(ex)
    receipt = str(ex.parameters.get("authoring_receipt") or "").strip()
    launch_file = str(ex.parameters.get("launch_manifest") or "").strip()
    expected = str(ex.parameters.get("script_sha256") or "").removeprefix("sha256:")
    if not receipt or not launch_file or len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise PrerequisiteUnavailable("Supply native authoring_receipt, launch_manifest and reviewed script_sha256")
    prior = verified_authoring(receipt, expected_sha256=expected)
    arguments, requested_environment, launch_digest = load_launch(launch_file)
    input_profile = ex.parameters.get("input_profile", "faker_input")
    ex.final_evidence["desktop_session"] = require_live_console(arguments, input_profile=input_profile)
    ex.final_evidence["input_profile"] = input_profile
    script = prior["authored_files"]["automation.py"]["path"]
    settings = ex.selector.settings_manager
    from runtime.dependencies import RuntimeDependencyService
    service = RuntimeDependencyService(settings_manager=settings)
    ex.preserve_setting("runtime_dependencies.components", service.load_policy())
    service.set_component_custom_path("script.runtime", ex.context.python_executable)
    service.set_component_enabled("script.runtime", True)
    frozen_settings = snapshot_runtime_dependency_settings(settings)
    environment = dict(os.environ)
    environment.update(requested_environment)
    frozen_environment = snapshot_python_final_code_environment(environment)
    timeout = ex.parameters["timeout_seconds"]

    def prepare():
        spec = build_python_final_code_launch_spec(script, settings_manager=frozen_settings,
            environment_source=frozen_environment, script_arguments=arguments)
        if spec.subject.digest != "sha256:" + expected:
            raise ValueError("Reviewed native script changed before Run and inspect preflight")
        return replace(spec, timeout_seconds=timeout)

    spec = yield from worker(ex, prepare, operation="shotcut.final_code_preflight")
    session = GeneratedCodeRuntimeSession(spec, project_id="shotcut-cv-demo",
        project_revision="sha256:" + expected, parent=ex.selector)
    register_runtime_cleanup(ex, session)
    ex.defer(session.close)
    ex.final_evidence.update(authoring_origin=prior, launch_manifest_sha256=launch_digest,
        script_sha256=expected, script_arguments=list(arguments),
        environment_override_keys=sorted(requested_environment), model_request_sent=False,
        automation_execution="requested", timeout_seconds=timeout)
    try:
        session.open()
        yield ex.settle()
        ex.final_evidence["desktop_session"] = require_live_console(arguments, input_profile=input_profile)
        if "--live" in arguments and input_profile == "pyautogui":
            ex.final_evidence["target_preparation"] = focus_reviewed_target(arguments)
        session.start()
        yield ex.wait(session.terminal, "Run and inspect completed the reviewed Shotcut program", timeout + 15)
        yield ex.wait(session.terminal_visible, "Run and inspect displays the Shotcut terminal receipt", 10)
        evidence = dict(session.evidence, terminal_ui_visible=True)
        screenshot = ex.output / "shotcut-runtime.png"
        if not session.window.grab().save(str(screenshot)):
            raise RuntimeError("Could not retain Shotcut Run and inspect evidence")
        evidence["screenshot"] = str(screenshot)
        terminal = ex.output / "terminal-receipt.json"
        terminal.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        ex.final_evidence["automation_runtime"] = dict(evidence, receipt_path=str(terminal))
        session.require_completed()
        verified_authoring(receipt, expected_sha256=expected)
        ex.final_evidence["automation_execution"] = "completed"
    finally:
        session.request_cleanup()
    yield ex.wait(session.cleanup_ready, "Run and inspect released the Shotcut program execution", 35)
    session.close()


def create_execution(context, parameters, parent=None):
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=video_editor_run, parent=parent, prepare=False, manage_canvas=False)
