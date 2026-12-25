"""Proof that the autosave on disk already holds the open project.

Closing the window may skip its synchronous save only on this proof. Anything
that cannot be compared raises or differs, and the caller then saves in full.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
import hashlib
import os
from pathlib import Path
import pickle
from typing import NamedTuple

import networkx
from PySide6.QtGui import QImage

from screen_selector.capture.domain.project_timeline_state import (
    project_timeline_state_is_saved,
)

# The writer replaces these from the PNG it stores, and a restored timeline
# replaces them from its frame, so they name the same pixels differently. The
# pixels themselves and every other capture field take part in the comparison.
_SOURCE_IDENTITY_KEYS = frozenset({
    "primary_source_image_id", "source_image_hash", "source_image_ref",
    "source_image_sha256", "source_screenshot_id", "timestamp",
})
# The same identity again, as Canvas session state.
_CANVAS_SESSION_FIELDS = frozenset({
    "image_source", "source_revision", "_geometry_source_revision",
})


class _Digest:
    def __init__(self) -> None:
        self._sha256 = hashlib.sha256()

    def write(self, data) -> int:
        self._sha256.update(data)
        return len(data)

    def hexdigest(self) -> str:
        return self._sha256.hexdigest()


class _ContentPickler(pickle.Pickler):
    """Equal content gives equal bytes, however the copies share objects."""

    def __init__(self, sink: _Digest) -> None:
        super().__init__(sink, protocol=5)
        self.fast = True

    def reducer_override(self, value):
        if isinstance(value, QImage):
            return QImage, (
                value.width(), value.height(), value.format().value,
                value.devicePixelRatio(), value.colorTable(),
                bytes(value.constBits() or b""),
            )
        if isinstance(value, networkx.Graph):  # Its adjacency maps are cyclic.
            return type(value), (
                list(value.nodes(data=True)), list(value.edges(data=True)), value.graph,
            )
        return NotImplemented


def _digest_of(content) -> str:
    digest = _Digest()
    _ContentPickler(digest).dump(content)
    return digest.hexdigest()


class AutosaveContent(NamedTuple):
    """What a snapshot holds; the rows of its stored images apart, a save gives them new places."""

    digest: str
    image_rows: str

    def with_image_rows(self, rows) -> "AutosaveContent":
        return self._replace(image_rows=_digest_of(list(rows or ())))


def autosave_content(snapshot) -> AutosaveContent:
    """Every writer input except the timeline and source identity.

    The timeline is compared with its own sidecar, see ``AutosaveReceipt``.
    """
    content = {item.name: getattr(snapshot, item.name) for item in fields(snapshot)}
    del content["project_timeline_state"]
    for name in ("current_capture_context", "prepared_capture_context"):
        content[name] = {
            key: value for key, value in sorted(content[name].items())
            # CanvasImageContext reads an absent field and an empty one alike.
            if key not in _SOURCE_IDENTITY_KEYS and key != "source_images"
            and value not in (None, "", {}, [])
        }
    content["canvas_controller"] = {
        key: value for key, value in vars(snapshot.canvas_controller).items()
        if key not in _CANVAS_SESSION_FIELDS
    }
    return AutosaveContent(_digest_of(content), "").with_image_rows(
        snapshot.current_capture_context.get("source_images"))


def _files(root: Path, *, recursive: bool) -> dict[str, tuple[int, int]]:
    result: dict[str, tuple[int, int]] = {}
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if recursive:
                        pending.append(Path(entry.path))
                    continue
                # Not DirEntry.stat(): Windows may serve it from a stale directory record.
                stat = os.stat(entry.path, follow_symlinks=False)
                result[entry.path] = (stat.st_size, stat.st_mtime_ns)
    return result


def _stored_state(autosave_path: str, snapshot) -> dict[str, tuple[int, int]]:
    """Files of the autosave, and of the project its materials are copied from."""
    from .project_cv_store import get_artifact_storage

    autosave = Path(autosave_path).absolute()
    result = _files(autosave.parent, recursive=False)
    roots = {Path(get_artifact_storage(str(autosave))[1])}
    if snapshot.current_project_dir and snapshot.current_artifact_root_rel:
        roots.add(Path(snapshot.current_project_dir) / snapshot.current_artifact_root_rel)
    for root in roots:
        if root.is_dir():
            result.update(_files(root, recursive=True))
    return result


@dataclass(frozen=True)
class AutosaveReceipt:
    """What one published or loaded autosave held, and the files that hold it."""

    path: str
    contents: tuple[AutosaveContent, ...]  # of the open project before the save and after it
    stored: dict[str, tuple[int, int]]

    @classmethod
    def take(cls, path: str, contents: tuple[AutosaveContent, ...], snapshot) -> "AutosaveReceipt":
        return cls(path, contents, _stored_state(path, snapshot))

    def covers(self, path: str, content: AutosaveContent, snapshot) -> bool:
        from .project_location import resolve_project_location

        return (
            path == self.path
            and content in self.contents
            and _stored_state(path, snapshot) == self.stored
            and project_timeline_state_is_saved(
                path, snapshot.project_timeline_state,
                resource_root=resolve_project_location(path).workspace_root,
            )
        )
