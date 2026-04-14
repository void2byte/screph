from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer

from .runtime_parser import ClickermannRuntimeParser
from .session import ClickermannSession

logger = logging.getLogger(__name__)


class ClickermannRuntimeMonitor(QObject):
    def __init__(
        self,
        parent: Optional[QObject] = None,
        *,
        append_log: Optional[Callable[[str], None]] = None,
        set_status: Optional[Callable[[str, str], None]] = None,
        set_summary: Optional[Callable[[dict[str, object]], None]] = None,
        on_finished: Optional[Callable[[dict[str, object], Optional[int]], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._append_log = append_log
        self._set_status = set_status
        self._set_summary = set_summary
        self._on_finished = on_finished
        self._session: Optional[ClickermannSession] = None
        self._log_path: Optional[Path] = None
        self._log_offset = 0
        self._parser = ClickermannRuntimeParser()
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._poll)

    def start(self, session: ClickermannSession) -> None:
        self._session = session
        self._parser.reset()
        script_path = session.current_script_path()
        self._log_path = session.log_path()
        self._log_offset = 0
        if script_path is not None:
            self._append(
                f"Clickermann PID: {session.pid() or '?'}\nScript: {script_path}"
            )
        else:
            self._append(f"Clickermann PID: {session.pid() or '?'}")
        if self._log_path is not None:
            self._append(f"Log file: {self._log_path}")
            try:
                if self._log_path.exists():
                    self._log_offset = self._log_path.stat().st_size
            except Exception:
                self._log_offset = 0
        else:
            self._append("Log file: not configured (#logfile not found)")
        self._status("▶ Clickermann выполняется", "#4caf50")
        self._emit_summary()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._session = None
        self._log_path = None
        self._log_offset = 0

    def _append(self, text: str) -> None:
        if text and self._append_log is not None:
            self._append_log(text)

    def _status(self, text: str, color: str) -> None:
        if self._set_status is not None:
            self._set_status(text, color)

    def _emit_summary(self, payload: Optional[dict[str, object]] = None) -> None:
        if self._set_summary is not None:
            self._set_summary(payload or self._parser.snapshot())

    def snapshot(self) -> dict[str, object]:
        return self._parser.snapshot()

    def _poll(self) -> None:
        session = self._session
        if session is None:
            self._timer.stop()
            return

        log_path = self._log_path
        if log_path is not None:
            try:
                if log_path.exists():
                    with open(log_path, "rb") as fh:
                        fh.seek(self._log_offset)
                        chunk = fh.read()
                        self._log_offset = fh.tell()
                    if chunk:
                        try:
                            text = chunk.decode("utf-8")
                        except UnicodeDecodeError:
                            text = chunk.decode("cp1251", errors="replace")
                        self._append(text)
                        payload = self._parser.consume_text(text)
                        lines = [line.strip() for line in text.splitlines() if line.strip()]
                        if lines:
                            self._status(f"▶ Clickermann: {lines[-1]}", "#4caf50")
                        self._emit_summary(payload)
            except Exception:
                logger.exception("Failed to read Clickermann runtime log")

        try:
            exit_code = session.poll()
        except Exception:
            exit_code = None
        if exit_code is not None:
            self._append(f"[Clickermann exited with code {exit_code}]")
            self._status(f"Clickermann завершился: code={exit_code}", "gray")
            payload = self._parser.mark_finished(exit_code)
            self._emit_summary(payload)
            if self._on_finished is not None:
                try:
                    self._on_finished(payload, exit_code)
                except Exception:
                    logger.exception("Failed to publish Clickermann runtime finish")
            self.stop()
