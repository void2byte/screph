"""The person's stop of every agent, one for all Screph programs of a data folder.

The file is the stop: while it exists, no agent changes anything, whether the agent works in
this window, in a second Screph with the same folder or in the separate Screph Code process.
A check asks the file system for the file and never reads it, so damaged text cannot lift the stop.
Only the person lifts it. No Qt here: ``ui_common.agents_stop`` tells the windows.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import logging
import os
from pathlib import Path
import threading

from screph_process.messages import translate

logger = logging.getLogger(__name__)

CODE = "agent.control.all_stopped"  # the one refusal code of the stop, wherever an agent meets it


class GeneralStop:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.error = ""  # why the last command could not be written to the folder
        self._here = False  # holds in this program without the file: not written yet, or cannot be
        self._due = False  # a thread is on its way to write the file
        self._stops = 0
        self._mark = threading.Lock()  # the fields above; never held during file work
        self._files = threading.Lock()
        self._listeners: list[Callable[[], None]] = []

    def active(self) -> bool:
        if self._here:
            return True
        try:
            os.stat(self.path)
        except FileNotFoundError:
            return False
        except OSError:
            pass  # Nothing says that the person lifted the stop.
        return True

    @property
    def unwritten(self) -> bool:
        """The stop could not reach the folder: it holds here only, until this program ends."""
        return self._here and bool(self.error)

    def stop(self) -> None:
        """Any thread, at once: the observer of the emergency keys calls it. A thread writes the file."""
        with self._mark:
            self._here = True
            self._stops += 1
            due, self._due = self._due, True
            if not due:
                self.error = ""
        self._tell()
        if not due:
            threading.Thread(target=self._write, name="agents-stop", daemon=True).start()

    def release(self) -> bool:
        """Only the person's button. False: the stop stays, ``error`` says why."""
        stops = self._stops
        with self._files:
            if self._stops == stops:  # Otherwise the person has stopped the agents again meanwhile.
                try:
                    self.path.unlink(missing_ok=True)
                except OSError as error:
                    logger.warning("The stop of all agents could not be lifted: %s", error)
                    self.error = str(error)
                else:
                    self.error = ""
                    with self._mark:
                        if self._stops == stops:
                            self._here = False
        self._tell()
        return not self.active()

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """``listener()`` hears each command given in this program, in the thread which gave it."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    def _write(self) -> None:
        with self._files:
            with self._mark:
                self._due = False
                if not self._here:  # The person has lifted the stop already.
                    return
            error = ""
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(
                    f"The person stopped all agents at {now}.\n"
                    "Agents change nothing while this file exists. The button in Screph removes it.\n",
                    encoding="utf-8")
            except OSError as problem:
                logger.warning("The stop of all agents holds in this program only: %s", problem)
                error = str(problem)
            with self._mark:
                self.error = error
                if not error:
                    self._here = False  # The file holds the stop now, here and in every other program.
        if error:
            self._tell()

    def _tell(self) -> None:
        for listener in tuple(self._listeners):
            try:
                listener()
            except Exception:
                logger.exception("A listener of the stop of all agents failed")


def stopped_text() -> str:
    """The refusal for the person."""
    return translate("AgentMessages", "Все агенты остановлены. Чтобы они работали дальше, нажмите "
                                      "«Разрешить продолжить» в окне «Агенты».")


_shared: GeneralStop | None = None


def general_stop() -> GeneralStop:
    global _shared
    if _shared is None:
        from utils.app_paths import get_runtime_file

        _shared = GeneralStop(get_runtime_file("agents_stopped.txt"))
    return _shared
