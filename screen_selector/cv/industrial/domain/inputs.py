from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping

import numpy as np


@dataclass(frozen=True)
class IndustrialFrameInput:
    source_ref: str
    image: np.ndarray = field(repr=False, compare=False)
    metadata: dict[str, Any] = field(default_factory=dict)
    content_hash: str = field(init=False)

    def __post_init__(self) -> None:
        source_ref = str(self.source_ref or "").strip()
        if not source_ref:
            raise ValueError("Industrial frame input source_ref is required.")
        if not isinstance(self.image, np.ndarray):
            raise TypeError("Industrial frame input image must be a numpy array.")
        if self.image.size == 0 or self.image.ndim not in {2, 3}:
            raise ValueError(
                "Industrial frame input image must be a non-empty 2D or 3D array."
            )
        snapshot = np.ascontiguousarray(self.image).copy()
        snapshot.setflags(write=False)
        object.__setattr__(self, "source_ref", source_ref)
        object.__setattr__(self, "image", snapshot)
        object.__setattr__(self, "metadata", _json_metadata(self.metadata))
        object.__setattr__(self, "content_hash", _image_content_hash(snapshot))

    def provenance(self) -> dict[str, Any]:
        """Return a detached source record for run/evidence consumers."""
        return {
            "source_ref": self.source_ref,
            "content_hash": self.content_hash,
            "shape": [int(value) for value in self.image.shape],
            "dtype": str(self.image.dtype),
            "metadata": deepcopy(self.metadata),
        }


@dataclass(frozen=True)
class IndustrialInputBundle:
    frames: tuple[IndustrialFrameInput, ...]
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        frames = tuple(self.frames or ())
        if not frames:
            raise ValueError("Industrial input bundle must contain at least one frame.")
        refs = [frame.source_ref for frame in frames]
        if len(set(refs)) != len(refs):
            raise ValueError("Industrial input bundle source_ref values must be unique.")
        object.__setattr__(self, "frames", frames)
        object.__setattr__(self, "metadata", _json_metadata(self.metadata))

    @classmethod
    def from_frames(
        cls,
        frames: Mapping[str, np.ndarray],
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> "IndustrialInputBundle":
        if not isinstance(frames, Mapping):
            raise TypeError("Industrial input frames must be a source_ref mapping.")
        return cls(
            frames=tuple(
                IndustrialFrameInput(source_ref=str(source_ref), image=image)
                for source_ref, image in frames.items()
            ),
            metadata=dict(metadata or {}),
        )

    def get(self, source_ref: str) -> IndustrialFrameInput | None:
        normalized_ref = str(source_ref or "").strip()
        return next(
            (frame for frame in self.frames if frame.source_ref == normalized_ref),
            None,
        )


def _image_content_hash(image: np.ndarray) -> str:
    digest = hashlib.sha256()
    digest.update(str(image.dtype).encode("ascii"))
    digest.update(b"\0")
    digest.update(",".join(str(value) for value in image.shape).encode("ascii"))
    digest.update(b"\0")
    digest.update(memoryview(image).cast("B"))
    return f"sha256:{digest.hexdigest()}"


def _json_metadata(value: Mapping[str, Any] | None) -> dict[str, Any]:
    metadata = dict(value or {})
    try:
        json.dumps(metadata, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Industrial input metadata must be JSON-serializable."
        ) from exc
    # Preserve accepted container types without sharing nested caller data.
    return deepcopy(metadata)
