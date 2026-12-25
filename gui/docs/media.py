"""Bounded, content-addressed help images stored in the same atomic cache as HTML."""
from __future__ import annotations

import base64
import binascii
from collections import OrderedDict
import hashlib
from io import BytesIO
import re
from threading import Lock
from urllib.parse import urljoin, urlsplit

from PIL import Image, UnidentifiedImageError

MEDIA_ORIGIN = "https://screph.com"
MEDIA_PREFIX = "/static/images/documentation/"
MEDIA_PATH = re.compile(
    re.escape(MEDIA_PREFIX)
    + r"[a-z][a-z0-9-]*(?:\.(?:ru|en|zh-hans)\.(?:light|dark))?"
    + r"\.([a-f0-9]{64})\.(png|gif)\Z"
)
MAX_MEDIA_BYTES = 8_000_000
MAX_TOTAL_MEDIA_BYTES = 32_000_000
MAX_MEDIA_COUNT = 64
MAX_IMAGE_PIXELS = 16_000_000
MAX_GIF_FRAMES = 600
MAX_TOTAL_GIF_PIXELS = 100_000_000
MAX_CACHE_BYTES = 80_000_000
_METADATA_CACHE_SIZE = 64
_metadata_cache: OrderedDict[tuple[str, int, str], tuple[dict, int]] = OrderedDict()
_metadata_lock = Lock()


def normalize_media_url(source: str) -> str | None:
    """Only immutable PNG/GIF from the help's own static directory are resources."""
    if not isinstance(source, str) or not source or source != source.strip():
        return None
    parsed = urlsplit(urljoin(MEDIA_ORIGIN, source))
    if (parsed.scheme != "https" or parsed.netloc != "screph.com"
            or parsed.query or parsed.fragment or not MEDIA_PATH.fullmatch(parsed.path)):
        return None
    return MEDIA_ORIGIN + parsed.path


def describe_media(url: str, content: bytes) -> dict:
    description, _decoded_pixels = _describe_media(url, content)
    return description


def _describe_media(url: str, content: bytes) -> tuple[dict, int]:
    if normalize_media_url(url) != url:
        raise ValueError("Unsupported documentation media URL")
    if not isinstance(content, bytes) or not 0 < len(content) <= MAX_MEDIA_BYTES:
        raise ValueError("Documentation media exceeds size limit or is empty")
    match = MEDIA_PATH.fullmatch(urlsplit(url).path)
    digest = hashlib.sha256(content).hexdigest()
    if digest != match[1]:
        raise ValueError("Documentation media checksum does not match its URL")
    expected = match[2].upper()
    cache_key = (digest, len(content), expected)
    with _metadata_lock:
        cached = _metadata_cache.get(cache_key)
        if cached is not None:
            _metadata_cache.move_to_end(cache_key)
            return dict(cached[0]), cached[1]

    decoded_pixels = 0
    try:
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
            if (image.format != expected or min(width, height) < 1
                    or max(width, height) > 8192 or width * height > MAX_IMAGE_PIXELS):
                raise ValueError("Unsupported documentation image format or dimensions")
            if expected == "GIF":
                # Each frame is a full logical canvas for QMovie. Bound the
                # total decoded work, including cheap but very long GIFs.
                for index in range(MAX_GIF_FRAMES + 1):
                    try:
                        image.seek(index)
                    except EOFError:
                        break
                    if image.size != (width, height):
                        raise ValueError("Documentation animation changes its canvas size")
                    decoded_pixels += image.width * image.height
                    if decoded_pixels > MAX_TOTAL_GIF_PIXELS:
                        raise ValueError("Documentation animation exceeds decoded pixel budget")
                    image.load()
                else:
                    raise ValueError("Documentation animation has too many frames")
            else:
                image.verify()
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise ValueError("Invalid documentation image") from error
    description = {"sha256": digest, "mime": "image/" + expected.lower(),
                   "width": width, "height": height, "bytes": len(content)}
    with _metadata_lock:
        _metadata_cache[cache_key] = (description, decoded_pixels)
        _metadata_cache.move_to_end(cache_key)
        if len(_metadata_cache) > _METADATA_CACHE_SIZE:
            _metadata_cache.popitem(last=False)
    return dict(description), decoded_pixels


def encode_media(url: str, content: bytes) -> dict:
    return {**describe_media(url, content), "data": base64.b64encode(content).decode("ascii")}


def decode_media(resources: dict, referenced: set[str]) -> dict[str, bytes]:
    if (not isinstance(resources, dict) or set(resources) != referenced
            or len(resources) > MAX_MEDIA_COUNT):
        raise ValueError("Documentation media must match all referenced illustrations")
    decoded, total, gif_pixels = {}, 0, 0
    for url, record in resources.items():
        if not isinstance(record, dict):
            raise ValueError("Invalid documentation media record")
        encoded = record.get("data")
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_MEDIA_BYTES + 2) // 3):
            raise ValueError("Documentation media exceeds encoded size limit")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("Invalid documentation media encoding") from error
        total += len(content)
        if total > MAX_TOTAL_MEDIA_BYTES:
            raise ValueError("Documentation media set exceeds size limit")
        expected, decoded_pixels = _describe_media(url, content)
        gif_pixels += decoded_pixels
        if gif_pixels > MAX_TOTAL_GIF_PIXELS:
            raise ValueError("Documentation animations exceed decoded pixel budget")
        if any(record.get(key) != value for key, value in expected.items()):
            raise ValueError("Documentation media metadata does not match its bytes")
        decoded[url] = content
    return decoded
