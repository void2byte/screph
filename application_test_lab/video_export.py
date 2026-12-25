"""Sequential, run-owned MP4 exports for completed Test Lab demonstrations."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from .demonstrations import DEMONSTRATIONS


_DEMONSTRATION_IDS = frozenset(item.scenario_id for item in DEMONSTRATIONS)


def movie_roots_from_report(report: object) -> tuple[Path, ...]:
    """Return only movie roots explicitly referenced by this completed run."""
    if not isinstance(report, dict):
        return ()
    roots: list[Path] = []
    seen: set[Path] = set()
    for result in report.get("results", ()):
        if not isinstance(result, dict) or result.get("scenario_id") not in _DEMONSTRATION_IDS:
            continue
        evidence = result.get("evidence")
        if not isinstance(evidence, dict):
            continue
        movie = evidence.get("movie_manifest")
        tour_report = evidence.get("tour_report")
        candidate = Path(movie).resolve() if isinstance(movie, str) and movie else (
            Path(tour_report).resolve().parent / "movie.json"
            if isinstance(tour_report, str) and tour_report else None
        )
        if (candidate is None or candidate.name != "movie.json"
                or not _is_successful_movie_manifest(candidate)
                or not (candidate.parent / "tour-report.json").is_file()):
            continue
        root = candidate.parent.resolve()
        if root not in seen:
            roots.append(root)
            seen.add(root)
    return tuple(roots)


def _is_successful_movie_manifest(path: Path) -> bool:
    try:
        if path.stat().st_size > 8_000_000:
            return False
        manifest = json.loads(path.read_text(encoding="utf-8"))
        return (isinstance(manifest, dict)
                and manifest.get("format") == "screph.tour-movie.v1"
                and manifest.get("writer_status") == "passed")
    except (OSError, ValueError, TypeError):
        return False


def completed_export_path(root: Path) -> Path | None:
    """Return a previously successful output without trusting arbitrary paths."""
    try:
        report = json.loads((root / "encoding-report.json").read_text(encoding="utf-8"))
        output = report.get("output")
        if report.get("status") != "passed" or not isinstance(output, str):
            return None
        path = (root / output).resolve()
        if path.parent != root.resolve() or not path.is_file():
            return None
        return path
    except (OSError, ValueError, TypeError):
        return None


class VideoExportQueue(QObject):
    """Own one encoder process and never scan a workspace for videos."""

    status_changed = Signal(str, str, str)
    busy_changed = Signal(bool)

    def __init__(self, *, project_root: Path, python_executable: str | Path = sys.executable, parent=None):
        super().__init__(parent)
        self.project_root = Path(project_root).resolve(strict=True)
        self.python_executable = str(python_executable)
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._process_error)
        self._queued: list[Path] = []
        self._seen: set[Path] = set()
        self._active: Path | None = None
        self._output = ""

    @property
    def is_running(self) -> bool:
        return self._active is not None or self.process.state() != QProcess.ProcessState.NotRunning

    def enqueue_report(self, report: object) -> None:
        for root in movie_roots_from_report(report):
            if root in self._seen:
                continue
            self._seen.add(root)
            existing = completed_export_path(root)
            if existing is not None:
                self.status_changed.emit("already_exported", str(existing), "")
            else:
                self._queued.append(root)
                self.status_changed.emit("queued", str(root), "")
        self._start_next()

    def _start_next(self) -> None:
        if self.process.state() != QProcess.ProcessState.NotRunning or not self._queued:
            return
        self._active = self._queued.pop(0)
        self._output = ""
        self.status_changed.emit("running", str(self._active), "")
        self.busy_changed.emit(True)
        environment = QProcessEnvironment.systemEnvironment()
        self.process.setProcessEnvironment(environment)
        self.process.setWorkingDirectory(str(self.project_root))
        from .runtime_commands import helper_command
        command = helper_command('encode', [self._active], python_executable=self.python_executable)
        self.process.start(command[0], command[1:])

    def _process_error(self, error) -> None:
        if self._active is None or error != QProcess.ProcessError.FailedToStart:
            return
        detail = self.process.errorString() or "Не удалось запустить экспорт видео"
        self.status_changed.emit("failed", str(self._active), detail)
        self._active = None
        if not self._queued:
            self.busy_changed.emit(False)
        self._start_next()

    def _finished(self, exit_code: int, _exit_status) -> None:
        if self._active is None:
            return
        root = self._active
        self._output += bytes(self.process.readAll()).decode("utf-8", errors="replace")
        path = completed_export_path(root)
        if exit_code == 0 and path is not None:
            self.status_changed.emit("passed", str(path), "")
        else:
            detail = self._encoding_error(root) or self._output.strip()[-2000:] or f"Кодировщик завершился с кодом {exit_code}"
            self.status_changed.emit("failed", str(root), detail)
        self._active = None
        if not self._queued:
            self.busy_changed.emit(False)
        self._start_next()

    @staticmethod
    def _encoding_error(root: Path) -> str:
        try:
            report = json.loads((root / "encoding-report.json").read_text(encoding="utf-8"))
            return str(report.get("error") or report.get("reason") or "")
        except (OSError, ValueError, TypeError):
            return ""
