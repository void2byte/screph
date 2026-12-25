"""CLI entry point for the film's controlled, mouse-driven Explorer discovery."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time

REPOSITORY = Path(__file__).resolve().parents[2]
if str(REPOSITORY) not in sys.path:
    sys.path.insert(0, str(REPOSITORY))

from experiments.intro_film.explorer_automation.core import (
    COPY_PATH_LABELS, DiscoveryOptions, ExplorerBlocked, ExplorerDiscovery, validated_hashes,
)


def fingerprint(settings):
    return hashlib.sha256(json.dumps(settings, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def input_preflight():
    """Use the configured runtime root; never guess or substitute a backend."""
    from screph_input.settings import (
        load_input_emulation_settings, settings_file_path,
    )
    from automation_runtime import preflight_gui_actuation

    path = settings_file_path()
    try:
        settings = load_input_emulation_settings(allow_missing=False)
    except Exception as exc:
        return {"ready": False, "backend": None, "settings_path": str(path),
                "settings_exists": path.is_file(), "detail": str(exc)}, None
    report = preflight_gui_actuation({"actuation_mode": "live", "allow_live_actuation": True}, _settings=settings)
    try:
        stored_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        return {"ready": False, "backend": settings["connection_mode"], "settings_path": str(path),
                "settings_exists": path.is_file(), "detail": str(exc)}, None
    return {**report.as_dict(), "settings_path": str(path), "settings_exists": True,
            "settings_sha256": stored_digest,
            "effective_settings_sha256": fingerprint(settings)}, settings


def plan(options, preflight):
    return {"format": "screph.intro-film.explorer-plan.v1", "status": "ready" if preflight["ready"] else "blocked",
            "folder": options.folder, "extension": options.extension,
            "max_scrolls": options.max_scrolls, "timeout": options.timeout,
            "metadata_timeout": options.metadata_timeout, "settle_timeout": options.settle_timeout,
            "expected_count": options.expected_count, "input_preflight": preflight,
            "workflow": ["create_new_explorer_window_and_bind_hwnd_pid",
                         "confirm_current_folder_from_address_metadata",
                         "find_unique_file_pane_and_scroll_to_top",
                         "mouse_select_visible_items_and_copy_path_from_context_menu",
                         "bounded_overlapping_scroll_until_read_only_scrollpattern_confirms_bottom",
                         "filter_extension_validate_direct_child_paths_and_hash_named_files",
                         "close_only_owned_window"],
            "actuation": "Screph unified API with the saved backend; no fallback",
            "discovery": "read-only UIA metadata and changed Unicode clipboard after physical menu click",
            "prerequisites": ["full absolute path exposed in Address toolbar metadata",
                              "unique ItemsView file pane and unambiguous visible item labels",
                              "SelectionItemPattern current selection state",
                              "Copy as path menu item included in the owned window ControlView",
                              "read-only ScrollPattern reports vertical start/end or non-scrollable and horizontal=false",
                              "foreground remains owned and file pane has overlapping wheel pages"]}


def run(options, preflight, settings):
    from automation_runtime import LiveGuiActuator
    from automation_runtime.windows_ui import UiSelector, WindowsUiClient
    from screph_input.actuation import gui_actuator_scope
    from screph_input import input_controller as unified
    from screph_input.settings import load_input_emulation_settings
    from experiments.intro_film.explorer_automation.native import WindowsDesktop

    if not preflight["ready"] or settings is None:
        raise ExplorerBlocked("selected_input_backend_not_ready")
    desktop = WindowsDesktop()
    # The existing API captures one settings snapshot per action. Its preflight
    # is the final check before device open: reject a different effective store.
    class PinnedLiveActuator(LiveGuiActuator):
        def _preflight(self, snapshot):
            if fingerprint(snapshot) != preflight["effective_settings_sha256"]:
                raise ExplorerBlocked("input_settings_changed_during_run")
            super()._preflight(snapshot)

    actuator = PinnedLiveActuator({"actuation_mode": "live", "allow_live_actuation": True})
    owned, workflow, startup = None, None, None
    stop = threading.Event()
    monitor_errors = []
    monitor = None
    cleanup = {"input_closed": False, "owned_window_closed": False}
    receipt = {"format": "screph.intro-film.explorer-run.v1", "status": "blocked", "paths": [], "sha256": [],
               "started_at": datetime.now(timezone.utc).isoformat(), "folder": options.folder,
               "extension": options.extension, "input_preflight": preflight,
               "execution": "native_windows_with_selected_screph_input", "cleanup": cleanup,
               "source_sha256": {str(path.relative_to(REPOSITORY)): hashlib.sha256(path.read_bytes()).hexdigest()
                                 for path in (Path(__file__), Path(__file__).parent / "explorer_automation/core.py",
                                              Path(__file__).parent / "explorer_automation/native.py")}}
    try:
        owned, startup = desktop.launch_owned(options.folder)
        receipt["owned_window"], receipt["startup"] = vars(owned), startup

        def guard():
            if monitor_errors:
                raise ExplorerBlocked("input_monitor_stopped:" + str(monitor_errors[0]))
            desktop.assert_owned(owned, foreground=True)
            if fingerprint(load_input_emulation_settings(allow_missing=False)) != preflight["effective_settings_sha256"]:
                raise ExplorerBlocked("input_settings_changed_during_run")

        def monitor_target():
            while not stop.wait(.05):
                try:
                    desktop.assert_owned(owned, foreground=True)
                except Exception as exc:
                    monitor_errors.append(exc)
                    actuator.close()
                    return

        monitor = threading.Thread(target=monitor_target, name="film-explorer-input-guard", daemon=True)
        monitor.start()
        client = WindowsUiClient()

        def observe():
            guard()
            remaining = workflow.deadline - time.monotonic()
            if remaining <= 0:
                raise ExplorerBlocked("workflow_timeout")
            return client.inspect_tree(UiSelector("ControlType.Window", name=desktop.title(owned), class_name="CabinetWClass"),
                                       timeout=min(options.metadata_timeout, remaining), max_nodes=2048, max_depth=32, cancel=guard)

        workflow = ExplorerDiscovery(options, owned, observe=observe, desktop=desktop,
                                     actuator=unified, settings_guard=guard)
        with gui_actuator_scope(actuator):
            paths = workflow.discover()
        digests = validated_hashes(paths, options)
        guard()
        receipt.update(format="screph.intro-film.paths.v1", status="complete", paths=paths, sha256=digests,
                       order="filename_casefold_then_filename",
                       traversal_evidence="overlapping_visible_pages_and_read_only_scrollpattern_boundaries",
                       scroll_end_evidence=workflow.scroll_end_evidence,
                       independent_validation={"direct_children": True, "extension": True,
                                                "unique": True, "order": True, "sha256_named_files": True})
    except (Exception, KeyboardInterrupt) as exc:
        receipt["reason"] = "caller_interrupted" if isinstance(exc, KeyboardInterrupt) else str(exc)
    finally:
        stop.set()
        if monitor is not None:
            monitor.join(timeout=1)
        try:
            actuator.close()
            cleanup["input_closed"] = True
        except Exception as exc:
            cleanup["input_error"] = str(exc)
        if owned is not None:
            try:
                cleanup["owned_window_closed"] = desktop.close_owned(owned)
            except Exception as exc:
                cleanup["window_error"] = str(exc)
        else:
            cleanup["owned_window_closed"] = True
        if not all(cleanup[key] for key in ("input_closed", "owned_window_closed")):
            receipt.update(format="screph.intro-film.explorer-run.v1", status="blocked", reason="cleanup_incomplete")
        if workflow is not None:
            receipt["actions"], receipt["observations"] = workflow.actions, workflow.observations
            receipt["discovered_items"], receipt["scroll_count"] = workflow.discovered, workflow.scrolls
        receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True)
    parser.add_argument("--extension", required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--inspect", action="store_true")
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--run", action="store_true")
    parser.add_argument("--authorized-live-input", action="store_true",
                        help="Caller confirms the explicitly authorized controlled live run")
    parser.add_argument("--config-dir", type=Path, help="Existing user-selected Screph runtime config root")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--expected-count", type=int)
    parser.add_argument("--max-scrolls", type=int, default=200)
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--metadata-timeout", type=float, default=8)
    parser.add_argument("--settle-timeout", type=float, default=20)
    parser.add_argument("--copy-path-label", action="append", help="Exact localized menu label; repeat if needed")
    args = parser.parse_args(argv)
    if args.run and not args.authorized_live_input:
        parser.error("--run requires --authorized-live-input from the authorized caller")
    if args.run and args.receipt is None:
        parser.error("--run requires --receipt")
    if args.config_dir:
        if not args.config_dir.is_absolute() or not args.config_dir.is_dir():
            parser.error("--config-dir must name an existing absolute runtime config root")
        os.environ["SCREPH_CONFIG_DIR"] = str(args.config_dir)
    try:
        options = DiscoveryOptions(args.folder, args.extension, max_scrolls=args.max_scrolls,
                                   timeout=args.timeout, expected_count=args.expected_count,
                                   metadata_timeout=args.metadata_timeout, settle_timeout=args.settle_timeout,
                                   copy_path_labels=tuple(args.copy_path_label or COPY_PATH_LABELS))
    except ValueError as exc:
        parser.error(str(exc))
    preflight, settings = input_preflight()
    if args.run and preflight["ready"]:
        try:
            result = run(options, preflight, settings)
        except Exception as exc:
            # Initialization can fail before the run owns any window/device.
            result = {"format": "screph.intro-film.explorer-run.v1", "status": "blocked",
                      "folder": options.folder, "extension": options.extension,
                      "input_preflight": preflight, "reason": str(exc), "paths": [], "sha256": []}
    else:
        result = plan(options, preflight)
        result["mode"] = "run_blocked_preflight" if args.run else "inspect" if args.inspect else "dry_run"
        result["live_input_dispatched"] = False
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # Full observations are kept in the local receipt, not spilled to terminal.
    print(json.dumps({key: value for key, value in result.items() if key not in {"observations", "actions", "discovered_items"}},
                     ensure_ascii=False, indent=2))
    return 0 if result["status"] in {"complete", "ready"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
