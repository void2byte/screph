"""Content-addressed approved pixels. No manifest-controlled filesystem paths."""

import hashlib
import os
from pathlib import Path
import stat
from uuid import uuid4

from .media_contract import MediaDescriptor, MAX_MEDIA_BYTES, CAPTURE_KIND, PRIVACY_POLICY, validate_png, validate_media_bytes
from .paths import get_feedback_dir
from runtime.filesystem.locking import exclusive_file_lock


class MediaBlobStore:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else get_feedback_dir() / "media"

    def _safe_path(self, digest):
        import re
        if type(digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid media storage key")
        path = self.root.absolute() / (digest + ".png")
        for parent in (path, *path.parents):
            try:
                info = parent.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise ValueError("Media store links are not permitted")
        return path

    def put_png(self, data: bytes, observation_id: str, capture_kind=CAPTURE_KIND, privacy_policy=PRIVACY_POLICY):
        width, height = validate_png(data)
        descriptor = MediaDescriptor(uuid4().hex, observation_id, hashlib.sha256(data).hexdigest(),
                                     len(data), width, height, capture_kind=capture_kind, privacy_policy=privacy_policy)
        path = self._safe_path(descriptor.sha256)
        path.parent.mkdir(parents=True, exist_ok=True)
        with exclusive_file_lock(path.parent / ".media.lock"):
            path = self._safe_path(descriptor.sha256)
            if path.exists():
                self.read(descriptor)
            else:
                from .store import _atomic_write
                _atomic_write(path, data)
        return descriptor

    def read(self, descriptor: MediaDescriptor) -> bytes:
        if not isinstance(descriptor, MediaDescriptor):
            raise ValueError("Expected approved media descriptor")
        path = self._safe_path(descriptor.sha256)
        with path.open("rb") as handle:
            before = os.fstat(handle.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size != descriptor.byte_length:
                raise ValueError("Media blob changed")
            data = handle.read(MAX_MEDIA_BYTES + 1)
            after = os.fstat(handle.fileno())
        self._safe_path(descriptor.sha256)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("Media blob changed during read")
        validate_media_bytes(descriptor, data)
        return data
