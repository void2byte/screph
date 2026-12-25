"""Where the changes of a copy are kept. Every start imports only this and ``startup``."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys


def changes_dir(environ: dict[str, str] | None = None) -> Path:
    """Folder of all copies. Resolve only: nothing is created or read."""
    environ = os.environ if environ is None else environ
    override = environ.get("SCREPH_CONFIG_DIR")
    if override:
        return Path(override) / "changes"
    if sys.platform == "win32":
        base = environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "Screph" / "changes"
    base = environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "Screph" / "changes"


def copy_dir(root: Path, base: Path | None = None) -> Path:
    name = os.path.normcase(os.path.realpath(root))
    return (base or changes_dir()) / hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:16]
