"""Immutable reviewed UI context for a task of Screph Code; no GUI or agent imports."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
from uuid import uuid4

from ui_common.context_picker.contracts import ContextEnvelope, canonical_bytes
from .media_contract import MediaDescriptor, validate_media_bytes, validate_media_set
from .media_store import MediaBlobStore
from .paths import get_feedback_dir

FORMAT = "screph.reviewed-ui-context.v1"
MAX_DOCUMENT_BYTES = 1024 * 1024
_RECEIPT_FIELDS = frozenset({"path", "document_sha256", "draft_id", "revision", "media_count"})


def _validate_receipt(receipt):
    if (type(receipt) is not dict or set(receipt) != _RECEIPT_FIELDS
            or type(receipt["path"]) is not str or not Path(receipt["path"]).is_absolute()
            or ".." in Path(receipt["path"]).parts
            or type(receipt["document_sha256"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", receipt["document_sha256"]) is None
            or type(receipt["revision"]) is not int or receipt["revision"] < 0
            or type(receipt["media_count"]) is not int or receipt["media_count"] < 0
            or type(receipt["draft_id"]) is not str or not 1 <= len(receipt["draft_id"]) <= 128):
        raise ValueError("reviewed_context_receipt_invalid")


@dataclass(frozen=True, slots=True)
class PreparedTaskContext:
    """Verified worker result. All stored values and GUI access are memory-only.

    PNG bytes are verified by prepare_context_task, then their expected hashes
    remain authoritative for the existing model-dispatch image checks. This DTO
    is not a live permission token and never rereads a file on property access.
    """
    receipt_json: bytes
    document: bytes
    image_paths: tuple[str, ...]

    def __post_init__(self):
        self.values()

    def values(self) -> tuple[dict, dict, tuple[str, ...]]:
        """Return detached receipt/payload and immutable paths after memory checks."""
        if (type(self.receipt_json) is not bytes or len(self.receipt_json) > MAX_DOCUMENT_BYTES
                or type(self.document) is not bytes or len(self.document) > MAX_DOCUMENT_BYTES
                or type(self.image_paths) is not tuple or any(type(path) is not str for path in self.image_paths)):
            raise ValueError("reviewed_context_prepared_values_invalid")
        receipt, payload = json.loads(self.receipt_json), json.loads(self.document)
        _validate_receipt(receipt)
        media = _validate(payload)
        if (sha256(self.document).hexdigest() != receipt["document_sha256"]
                or any(receipt[key] != payload[key] for key in ("draft_id", "revision"))
                or receipt["media_count"] != len(media) or len(self.image_paths) != len(media)):
            raise ValueError("reviewed_context_prepared_identity_mismatch")
        root = Path(receipt["path"])
        expected = tuple(root / "media" / (descriptor.sha256 + ".png") for descriptor in media)
        if any(Path(actual) != required for actual, required in zip(self.image_paths, expected)):
            raise ValueError("reviewed_context_prepared_image_paths_mismatch")
        return receipt, payload, self.image_paths

    @property
    def receipt(self) -> dict:
        return self.values()[0]

    @property
    def payload(self) -> dict:
        return self.values()[1]


def _validate(payload):
    if type(payload) is not dict or set(payload) != {
        "format", "draft_id", "revision", "text", "context", "media",
    }:
        raise ValueError("reviewed_context_fields_invalid")
    if (payload["format"] != FORMAT
            or type(payload["revision"]) is not int or payload["revision"] < 0
            or type(payload["draft_id"]) is not str or not 1 <= len(payload["draft_id"]) <= 128
            or type(payload["text"]) is not str or not 1 <= len(payload["text"].strip()) <= 4000
            or type(payload["media"]) is not list):
        raise ValueError("reviewed_context_identity_invalid")
    context = ContextEnvelope.from_dict(payload["context"])
    media = tuple(MediaDescriptor.from_dict(item) for item in payload["media"])
    validate_media_set(media, context.observations, require_visual=True)
    return media


@dataclass(frozen=True)
class FrozenTaskContext:
    """Value-only draft cut. A consumer rechecks the draft revision before staging."""
    document: bytes

    def __post_init__(self):
        if type(self.document) is not bytes or len(self.document) > MAX_DOCUMENT_BYTES:
            raise ValueError("reviewed_context_size_limit")
        _validate(json.loads(self.document))

    @classmethod
    def from_draft(cls, draft):
        payload = {"format": FORMAT, "draft_id": draft.draft_id,
                   "revision": draft.revision,
                   "text": draft.delivery_text, "context": draft.task_context.to_dict(),
                   "media": [item.to_dict() for item in draft.media]}
        _validate(payload)
        encoded = canonical_bytes(payload)
        if len(encoded) > MAX_DOCUMENT_BYTES:
            raise ValueError("reviewed_context_size_limit")
        return cls(encoded)

    def publish(self, *, root=None, media_store=None, checkpoint=lambda: None):
        """Worker operation. Publish exact owned bytes, then the document last."""
        payload = json.loads(self.document)
        media = _validate(payload)
        store = media_store or MediaBlobStore()
        blobs = {}
        for descriptor in media:
            checkpoint()
            blobs[descriptor.sha256] = store.read(descriptor)
        checkpoint()
        parent = Path(root) if root is not None else get_feedback_dir() / "agent_tasks"
        target = parent / uuid4().hex
        target.mkdir(parents=True, exist_ok=False)
        if blobs:
            (target / "media").mkdir()
        for digest, data in blobs.items():
            checkpoint()
            with (target / "media" / (digest + ".png")).open("xb") as output:
                output.write(data)
        checkpoint()
        with (target / "context.json").open("xb") as output:
            output.write(self.document)
        return {"path": str(target.resolve()), "document_sha256": sha256(self.document).hexdigest(),
                "draft_id": payload["draft_id"], "revision": payload["revision"],
                "media_count": len(media)}

    def publish_for_task(self, *, root=None, media_store=None, checkpoint=lambda: None) -> PreparedTaskContext:
        """Worker operation: publish and fully verify before the GUI handoff."""
        receipt = self.publish(root=root, media_store=media_store, checkpoint=checkpoint)
        checkpoint()
        prepared = prepare_context_task(receipt)
        checkpoint()
        return prepared


def _regular(path):
    for item in (path, *path.parents):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("reviewed_context_links_rejected")
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("reviewed_context_regular_file_required")


def _read_verified_package(path, *, expected_sha256):
    if type(expected_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("reviewed_context_digest_required")
    root = Path(path).absolute()
    document = root / "context.json"
    _regular(document)
    with document.open("rb") as source:
        raw = source.read(MAX_DOCUMENT_BYTES + 1)
    if len(raw) > MAX_DOCUMENT_BYTES or sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("reviewed_context_document_changed")
    payload = json.loads(raw)
    media = _validate(payload)
    image_paths = []
    for descriptor in media:
        image = root / "media" / (descriptor.sha256 + ".png")
        _regular(image)
        with image.open("rb") as source:
            data = source.read(descriptor.byte_length + 1)
        validate_media_bytes(descriptor, data)
        image_paths.append(str(image))
    return raw, payload, tuple(image_paths)


def read_context_package(path, *, expected_sha256):
    """Worker read: verified payload and approved paths; never follow JSON paths."""
    _raw, payload, image_paths = _read_verified_package(path, expected_sha256=expected_sha256)
    return {"payload": payload, "image_paths": image_paths}


def prepare_context_task(receipt) -> PreparedTaskContext:
    """Worker read/verification. The GUI receives only the immutable result."""
    _validate_receipt(receipt)
    raw, _payload, image_paths = _read_verified_package(
        receipt["path"], expected_sha256=receipt["document_sha256"])
    return PreparedTaskContext(canonical_bytes(receipt), raw, image_paths)


__all__ = ["FORMAT", "FrozenTaskContext", "PreparedTaskContext", "read_context_package", "prepare_context_task"]
