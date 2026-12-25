"""Worker-side pixel preparation; only immutable bytes cross into Qt."""

from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from PIL import Image

from ai_agent.dataset_tasks import read_dataset_image
from project_core import ArtifactStore


@dataclass(frozen=True)
class ReviewPixels:
    width: int
    height: int
    rgba: bytes = field(repr=False)


def dataset_review_pixels(root, sample):
    with (
        read_dataset_image(ArtifactStore(root), sample) as source,
        source.convert("RGBA") as image,
    ):
        return ReviewPixels(image.width, image.height, image.tobytes())


def generated_review_pixels(candidate):
    path = Path(candidate.path)
    if path.stat().st_size > 24 * 1024 * 1024:
        raise ValueError("Generated image exceeds its limit")
    raw = path.read_bytes()
    if "sha256:" + sha256(raw).hexdigest() != candidate.content_sha256:
        raise ValueError("Generated image changed")
    with Image.open(BytesIO(raw)) as source:
        if (
            source.size != (candidate.width, candidate.height)
            or source.width * source.height > 24_000_000
        ):
            raise ValueError("Generated image dimensions changed")
        with source.convert("RGBA") as image:
            return ReviewPixels(image.width, image.height, image.tobytes())
