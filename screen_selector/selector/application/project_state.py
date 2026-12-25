"""Which project is open and whether its work is on disk: one answer for the window.

The project row, the window title and any later surface take the name, the
phrase and the mark from here, so they cannot disagree. The path and the name
still belong to the Canvas and the unsaved mark to the window; this service
only reads them. It owns what nobody else remembers: the running save, the
reason it failed, the time of the stored record, that its file is gone and
which frames the record has.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from screen_selector.selector.application.frame_service import FINISHED_IMPORT_STATES
from screen_selector.selector.application.recording_control import RecordingState
from screen_selector.selector.persistence.result_project_adapter import (
    SOURCE_PROJECT_DIR_NAME,
)
from screen_selector.selector.project_io.file_lookup import look_for_files

MARK_UNWRITTEN = "●"
MARK_NEEDS_HELP = "!"

_RECORDING_STATES = frozenset({
    RecordingState.STARTING,
    RecordingState.RECORDING,
    RecordingState.PAUSED,
    RecordingState.STOPPING,
})


class ProjectPhase(StrEnum):
    """What the user has to know about the project now; one at a time."""

    OPENING = "opening"
    EMPTY = "empty"
    UNSAVED = "unsaved"
    SAVED = "saved"
    MODIFIED = "modified"
    SAVING = "saving"
    SAVE_FAILED = "save_failed"
    FILE_MISSING = "file_missing"
    RECORDING = "recording"


_SEMANTICS = {
    ProjectPhase.SAVED: "success",
    ProjectPhase.UNSAVED: "warning",
    ProjectPhase.MODIFIED: "warning",
    ProjectPhase.SAVE_FAILED: "danger",
    ProjectPhase.FILE_MISSING: "danger",
}


@dataclass(frozen=True)
class ProjectState:
    """Facts about the open project at one moment."""

    name: str = ""
    path: str = ""  # Empty until the project has a file of its own.
    recovered: bool = False  # The document came from the recovery copy.
    has_content: bool = False
    modified: bool = False
    opening: bool = False
    saving: bool = False
    recording: bool = False
    failure: str = ""
    file_missing: bool = False
    stored_at: datetime | None = None
    store_seconds: float | None = None
    recovery_at: datetime | None = None
    today: date | None = None  # The day the times are written against.

    @property
    def phase(self) -> ProjectPhase:
        if self.opening:
            return ProjectPhase.OPENING
        if self.saving:
            return ProjectPhase.SAVING
        if self.recording:
            return ProjectPhase.RECORDING
        if self.failure:
            return ProjectPhase.SAVE_FAILED
        if self.file_missing:
            return ProjectPhase.FILE_MISSING
        if not self.path:
            return ProjectPhase.UNSAVED if self.has_content else ProjectPhase.EMPTY
        return ProjectPhase.MODIFIED if self.modified else ProjectPhase.SAVED

    @property
    def has_unwritten_work(self) -> bool:
        """Something would be lost if the window disappeared now."""
        if self.opening:
            return False
        if self.path and not self.file_missing:
            return self.modified
        return self.has_content

    @property
    def mark(self) -> str:
        if self.phase in {ProjectPhase.SAVE_FAILED, ProjectPhase.FILE_MISSING}:
            return MARK_NEEDS_HELP
        return MARK_UNWRITTEN if self.has_unwritten_work else ""

    @property
    def semantic(self) -> str:
        """Meaning of the colour next to the phrase, as the icon theme names it."""
        return _SEMANTICS.get(self.phase, "muted")


def project_name(state: ProjectState) -> str:
    """The name to show; work of an unknown project is called what it is."""
    if state.opening:
        return ""
    if state.recovered and state.has_content:
        return QCoreApplication.translate("ProjectState", "Восстановленная работа")
    if state.name and not state.recovered:
        return state.name
    return QCoreApplication.translate("ProjectState", "Без имени")


def titled_name(state: ProjectState) -> str:
    """The name with its mark in front, for a window title."""
    return " ".join(part for part in (state.mark, project_name(state)) if part)


def _moment(moment: datetime, today: date | None) -> str:
    """A time today, otherwise the day; the year only when it differs."""
    if today is None or moment.date() == today:
        return moment.strftime("%H:%M")
    return moment.strftime("%d.%m" if moment.year == today.year else "%d.%m.%Y")


def _exact_moment(moment: datetime, today: date | None) -> str:
    day = _moment(moment, today)
    time = moment.strftime("%H:%M")
    return time if day == time else f"{day}, {time}"


def state_phrase(state: ProjectState) -> str:
    """One phrase about the project, the same on every surface."""
    phase = state.phase
    if phase is ProjectPhase.OPENING:
        return QCoreApplication.translate("ProjectState", "Открывается…")
    if phase is ProjectPhase.EMPTY:
        return QCoreApplication.translate("ProjectState", "Пустой проект")
    if phase is ProjectPhase.UNSAVED:
        return QCoreApplication.translate("ProjectState", "Ещё не сохранён")
    if phase is ProjectPhase.MODIFIED:
        return QCoreApplication.translate("ProjectState", "Есть изменения")
    if phase is ProjectPhase.SAVING:
        return QCoreApplication.translate("ProjectState", "Сохраняется…")
    if phase is ProjectPhase.SAVE_FAILED:
        return QCoreApplication.translate("ProjectState", "Ошибка сохранения")
    if phase is ProjectPhase.FILE_MISSING:
        return QCoreApplication.translate("ProjectState", "Файл не найден")
    if phase is ProjectPhase.RECORDING:
        return QCoreApplication.translate("ProjectState", "Идёт запись кадров")
    if state.stored_at is None:
        return QCoreApplication.translate("ProjectState", "Сохранён")
    moment = _moment(state.stored_at, state.today)
    if state.today is None or state.stored_at.date() == state.today:
        return QCoreApplication.translate("ProjectState", "Сохранён в {time}").format(time=moment)
    return QCoreApplication.translate("ProjectState", "Сохранён {date}").format(date=moment)


def state_explanation(state: ProjectState) -> str:
    """What stands behind the phrase; lines of plain text."""
    phase = state.phase
    lines: list[str] = []
    if phase is ProjectPhase.EMPTY:
        lines.append(QCoreApplication.translate("ProjectState", "Сохранять пока нечего."))
    elif phase is ProjectPhase.UNSAVED:
        if state.recovery_at is not None:
            lines.append(QCoreApplication.translate(
                "ProjectState",
                "Есть только в этом окне и в копии для восстановления от {time}.",
            ).format(time=_exact_moment(state.recovery_at, state.today)))
        else:
            lines.append(QCoreApplication.translate(
                "ProjectState", "Есть только в этом окне."))
    elif phase is ProjectPhase.MODIFIED:
        if state.stored_at is not None:
            lines.append(QCoreApplication.translate(
                "ProjectState", "Изменения не записаны с {time}.",
            ).format(time=_exact_moment(state.stored_at, state.today)))
    elif phase is ProjectPhase.SAVED:
        if state.stored_at is not None:
            lines.append(QCoreApplication.translate(
                "ProjectState", "Записан {time}.",
            ).format(time=_exact_moment(state.stored_at, state.today)))
        if state.store_seconds is not None and state.store_seconds >= 1:
            lines.append(QCoreApplication.translate(
                "ProjectState", "Запись заняла {seconds} с.",
            ).format(seconds=round(state.store_seconds)))
    elif phase is ProjectPhase.SAVE_FAILED:
        lines.append(state.failure)
        if state.path and not state.file_missing:
            lines.append(QCoreApplication.translate(
                "ProjectState", "На диске прежняя запись."))
    elif phase is ProjectPhase.FILE_MISSING:
        lines.append(QCoreApplication.translate(
            "ProjectState", "Файл перемещён или удалён."))
    elif phase is ProjectPhase.RECORDING:
        lines.append(QCoreApplication.translate(
            "ProjectState", "Остановите запись, чтобы сохранить проект."))
    if state.path and phase is not ProjectPhase.SAVING:
        lines.append(state.path)
    return "\n".join(line for line in lines if line)


def _record_file(entry: str) -> Path:
    """The file with the markup: a result project keeps it one folder deeper."""
    path = Path(entry)
    source = path.parent / SOURCE_PROJECT_DIR_NAME / path.name
    return source if source.is_file() else path


def _written_at(record: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(record.stat().st_mtime)
    except OSError:
        return None


class ProjectStateService(QObject):
    """Reads the owners of the open project and announces every difference."""

    changed = Signal(object)

    def __init__(self, window, *, parent: QObject | None = None, now=datetime.now):
        super().__init__(parent)
        self._window = window
        self._now = now
        self._state = ProjectState(opening=True)
        self._document: tuple[str, int] | None = None
        self._record: Path | None = None
        self._file_missing = False
        self._stored_at: datetime | None = None
        self._store_seconds: float | None = None
        self._saving_since: float | None = None
        self._failure = ""
        self._checking = False
        self._stored_frames: tuple[str, int] | None = None  # None: not known.
        self._reading_frames = False
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(0)
        self._soon.timeout.connect(self.refresh)

    @property
    def state(self) -> ProjectState:
        return self._state

    def refresh(self) -> ProjectState:
        """Read the owners again; surfaces hear only about a difference."""
        self._soon.stop()
        state = self._read()
        if state != self._state:
            self._state = state
            self.changed.emit(state)
        return state

    def refresh_soon(self) -> None:
        """One reading for a burst of signals."""
        if not self._soon.isActive():
            self._soon.start()

    def content_changed(self) -> None:
        """The Canvas gained or lost something; a project with a file tells nothing new."""
        if not self._state.path or self._state.file_missing:
            self.refresh_soon()

    # The frames: neither the unsaved mark nor the history knows about new ones.

    def frames_changed(self) -> None:
        """Recording reports every frame; only the first one changes the answer."""
        if self._state.phase is ProjectPhase.SAVED:
            self.refresh_soon()

    def frames_restored(self) -> None:
        """The opened project has given its frames to the timeline or still reads them."""
        self._follow()
        self._reading_frames = self._window.screen_capture_widget.is_media_import_pending()
        self._stored_frames = None if self._reading_frames else self._frames()
        self.refresh()

    def import_state_changed(self, payload: dict) -> None:
        if self._reading_frames and payload.get("state") in FINISHED_IMPORT_STATES:
            self._reading_frames = False
            self._stored_frames = self._frames()
        self.refresh_soon()

    def has_unwritten_frames(self) -> bool:
        """Frames were captured, imported or cleared since the project was opened or saved."""
        return self._stored_frames is not None and self._stored_frames != self._frames()

    def _frames(self) -> tuple[str, int]:
        capture = self._window.screen_capture_widget
        return capture.controller.model.frame_manager.source_session

    # One save of the project, reported by the save flow.

    def save_started(self) -> None:
        self._saving_since = monotonic()
        self.refresh()

    def save_failed(self, reason: str) -> None:
        """The project itself was not written; the previous record stays."""
        self._saving_since = None
        self._follow()  # The reason belongs to the document that is open now.
        self._failure = str(reason or "").strip() or QCoreApplication.translate(
            "ProjectState", "Причина записана в журнал.")
        self.refresh()

    def save_finished(self) -> None:
        """The record is on disk, whatever happens to the files made from it."""
        started, self._saving_since = self._saving_since, None
        self._follow()
        self._failure = ""
        self._file_missing = False
        self._reading_frames = False
        self._stored_frames = self._frames()
        self._store_seconds = None if started is None else monotonic() - started
        self._stored_at = (
            _written_at(self._record) if self._record is not None else None
        ) or self._now()
        self.refresh()

    def check_record(self) -> None:
        """Find out in the background whether the open project still has its file."""
        record = self._record
        if record is None or self._checking or self._saving_since is not None:
            return
        self._checking = True
        look_for_files((record,), self._on_record_checked)

    def _on_record_checked(self, values) -> None:
        found, = values
        (record, exists), = found.items()
        self._checking = False
        # The answer may come after another project was opened or saved.
        if record != self._record or self._saving_since is not None:
            return
        self._file_missing = not exists
        self.refresh()

    # Reading the owners.

    def _follow(self) -> str:
        """The open file; what was known about the document before it is forgotten."""
        canvas = self._window.canvas_controller
        entry = str(canvas.current_project_file_path or "")
        document = entry, canvas._project_generation
        previous, self._document = self._document, document
        if document == previous:
            return entry
        record = _record_file(entry) if entry else None
        replaced = previous is None or previous[1] != document[1]
        if record == self._record and not replaced:
            return entry  # The same project named by its result file.
        self._record = record
        self._failure = ""
        self._store_seconds = None
        self._stored_at = _written_at(record) if record is not None else None
        self._file_missing = record is not None and self._stored_at is None
        if replaced:
            self._reading_frames = False
            self._stored_frames = None
        return entry

    def _read(self) -> ProjectState:
        window = self._window
        canvas = getattr(window, "canvas_controller", None)
        handler = getattr(window, "action_handler", None)
        frames = getattr(window, "frame_service", None)
        if canvas is None or handler is None or frames is None or frames.startup_pending:
            return ProjectState(opening=True)
        from .project_save_flow_service import (
            has_project_content,
            is_recovery_document,
        )

        entry = self._follow()
        recovered = is_recovery_document(handler, entry)
        path = "" if recovered else entry
        history = getattr(window, "project_undo_service", None)
        recording = window.recording_state() in _RECORDING_STATES
        state = ProjectState(
            name=str(getattr(canvas, "current_project_name", None) or ""),
            path=path,
            recovered=recovered,
            # A project with a file has a record; reading its content is not needed.
            has_content=(not path or self._file_missing) and has_project_content(
                handler,
                # The recovery copy did not open: its frames are not in this window.
                unread_timeline=bool(entry) or recording,
            ),
            modified=bool(window.unsaved_changes)
            or (history is not None and not history.is_clean)
            or self.has_unwritten_frames(),
            saving=self._saving_since is not None,
            recording=recording,
            file_missing=bool(path) and self._file_missing,
            stored_at=self._stored_at if path else None,
            store_seconds=self._store_seconds if path else None,
            recovery_at=getattr(canvas.data_manager, "last_autosave_at", None),
            today=self._now().date(),
        )
        if not state.saving and not state.has_unwritten_work:
            self._failure = ""  # The file says the same as the window; nothing is at stake.
        return replace(state, failure=self._failure)
