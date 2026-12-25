"""Recordings of user actions into folders, as the capture window and agents drive them.

A recording runs in a process of ``screph_action_recording`` and outlives Screph; its registry and
its folder are the truth, this owner only starts it, asks it and turns its folder into a clip. Slow
steps are jobs on worker threads: a job is a dictionary with ``state`` running, completed or failed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import fields
import logging
from pathlib import Path
import threading
import time

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QObject, QTimer, Signal
from shiboken6 import isValid

from ui_common.worker_result import WorkerResult
from .recording_clip import (
    read_recording, recorded_steps, recording_clip_spec, saved_recordings, take_into_project)
from .temporal_source_service import CaptureTemporalSourceService

logger = logging.getLogger(__name__)

POLL_MS = 1000
FIRST_ANSWER_S = 0.4
SHOWN_TIMEOUT_S = 20.0
KEPT_JOBS = 40
COMMANDS = ("pause", "resume", "snapshot", "describe", "stop")
LOCAL = {"kind": "local", "name": "local"}


class FolderRecordingError(RuntimeError):
    """``code`` is stable, the text is for the user."""

    def __init__(self, code: str, text: str = ""):
        super().__init__(text or message_for(code))
        self.code = code


_MESSAGES = {
    "mode_not_allowed": QT_TRANSLATE_NOOP(
        "FolderRecordings",
        "Запись действий доступна только в общем режиме и режиме автоматизации GUI."),
    "platform_not_supported": QT_TRANSLATE_NOOP("FolderRecordings", "Запись действий работает только на Windows."),
    "machine_unavailable": QT_TRANSLATE_NOOP(
        "FolderRecordings",
        "Компьютер недоступен. Проверьте адрес и вход по ключу SSH без вопросов."),
    "window_not_found": QT_TRANSLATE_NOOP("FolderRecordings", "Такое окно не открыто на выбранном компьютере."),
    "window_minimized": QT_TRANSLATE_NOOP("FolderRecordings", "Окно свёрнуто. Разверните его и повторите."),
    "window_required": QT_TRANSLATE_NOOP("FolderRecordings", "Выберите окно для записи."),
    "command_required": QT_TRANSLATE_NOOP("FolderRecordings", "Введите команду подключения."),
    "start_timeout": QT_TRANSLATE_NOOP("FolderRecordings", "Запись не ответила вовремя."),
    "capture_timeout": QT_TRANSLATE_NOOP("FolderRecordings", "Окно не дало снимка."),
    "snapshot_timeout": QT_TRANSLATE_NOOP("FolderRecordings", "Окно не дало снимка."),
    "connection_lost": QT_TRANSLATE_NOOP(
        "FolderRecordings",
        "Связь с компьютером прервалась. Уже полученные кадры сохранены."),
    "recording_ended": QT_TRANSLATE_NOOP("FolderRecordings", "Запись уже закончилась."),
    "no_recording": QT_TRANSLATE_NOOP("FolderRecordings", "Эта запись не идёт."),
    "recording_running": QT_TRANSLATE_NOOP("FolderRecordings", "Запись ещё идёт. Сначала остановите её."),
    "project_folder_unavailable": QT_TRANSLATE_NOOP(
        "FolderRecordings",
        "У проекта нет папки. Сохраните проект и повторите."),
    "capture_insert_requires_media_timeline": QT_TRANSLATE_NOOP(
        "FolderRecordings",
        "На таймлайне кадры живой записи, к ним нельзя добавить клип. Экспортируйте их в папку "
        "или очистите таймлайн."),
    "capture_timeline_busy": QT_TRANSLATE_NOOP(
        "FolderRecordings",
        "Таймлайн занят: остановите запись, поток или импорт и повторите."),
    "capture_frame_gap_inside_clip": QT_TRANSLATE_NOOP(
        "FolderRecordings",
        "Запись нельзя вставить внутрь другого клипа."),
    "stale_capture_source": QT_TRANSLATE_NOOP("FolderRecordings", "Таймлайн изменился. Выберите место заново."),
    "import_failed": QT_TRANSLATE_NOOP("FolderRecordings", "Не удалось открыть кадры записи на таймлайне."),
}
_UNKNOWN = QT_TRANSLATE_NOOP("FolderRecordings", "Действие не выполнено: {code}")


def message_for(code: str, fallback: str = "") -> str:
    code = str(code).split(":")[0]
    if code in _MESSAGES:
        return QCoreApplication.translate("FolderRecordings", _MESSAGES[code])
    return fallback or QCoreApplication.translate("FolderRecordings", _UNKNOWN).format(code=code)


def error_row(error: BaseException) -> dict:
    code = str(getattr(error, "code", "") or (error.args[0] if type(error) is ValueError and error.args else "")
               or type(error).__name__).split(":")[0]
    return {"error_code": code, "error": message_for(code, str(error)), "details": str(error)}


class FolderRecordings(QObject):
    """One owner per Selector window. All methods are called on the GUI thread and return at once."""

    changed = Signal()  # the list of recordings or their states
    job_finished = Signal(object)

    def __init__(self, capture, *, project_folder: Callable[[], Path | None], allowed: Callable[[], bool],
                 frame_pending: Callable[[], bool] = lambda: False, parent: QObject | None = None):
        """``frame_pending`` tells whether the chosen timeline frame is still on its way to Canvas."""
        super().__init__(parent)
        self._capture, self._project_folder, self._allowed = capture, project_folder, allowed
        self._frame_pending = frame_pending
        self._jobs: dict[str, dict] = {}
        self._job_number = 0
        self._recordings: dict[str, dict] = {}
        self._to_timeline: dict[str, dict] = {}  # recordings that become clips when they end
        self._asked_at = 0.0
        self._asking = False
        self.watched = False  # a window shows the states now
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self.refresh)

    # State

    def blocker(self) -> str:
        """Why recording is impossible now, as a code, or nothing."""
        from screph_process.platform_support import supports_action_recording

        if not self._allowed():
            return "mode_not_allowed"
        return "" if supports_action_recording() else "platform_not_supported"

    def _require(self) -> None:
        if blocker := self.blocker():
            raise FolderRecordingError(blocker)

    def recordings(self) -> list[dict]:
        """The last known states: running recordings first, then the ones that ended while Screph watched."""
        newest_first = sorted((dict(row) for row in self._recordings.values()), key=lambda row: row["id"], reverse=True)
        return sorted(newest_first, key=lambda row: not row["running"])

    def saved(self) -> list[dict]:
        """Recordings in the chosen folder that Screph did not see: of an earlier run or of the command."""
        seen = {Path(row["folder"]).name for row in self._recordings.values()}
        return [row for row in saved_recordings(self.default_folder()) if row["id"] not in seen]

    def job(self, job_id: str) -> dict | None:
        job = self._jobs.get(job_id)
        return dict(job) if job else None

    def jobs(self) -> list[dict]:
        return [dict(job) for job in self._jobs.values()]

    @property
    def busy(self) -> bool:
        return any(job["state"] == "running" for job in self._jobs.values())

    def default_folder(self) -> Path:
        from screph_action_recording.control import default_output

        chosen = self._settings().folder_path
        return Path(chosen) if chosen else default_output()

    def _settings(self):
        return self._capture.model.capture_settings.action_sequence_settings

    def set_watched(self, watched: bool) -> None:
        self.watched = bool(watched)
        if watched:
            self.refresh()
        self._pace()

    def _pace(self) -> None:
        wanted = self.watched or any(row["running"] for row in self._recordings.values())
        if wanted != self._timer.isActive():
            self._timer.start() if wanted else self._timer.stop()

    def refresh(self) -> None:
        """Ask the running recordings for their states on a worker thread."""
        if self._asking:
            return
        self._asking = True
        self._start_thread(_running_states, self._take_states)

    def read_now(self, timeout: float = FIRST_ANSWER_S) -> list[dict]:
        """Fresh states for a caller that waits. A recording that does not answer in time keeps its last state."""
        found: list = []
        reader = threading.Thread(target=lambda: found.append(_running_states()), daemon=True)
        reader.start()
        reader.join(timeout)
        if found:
            self._take_states((found[0], None), asked=False)
        return self.recordings()

    def _take_states(self, answer, asked: bool = True) -> None:
        if asked:
            self._asking = False
        states, error = answer
        if error is not None:
            logger.warning("The recordings did not answer: %s", error)
            return
        before = self._recordings
        rows = {row["id"]: {**row, "running": True} for row in states}
        for key, row in before.items():
            if key not in rows:
                rows[key] = {**row, **_ended_state(row["folder"])} if row["running"] else row
        self._recordings = rows
        self._asked_at = time.monotonic()
        for key, row in rows.items():
            if not row["running"] and key in self._to_timeline:
                self._add_ended(key, row)
        if rows != before:
            self.changed.emit()
        self._pace()

    def _add_ended(self, key: str, row: dict) -> None:
        details = self._to_timeline.pop(key)
        try:
            self.add_to_timeline(row["folder"], **details)
        except (FolderRecordingError, ValueError) as error:
            logger.warning("The recording was not added to the timeline: %s", error)
            self._finish(self._new_job("add", folder=row["folder"]), None, error)

    # Jobs

    def _new_job(self, kind: str, **facts) -> dict:
        self._job_number += 1
        job = {"job_id": f"recording-{self._job_number}", "kind": kind, "state": "running", **facts}
        self._jobs[job["job_id"]] = job
        for old in [key for key, row in self._jobs.items() if row["state"] != "running"][:-KEPT_JOBS]:
            del self._jobs[old]
        return job

    def _start_thread(self, work, take) -> None:
        # The window may be gone before the answer comes.
        result = WorkerResult(lambda answer: take(answer) if isValid(self) else None)

        def run():
            try:
                answer = work(), None
            except Exception as error:
                answer = None, error
            result.deliver(*answer)

        threading.Thread(target=run, name="folder-recording", daemon=True).start()

    def _run(self, kind: str, work, then=None, **facts) -> dict:
        """Do ``work`` on a thread. ``then(job, result)`` continues on the GUI thread and gives the result."""
        job = self._new_job(kind, **facts)

        def take(answer):
            result, error = answer
            if error is None and then is not None:
                try:
                    result = then(job, result)
                except (FolderRecordingError, RuntimeError, ValueError, OSError) as failure:
                    error = failure
                if error is None and result is None:
                    return  # the continuation finishes the job itself
            self._finish(job, result, error)

        self._start_thread(work, take)
        return dict(job)

    def _finish(self, job: dict, result, error: BaseException | None = None) -> None:
        if job["state"] != "running":
            return
        if error is not None:
            if not isinstance(error, (FolderRecordingError, RuntimeError, ValueError, OSError)):
                logger.error("A recording job failed: %s", job["kind"], exc_info=error)
            job.update(state="failed", **error_row(error))
        else:
            job.update(state="completed", result=result)
        self.job_finished.emit(dict(job))

    # Machines and windows

    def machines(self) -> list[dict]:
        """This computer and the names of the user's SSH configuration."""
        from screph_action_recording.machines import known_ssh_hosts

        names = list(dict.fromkeys(filter(None, (self._settings().folder_machine, *known_ssh_hosts()))))
        return [dict(LOCAL), *({"kind": "ssh", "name": name} for name in names)]

    def list_windows(self, machine: dict | None = None) -> dict:
        self._require()
        machine = _checked_machine(machine)

        def work():
            from screph_action_recording import list_windows
            from screph_action_recording.machines import machine_from

            return list_windows(machine_from(machine))
        return self._run("windows", work, machine=_public(machine))

    # Recording

    def start(self, *, machine: dict | None = None, window: dict, folder: str = "", description: str = "",
              overlay: bool | None = None, notice_seconds: float | None = None, to_timeline: bool = False,
              label: str = "") -> dict:
        """Start a recording. ``to_timeline`` turns it into a clip as soon as it ends."""
        self._require()
        machine = _checked_machine(machine)
        if not any(window.get(name) for name in ("process", "title", "pid", "handle", "foreground")):
            raise FolderRecordingError("window_required")
        settings = self._settings()
        output = Path(folder).expanduser() if folder else self.default_folder()
        overlay = settings.show_overlay if overlay is None else bool(overlay)
        notice = settings.overlay_notice_seconds if notice_seconds is None else max(0, notice_seconds)

        def work():
            from screph_action_recording import WindowChoice
            from screph_action_recording.control import start_background_recording
            from screph_action_recording.machines import machine_from
            from screph_action_recording.options import RecordingOptions

            options = RecordingOptions(**{field.name: getattr(settings, field.name)
                                          for field in fields(RecordingOptions)})
            recording = start_background_recording(
                machine_from(machine), window=WindowChoice.from_dict(window), output=output,
                description=description.strip(), options=options, overlay=overlay, notice_seconds=notice)
            return recording.status()

        def started(_job, state):
            if to_timeline:
                self._to_timeline[state["id"]] = {"label": label}
            self._capture.model.capture_settings.update_action_sequence_settings(
                folder_path=folder or None, folder_machine=machine["name"] if machine["kind"] == "ssh" else "")
            self._put_state(state)
            return state
        return self._run("start", work, started, machine=_public(machine))

    def _put_state(self, state: dict) -> None:
        running = state["state"] in {"starting", "recording", "paused"}
        self._recordings[state["id"]] = {**self._recordings.get(state["id"], {}), **state, "running": running}
        if not running and state["id"] in self._to_timeline:
            self._add_ended(state["id"], self._recordings[state["id"]])
        self.changed.emit()
        self._pace()

    def command(self, recording: str, operation: str, *, text: str = "") -> dict:
        """Pause, resume, snapshot, describe or stop a running recording, given by its id or folder."""
        if operation not in COMMANDS:
            raise ValueError(f"Unknown recording command: {operation}")

        def work():
            from screph_action_recording.control import find_recording

            found = find_recording(recording or None)
            answer = found.describe(text) if operation == "describe" else getattr(found, operation)()
            return answer if "folder" in answer else found.status()

        def answered(_job, state):
            self._put_state(state)
            return state
        return self._run(operation, work, answered, recording=recording)

    def keep_for_timeline(self, recording: str, wanted: bool) -> None:
        """Whether this running recording becomes a clip when it ends."""
        if wanted:
            self._to_timeline.setdefault(recording, {})
        else:
            self._to_timeline.pop(recording, None)

    # Timeline

    def _source(self) -> dict:
        return CaptureTemporalSourceService(self._capture.model.frame_manager).revision_snapshot()

    def add_to_timeline(self, folder: str, *, label: str = "", description: str | None = None,
                        frame_gap: int | None = None) -> dict:
        """Copy a finished recording beside the project and put it on the timeline as one clip.

        Without ``frame_gap`` the clip goes to the end, whatever happened to the timeline meanwhile.
        """
        project = self._project_folder()
        if project is None:
            raise FolderRecordingError("project_folder_unavailable")
        self._capture.playback_controller.stop_playback()
        before = self._source()
        self._capture.insert_folder_clip(None, frame_gap=frame_gap, expected_source=before, apply=False)

        def work():
            from screph_action_recording.control import find_recording
            from screph_action_recording.session import RecordingFailed

            try:
                find_recording(folder)
            except RecordingFailed:
                return take_into_project(read_recording(folder), project)
            raise FolderRecordingError("recording_running")

        def copied(job, recording):
            if self._project_folder() != project:
                raise FolderRecordingError("stale_capture_source")
            self._capture.playback_controller.stop_playback()
            spec = recording_clip_spec(recording, label=label, description=description)
            facts = {"folder": str(recording.folder), "label": spec.label, "description": spec.description,
                     "frame_count_added": len(recording.frames), "actions": recording.actions}
            receipt = self._capture.insert_folder_clip(
                spec, frame_gap=frame_gap, expected_source=self._source() if frame_gap is None else before,
                on_added=lambda row: self._finish_when_shown(job, {**row, **facts}))
            if receipt["state"] == "opening":
                self._watch_import(job)
            return None
        return self._run("add", work, copied, folder=str(folder))

    def _finish_when_shown(self, job: dict, result: dict) -> None:
        """The clip stands on the timeline. The job ends when Canvas shows its frame: until then the
        image under the markup may still change, and an agent's next command would be refused."""
        job["result"], deadline = result, time.monotonic() + SHOWN_TIMEOUT_S

        def look():
            if self._frame_pending() and time.monotonic() < deadline:
                QTimer.singleShot(100, self, look)
            else:
                self._finish(job, result)
        QTimer.singleShot(0, self, look)

    def _watch_import(self, job: dict) -> None:
        """An import that ends without its clip has failed; its owner shows the reason."""
        def look():
            if job["state"] != "running" or "result" in job:
                return
            if self._capture.has_pending_media_import():
                QTimer.singleShot(200, self, look)
            else:
                self._finish(job, None, FolderRecordingError("import_failed"))
        QTimer.singleShot(200, self, look)

    def clip_steps(self, clip_id: str) -> dict:
        """The recorded actions behind a clip with the timeline frames that show them."""
        manager = self._capture.model.frame_manager
        rows = [row for row in zip(manager.get_timeline_media_clips(), manager.get_timeline_media_source_specs())
                if row[0]["clip_id"] == clip_id]
        if not rows:
            raise ValueError("capture_clip_missing")
        clip, spec = rows[0]
        paths = spec.resolved_frame_paths[spec.source_start_frame:spec.source_start_frame + int(clip["frame_count"])]
        positions = {Path(path).name: int(clip["start_frame"]) + index for index, path in enumerate(paths)}
        recording = read_recording(clip["source_path"])
        return {"clip_id": clip_id, "label": clip["label"], "description": clip["description"],
                "folder": str(recording.folder), "window": recording.window, "machine": recording.machine,
                "frame_range": [clip["start_frame"], clip["end_frame"]],
                "steps": recorded_steps(recording.folder, positions)}


def _checked_machine(machine: dict | None) -> dict:
    from screph_action_recording.machines import machine_from

    machine = dict(machine or LOCAL)
    if machine.get("kind") == "command" and not machine.get("command"):
        raise FolderRecordingError("command_required")
    try:
        return {**machine, **machine_from(machine).describe()}
    except (KeyError, ValueError) as error:
        raise FolderRecordingError("machine_unavailable", message_for("machine_unavailable")) from error


def _public(machine: dict) -> dict:
    """A connection command may carry secrets: it is not repeated in states and logs."""
    return {name: machine[name] for name in ("kind", "name") if name in machine}


def _running_states() -> list[dict]:
    from screph_action_recording.control import active_recordings

    return [recording.last for recording in active_recordings()]


def _ended_state(folder: str) -> dict:
    from screph_action_recording.control import read_manifest

    row = {"running": False, "state": "interrupted"}
    try:
        manifest = read_manifest(folder)
    except (OSError, ValueError):
        return row
    state = str(manifest.get("state") or "")
    return {**row, "state": state if state not in {"starting", "recording", "paused"} else "interrupted",
            "actions": manifest.get("action_count", 0), "frames": manifest.get("frame_count", 0),
            "error": manifest.get("error", ""), "stop_reason": manifest.get("stop_reason", "")}
