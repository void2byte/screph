"""One cleanup pass of a declared project: purge expired trash, plan, move to trash, compress, archive.

Passes are serialized per project by an OS lock in ``<state_dir>/lock``; a receipt goes to
``<state_dir>/last.json`` and one line to ``history.jsonl``. ``spawn_if_due`` starts a detached,
low-priority pass when ``interval_hours`` have passed (a script launcher before every scenario, the
Screph app timer); it never raises, because housekeeping must not stop a scenario or the app.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Callable

from . import archive, space
from .declaration import ProjectStorage, load_declaration
from .locks import try_lock
from .planner import Action, Plan, plan
from .policy import StoragePolicy, StorageSettings, load_settings
from .references import scan_references
from .temporary import evict
from .trash import TrashBatch, purge, recorded_bytes, trash_root
from .walk import folder_bytes

RECEIPT = "last.json"
REQUESTED = "requested"


def compress_frame(path: Path, quality: int, trash: TrashBatch) -> tuple[str | None, int]:
    """PNG -> JPEG ``quality`` with 4:4:4 sampling beside it, keeping the PNG's times; the PNG goes to
    the trash. Returns (reason it was skipped or None, bytes saved)."""
    import cv2
    import numpy as np

    target = path.with_suffix(".jpg")
    if target.exists():
        return "target_exists", 0
    # cv2.imread cannot open a path with letters outside the system code page.
    source = np.fromfile(path, np.uint8)
    image = cv2.imdecode(source, cv2.IMREAD_UNCHANGED) if source.size else None
    if image is None:
        return "unreadable", 0
    if image.ndim == 3 and image.shape[2] == 4:
        if image[:, :, 3].min() != 255:
            return "transparent", 0
        image = image[:, :, :3]
    params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
    if hasattr(cv2, "IMWRITE_JPEG_SAMPLING_FACTOR"):
        params += [cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444]
    ok, data = cv2.imencode(".jpg", image, params)
    if not ok:
        return "encode_failed", 0
    info = path.stat()
    partial = target.with_name(target.name + ".part")
    partial.write_bytes(data.tobytes())
    os.utime(partial, ns=(info.st_atime_ns, info.st_mtime_ns))
    partial.replace(target)
    trash.put(path, action="compress", replacement=target)
    return None, info.st_size - len(data)


def execute(actions: list[Action], trash: TrashBatch, policy: StoragePolicy, *, deadline: float) -> dict:
    """Apply actions until ``deadline`` (monotonic); one attempt per file or folder. Moves first (fast),
    then frames, then whole folders to the archive."""
    counters = dict(trashed_files=0, trashed_bytes=0, compressed_files=0, compression_saved_bytes=0,
                    archived_folders=0, archived_bytes=0, archive_bytes=0,
                    failed_files=0, skipped_files=0, incomplete=False, issues=[])
    compress_available = True
    for action in sorted(actions, key=lambda item: ("trash", "compress", "archive").index(item.kind)):
        if time.monotonic() >= deadline:
            counters["incomplete"] = True
            break
        try:
            if action.kind == "trash":
                size = action.path.stat().st_size
                trash.put(action.path, action="trash")
                counters["trashed_files"] += 1
                counters["trashed_bytes"] += size
            elif action.kind == "archive":
                try:
                    saved = archive.pack(trash.project, action.path, trash, area_id=action.area_id,
                                         describe=action.describe)
                except archive.ArchiveError as error:
                    # In use, changed or not packable: the folder stays and the next pass tries again.
                    counters["skipped_files"] += 1
                    if len(counters["issues"]) < 20:
                        counters["issues"].append(dict(path=str(action.path), error=error.reason))
                    continue
                counters["archived_folders"] += 1
                counters["archived_bytes"] += saved["bytes"]
                counters["archive_bytes"] += saved["archive_bytes"]
            elif compress_available:
                if action.describe is not None and action.describe() is None:
                    counters["skipped_files"] += 1  # needed again since the plan
                    continue
                try:
                    skipped, saved = compress_frame(action.path, policy.jpeg_quality, trash)
                except ImportError:
                    compress_available = False
                    counters["issues"].append(dict(error="cv2 unavailable: frames not compressed"))
                    continue
                if skipped:
                    counters["skipped_files"] += 1
                else:
                    counters["compressed_files"] += 1
                    counters["compression_saved_bytes"] += saved
        except FileNotFoundError:
            counters["skipped_files"] += 1
        except OSError as error:
            counters["failed_files"] += 1
            if len(counters["issues"]) < 20:
                counters["issues"].append(dict(path=str(action.path), error=str(error)))
    return counters


def disk_shortage(project: ProjectStorage, policy: StoragePolicy, free_bytes: int | None = None) -> int:
    """Bytes missing up to ``min_free_gb``. The trash counts as free: a low disk empties it early."""
    if free_bytes is None:
        try:
            free_bytes = shutil.disk_usage(project.root).free
        except OSError:
            return 0
    missing = int(policy.min_free_gb * 2**30) - free_bytes
    return max(0, missing - folder_bytes(trash_root(project))) if missing > 0 else 0


def preview(project: ProjectStorage, policy: StoragePolicy, *, now: float | None = None,
            data_dirs: tuple[Path, ...] | None = None, use_cache: bool = True,
            free_bytes: int | None = None) -> Plan:
    """``data_dirs``: Screph data folders that may cite the project's files; default: the machine's
    settings (``StorageSettings.reference_data_dirs``)."""
    if data_dirs is None:
        data_dirs = load_settings().reference_data_dirs()
    references = scan_references(project, data_dirs=data_dirs, use_cache=use_cache)
    return plan(project, policy, references, now=now,
                shortage_bytes=disk_shortage(project, policy, free_bytes))


def prune(project: ProjectStorage, policy: StoragePolicy, *, now: float | None = None,
          max_minutes: float | None = None, data_dirs: tuple[Path, ...] | None = None,
          free_bytes: int | None = None,
          use_cache: bool = True, planner: Callable[[int | None], Plan] | None = None) -> dict:
    """One pass under the project's lock; returns the receipt (``status`` busy, done or incomplete).

    ``planner``: an owner whose folders age by its own rules (agent dialogues) gives the plan itself,
    from the free bytes left after the trash; the trash, the archive and the receipts stay common."""
    stream = try_lock(project.state_path / "lock")
    if stream is None:
        return dict(status="busy", project=str(project.root))
    try:
        started = time.monotonic()
        purged = purge(project, policy, now=now, free_bytes=free_bytes)
        # Before the long scan of citations: temporary output needs none and frees space at once.
        evicted = evict(project, policy, now=now,
                        free_bytes=None if free_bytes is None else free_bytes + purged["purged_bytes"])
        settled = archive.settle(project)
        left = None if free_bytes is None else free_bytes + purged["purged_bytes"] + evicted["bytes"]
        planned = planner(left) if planner is not None else preview(
            project, policy, now=now, data_dirs=data_dirs, use_cache=use_cache, free_bytes=left)
        trash = TrashBatch(project, now)
        try:
            minutes = policy.max_minutes if max_minutes is None else max_minutes
            # The limit covers the changes, not the scan of citations: on a busy machine the scan alone
            # can outlast it, and a pass counted from its start would then never remove anything.
            counters = execute(planned.actions, trash, policy, deadline=time.monotonic() + minutes * 60)
        finally:
            trash.close()
        counters["issues"] = purged.pop("issues") + evicted.pop("issues") + counters["issues"]
        status = "skipped_incomplete_references" if not planned.complete else (
            "incomplete" if counters["incomplete"] else "done")
        receipt = dict(status=status, project=str(project.root),
                       finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       elapsed_s=round(time.monotonic() - started, 1), trash_batch=trash.directory.name,
                       trash_purge=purged, temp_evicted=evicted, archive_settled=settled, **counters,
                       plan=planned.summary(), policy=policy.to_dict())
        (project.state_path / RECEIPT).write_text(json.dumps(receipt, ensure_ascii=False, indent=1, default=str),
                                                  encoding="utf-8")
        with (project.state_path / "history.jsonl").open("a", encoding="utf-8") as history:
            history.write(json.dumps({key: receipt[key] for key in (
                "finished_at", "status", "trash_batch", "trashed_files", "trashed_bytes", "compressed_files",
                "compression_saved_bytes", "archived_folders", "archived_bytes", "archive_bytes", "failed_files",
                "elapsed_s")} | dict(purged_bytes=purged["purged_bytes"], temp_bytes=evicted["bytes"],
                                     temp_failed=evicted["failed"])) + "\n")
        space.report(project, now=now, archive=archive.archived_bytes(project), trash=recorded_bytes(project),
                     live=None if planned.live_bytes is None else (
                         planned.live_bytes - counters["archived_bytes"] - counters["compression_saved_bytes"]))
        return receipt
    finally:
        stream.close()


def last_receipt(project: ProjectStorage) -> dict | None:
    path = project.state_path / RECEIPT
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def due(project: ProjectStorage, policy: StoragePolicy, *, now: float | None = None) -> bool:
    """True when the last pass started or finished more than ``interval_hours`` ago."""
    now = time.time() if now is None else now
    stamps = [path.stat().st_mtime for path in (project.state_path / RECEIPT, project.state_path / REQUESTED)
              if path.exists()]
    return not stamps or now - max(stamps) >= policy.interval_hours * 3600


def spawn_if_due(project_root: str | Path, python: str | None = None,
                 settings: StorageSettings | None = None) -> int | None:
    """Start one detached, low-priority ``python -m screph_storage run`` when due and allowed."""
    try:
        project = load_declaration(project_root)
        settings = load_settings() if settings is None else settings
        if (project is None or not settings.auto_cleanup or not settings.project_enabled(project.root)
                or not due(project, settings.policy)):
            return None
        project.state_path.mkdir(parents=True, exist_ok=True)
        (project.state_path / REQUESTED).write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")
        flags = 0
        if os.name == "nt":
            # A hidden console, not none: a venv python.exe is a launcher, and the
            # base interpreter it starts would open a visible console of its own
            # without one, take the focus and minimize a full-screen application.
            flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                     | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        library_root = Path(__file__).resolve().parents[1]
        environment = dict(os.environ)
        environment["PYTHONPATH"] = os.pathsep.join(filter(None, [str(library_root), environment.get("PYTHONPATH")]))
        process = subprocess.Popen([python or sys.executable, "-m", "screph_storage", "run", str(project.root)],
                                   cwd=project.root, env=environment, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                                   creationflags=flags)
        return process.pid
    except Exception:  # housekeeping never stops a scenario or the app
        return None


def keep(folder: str | Path, reason: str = "") -> Path:
    """Exempt one run or scratch folder from every pass with a ``KEEP`` file."""
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder.")
    marker = folder / "KEEP"
    marker.write_text(json.dumps(dict(reason=reason, at=datetime.now(timezone.utc).isoformat(timespec="seconds")),
                                 ensure_ascii=False), encoding="utf-8")
    return marker


def usage(project_root: str | Path) -> dict:
    """Disk usage of one project folder: bytes of images and of everything, links not followed."""
    from .walk import is_image, walk_files

    total = images = files = 0
    for path, info in walk_files(project_root):
        files += 1
        total += info.st_size
        if is_image(path):
            images += info.st_size
    try:
        free = shutil.disk_usage(project_root).free
    except OSError:
        free = None
    return dict(project=str(Path(project_root).absolute()), files=files, bytes=total, image_bytes=images,
                disk_free_bytes=free)
