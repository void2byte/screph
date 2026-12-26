"""Where agent dialogues are kept and archived: ``<sessions root>/<session id>``.

``.storage`` beside the dialogues holds their archive and trash; ``screph_storage`` owns both. Here is
only what a dialogue is for them: when it was last used, what is still unfinished in it, and what its
archived row shows. An executor's own history may lie inside the folder (OpenHands) and then goes with
it, or outside (Codex keeps its threads itself) and then is not touched.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
from pathlib import Path
import stat
import time
from typing import Any, Collection
import zlib

from screph_storage import archive
from screph_storage.declaration import ProjectStorage, StorageArea

STATE_DIR = ".storage"
AREA_ID = "dialogues"
OPENED = "last_opened"
# Actions applied outside any dialogue (``ai_agent.history``). Nobody opens this folder, and it is written to
# without a look at the archive, so it never ages.
RUNTIME_ACTIONS = "runtime_actions"
_MAX_ACTIONS_BYTES = 16 * 1024 * 1024
logger = logging.getLogger(__name__)
# Rows of unchanged archive records, by record file: (mtime_ns, size) and the row.
_ARCHIVED_ROWS: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}


def dialogue_storage(sessions_root: str | Path) -> ProjectStorage:
    return ProjectStorage(root=Path(sessions_root).absolute(), state_dir=STATE_DIR,
                          areas=(StorageArea(AREA_ID, "runs", "."),))


def dialogue_folders(sessions_root: str | Path) -> list[os.DirEntry]:
    """Folders of the sessions root; a leading dot marks housekeeping."""
    try:
        with os.scandir(sessions_root) as entries:
            return [entry for entry in entries if entry.is_dir() and not entry.name.startswith(".")]
    except OSError:
        return []


def last_used(session_dir: str | Path) -> float | None:
    """Time of the last message, event or opening: each writes a file at the top of the folder. None when
    the folder is not a dialogue. The text of the index would answer too, but it grows with the dialogue."""
    newest, is_dialogue = 0.0, False
    try:
        with os.scandir(session_dir) as entries:
            for entry in entries:
                if entry.is_file(follow_symlinks=False):
                    is_dialogue |= entry.name == "session.json"
                    newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
    except FileNotFoundError:
        return None
    return newest if is_dialogue else None


def owning_dialogue(sessions_root: str | Path, session_id: str) -> tuple[Path, str]:
    """The root and id of the whole dialogue: a subagent's own dialogue lies inside its parent's folder."""
    root = Path(sessions_root)
    while root.name == "subagents":
        session_id, root = root.parent.name, root.parent.parent
    return root, session_id


def mark_opened(sessions_root: str | Path, session_id: str) -> bool:
    """A dialogue on screen does not age, in this process or another. False when it has no folder: it is
    new or archived."""
    root, session_id = owning_dialogue(sessions_root, session_id)
    try:
        (root / session_id / OPENED).write_text(f"{time.time():.0f}\n", encoding="ascii")
    except FileNotFoundError:
        return False
    except OSError:
        logger.warning("agent.dialogue.opening_not_marked session_id=%s", session_id, exc_info=True)
        return (root / session_id).is_dir()
    return True


def unfinished_reason(session_dir: str | Path) -> str:
    """What still waits in a dialogue, "" when nothing does. Ageing, the archive step and manual cleanup
    all ask here and nowhere else, so a new reason to keep a dialogue belongs in this function."""
    pending = [Path(session_dir)]
    while pending:
        folder = pending.pop()
        unresolved = _has_unresolved_actions(folder)
        if unresolved is not False:
            return "invalid_actions" if unresolved is None else "unresolved_action"
        if _waits_for_answer(folder):
            return "unanswered_message"
        pending.extend(Path(entry.path) for entry in dialogue_folders(folder / "subagents"))
    return ""


def _has_unresolved_actions(session_dir: Path) -> bool | None:
    path = session_dir / "actions.jsonl"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or info.st_size > _MAX_ACTIONS_BYTES):
        return None
    try:
        rows = [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]
    except (OSError, ValueError):
        return None
    if not all(isinstance(row, dict) for row in rows):
        return None
    resolved = {str(row["metadata"].get("source_action_record_id") or "")
                for row in rows if isinstance(row.get("metadata"), dict)}
    return any(
        str(row.get("status") or "").strip().lower() == "blocked"
        and row.get("error_code") == "agent.confirmation_required"
        and (not str(row.get("id") or "").strip() or str(row["id"]).strip() not in resolved)
        for row in rows)


def _waits_for_answer(session_dir: Path) -> bool:
    """Whether the person or an agent has not been answered yet (ADR-051)."""
    from ..conversations.message_log import MessageLog

    log = MessageLog("")
    try:
        with (session_dir / "messages.jsonl").open("rb") as stream:
            for line in stream:
                if b'"log"' in line:
                    log.apply(json.loads(line)["log"])
    except FileNotFoundError:
        return False
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("agent.dialogue.messages_unreadable path=%s", session_dir, exc_info=True)
        return True  # nobody can tell, so it stays
    return log.unanswered


def is_archived(sessions_root: str | Path, session_id: str) -> bool:
    root = Path(sessions_root)
    return (not (root / session_id).exists()
            and archive.archive_path(dialogue_storage(root), session_id).is_file())


def restore_dialogue(sessions_root: str | Path, session_id: str) -> Path:
    """Return a dialogue from the archive for work. Raises ``screph_storage.ArchiveError``. Reads and writes the
    whole dialogue: not for the GUI thread."""
    folder = archive.restore(dialogue_storage(sessions_root), session_id)
    mark_opened(sessions_root, session_id)  # or the next pass would take it away again
    return folder


def archived_rows(sessions_root: str | Path, live: Collection[str] = (), *, search_text: bool = False
                  ) -> list[dict[str, Any]]:
    """List rows of archived dialogues, from their records; no archive is opened. ``live``: ids with a
    folder, which is the dialogue itself while an archive is being made or returned."""
    rows, seen = [], set()
    project = dialogue_storage(sessions_root)
    for entry in archive.record_files(project):
        session_id = entry.name.removesuffix(".json")
        if session_id in live:
            continue
        try:
            info = entry.stat()
            identity = info.st_mtime_ns, info.st_size
            cached = _ARCHIVED_ROWS.get(entry.path)
            if search_text or cached is None or cached[0] != identity:
                saved = archive.record(project, session_id)
                if saved is None:
                    continue
                data = saved["data"]
                row = dict(data["row"], archived=True, title=data["title"], backend_id=data["backend_id"],
                           agent=data["agent"])
                cached = identity, row
                _ARCHIVED_ROWS[entry.path] = cached
                if search_text:
                    row = dict(row, search_text=unpacked_text(data["search"]))
            else:
                row = cached[1]
        except (OSError, ValueError, KeyError, TypeError, archive.ArchiveError):
            logger.warning("agent.dialogue.archive_record_unreadable path=%s", entry.path, exc_info=True)
            continue
        seen.add(entry.path)
        rows.append(dict(row))
    prefix = str(archive.archive_root(project)) + os.sep
    for key in [key for key in _ARCHIVED_ROWS if prefix in key and key not in seen]:
        _ARCHIVED_ROWS.pop(key, None)
    return rows


def archived_search_text(sessions_root: str | Path, session_id: str) -> str:
    """Read the text stored beside a packed dialogue without restoring it or changing the list cache."""
    try:
        saved = archive.record(dialogue_storage(sessions_root), session_id)
        return unpacked_text(saved["data"]["search"]) if saved is not None else ""
    except (OSError, ValueError, KeyError, TypeError, archive.ArchiveError):
        logger.warning("agent.dialogue.archive_search_unreadable session_id=%s", session_id, exc_info=True)
        return ""


def packed_text(text: str) -> str:
    return base64.b64encode(zlib.compress(text.encode("utf-8"), 9)).decode("ascii")


def unpacked_text(value: str) -> str:
    try:
        return zlib.decompress(base64.b64decode(value)).decode("utf-8")
    except (binascii.Error, zlib.error) as error:
        raise ValueError("The search text of an archived dialogue is damaged.") from error
