"""Publish derived history files while the GUI continues appending audit records."""

import logging
from threading import Lock, Thread
from time import sleep

from .session_summary import write_workspace_session_summary
from .workspace_store import AgentWorkspaceStore, write_workspace_turn_process_files


logger = logging.getLogger(__name__)


class BackgroundHistoryPublication:
    """One writer for one controlled session, with at most one pending rebuild."""

    def __init__(self, paths, on_idle):
        # The worker must not share the GUI store's deferral scope.
        self.store = AgentWorkspaceStore(sessions_root=paths.root, session_id=paths.session_id,
                                         mirror_project_history=False)
        self._on_idle = on_idle
        self._lock = Lock()
        self._running = False
        self._pending = False
        self._summary = False
        self._turns = []

    @property
    def busy(self):
        with self._lock:
            return self._running

    def request(self, *, summary=False, turn=None):
        with self._lock:
            self._pending = True
            self._summary |= summary
            if turn is not None:
                self._turns.append(turn)
            if self._running:
                return
            self._running = True
            try:
                Thread(target=self._publish, name="agent-history-publication", daemon=False).start()
            except BaseException:
                self._running = False
                raise

    def _publish(self):
        while True:
            with self._lock:
                if not self._pending:
                    self._running = False
                    break
            # Requests for a preview, its approval and the next turn arrive in
            # bursts. Leave the disk available for their immediate audit writes.
            sleep(0.2)
            with self._lock:
                summary = self._summary
                turns, self._turns = self._turns, []
                self._pending = self._summary = False
            for turn in turns:
                try:
                    write_workspace_turn_process_files(self.store.paths, **turn)
                except Exception:
                    logger.exception("agent.history.turn_publication_failed turn=%s", turn["turn_id"])
            try:
                if summary:
                    write_workspace_session_summary(self.store)  # also publishes its index
                else:
                    self.store.refresh_session_index()
            except Exception:
                logger.exception("agent.history.publication_failed session=%s", self.store.session_id)
        self._on_idle()
