"""Process settings that must be in place before the libraries that read them are loaded."""

import logging
import os
from pathlib import Path
import sys

from utils.dll_directories import add_persistent_dll_directories

logger = logging.getLogger(__name__)


def limit_math_threads() -> None:
    """Keep numpy from reserving memory for every processor core.

    OpenBLAS commits a 32 MiB buffer per thread when numpy is first imported
    (384 MiB on 12 cores) although the GUI process rarely multiplies matrices.
    An explicit user or launcher value wins; child processes inherit the limit.
    """
    os.environ.setdefault("OPENBLAS_NUM_THREADS", str(min(4, os.cpu_count() or 1)))


def _prepend_runtime_path_entries(*directories: Path) -> list[str]:
    current_path = os.environ.get("PATH", "")
    path_parts = current_path.split(os.pathsep) if current_path else []
    new_entries: list[str] = []

    for directory in directories:
        if not directory.exists() or not directory.is_dir():
            continue
        resolved = str(directory.resolve())
        if resolved in path_parts or resolved in new_entries:
            continue
        new_entries.append(resolved)

    if new_entries:
        os.environ["PATH"] = os.pathsep.join(new_entries + path_parts)

    return new_entries


def configure_packaged_qt_runtime(base_dir: Path) -> list[str]:
    """Let Windows find the Qt libraries that lie beside a compiled program."""
    if sys.platform != "win32":
        return []

    pyside_dir = base_dir / "PySide6"
    shiboken_dir = base_dir / "shiboken6"
    if not pyside_dir.exists() and not shiboken_dir.exists():
        return []

    _prepend_runtime_path_entries(base_dir, pyside_dir, shiboken_dir)
    return add_persistent_dll_directories(base_dir, pyside_dir, shiboken_dir)


def configure_library_defaults() -> None:
    """Set what pydub, matplotlib and the debugger would otherwise look for themselves."""
    # Without it pydub scans the system for ffmpeg.
    os.environ.setdefault("FFMPEG_BINARY", "ffmpeg")

    # debugpy and IPython try to integrate Qt through the obsolete QtGui.QApplication.
    # Under the debugger, use a matplotlib backend without a window and name PySide6 for Qt.
    try:
        if "debugpy" in sys.modules:
            os.environ.setdefault("QT_API", "pyside6")
            os.environ.setdefault("MPLBACKEND", "Agg")
            matplotlib = sys.modules.get("matplotlib")
            if matplotlib is not None:
                matplotlib.use(os.environ["MPLBACKEND"])
                try:
                    matplotlib.interactive(False)
                except Exception:
                    # Some matplotlib versions may not have interactive()
                    pass
    except Exception:
        logger.error("Error setting up Qt backend", exc_info=True)
