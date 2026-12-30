"""Build the Windows practice, assigned-window or process kit. Run from the repository with python -m."""

import argparse
from pathlib import Path

from .build_capture_node import _MODULES, build_sources

_PACKAGES = {
    **_MODULES,
    "runtime/host_execution": ("bridge", "drag", "ledger", "liveness", "owner", "protocol", "review_node",
                               "review_policy", "window_guard", "release_witness", "release_observer"),
    "runtime/program": ("commands",),
    "screph_input": (
        "actuation", "backend_profiles", "backend_qualification", "backend_selection", "control_state",
        "input_controller", "input_log", "input_warning", "mouse_tracks", "observation_events", "paths", "pointer_progress",
        "preflight", "protocols", "safety_overlay", "safety_presentation", "safety_ui", "session", "settings",
        "settings_specs", "timeout_profile", "track_paths", "track_sampling",
    ),
    "screph_input/input_devices": (
        "actions", "arduino_protocol", "capabilities", "desktop", "emergency", "emergency_windows", "errors",
        "faker_input", "focus_sequence", "hid_protocol", "hid_transport", "keyboard_operations", "motion",
        "mouse_operations", "native_driver", "pause", "protocol", "relative_input", "serial_transport",
        "text_mapping", "thread_priority", "track_cache", "track_preparation", "windows_coordinates", "windows_keyboard_layout",
        "windows_mouse_settings", "wrapper",
    ),
    "screph_input/windows_native": (
        "assigned_pointer", "backends", "driver_devices", "driver_transport", "faker_input", "faker_input_transport", "scan_codes",
        "window_queries",
    ),
}


# Still distributed while installed plan consumers remain. Direct I/O must run without these modules.
_WINDOW_PLAN_MODULES = (
    "attempt_owner", "window_plan", "verification_node", "session_node", "session_plan", "process_contract",
    "process_evidence", "successor_node", "successor_image", "launcher_node", "preparation_node", "exit_node",
    "milestone_plan",
)


def _requirement(filename, prefix):
    path = Path(__file__).resolve().parents[2] / "requirements" / filename
    value, = (line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith(prefix))
    return value


def build_process(output: Path) -> str:
    packages = {key: _MODULES[key] for key in (
        "runtime", "runtime/inspection", "runtime/sources", "runtime/transport", "screph_client"
    )}
    packages.update({
        "runtime/host_capture": ("_interactive", "protocol", "zenoh_owner"),
        "runtime/host_execution": ("assigned_channel", "ledger", "liveness", "owner", "protocol", "reconcile", "review_node", "review_policy",
                                   "release_witness",
                                   "process_contract", "process_link", "process_node", "process_owner", "process_windows"),
        "runtime/process_host": ("contracts", "host", "protocol"),
        # The process review CLI can inspect a saved frame history. It never runs the application.
        "runtime/program": (*_PACKAGES["runtime/program"], "history"),
        "screph_process": ("windows_job", "windows_process_identity", "windows_window_lifetime"),
    })
    dependencies = (_requirement("base.txt", "cryptography>="), _requirement("windows.txt", "pywin32=="))
    return build_sources(output, packages=packages, assets=(), extra_requires=dependencies,
                         index="process-node.json", schema="screph.process.windows.3")


def build(output: Path, *, window=False, practice_owner=False) -> str:
    if practice_owner and not window:
        raise ValueError("The retirement tool requires the local window owner")
    packages = dict(_PACKAGES)
    packages["screph_capture"] += ("win32_targets",)
    if window:
        packages["runtime/host_execution"] += (
            "assigned_channel", "attempts", "reservation", "window_access", "window_console", "window_device",
            "window_service", "window_actions", "window_resource", "window_resource_node", "window_identity",
            "window_catalog", "window_reads", "window_overlay",
            *_WINDOW_PLAN_MODULES,
        )
        if practice_owner:
            packages["runtime/host_execution"] += ("practice_retirement",)
        packages["screph_process"] += ("windows_window_lifetime", "windows_process_identity", "windows_lineage")
        name = "window"
    else:
        packages["runtime/host_execution"] += ("console", "practice_device", "practice_window", "recipe")
        name = "practice"
    from runtime.host_execution.window_access import KIT
    schema = KIT if window else "screph.practice.windows.8"
    # The resident pairing verifies a certificate's UTC validity interval.
    dependencies = (("cryptography>=42", _requirement("windows.txt", "pywin32=="),
                     _requirement("base.txt", "Pillow=="), _requirement("windows.txt", "hidapi==")) if window
                    else (_requirement("base.txt", "cryptography>="),))
    dependencies += (_requirement("base.txt", "defusedxml>="),)
    return build_sources(output, packages=packages, assets=("screph_input/MouseMoveData.xml",),
                         extra_requires=dependencies,
                         index=f"{name}-node.json", schema=schema)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--process", action="store_true", help="Build only the assigned-process endpoint")
    kind.add_argument("--window", action="store_true", help="Build only the assigned-window endpoint")
    kind.add_argument("--practice-owner", action="store_true", help="Temporary window kit for local practice review")
    args = parser.parse_args()
    print(build_process(args.archive) if args.process else build(
        args.archive, window=args.window or args.practice_owner, practice_owner=args.practice_owner))
