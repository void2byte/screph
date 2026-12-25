"""Reuse decoded image evidence only within one canonical CV entry import."""

from collections import OrderedDict
from dataclasses import replace
from pathlib import Path

from project_core.storage import ArtifactRecord, ArtifactStore
from screen_selector.cv.image_artifacts.contracts import OBJECTS_DIR, SUFFIX
from screen_selector.cv.image_artifacts.qt import load_qimage
from screen_selector.cv.image_artifacts.reader import is_image_view
from screen_selector.cv.image_artifacts.writer import (
    copy_image_artifact, image_dependency_closure,
)


class CVImportImageEvidence:
    """Cache expensive conclusions by fresh complete content proofs, never stat.

    Every admission reopens and hashes the entire guarded source closure. A copy
    can be reused only after freshly reading every published dependency too.
    The owning importer discards this bounded cache before the next Save.
    """

    _MAX_ENTRIES = 64

    def __init__(self) -> None:
        self._dimensions = OrderedDict()
        self._copies = OrderedDict()

    @staticmethod
    def _proof(path, expected_sha256):
        closure = image_dependency_closure(path, expected_sha256=expected_sha256)
        signature = tuple(sorted((str(item), digest) for item, digest in closure.items()))
        return closure, signature

    def _remember(self, cache, key, value):
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > self._MAX_ENTRIES:
            cache.popitem(last=False)

    def dimensions(self, path, *, expected_sha256="") -> dict[str, int]:
        closure, signature = self._proof(path, expected_sha256)
        if signature not in self._dimensions:
            source = Path(path).absolute()
            image = load_qimage(source, expected_sha256=closure[source], verify=True)
            if image.isNull():
                raise ValueError("CV spatial source is not an image")
            self._remember(self._dimensions, signature, (image.width(), image.height()))
        width, height = self._dimensions[signature]
        return {"w": width, "h": height}

    def copy(self, path, target_store: ArtifactStore, *, producer: str,
             expected_sha256="", metadata=None) -> ArtifactRecord:
        closure, signature = self._proof(path, expected_sha256)
        key = (str(target_store.root_dir), signature)
        record = self._copies.get(key)
        if record is not None:
            # Fresh guarded read-back is mandatory even for our earlier writes.
            for source, digest in closure.items():
                suffix = SUFFIX if is_image_view(source) else ".png"
                ref = f"{OBJECTS_DIR}/{digest.removeprefix('sha256:')}{suffix}"
                if target_store.current_digest(ref) != digest:
                    break
            else:
                # Retain the writer's changed-during-copy check after read-back.
                _, current_signature = self._proof(path, expected_sha256)
                if current_signature != signature:
                    raise ValueError("Image dependency changed while copying")
                return replace(record, producer=producer, metadata=dict(metadata or {}))
        record = copy_image_artifact(
            path, target_store, producer=producer,
            expected_sha256=expected_sha256, metadata=metadata,
        )
        self._remember(self._copies, key, record)
        return record
