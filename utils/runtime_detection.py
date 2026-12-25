"""Helpers for detecting packaged/compiled Screph runtimes."""

from __future__ import annotations

import builtins
import os
import sys
from collections.abc import Mapping


def is_packaged_runtime(
    *,
    frozen: bool | None = None,
    compiled: bool | None = None,
    module_globals: Mapping[str, object] | None = None,
) -> bool:
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if compiled is None:
        compiled = bool(getattr(sys, "__compiled__", False))
        if not compiled and module_globals is not None:
            compiled = "__compiled__" in module_globals
    return bool(frozen or compiled)


def configure_compiled_executable(
    *, module_globals: Mapping[str, object],
) -> None:
    """Bind native self-reentry before any helper dispatch in a compiled build.

    Nuitka 2.8 standalone initially exposes a fictitious bundled CPython path
    in sys.executable. Its multiprocessing import hook normally repairs this,
    but an application must not depend on an unrelated optional import. The
    compiler supplies its resolved binary path as a builtin; never infer a
    Python interpreter from argv, PATH, cwd or the build machine.
    """
    if sys.platform not in {"linux", "win32"} or not is_packaged_runtime(
        frozen=False, module_globals=module_globals
    ):
        return
    executable = getattr(builtins, "__nuitka_binary_exe", None)
    if (not isinstance(executable, str) or not os.path.isabs(executable)
            or not os.path.isfile(executable) or not os.access(executable, os.X_OK)):
        raise RuntimeError("Nuitka did not provide an available native self-reentry executable")
    sys.executable = executable
    sys._base_executable = executable
