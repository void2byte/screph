"""Requests that the site has not confirmed yet, kept across restarts. No Qt.

The message, the choice made for it and the document of the request become durable one after
another, so a stop at any point leaves a request that the person can send again. Nothing here
sends by itself.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
import json
import logging
from pathlib import Path

from feedback.store import _atomic_write
from runtime.filesystem.locking import exclusive_file_lock
from runtime.program_changes.documents import HEX64, MAX_REQUEST_TEXT, REQUEST_KINDS, ChangeRefused
from runtime.program_changes.store import ChangeStore, tree_revision

logger = logging.getLogger(__name__)

SCHEMA = "support-request-outbox.v1"
MAX_ITEMS = 32
MAX_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class OutgoingRequest:
    message_key: str  # of the message that asks for it
    copy: str
    origin: str
    recipient: str
    kind: str
    text: str
    consent: str  # the exact terms that the person agreed to, or nothing
    context_sha256: str | None = None
    message_id: int | None = None  # None: the site has not accepted the message itself yet
    document_sha256: str | None = None


_FIELDS = {field.name for field in fields(OutgoingRequest)}


def _read_item(value: object) -> OutgoingRequest | None:
    if type(value) is not dict or set(value) != _FIELDS:
        return None
    hashes = (value["context_sha256"], value["document_sha256"])
    if (not all(type(value[name]) is str for name in ("message_key", "copy", "origin", "recipient", "text",
                                                         "consent"))
            or value["kind"] not in REQUEST_KINDS
            or not value["text"].strip() or len(value["text"]) > MAX_REQUEST_TEXT
            or not (value["message_id"] is None or type(value["message_id"]) is int and value["message_id"] > 0)
            or not all(item is None or type(item) is str and HEX64.fullmatch(item) for item in hashes)):
        return None
    return OutgoingRequest(**value)


def program_facts(root: Path) -> dict:
    """Which program asks, in the form of the request document."""
    from utils.app_version import get_app_version
    from utils.runtime_detection import is_packaged_runtime

    packaged = is_packaged_runtime(module_globals=globals())
    return {"version": get_app_version(), "execution": "packaged" if packaged else "source",
            "revision": None if packaged else tree_revision(root)}


class RequestOutbox:
    def __init__(self, path: Path, store: ChangeStore) -> None:
        self.path, self.store = Path(path), store
        self._items = self._read()
        self._texts: dict[str, str] = {}

    @property
    def copy(self) -> str:
        return self.store.folder.name

    def _read(self) -> dict[str, OutgoingRequest]:
        try:
            with self.path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            value = json.loads(data) if len(data) <= MAX_BYTES else None
            if type(value) is not dict or value.get("schema") != SCHEMA or type(value.get("items")) is not list:
                raise ValueError("unknown format")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError) as error:
            logger.warning("Unconfirmed requests are not readable: %s", type(error).__name__)
            return {}
        items = (_read_item(item) for item in value["items"][:MAX_ITEMS])
        return {item.message_key: item for item in items if item is not None}

    def _change(self, key: str, item: OutgoingRequest | None) -> None:
        """Memory changes in any case: a disk failure must not stop the request itself."""
        self._items.pop(key, None)
        if item is not None:
            self._items[key] = item
        try:
            with exclusive_file_lock(self.path.with_suffix(".lock")):
                # Another running copy of the program keeps its requests in the same file.
                saved = self._read()
                saved.pop(key, None)
                if item is not None:
                    saved[key] = item
                if saved:
                    _atomic_write(self.path, json.dumps(
                        {"schema": SCHEMA, "items": [asdict(value) for value in list(saved.values())[-MAX_ITEMS:]]},
                        ensure_ascii=False).encode("utf-8"))
                else:
                    self.path.unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Unconfirmed requests are not saved: %s", type(error).__name__)

    def items(self, origin: str, recipient: str) -> tuple[OutgoingRequest, ...]:
        """Requests of this copy of the program to this very recipient."""
        return tuple(item for item in self._items.values()
                     if (item.copy, item.origin, item.recipient) == (self.copy, origin, recipient))

    def get(self, key: str) -> OutgoingRequest | None:
        return self._items.get(key)

    def put(self, item: OutgoingRequest) -> None:
        self._change(item.message_key, item)

    def remove(self, key: str) -> None:
        if key in self._items:
            self._change(key, None)

    def document(self, item: OutgoingRequest) -> tuple[OutgoingRequest, str]:
        """The exact document to send. It is created once and stays the same in every attempt."""
        if item.document_sha256 is None:
            document = self.store.create_request(
                kind=item.kind, text=item.text, program=program_facts(self.store.root), origin=item.origin,
                context_sha256=item.context_sha256)
            item = replace(item, document_sha256=document.sha256)
            self.put(item)
        else:
            document, _origin, _number = self.store.request(item.document_sha256)
        return item, document.raw.decode("utf-8")

    def accepted(self, item: OutgoingRequest, number: int) -> None:
        """Remember the number: a signed change is accepted only for a known request."""
        try:
            self.store.request_accepted(item.document_sha256, number)
        except ChangeRefused as error:
            logger.error("The number of a request is not accepted: %s", error.code)
        except OSError as error:
            # The item stays, and the next loaded conversation records the number again.
            logger.warning("The number of a request is not saved: %s", type(error).__name__)
            return
        self.remove(item.message_key)

    def discard(self, item: OutgoingRequest) -> None:
        """Forget a request that the site has definitely refused."""
        if item.document_sha256 is not None:
            try:
                self.store.forget_request(item.document_sha256)
            except (ChangeRefused, OSError) as error:
                logger.warning("A refused request is not forgotten: %s", type(error).__name__)
        self.remove(item.message_key)

    def text(self, sha256: str) -> str | None:
        """Words of a request made in this copy; None for a request of another copy."""
        if sha256 not in self._texts:
            try:
                self._texts[sha256] = self.store.request(sha256)[0].text
            except (ChangeRefused, OSError):
                return None
        return self._texts[sha256]
