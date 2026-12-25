"""Automatic project storage passes while Screph runs (setting "Clean up automatically").

Every 30 minutes (first look two minutes after start) each declared, enabled project whose last pass
is older than ``interval_hours`` gets one pass on a daemon thread, one project at a time. The owner is
``screph_storage``: the pass moves files to the project's own trash, never deletes at once, and touches
nothing any Screph data folder cites. The dialogues of the agent get a pass at the same interval by the
periods of the agent's settings, also when the cleanup of projects is off: it only compresses and
archives them. The tray also registers this Screph's data folder in the storage
settings, so passes started by other programs (an application program's launcher) read its projects and timelines.
"""

from __future__ import annotations

from functools import partial
import logging
import sys
import threading

from PySide6.QtCore import QObject, QTimer

import screph_storage
from screph_storage import engine
from utils.app_paths import get_runtime_data_dir

logger = logging.getLogger(__name__)
FIRST_LOOK_MS = 2 * 60 * 1000
LOOK_EVERY_MS = 30 * 60 * 1000


class ProjectStorageScheduler(QObject):
    def __init__(self, settings_manager, parent=None) -> None:
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._thread: threading.Thread | None = None
        self._stopped = False
        self._timer = QTimer(self)
        self._timer.setInterval(LOOK_EVERY_MS)
        self._timer.timeout.connect(self.look)
        # Owned timers, not QTimer.singleShot: stop() makes every pending look inert.
        self._first = QTimer(self)
        self._first.setSingleShot(True)
        self._first.setInterval(FIRST_LOOK_MS)
        self._first.timeout.connect(self.look)

    def start(self) -> None:
        # Nothing is read or written at start: the first look comes two minutes later.
        self._timer.start()
        self._first.start()

    def stop(self) -> None:
        self._stopped = True
        self._timer.stop()
        self._first.stop()

    def look(self) -> None:
        if self._stopped or (self._thread is not None and self._thread.is_alive()):
            return
        self._register_data_dir()
        try:
            settings = screph_storage.load_settings()
        except (OSError, ValueError):
            logger.warning("project_storage.settings_unreadable", exc_info=True)
            return
        due = []
        if settings.auto_cleanup:
            from data_privacy_center.providers.project_storage import declared_projects

            due = [project for project in declared_projects((get_runtime_data_dir() / "projects",))
                   if settings.project_enabled(project.root) and engine.due(project, settings.policy)]
        dialogues = self._dialogue_pass(settings.policy)
        if not due and dialogues is None:
            return
        self._thread = threading.Thread(target=self._run, args=(due, settings, dialogues),
                                        name="project-storage-pass", daemon=True)
        self._thread.start()

    def _dialogue_pass(self, policy):
        """The pass over agent dialogues when one is due. What windows hold open is asked here, on the GUI
        thread that owns them."""
        root = get_runtime_data_dir() / "runtime" / "ai_assistant" / "sessions"
        if not root.is_dir():
            return None
        from ai_agent.chat.session_storage import dialogue_storage
        from ai_agent.conversations.ageing import AgeingPeriods, age_dialogues

        if not engine.due(dialogue_storage(root), policy):
            return None
        coordination = sys.modules.get("ai_agent.conversations.coordination")  # no window: nothing to import for
        in_use = coordination.conversation_coordinator().sessions_in_use(root) if coordination else ()
        return partial(age_dialogues, root, AgeingPeriods.from_settings(self._settings_manager), policy, in_use=in_use)

    def _run(self, projects, settings, dialogues) -> None:
        if dialogues is not None:
            try:
                receipt = dialogues()
                logger.info("agent.dialogues.pass %s archived=%s compressed=%s", receipt.get("status"),
                            receipt.get("archived_folders"), receipt.get("compressed_files"))
            except Exception:
                logger.exception("agent.dialogues.pass_failed")
        dirs = settings.reference_data_dirs()
        for project in projects:
            if self._stopped:
                return
            try:
                receipt = engine.prune(project, settings.policy, data_dirs=dirs)
                logger.info("project_storage.pass %s %s trashed=%s compressed=%s", project.root,
                            receipt.get("status"), receipt.get("trashed_files"), receipt.get("compressed_files"))
            except Exception:
                logger.exception("project_storage.pass_failed %s", project.root)

    def _register_data_dir(self) -> None:
        try:
            settings = screph_storage.load_settings()
            own = get_runtime_data_dir()
            if own.is_dir():
                updated = settings.with_data_dir(own)
                if updated is not settings:
                    screph_storage.save_settings(updated)
        except (OSError, ValueError):
            logger.warning("project_storage.data_dir_not_registered", exc_info=True)


__all__ = ["ProjectStorageScheduler"]
