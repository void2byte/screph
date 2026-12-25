"""The project state of a stand-in window: it only remembers what it was told."""

from __future__ import annotations


class ProjectStateRecorder:
    """Takes the reports of the save flow in place of ``ProjectStateService``."""

    def __init__(self) -> None:
        self.reports: list[str] = []

    def save_started(self) -> None:
        self.reports.append("started")

    def save_finished(self) -> None:
        self.reports.append("finished")

    def save_failed(self, reason: str) -> None:
        self.reports.append(f"failed: {reason}")
