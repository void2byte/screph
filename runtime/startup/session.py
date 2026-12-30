"""One run of the program with a window: logging, crash reports, the application and its end."""

from collections.abc import Callable
from dataclasses import dataclass
import logging
import os
import sys

from runtime.program_changes import startup as program_changes
from runtime.startup.diagnostics import (
    configure_startup_logging,
    log_missing_dependency_hint,
    record_critical_startup_exception,
)
from runtime.startup.modes import run_codegen_gui
from utils.app_version import get_app_version
from utils.crash_reporting import (
    initialize_crash_reporting,
    register_exception_logger,
    shutdown_crash_reporting,
)
from utils.dev_server_launcher import get_default_dev_server_supervisor
from utils.launch_identity import LAUNCHER_MCP_AGENT, LAUNCHER_TEST_LAB, LAUNCHER_USER, record_launch
from utils.runtime_mode import setup_environment_mode

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LabSession:
    """The Application Test Lab session that started this process, if any."""

    name: str = ""
    workspace: str = ""

    @classmethod
    def from_arguments(cls, args) -> "LabSession":
        return cls(
            str(getattr(args, "application_test_session", "") or "").strip(),
            str(getattr(args, "application_test_workspace", "") or "").strip(),
        )

    @property
    def is_complete(self) -> bool:
        return bool(self.name) == bool(self.workspace)

    def __bool__(self) -> bool:
        return bool(self.name)


def record_launch_identity(args, lab: LabSession) -> None:
    """Window titles name who started this process (several instances run at once)."""
    record_launch(
        LAUNCHER_TEST_LAB if lab
        else LAUNCHER_MCP_AGENT if args.agent_control_dir
        else LAUNCHER_USER,
        agent_name=str(getattr(args, "agent_name", "") or ""),
    )


def handle_oauth_callback(app, callback_uri: str) -> int:
    logger.info("OAuth callback received")
    try:
        result = app.handle_oauth_callback(callback_uri)
        exit_code = int(result.exit_code)
    except Exception:
        # Callback exceptions may contain credentials. Keep them out of the
        # general startup exception logger and crash-reporting path.
        exit_code = 1
    if exit_code == 0:
        logger.info("OAuth callback process completed successfully")
    else:
        logger.error("OAuth callback process failed")
    return exit_code


def _start_crash_reporting(args, settings_manager, log_file) -> None:
    try:
        register_exception_logger(__name__)
        # CRASH DIAGNOSTICS - read this before analysing a crash or freeze.
        # The minimal level always runs: faulthandler.log, session.json that
        # stays "running" unless the exit was clean, Python exception hooks
        # (logs/crash_reports/<session>/). The DETAILED level - GUI input
        # breadcrumbs (breadcrumbs.jsonl) and 5 s runtime_state.json
        # heartbeats - is OFF by default: it wrote to disk on every mouse
        # event and cost 50-90 ms per click. Turn it on to reproduce a crash:
        #   * SCREPH_CRASH_DIAGNOSTICS=1 (0 forces it off), for one run;
        #   * python main.py --verbose (a debug run; dev mode alone does not);
        #   * Selector menu "File -> Detailed crash diagnostics" or setting
        #     logging.crash_reports.detailed_enabled=true (applies at once).
        # Owner and contract: utils/crash_reporting.py, DetailedDiagnosticsState;
        # docs/implementation/CRASH_REPORTING.md.
        initialize_crash_reporting(
            settings_manager=settings_manager,
            log_file=log_file,
            app_version=get_app_version(),
            debug_run=bool(getattr(args, "verbose", False)),
        )
    except Exception as e:
        print(f"Failed to initialize crash reporting: {e}")


class _Window:
    """The application of this process.

    ``run`` keeps this object, and with it the application, until crash reporting is closed.
    """

    def __init__(self, args, lab: LabSession, dev_server) -> None:
        self._args = args
        self._lab = lab
        self._dev_server = dev_server
        self._app = None
        self._lab_server = None

    def _create(self, **options) -> None:
        from gui.app import Application

        self._app = Application(
            sys.argv,
            agent_control_dir=self._args.agent_control_dir,
            dev_server_supervisor=self._dev_server,
            selector_learning_workspace_root=self._lab.workspace if self._lab else None,
            startup_background_services_enabled=not bool(self._lab or self._args.agent_control_dir),
            **options,
        )

    def _start_dev_server(self) -> None:
        if self._dev_server is not None:
            self._dev_server.start()

    def record(self, phase: str, **details) -> None:
        """Write a stage of a Test Lab run; does nothing outside of it."""
        if self._lab_server is None:
            return
        from application_test_lab.lifecycle_diagnostics import record_test_lifecycle

        record_test_lifecycle(self._lab.workspace, phase, application=self._app, **details)

    def _connect_lab(self) -> None:
        from application_test_lab.session_server import install_application_test_session

        self._lab_server = install_application_test_session(
            self._app,
            server_name=self._lab.name,
            workspace_root=self._lab.workspace,
            python_executable=getattr(self._args, "application_test_python", None) or sys.executable,
        )

    def run(self) -> int:
        self._create(test_dialog_guard_root=self._lab.workspace if self._lab else None)
        if self._lab:
            self._connect_lab()
        self._start_dev_server()
        if self._args.oauth_callback:
            return handle_oauth_callback(self._app, self._args.oauth_callback)

        self.record("app_run_enter")
        from PySide6.QtCore import QTimer

        # Counted from the running event loop: building the window can itself take longer than that.
        QTimer.singleShot(0, lambda: QTimer.singleShot(10_000, program_changes.finish_start))
        exit_code = self._app.run()
        self.record("app_run_returned", snapshot=True, exit_code=exit_code)
        if self._lab_server is not None:
            self.record("session_close_enter")
            self._lab_server.close()
            self.record("session_close_returned")
        return exit_code


def _run_profiled(launch: Callable[[], int]) -> int:
    """Measure the selected GUI session without changing its lifecycle."""
    import cProfile
    import pstats

    profiler = cProfile.Profile()
    try:
        return profiler.runcall(launch)
    finally:
        pstats.Stats(profiler, stream=sys.stdout).sort_stats("cumtime").print_stats(50)


def run(args, lab: LabSession) -> int:
    """Start the program and return its exit code."""
    setup_environment_mode(args.mode)
    settings_manager, log_file = configure_startup_logging(args)
    _start_crash_reporting(args, settings_manager, log_file)

    logger.info(f"Starting Screph in mode: {args.mode.upper()}")
    logger.info(f"API URL: {os.environ.get('SCREPH_API_BASE_URL')}")
    if args.config_dir:
        logger.info(f"Configuration directory: {args.config_dir}")

    codegen_gui = getattr(args, "codegen_gui", False)
    window = _Window(
        args, lab, get_default_dev_server_supervisor() if args.mode == "dev" and not codegen_gui else None)
    exit_code = 1
    try:
        launch = run_codegen_gui if codegen_gui else window.run
        exit_code = _run_profiled(launch) if args.profile_startup else launch()
        return exit_code
    except KeyboardInterrupt:
        logger.info("Application interrupted by the user")
        exit_code = 0
        return 0
    except ModuleNotFoundError as e:
        log_missing_dependency_hint(e)
        logger.error(f"Critical application error: {e}", exc_info=True)
        record_critical_startup_exception("main.module_not_found", e)
        return 1
    except Exception as e:
        logger.error(f"Critical application error: {e}", exc_info=True)
        record_critical_startup_exception("main.critical_exception", e)
        return 1
    finally:
        if exit_code == 0:
            program_changes.finish_start()
        window.record("crash_reporting_shutdown_enter")
        shutdown_crash_reporting(exit_code=exit_code)
        window.record("crash_reporting_shutdown_returned")
        window.record("main_returning", snapshot=True, exit_code=exit_code)
