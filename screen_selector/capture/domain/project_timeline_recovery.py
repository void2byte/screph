"""Explicit recovery of a saved project timeline whose sources moved or vanished.

A project copied to another computer keeps absolute timeline paths of the old
location. Planning searches each missing source at the same relative position
below the project folder and its ancestors; it only checks presence and the
recorded size. Content proof is a separate step over recorded fingerprints.
Nothing here changes Capture: the caller applies ``recovered_state`` only
after the user explicitly chooses recovery, because unavailable sources are
dropped from the recovered timeline.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import os
from pathlib import Path
import stat
from typing import Callable

from .clip_groups import retain_clip_groups
from .external_sources import SOURCE_KIND_IMAGE_FOLDER, MediaSourceSpec
from .project_timeline_state import ProjectTimelineState, build_project_timeline_state
from .source_fingerprint import (
    FingerprintCancelledError,
    SourceVerificationLevel,
    fingerprint_file,
    fingerprint_folder_members,
)

STATUS_AVAILABLE = "available"
STATUS_RELOCATED = "relocated"
STATUS_UNAVAILABLE = "unavailable"

REASON_MISSING = "missing"
REASON_SIZE_MISMATCH = "size_mismatch"

CONTENT_CHECK_FILE_SHA256 = "sha256"
CONTENT_CHECK_FOLDER_SHA256 = "folder_members_sha256_v1"
_CONTENT_LEVELS = {SourceVerificationLevel.CONTENT_SHA256.value, "content_verified"}


@dataclass(frozen=True)
class TimelineSourceRecovery:
    """Recovery decision for one saved source and its timeline clip."""

    index: int
    stored_path: str
    status: str
    frame_count: int
    source: MediaSourceSpec
    reason: str = ""
    content_check: str = ""

    @property
    def retained(self) -> bool:
        return self.status != STATUS_UNAVAILABLE


@dataclass(frozen=True)
class ProjectTimelineRecoveryPlan:
    state: ProjectTimelineState
    project_dir: str
    items: tuple[TimelineSourceRecovery, ...]
    relocations: tuple[tuple[str, str], ...] = ()

    def _frames(self, predicate) -> int:
        return sum(item.frame_count for item in self.items if predicate(item))

    @property
    def total_frames(self) -> int:
        return self._frames(lambda _item: True)

    @property
    def relocated_frames(self) -> int:
        return self._frames(lambda item: item.status == STATUS_RELOCATED)

    @property
    def unchecked_relocated_frames(self) -> int:
        return self._frames(
            lambda item: item.status == STATUS_RELOCATED and not item.content_check
        )

    @property
    def lost_frames(self) -> int:
        return self._frames(lambda item: item.status == STATUS_UNAVAILABLE)

    @property
    def unavailable(self) -> tuple[TimelineSourceRecovery, ...]:
        return tuple(item for item in self.items if item.status == STATUS_UNAVAILABLE)

    @property
    def content_checked(self) -> tuple[TimelineSourceRecovery, ...]:
        return tuple(
            item for item in self.items
            if item.status == STATUS_RELOCATED and item.content_check
        )

    def recovered_state(self) -> ProjectTimelineState:
        """Timeline of the retained sources; unavailable clips are removed.

        Relocation alone keeps the timeline revision: frame identity and order
        do not change. Dropping a source is an edit and gets a new revision.
        """
        state = self.state
        dropped = any(not item.retained for item in self.items)
        revision = state.timeline_revision + (1 if dropped else 0)
        kept = [item for item in self.items if item.retained]
        if not kept:
            return build_project_timeline_state(
                sources=(), clips=(), frame_count=0, current_frame=0,
                timeline_id=state.timeline_id, timeline_revision=revision, kind="empty",
            )
        clips = []
        old_start = new_start = 0
        current = 0
        for item in self.items:
            if old_start <= state.current_frame < old_start + item.frame_count:
                offset = state.current_frame - old_start if item.retained else 0
                current = new_start + offset
            if item.retained:
                clip = dict(state.clips[item.index])
                clip.pop("start_frame", None)
                clip.pop("end_frame", None)
                clip["source_path"] = item.source.path
                clips.append(clip)
                new_start += item.frame_count
            old_start += item.frame_count
        return build_project_timeline_state(
            sources=[item.source for item in kept],
            clips=clips,
            frame_count=new_start,
            current_frame=min(current, new_start - 1),
            timeline_id=state.timeline_id,
            timeline_revision=revision,
            saved_at=state.saved_at,
            kind="media",
            clip_groups=retain_clip_groups(list(state.clip_groups), clips),
        )


def plan_project_timeline_recovery(
    state: ProjectTimelineState,
    project_dir: str | Path,
) -> ProjectTimelineRecoveryPlan:
    """Decide per source: in place, found elsewhere, or unavailable. Reads no content."""
    if state.kind != "media":
        raise ValueError("Only a media timeline references recoverable sources.")
    locator = _SourceLocator(Path(project_dir))
    items = []
    for index, (source, clip) in enumerate(zip(state.sources, state.clips)):
        status, spec, reason = locator.recover(source)
        items.append(TimelineSourceRecovery(
            index=index,
            stored_path=source.path,
            status=status,
            frame_count=int(clip["frame_count"]),
            source=spec,
            reason=reason,
            content_check=_content_check(source) if status == STATUS_RELOCATED else "",
        ))
    return ProjectTimelineRecoveryPlan(
        state=state,
        project_dir=str(project_dir),
        items=tuple(items),
        relocations=locator.relocations(),
    )


def verify_relocated_content(
    plan: ProjectTimelineRecoveryPlan,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[str, ...]:
    """Return relocated paths whose bytes differ from the recorded fingerprint.

    Sources without a recorded content fingerprint are not checked; the plan
    reports them separately. Raises ``FingerprintCancelledError`` on cancel.
    """
    checked = plan.content_checked
    mismatches: list[str] = []
    for done, item in enumerate(checked, start=1):
        if is_cancelled is not None and is_cancelled():
            raise FingerprintCancelledError("Timeline recovery verification cancelled.")
        spec = item.source
        try:
            if item.content_check == CONTENT_CHECK_FOLDER_SHA256:
                actual = fingerprint_folder_members(
                    spec.resolved_frame_paths, root=spec.path, is_cancelled=is_cancelled,
                )
            else:
                actual = fingerprint_file(spec.path, is_cancelled=is_cancelled)
        except FingerprintCancelledError:
            raise
        except (OSError, ValueError, RuntimeError):
            mismatches.append(spec.path)
        else:
            if actual.digest.lower() != spec.fingerprint_digest.lower() or (
                spec.fingerprint_size_bytes and actual.size_bytes != spec.fingerprint_size_bytes
            ):
                mismatches.append(spec.path)
        if progress is not None:
            progress(done, len(checked))
    return tuple(mismatches)


def _content_check(source: MediaSourceSpec) -> str:
    level = source.fingerprint_verification_level
    if level not in _CONTENT_LEVELS or not source.fingerprint_digest:
        return ""
    if source.kind == SOURCE_KIND_IMAGE_FOLDER:
        return CONTENT_CHECK_FOLDER_SHA256 if (
            source.fingerprint_algorithm == CONTENT_CHECK_FOLDER_SHA256
        ) else ""
    return CONTENT_CHECK_FILE_SHA256 if source.fingerprint_algorithm == "sha256" else ""


def _required_frames(source: MediaSourceSpec) -> tuple[str, ...]:
    frames = source.resolved_frame_paths
    if frames and source.segment_frame_count > 0:
        start = max(0, int(source.source_start_frame))
        frames = frames[start:start + int(source.segment_frame_count)]
    return tuple(frames)


class _SourceLocator:
    """Find a moved file at the same relative position below project ancestors.

    Candidates are ``ancestor / tail`` where ``tail`` is a suffix of the stored
    path with at least one directory. The nearest ancestor and the longest
    tail win. A prefix mapping found once is tried first for later sources.
    Linked directories are never followed.
    """

    def __init__(self, project_dir: Path) -> None:
        current = Path(os.path.normpath(str(project_dir.absolute())))
        roots = []
        while True:
            roots.append(current)
            if current.parent == current:
                break
            current = current.parent
        self._roots = tuple(roots)
        # (casefolded old prefix, new root, old prefix as stored for display)
        self._mappings: list[tuple[tuple[str, ...], Path, tuple[str, ...]]] = []
        self._dirs: dict[str, bool] = {}
        self._links: dict[str, bool] = {}

    def relocations(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (str(Path(*shown)) if shown else "", str(root))
            for _prefix, root, shown in self._mappings
        )

    def recover(self, source: MediaSourceSpec) -> tuple[str, MediaSourceSpec, str]:
        required = _required_frames(source)
        path_exists = Path(source.path).exists()
        if path_exists and all(Path(path).exists() for path in required):
            return STATUS_AVAILABLE, source, ""
        folder = source.kind == SOURCE_KIND_IMAGE_FOLDER
        new_path = source.path
        reason = REASON_MISSING
        if not path_exists:
            size = 0 if folder else int(source.fingerprint_size_bytes or 0)
            found, rejected_by_size = self._locate(source.path, folder=folder, size=size)
            if found is None:
                return STATUS_UNAVAILABLE, source, (
                    REASON_SIZE_MISMATCH if rejected_by_size else REASON_MISSING
                )
            new_path = str(found)
        frames = tuple(
            self._member(member, source.path, new_path) for member in source.resolved_frame_paths
        )
        relocated = replace(source, path=new_path, resolved_frame_paths=frames)
        if any(not Path(path).exists() for path in _required_frames(relocated)):
            return STATUS_UNAVAILABLE, source, reason
        return STATUS_RELOCATED, relocated, ""

    def _member(self, member: str, old_folder: str, new_folder: str) -> str:
        if Path(member).exists():
            return member
        try:
            relative = Path(member).relative_to(old_folder)
        except ValueError:
            relative = None
        if relative is not None:
            candidate = Path(new_folder) / relative
            if candidate.is_file():
                return str(candidate)
        found, _ = self._locate(member, folder=False, size=0)
        return str(found) if found is not None else member

    def _locate(self, stored: str, *, folder: bool, size: int) -> tuple[Path | None, bool]:
        parts = Path(stored).parts
        if len(parts) < 3 or not Path(stored).is_absolute():
            return None, False
        rejected_by_size = False
        folded = tuple(part.casefold() for part in parts)
        for prefix, root, _shown in self._mappings:
            if folded[:len(prefix)] == prefix and len(parts) - len(prefix) >= 2:
                candidate = root.joinpath(*parts[len(prefix):])
                verdict = self._accept(candidate, folder, size)
                if verdict is True and not self._traverses_link(candidate, root):
                    return candidate, False
                rejected_by_size |= verdict is None
        for root in self._roots:
            for start in range(1, len(parts) - 1):
                tail = parts[start:]
                if any(part in {"..", "."} for part in tail):
                    continue
                candidate = root.joinpath(*tail)
                if os.path.normcase(str(candidate)) == os.path.normcase(stored):
                    continue
                if not self._dir_exists(candidate.parent):
                    continue
                verdict = self._accept(candidate, folder, size)
                if verdict is None:
                    rejected_by_size = True
                if verdict is not True or self._traverses_link(candidate, root):
                    continue
                self._mappings.append((folded[:start], root, parts[:start]))
                return candidate, False
        return None, rejected_by_size

    def _dir_exists(self, path: Path) -> bool:
        key = os.path.normcase(str(path))
        if key not in self._dirs:
            self._dirs[key] = path.is_dir()
        return self._dirs[key]

    def _traverses_link(self, candidate: Path, root: Path) -> bool:
        """Whether a directory between ``root`` and the accepted candidate is a link.

        The candidate itself was already checked by ``_accept`` from its lstat.
        """
        current = candidate.parent
        while current != root and current.parent != current:
            key = os.path.normcase(str(current))
            if key not in self._links:
                self._links[key] = _is_link(current)
            if self._links[key]:
                return True
            current = current.parent
        return False

    @staticmethod
    def _accept(candidate: Path, folder: bool, size: int) -> bool | None:
        """True: usable; False: absent or a link; None: present with another recorded size.

        One ``lstat`` per candidate: on SMB every metadata call is a round trip.
        """
        try:
            info = os.lstat(candidate)
        except OSError:
            return False
        if _is_reparse_point(info):
            return False
        if folder:
            return stat.S_ISDIR(info.st_mode)
        if not stat.S_ISREG(info.st_mode):
            return False
        if size and info.st_size != size:
            return None
        return True


def _is_link(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or _is_reparse_point(info)


def _is_reparse_point(info: os.stat_result) -> bool:
    """Symlinks and junctions (Windows reparse points) are never followed."""
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(
        attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


__all__ = [
    "CONTENT_CHECK_FILE_SHA256",
    "CONTENT_CHECK_FOLDER_SHA256",
    "ProjectTimelineRecoveryPlan",
    "REASON_MISSING",
    "REASON_SIZE_MISMATCH",
    "STATUS_AVAILABLE",
    "STATUS_RELOCATED",
    "STATUS_UNAVAILABLE",
    "TimelineSourceRecovery",
    "plan_project_timeline_recovery",
    "verify_relocated_content",
]
