"""Compatibility hooks for pytest under the Codex Windows sandbox.

The sandbox runs commands as a restricted user. On Windows, directories created
with mode 0o700 can become inaccessible to that same sandboxed process, which
breaks pytest's tmp_path and Python's tempfile.TemporaryDirectory cleanup.
"""

from __future__ import annotations

import os
import sys


if sys.platform == "win32" and os.environ.get("SCREPH_CODEX_SANDBOX_PYTEST") == "1":
    _real_mkdir = os.mkdir

    def _sandbox_compatible_mkdir(path, mode=0o777, *args, **kwargs):
        if mode == 0o700:
            mode = 0o777
        return _real_mkdir(path, mode, *args, **kwargs)

    os.mkdir = _sandbox_compatible_mkdir
