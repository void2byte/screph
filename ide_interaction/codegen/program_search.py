"""Bare program names must not resolve to files of the opened folder."""
from __future__ import annotations

import os
import sys

# Windows checks the working directory before PATH unless this variable exists.
_VARIABLE = "NoDefaultCurrentDirectoryInExePath"
_ADDED_BY_SCREPH = "screph-code"


def exclude_working_directory_programs() -> None:
    """Protect a Screph Code process whose working directory is the opened folder.

    Without this, a file such as ``pwsh.exe`` or ``explorer.exe`` placed in that
    folder would start instead of the installed program.
    """
    if sys.platform == "win32":
        os.environ.setdefault(_VARIABLE, _ADDED_BY_SCREPH)


def user_environment_names() -> tuple[str, ...]:
    """Variables a user terminal inherits: the environment without our addition."""
    return tuple(name for name, value in os.environ.items()
                 if "=" not in name
                 and (name.upper(), value) != (_VARIABLE.upper(), _ADDED_BY_SCREPH))


__all__ = ["exclude_working_directory_programs", "user_environment_names"]
