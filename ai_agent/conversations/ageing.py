"""Old dialogues: first their images become smaller, later the whole dialogue goes to the archive.

One rule for every executor. Nothing is deleted here: a person deletes dialogues in the data window
(``chat.session_retention``). ``screph_storage`` runs the pass, keeps the originals in the trash and the
receipts beside the dialogues; the tray's storage scheduler starts it as often as the pass of a project.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from functools import partial
import json
import logging
import os
from pathlib import Path
import time

from screph_storage import engine
from screph_storage.declaration import ProjectStorage
from screph_storage.planner import COMPRESSIBLE, Action, Plan
from screph_storage.policy import StoragePolicy
from screph_storage.walk import folder_bytes

from ..chat.session_retention import finish_deletions, native_history_outside
from ..chat.session_storage import (AREA_ID, RUNTIME_ACTIONS, dialogue_folders, dialogue_storage, last_used,
                                    packed_text, unfinished_reason)
from ..chat.workspace_store import AgentSessionPaths, AgentWorkspaceStore, archive_description
from .store import ConversationStore

DAY = 86400.0
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgeingPeriods:
    compress_images_days: int
    archive_days: int

    @classmethod
    def from_settings(cls, settings) -> "AgeingPeriods":
        return cls(settings.get_setting("ai_agent.history.compress_images_after_days", expected_type=int),
                   settings.get_setting("ai_agent.history.archive_after_days", expected_type=int))


def age_dialogues(sessions_root: str | Path, periods: AgeingPeriods, policy: StoragePolicy, *,
                  in_use: Collection[str] = (), now: float | None = None) -> dict:
    """One pass; returns its receipt. ``in_use``: dialogues this process works with. Another process
    keeps its own by ``mark_opened``."""
    finish_deletions(sessions_root)
    project = dialogue_storage(sessions_root)
    return engine.prune(project, policy, now=now, planner=lambda _free: plan_ageing(
        project, periods, in_use=in_use, now=now))


def plan_ageing(project: ProjectStorage, periods: AgeingPeriods, *, in_use: Collection[str] = (),
                now: float | None = None) -> Plan:
    now = time.time() if now is None else now
    plan = Plan(project=project)
    known, sizes = _saved_sizes(project), {}
    dialogues = []
    for entry in dialogue_folders(project.root):
        used = last_used(entry.path)
        if used is None:
            plan.skipped_folders.append(entry.name)
            continue
        saved = known.get(entry.name)
        size = saved[1] if saved and saved[0] == used else folder_bytes(entry.path)
        sizes[entry.name] = [used, size]
        dialogues.append((used, entry.name, size))
    for used, session_id, size in sorted(dialogues):
        folder = project.root / session_id
        age = (now - used) / DAY
        if age < min(periods.compress_images_days, periods.archive_days):
            continue
        if session_id == RUNTIME_ACTIONS or session_id in in_use or unfinished_reason(folder):
            plan.protected_files += 1
            plan.protected_bytes += size
            continue
        if age >= periods.compress_images_days:
            images = _images(project.root, session_id)
            if images:
                sizes.pop(session_id)  # measured again after they became smaller
            plan.actions.extend(Action(path, "compress", info.st_size, AREA_ID, "old_image",
                                       partial(_still_old, folder, used)) for path, info in images)
        if age >= periods.archive_days:
            plan.actions.append(Action(folder, "archive", size, AREA_ID, "old_dialogue",
                                       partial(_describe, project, session_id, used)))
    plan.managed_files, plan.managed_bytes = len(dialogues), sum(size for _, _, size in dialogues)
    plan.live_bytes = plan.managed_bytes
    _save_sizes(project, sizes)
    return plan


def _still_old(folder: Path, used: float) -> dict | None:
    """None when the dialogue is needed again: the plan can be many dialogues old by now."""
    return None if last_used(folder) != used or unfinished_reason(folder) else {}


def _describe(project: ProjectStorage, session_id: str, used: float) -> dict | None:
    """The dialogue's part of its archive record, None when it is needed again."""
    if _still_old(project.root / session_id, used) is None:
        return None
    try:
        store = AgentWorkspaceStore(sessions_root=project.root, session_id=session_id, mirror_project_history=False)
        binding = ConversationStore(store).read()
        described = archive_description(store.paths)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("agent.dialogue.not_archived: unreadable session_id=%s", session_id, exc_info=True)
        return None
    return dict(row=described["row"], title=described["title"], backend_id=binding["backend_id"],
                agent=binding.get("agent", ""),
                native_outside=native_history_outside(binding), search=packed_text(described["search"]))


def _images(root: Path, session_id: str) -> list[tuple[Path, os.stat_result]]:
    """Images of a dialogue and of its subagents."""
    found = []
    paths = AgentSessionPaths(root=root, session_id=session_id)
    try:
        with os.scandir(paths.attachment_files_dir) as entries:
            found = [(Path(entry.path), entry.stat()) for entry in entries if entry.is_file(follow_symlinks=False)
                     and Path(entry.name).suffix.lower() in COMPRESSIBLE]
    except FileNotFoundError:
        pass
    children = paths.session_dir / "subagents"
    for child in dialogue_folders(children):
        found += _images(children, child.name)
    return found


def _saved_sizes(project: ProjectStorage) -> dict[str, list]:
    """Sizes of dialogues by the time of their last use: a pass walks only the ones that changed."""
    try:
        rows = json.loads((project.state_path / "sizes.json").read_text(encoding="utf-8"))
        return {name: row for name, row in rows.items() if isinstance(row, list) and len(row) == 2}
    except (OSError, ValueError, AttributeError):
        return {}


def _save_sizes(project: ProjectStorage, sizes: dict[str, list]) -> None:
    try:
        (project.state_path / "sizes.json").write_text(json.dumps(sizes), encoding="utf-8")
    except OSError:
        logger.warning("agent.dialogue.sizes_not_saved", exc_info=True)
