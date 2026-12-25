"""Finite execution of exact Code-authored bytes, with owned-window evidence."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic, sleep

from .delegated_workflow_fixture import verify_fixture_image
from .explorer_items_evidence import runtime_items, validate_found_items


def freeze_candidate(candidate, output):
    if not isinstance(candidate, dict) or not all(isinstance(candidate.get(key), str)
            for key in ("path", "workspace", "sha256")):
        raise ValueError("Code delivery has no concrete candidate identity")
    unresolved = Path(candidate["path"])
    source = unresolved.resolve(strict=True)
    workspace = Path(candidate["workspace"]).resolve(strict=True)
    if (unresolved.is_symlink() or not source.is_relative_to(workspace) or not source.is_file()
            or source.suffix.casefold() != ".py" or source.stat().st_size > 1_000_000):
        raise ValueError("Code candidate must be a bounded standalone Python file in its owned workspace")
    data = source.read_bytes()
    digest = sha256(data).hexdigest()
    if candidate["sha256"].removeprefix("sha256:").lower() != digest:
        raise ValueError("Code candidate differs from its delivery receipt")
    output.mkdir(parents=True, exist_ok=False)
    frozen = output / "program.py"
    shutil.copy2(source, frozen)
    if frozen.read_bytes() != data:
        raise ValueError("Code candidate changed while freezing")
    compile(data, str(frozen), "exec")
    return {"candidate_path": str(source), "path": str(frozen), "sha256": digest}


def _command(candidate, image, output, frozen, *, gui=False):
    command = [sys.executable, "-I", str(Path(__file__).with_name("explorer_items_validation.py")),
               "--candidate", candidate["path"], "--candidate-sha256", candidate["sha256"],
               "--image", str(image.path), "--output", str(output / "found-items.json"),
               "--project", frozen["project_path"],
               "--trace", str(output / "runtime-trace.json"), "--project-sha256", frozen["project_sha256"],
               "--cv-python", frozen["python_executable"]]
    if gui:
        command.append("--gui")
    return command


def _launch(command, output):
    environment = {key: value for key, value in os.environ.items()
                   if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT"}}
    from contextlib import ExitStack
    streams = ExitStack()
    try:
        stdout = streams.enter_context((output / "stdout.txt").open("wb"))
        stderr = streams.enter_context((output / "stderr.txt").open("wb"))
        process = subprocess.Popen(command, cwd=output, env=environment, stdin=subprocess.DEVNULL,
                                   stdout=stdout, stderr=stderr,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        streams.close()
        raise
    return process, streams


def execute_candidate(candidate, image, output, frozen, *, should_stop=lambda: False):
    output.mkdir(parents=True, exist_ok=False)
    verify_fixture_image(image)
    process, streams = _launch(_command(candidate, image, output, frozen), output)
    deadline = monotonic() + 90
    try:
        while process.poll() is None:
            if should_stop() or monotonic() >= deadline or any((output / name).stat().st_size > 1_000_000
                                                             for name in ("stdout.txt", "stderr.txt")):
                raise RuntimeError("Item program cancelled, timed out, or exceeded its output limit")
            try:
                process.wait(timeout=.2)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        streams.close()
    verify_fixture_image(image)
    if process.returncode:
        error = (output / "stderr.txt").read_bytes()[-4000:].decode("utf-8", "replace")
        raise RuntimeError(f"Generated item program exited {process.returncode}: {error}")
    result_path, trace_path = output / "found-items.json", output / "runtime-trace.json"
    for path, limit in ((result_path, 128_000), (trace_path, 512_000)):
        if not path.is_file() or path.stat().st_size > limit:
            raise ValueError("Generated program did not publish bounded JSON output and execution trace")
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    if trace.get("format") != "screph.lab-project-cv-trace.v1" or not isinstance(trace.get("observations"), list):
        raise ValueError("Generated program has no actual saved-project CV observations")
    supported = runtime_items(trace["observations"], frozen, image)
    evaluation = validate_found_items(json.loads(result_path.read_text(encoding="utf-8")), image, output, supported)
    return {"exit_code": process.returncode, "candidate_sha256": candidate["sha256"],
            "output_path": str(result_path), "output_sha256": sha256(result_path.read_bytes()).hexdigest(),
            "runtime_trace_path": str(trace_path), "evaluation": evaluation}


def _owned_windows(pid):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    found = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(handle, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(handle):
            bounds = wintypes.RECT()
            user32.GetWindowRect(handle, ctypes.byref(bounds))
            if bounds.right - bounds.left >= 200 and bounds.bottom - bounds.top >= 150:
                found.append((handle, (bounds.left, bounds.top, bounds.right, bounds.bottom)))
        return True
    callback = callback_type(collect)
    user32.EnumWindows(callback, 0)
    return found


def capture_candidate_gui(candidate, image, output, frozen, *, should_stop=lambda: False):
    """Capture only a visible window owned by this exact spawned program PID."""
    if sys.platform != "win32":
        raise RuntimeError("Generated-program window qualification requires Windows")
    from PIL import ImageGrab
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    output.mkdir(parents=True, exist_ok=False)
    verify_fixture_image(image)
    process, streams = _launch(_command(candidate, image, output, frozen, gui=True), output)
    deadline, window = monotonic() + 45, None
    evidence, forced_termination = None, False
    try:
        while process.poll() is None and monotonic() < deadline and not should_stop():
            windows = _owned_windows(process.pid)
            if windows:
                window = windows[0]
                break
            sleep(.2)
        if window is None:
            raise RuntimeError("Generated program did not display an owned result window before its deadline")
        handle, bounds = window
        user32.SetForegroundWindow(handle)
        sleep(.5)
        current = _owned_windows(process.pid)
        bounds = next((rect for hwnd, rect in current if hwnd == handle), None)
        if bounds is None:
            raise RuntimeError("Generated result window disappeared before capture")
        screenshot = output / "generated-result-window.png"
        ImageGrab.grab(bbox=bounds, all_screens=True).save(screenshot)
        # This screenshot proves owned-window presentation. Its crop gallery is
        # reviewed visually by the operator; CLI pixels are checked separately.
        evidence = {"pid": process.pid, "candidate_sha256": candidate["sha256"],
                    "screenshot": str(screenshot), "capture_surface": "owned-pid-window",
                    "gallery_visual_review": "required", "window_observed": True}
        return evidence
    finally:
        if process.poll() is None:
            for handle, _ in _owned_windows(process.pid):
                user32.PostMessageW(handle, 0x0010, 0, 0)  # WM_CLOSE, owned PID only.
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                forced_termination = True
                process.kill()
                process.wait(timeout=5)
        streams.close()
        verify_fixture_image(image)
        if evidence is not None:
            evidence.update(process_exit_code=process.returncode, owned_process_stopped=process.poll() is not None,
                            forced_termination=forced_termination)
