"""When to offer the person a cleanup of old dialogues: rarely, and only when it would help.

The numbers are the shared estimate of ``screph_storage.space``: no file is walked here and the disk is
asked at most once an hour on the whole machine. The offer never deletes anything.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import time

from screph_storage import space
from screph_storage.locks import try_lock
from screph_storage.space import SpaceEstimate

from ..chat.session_storage import dialogue_storage

GIB = 2 ** 30
LOW_DISK_BYTES = 10 * GIB
WORTH_CLEANING_BYTES = 2 * GIB
TOO_MUCH_BYTES = 20 * GIB
OFFER_EVERY_S = 7 * 86400.0
logger = logging.getLogger(__name__)


def dialogue_bytes(estimate: SpaceEstimate) -> int:
    """Dialogues with their archive. Dialogues no pass has measured yet count as nothing."""
    return (estimate.live_bytes or 0) + estimate.archive_bytes


def disk_is_short(estimate: SpaceEstimate) -> bool:
    """The disk is nearly full and the dialogues are large enough for their cleanup to help."""
    return estimate.free_bytes < LOW_DISK_BYTES and dialogue_bytes(estimate) >= WORTH_CLEANING_BYTES


def trash_is_the_reason(estimate: SpaceEstimate) -> bool:
    """Whether emptying the trash frees more. On a short disk it does not matter: there every pass already
    empties the trash early, and the dialogues are what only the person can delete."""
    return not disk_is_short(estimate) and estimate.trash_bytes > dialogue_bytes(estimate)


def worth_offering(estimate: SpaceEstimate) -> bool:
    return disk_is_short(estimate) or dialogue_bytes(estimate) + estimate.trash_bytes > TOO_MUCH_BYTES


def claim_offer(sessions_root: str | Path, *, now: float | None = None) -> SpaceEstimate | None:
    """The numbers to show, at most once a week for all windows and processes; None: show nothing.
    The week starts here, so call it only when the line can be seen. Not for the GUI thread."""
    now = time.time() if now is None else now
    project = dialogue_storage(sessions_root)
    path = project.state_path / "cleanup-offer.json"
    if _shown_this_week(path, now) or space.saved(project) is None:
        return None  # no pass has measured these dialogues yet: there is nothing to say about them
    estimate = space.estimate(project, now=now)
    if estimate is None or not worth_offering(estimate):
        return None
    try:
        stream = try_lock(project.state_path / "cleanup-offer.lock")
        if stream is None:
            return None  # another window is showing it
        with stream:
            if _shown_this_week(path, now):
                return None
            path.write_text(json.dumps(dict(shown_at=now)), encoding="utf-8")
    except OSError:
        logger.warning("agent.dialogue.cleanup_offer_not_saved", exc_info=True)
        return None  # without the date the line would return every hour
    return estimate


def _shown_this_week(path: Path, now: float) -> bool:
    try:
        # A clock set back leaves a date in the future: the line stays silent then too.
        return abs(now - float(json.loads(path.read_text(encoding="utf-8"))["shown_at"])) < OFFER_EVERY_S
    except (OSError, ValueError, KeyError, TypeError):
        return False
