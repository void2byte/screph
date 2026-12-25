"""A finished action recording as a clip of the timeline.

The folder written by ``screph_action_recording`` stays the source of truth: the clip lists its
frames in the order in which they were taken, and the actions are read from the folder on request.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import shutil

from PySide6.QtCore import QCoreApplication

from ..domain.external_sources import SOURCE_KIND_IMAGE_FOLDER, MediaSourceSpec

RECORDINGS_FOLDER = Path("timeline-sources") / "recordings"
MANIFEST_FILE = "manifest.json"
EVENTS_FILE = "action_events.jsonl"
FRAMES_FILE = "action_frame_index.jsonl"
_FILES = (MANIFEST_FILE, EVENTS_FILE, FRAMES_FILE)
_WINDOW_NAME_LENGTH = 40
_SAVED_LIMIT = 20


class RecordingClipError(ValueError):
    """The folder cannot become a clip. ``code`` is stable, the text is for the user."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


@dataclass(frozen=True)
class ActionRecordingFolder:
    folder: Path
    state: str
    window: str
    machine: str
    started_at: str
    description: str
    actions: int
    frames: tuple[Path, ...]  # every picture once, in the order of time

    @property
    def label(self) -> str:
        """The name of the clip until the user gives another one."""
        name = self.window if len(self.window) <= _WINDOW_NAME_LENGTH else self.window[:_WINDOW_NAME_LENGTH - 1] + "…"
        return QCoreApplication.translate("RecordingClip", "Запись действий: {window}").format(
            window=name or self.folder.name)


def is_action_recording(folder: str | Path) -> bool:
    folder = Path(folder)
    return (folder / FRAMES_FILE).is_file() and (folder / MANIFEST_FILE).is_file()


def _rows(path: Path):
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:  # the last line of a recording that was cut off
                continue
            if isinstance(row, dict):
                yield row


def _frame_file(folder: Path, row: dict) -> Path | None:
    """The picture of an index row; a row never leads out of the folder."""
    name = Path(str(row.get("path") or "")).name
    return folder / name if name and row.get("disk_save_status") != "failed" else None


def read_recording(folder: str | Path) -> ActionRecordingFolder:
    folder = Path(folder).expanduser().resolve()
    if not is_action_recording(folder):
        raise RecordingClipError("recording_not_found", QCoreApplication.translate(
            "RecordingClip", "В этой папке нет записи действий: {folder}").format(folder=folder))
    try:
        manifest = json.loads((folder / MANIFEST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecordingClipError("recording_unreadable", str(exc)) from None
    taken: dict[Path, tuple[int, int]] = {}
    for order, row in enumerate(_rows(folder / FRAMES_FILE)):
        path = _frame_file(folder, row)
        if path is not None and path not in taken and path.is_file():
            taken[path] = int(row.get("capture_elapsed_ms") or 0), order
    window, source = manifest.get("window") or {}, manifest.get("source") or {}
    return ActionRecordingFolder(
        folder=folder, state=str(manifest.get("state") or ""),
        window=str(window.get("title") or window.get("process") or ""),
        machine="" if source.get("kind", "local") == "local" else str(source.get("name") or ""),
        started_at=str(manifest.get("session_started_at") or ""),
        description=str(manifest.get("description") or ""), actions=int(manifest.get("action_count") or 0),
        frames=tuple(sorted(taken, key=taken.__getitem__)))


def saved_recordings(root: Path) -> list[dict]:
    """The newest recordings lying in a folder, by their manifests alone. ``id`` is the folder's name."""
    try:
        folders = sorted((path for path in Path(root).iterdir() if path.name.startswith("actions_")),
                         key=lambda path: path.name, reverse=True)
    except OSError:
        return []
    rows = []
    for folder in folders:
        try:
            manifest = json.loads((folder / MANIFEST_FILE).read_text(encoding="utf-8"))
            window, source = manifest.get("window") or {}, manifest.get("source") or {}
            rows.append({
                "id": folder.name, "folder": str(folder), "state": manifest.get("state"),
                "window": {name: window.get(name) for name in ("title", "process")},
                "machine": {name: source.get(name) for name in ("kind", "name")},
                "started_at": manifest.get("session_started_at"), "description": manifest.get("description"),
                "actions": manifest.get("action_count"), "frames": manifest.get("frame_count")})
        except (OSError, ValueError, AttributeError):  # not a recording, or one that is being written
            continue
        if len(rows) == _SAVED_LIMIT:
            break
    return rows


def take_into_project(recording: ActionRecordingFolder, project_folder: Path,
                      cancelled: Callable[[], bool] = lambda: False) -> ActionRecordingFolder:
    """Copy the recording beside the project. The original stays; a recording of this project is used as is."""
    project_folder = Path(project_folder).resolve()
    if recording.folder.is_relative_to(project_folder):
        return recording
    target = project_folder / RECORDINGS_FOLDER / recording.folder.name
    if is_action_recording(target):
        return read_recording(target)
    part = target.with_name(target.name + ".part")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    try:
        for path in (*recording.frames, *(recording.folder / name for name in _FILES)):
            if cancelled():
                raise RecordingClipError("cancelled", QCoreApplication.translate(
                    "RecordingClip", "Добавление записи отменено"))
            if path.is_file():
                shutil.copy2(path, part / path.name)
        part.rename(target)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return read_recording(target)


def recording_clip_spec(recording: ActionRecordingFolder, *, label: str = "",
                        description: str | None = None) -> MediaSourceSpec:
    if not recording.frames:
        raise RecordingClipError("recording_has_no_frames", QCoreApplication.translate(
            "RecordingClip", "В записи нет кадров: {folder}").format(folder=recording.folder))
    return MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER, path=str(recording.folder), frame_count=len(recording.frames),
        resolved_frame_paths=tuple(map(str, recording.frames)), label=label.strip() or recording.label,
        description=(recording.description if description is None else description).strip())


def recorded_steps(folder: str | Path, positions: dict[str, int] | None = None) -> list[dict]:
    """The actions of a recording in time order, each with its frames.

    ``positions`` maps file names to frames of the timeline; a frame without a position was removed
    from the clip.
    """
    folder = Path(folder)
    frames: dict[str, list[dict]] = {}
    rows = []
    for row in _rows(folder / FRAMES_FILE):
        path = _frame_file(folder, row)
        if path is None:
            continue
        frame = {"phase": str(row.get("phase") or ""), "file": path.name,
                 **({"pointer": row["pointer"]} if row.get("pointer") else {})}
        if positions is not None:
            frame["frame_index"] = positions.get(path.name)
        event = str(row.get("event_id") or "")
        if event:
            frames.setdefault(event, []).append(frame)
        else:  # the start and the end of the recording belong to no action
            rows.append({"time_ms": int(row.get("capture_elapsed_ms") or 0),
                         "type": str(row.get("event_type") or ""), "frames": [frame]})
    names = ("event_id", "type", "time_ms", "button", "key", "x", "y", "delta", "axis", "duration_ms",
             "modifiers", "origin", "text_input_event_count", "requested_by", "note")
    for event in _rows(folder / EVENTS_FILE):
        rows.append({**{name: event[name] for name in names if event.get(name) not in (None, "")},
                     "frames": frames.pop(str(event.get("event_id") or ""), [])})
    return sorted(rows, key=lambda row: int(row.get("time_ms") or 0))
