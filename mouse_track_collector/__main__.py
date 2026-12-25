"""Run independently: python -m mouse_track_collector [--directory PATH]."""

import argparse
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication

from .gui import MouseTrackCollectorDialog


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Passive mouse track collection arcade"
    )
    parser.add_argument("--directory", type=Path)
    args = parser.parse_args()
    app = QApplication(["mouse-track-collector"])
    directory = (
        args.directory
        or Path(
            QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DocumentsLocation
            )
        )
        / "MouseTracks"
    )
    dialog = MouseTrackCollectorDialog(initial_directory=directory)
    dialog.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
