"""Which files of the program a delivered change may replace or add."""

from __future__ import annotations

from pathlib import PureWindowsPath
import re

from .documents import EXTENSION_MANIFEST, need

_PART = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,95}", re.ASCII)

# Imported before a change can be verified, or decides what may be applied: such a file
# changes only together with the program itself.
_VERIFIER = (
    "main.py", "pro_agent_main.py", "runtime/__init__.py", "runtime/program_changes/",
    "runtime/filesystem/__init__.py", "runtime/filesystem/locking.py", "utils/__init__.py",
    "utils/file_publication.py",
)
# Not part of a running program: tools, checks and separately delivered products.
_NOT_THE_PROGRAM = (
    "tests/", "scripts/", "tools/", "WebSite/", "installer/", "ops_center/", "experiments/", "benchmarks/",
    "docs/", "requirements/", "setup.py", "conftest.py",
    # Also run by a separate training environment, which applies no changes: the two would differ.
    "training_experiments/", "vision/sequence_models/",
)
# A child process runs these files by name, before it can apply a change.
WORKER_ENTRIES = (
    "camera_calibration/application/worker.py",
    "cnc_runtime/__main__.py", "cnc_runtime/apply_bridge.py", "cnc_runtime/batch_capture.py",
    "ide_interaction/codegen/gui_entry.py", "ide_interaction/codegen/pro_agent_server.py",
    "ide_interaction/trae/trae_main.py", "ide_interaction/window_commander/window_commander.py",
    "automation_runtime/recognition_lan_server.py", "project_core/lock_probe_helper.py",
    "runtime/host_execution/window_console.py", "runtime/ml/streaming_inference/worker.py",
    "screen_selector/capture/application/live_worker.py", "screph_capture/win32_window_worker.py",
    "screph_capture/x11_window_worker.py", "screph_storage/__main__.py",
    "training_experiments/run_control/supervisor.py", "training_experiments/worker_identity.py",
    "vision/ocr_service_host.py", "vision/sequence_models/worker.py",
)


def _listed(path: str, entries: tuple[str, ...]) -> bool:
    folded = path.casefold()
    return any(folded.startswith(entry.casefold()) if entry.endswith("/") else folded == entry.casefold()
               for entry in entries)


def _python_parts(path: object, code: str) -> list[str]:
    need(isinstance(path, str) and 3 < len(path) <= 240 and path.endswith(".py"), code, str(path)[:240])
    parts = path.removesuffix(".py").split("/")
    need(len(parts) <= 16 and all(_PART.fullmatch(part) and not PureWindowsPath(part).is_reserved()
                                  for part in parts), code, path)
    return parts


def check_module_path(path: object) -> str:
    """Accept a plain ``package/module.py`` inside the program; explain every refusal by a code."""
    # A new top-level module could take the name of a library.
    need(len(_python_parts(path, "path_invalid")) >= 2, "path_invalid", str(path))
    need(not _listed(path, _VERIFIER), "path_protected", path)
    need(not _listed(path, _NOT_THE_PROGRAM), "path_outside_program", path)
    need(not _listed(path, WORKER_ENTRIES), "path_worker_entry", path)
    return path


def check_extension_path(path: object) -> str:
    if path != EXTENSION_MANIFEST:
        _python_parts(path, "extension_path_invalid")
    return path
