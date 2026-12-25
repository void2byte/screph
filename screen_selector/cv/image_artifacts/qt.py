"""Qt adapter for image-artifact previews and materialization boundaries."""

from pathlib import Path

from PySide6.QtGui import QImage, QPixmap

from project_core.storage import ArtifactStore
from .contracts import MAX_ENCODED_BYTES
from .reader import decode_image, image_reader, is_image_view, sha256
from .writer import encode_png


def load_qimage(
    path: str | Path, *, expected_sha256: str = "", verify: bool = False
) -> QImage:
    if not is_image_view(path):
        if not expected_sha256 and not verify:
            return QImage(str(path))
        source = Path(path).absolute()
        data = ArtifactStore(source.parent).read_bytes(
            source.name, max_bytes=MAX_ENCODED_BYTES
        )
        if expected_sha256 and sha256(data) != expected_sha256:
            raise ValueError("Image artifact SHA-256 mismatch")
        decode_image(data)
        return QImage.fromData(data)
    pixels = image_reader.rgba(path, expected_sha256=expected_sha256, verify=verify)
    height, width = pixels.shape[:2]
    return QImage(
        pixels.data, width, height, pixels.strides[0], QImage.Format.Format_RGBA8888
    ).copy()


def load_qpixmap(path: str | Path) -> QPixmap:
    return QPixmap.fromImage(load_qimage(path))


def image_png_bytes(path: str | Path, *, expected_sha256: str = "") -> bytes:
    return encode_png(
        image_reader.rgba(path, expected_sha256=expected_sha256, verify=True)
    )
