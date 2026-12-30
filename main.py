#!/usr/bin/env python
"""Entry point of Screph.

Only the order of the start is here. The steps themselves are in ``runtime/startup``.
"""

from pathlib import Path
import sys

# Changes that the developer signed for this copy take the place of its modules in memory.
# This must stay the first project import: a module that is already loaded cannot be replaced.
from runtime.program_changes import startup as program_changes

if __name__ in ("__main__", "__mp_main__"):
    program_changes.activate(worker=True if __name__ == "__mp_main__" else None)

import utils.launch_identity  # noqa: F401 - the process start time for window titles
from runtime.startup import environment, workers

environment.limit_math_threads()

from utils.protected_runtime import configure_protected_runtime
from utils.runtime_detection import configure_compiled_executable
from utils.vendored_runtime import configure_vendored_runtime

PROJECT_ROOT = Path(__file__).parent.absolute()

configure_compiled_executable(module_globals=globals())
sys.path.insert(0, str(PROJECT_ROOT))

# A helper process leaves here, before the libraries, sign-in or window are loaded.
if __name__ == "__main__":
    workers.run_isolated_worker(sys.argv[1:])

environment.configure_packaged_qt_runtime(PROJECT_ROOT)
configure_vendored_runtime(PROJECT_ROOT)
configure_protected_runtime(PROJECT_ROOT)

if __name__ == "__main__":
    workers.run_runtime_worker(sys.argv[1:])

environment.configure_library_defaults()

from runtime.startup import modes, session
from runtime.startup.arguments import parse_arguments


def main() -> int:
    """Run what the command line asks for and return the exit code."""
    try:
        args, extra_args = parse_arguments()
    except SystemExit:  # --help or a wrong argument
        program_changes.finish_start(confirm=False)
        raise
    if extra_args or modes.is_without_main_window(args):
        program_changes.finish_start(confirm=False)

    lab = session.LabSession.from_arguments(args)
    if not lab.is_complete:
        print(
            "ERROR: --application-test-session and "
            "--application-test-workspace must be provided together",
            file=sys.stderr,
        )
        return 2
    session.record_launch_identity(args, lab)
    if extra_args and not modes.is_automation_manager_command(extra_args):
        print("ERROR: unrecognized arguments: " + " ".join(extra_args), file=sys.stderr)
        return 2

    exit_code = modes.run_without_main_window(args, extra_args, test_session=bool(lab))
    return session.run(args, lab) if exit_code is None else exit_code


if __name__ == "__main__":
    sys.exit(main())
