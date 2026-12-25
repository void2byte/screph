"""Keep the pinned pylsp Flake8 subprocess on the application's own code."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from typing import Any, Callable

from utils.runtime_detection import is_packaged_runtime


INTERNAL_FLAKE8_ARGUMENT = "--internal-codegen-flake8"


class _Flake8ProcessLauncher:
    """Replace only the plugin's launch command, retaining its pipe contract.

    Flake8 works in the opened folder, and that folder must not choose the code
    that runs. The default command names this interpreter or executable instead
    of a PATH search, which on Windows also covers the working directory.
    ``--isolated`` skips the folder's configuration file, because its
    ``[flake8:local-plugins]`` section names modules to import. pylsp reads the
    rule options of that file itself and passes them as arguments.
    """

    def __init__(self, popen: Callable[..., Any], default_command: Sequence[str]) -> None:
        self._popen = popen
        self._default_command = tuple(default_command)

    def __call__(self, command: Sequence[str], *args: Any, **kwargs: Any) -> Any:
        executable, *arguments = command
        if executable == "flake8":
            launch = self._default_command
        elif arguments[:2] == ["-m", "flake8"]:
            # The upstream fallback follows an executable that did not start.
            # Python's -m mode would import from the opened folder, and a
            # packaged executable has no such mode. Neither may silently
            # replace the selected executable.
            raise RuntimeError(
                "The selected Flake8 executable could not be started. "
                "Use the default or a valid explicit executable."
            )
        else:
            launch = (executable,)
        return self._popen([*launch, "--isolated", *arguments], *args, **kwargs)


def configure_flake8_launcher() -> None:
    """Install the adapter before pylsp loads its plugin hooks.

    pylsp 1.15's ``run_flake8`` imports Popen into its own module. Adapting that
    one seam preserves its option assembly, stdin, cwd and diagnostic parser
    without altering process launch elsewhere or consulting ambient PATH.
    """

    from pylsp.plugins import flake8_lint

    if isinstance(flake8_lint.Popen, _Flake8ProcessLauncher):
        return
    executable = str(sys.executable or "").strip()
    if not executable:
        raise RuntimeError("The Screph executable is unavailable for Flake8.")
    if is_packaged_runtime(module_globals=globals()):
        default_command = (executable, INTERNAL_FLAKE8_ARGUMENT)
    else:
        # -P keeps the working directory out of the module search path.
        default_command = (executable, "-P", "-m", "flake8")
    flake8_lint.Popen = _Flake8ProcessLauncher(flake8_lint.Popen, default_command)


def run_flake8_worker(arguments: Sequence[str]) -> int:
    """Run the shipped CLI with unchanged argv and normal stdio/exit semantics."""

    from flake8.main.cli import main as flake8_main

    return int(flake8_main(arguments))


__all__ = [
    "INTERNAL_FLAKE8_ARGUMENT",
    "configure_flake8_launcher",
    "run_flake8_worker",
]
