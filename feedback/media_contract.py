"""Bounded approved PNG descriptors; independent of GUI, paths and network."""

from dataclasses import asdict, dataclass
import hashlib
import math
import re
import struct
import zlib

MAX_MEDIA = 8
MAX_MEDIA_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 16 * 1024 * 1024
MAX_SIDE = 4096
CAPTURE_KIND = "widget-render"
PRIVACY_POLICY = "qt-fields-masked.v1"
VISUAL_SCHEMA = "qt-visual.v1"
# A file or a pasted image of the person: nothing in it was masked, and nothing claims that.
USER_IMAGE_KIND = "user-image"
USER_IMAGE_POLICY = "user-selected.v1"
USER_IMAGE_SCHEMA = "user-image.v1"
_KINDS = {VISUAL_SCHEMA: (CAPTURE_KIND, PRIVACY_POLICY), USER_IMAGE_SCHEMA: (USER_IMAGE_KIND, USER_IMAGE_POLICY)}


@dataclass(frozen=True)
class MediaDescriptor:
    id: str
    observation_id: str
    sha256: str
    byte_length: int
    width: int
    height: int
    content_type: str = "image/png"
    capture_kind: str = CAPTURE_KIND
    privacy_policy: str = PRIVACY_POLICY

    def __post_init__(self):
        if (type(self.id) is not str or not re.fullmatch(r"[0-9a-f]{32}", self.id)
                or self.id == "0" * 32 or type(self.observation_id) is not str
                or not 1 <= len(self.observation_id) <= 128
                or type(self.sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.sha256)
                or type(self.byte_length) is not int or not 1 <= self.byte_length <= MAX_MEDIA_BYTES
                or any(type(v) is not int or not 1 <= v <= MAX_SIDE for v in (self.width, self.height))
                or self.width * self.height > MAX_PIXELS
                or self.content_type != "image/png"
                or (self.capture_kind, self.privacy_policy) not in _KINDS.values()):
            raise ValueError("Invalid approved media descriptor")

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, value):
        if type(value) is not dict or set(value) != set(cls.__dataclass_fields__):
            raise ValueError("Invalid media descriptor fields")
        return cls(**value)


def validate_png(data: bytes) -> tuple[int, int]:
    """Validate exact PNG bytes, including bounded decoded rows, without rewriting."""
    if type(data) is not bytes or not 1 <= len(data) <= MAX_MEDIA_BYTES or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Invalid PNG bytes")
    offset, seen, compressed, chunks = 8, [], bytearray(), 0
    width = height = 0
    while offset < len(data):
        chunks += 1
        if chunks > 4096 or offset + 12 > len(data):
            raise ValueError("Invalid PNG chunks")
        length = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(data) or kind not in {b"IHDR", b"IDAT", b"IEND", b"pHYs", b"sRGB", b"gAMA", b"cHRM"}:
            raise ValueError("Unsupported PNG chunk")
        value = data[offset + 8:offset + 8 + length]
        crc = struct.unpack_from(">I", data, end - 4)[0]
        if zlib.crc32(kind + value) & 0xffffffff != crc:
            raise ValueError("PNG checksum mismatch")
        if kind == b"IHDR":
            if seen or length != 13:
                raise ValueError("Invalid PNG header")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", value)
            if (not 1 <= width <= MAX_SIDE or not 1 <= height <= MAX_SIDE
                    or width * height > MAX_PIXELS or (depth, color, compression, filtering, interlace) != (8, 2, 0, 0, 0)):
                raise ValueError("PNG must be bounded noninterlaced RGB8")
        elif not seen or seen[0] != b"IHDR":
            raise ValueError("Missing PNG header")
        elif kind == b"IDAT":
            if b"IDAT" in seen and seen[-1] != b"IDAT":
                raise ValueError("Noncontiguous PNG pixels")
            compressed.extend(value)
        elif kind == b"IEND":
            if length or end != len(data) or not compressed:
                raise ValueError("Invalid PNG ending")
        else:
            sizes = {b"pHYs": 9, b"sRGB": 1, b"gAMA": 4, b"cHRM": 32}
            if kind in seen or b"IDAT" in seen or length != sizes[kind]:
                raise ValueError("Invalid PNG rendering metadata")
        seen.append(kind)
        offset = end
    if not seen or seen[-1] != b"IEND":
        raise ValueError("Incomplete PNG")
    expected = height * (1 + width * 3)
    try:
        decoder = zlib.decompressobj()
        rows = decoder.decompress(bytes(compressed), expected + 1)
    except zlib.error as exc:
        raise ValueError("Invalid PNG compression") from exc
    if (len(rows) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
            or any(rows[start] > 4 for start in range(0, expected, 1 + width * 3))):
        raise ValueError("Invalid PNG decoded pixels")
    return width, height


def validate_media_bytes(descriptor, data):
    if not isinstance(descriptor, MediaDescriptor):
        raise ValueError("Expected media descriptor")
    if len(data) != descriptor.byte_length or hashlib.sha256(data).hexdigest() != descriptor.sha256:
        raise ValueError("Approved media changed")
    if validate_png(data) != (descriptor.width, descriptor.height):
        raise ValueError("Media dimensions mismatch")


def validate_media_set(media, observations, *, require_visual=False):
    if type(media) is not tuple or len(media) > MAX_MEDIA or any(not isinstance(v, MediaDescriptor) for v in media):
        raise ValueError("Invalid media collection")
    if (len({v.id for v in media}) != len(media)
            or len({v.observation_id for v in media}) != len(media)
            or sum(v.byte_length for v in media) > MAX_MEDIA_BYTES
            or sum(v.width * v.height for v in media) > MAX_PIXELS):
        raise ValueError("Media collection exceeds limits")
    visual_ids = {item.id for item in observations if item.target.kind == "visual"}
    media_ids = {v.observation_id for v in media}
    if not media_ids <= visual_ids or (require_visual and media_ids != visual_ids):
        raise ValueError("Visual observations and media must match exactly")


def validate_media_kind(descriptor, properties):
    """The pixels and the object that shows them must tell the same story of their origin."""
    if (descriptor.capture_kind, descriptor.privacy_policy) != (
            properties["capture_kind"], properties["privacy_policy"]):
        raise ValueError("Media kind does not match its observation")


def validate_visual(item, properties):
    target = item["target"]
    if (item["level"] != "visual" or item["status"] != "ready" or target["kind"] != "visual"
            or target["owner"] != item["surface_id"] or target["revision"] or target["project_id"]
            or type(target["key"]) is not str or not re.fullmatch(r"region:[0-9a-f]{32}", target["key"])
            or target["key"] == "region:" + "0" * 32):
        raise ValueError("Invalid visual observation")
    expected = {"schema", "capture_kind", "privacy_policy"}
    if type(properties) is not dict or not expected <= set(properties) or (
            type(properties["schema"]) is not str or properties["schema"] not in _KINDS
            or (properties["capture_kind"], properties["privacy_policy"]) != _KINDS[properties["schema"]]):
        raise ValueError("Invalid visual kind")
    if properties["schema"] == USER_IMAGE_SCHEMA:
        if set(properties) != expected:
            raise ValueError("Invalid user image properties")
        return
    if (set(properties) != expected | {"device_pixel_ratio", "mask_count"}
            or type(properties["device_pixel_ratio"]) not in (float, int)
            or not 0 < properties["device_pixel_ratio"] <= 8 or not math.isfinite(properties["device_pixel_ratio"])
            or type(properties["mask_count"]) is not int or not 0 <= properties["mask_count"] <= 4096):
        raise ValueError("Invalid visual privacy policy")
