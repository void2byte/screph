"""Requests of the support chat as the site describes them. No Qt and no network.

Contract: docs/implementation/PROGRAM_CHANGES.md. Only the listed fields pass, so an answer of the
site can neither break the chat nor bring in anything that the program does not expect.
"""

from __future__ import annotations

import logging
from typing import Any

from runtime.program_changes.documents import HEX64, MAX_SIGNED_BYTES, REQUEST_KINDS, REQUEST_SCHEMA

logger = logging.getLogger(__name__)

MAX_REQUESTS = 30
MAX_NUMBER = 2 ** 53 - 1
MAX_NOTE = 4000
ACTIONS = ("answer", "withdraw", "fits", "not_it", "installed", "reverted", "consent_on", "consent_off")
NOTE_REQUIRED = frozenset({"answer", "not_it"})
# The person has not received a result yet: the same set counts toward the limit on the site.
OPEN_STATUSES = frozenset({"received", "needs_info", "proposed", "accepted", "in_progress", "review", "ready"})


def _number(value: object) -> int | None:
    return value if type(value) is int and 0 < value <= MAX_NUMBER else None


def _text(value: object, limit: int, *, lines: bool = False) -> str:
    """Visible characters only: a control character could change how the rest of the line looks."""
    if type(value) is not str:
        return ""
    return "".join(char for char in value[:limit] if char.isprintable() or lines and char == "\n").strip()


def _hash(value: object) -> str | None:
    return value if type(value) is str and HEX64.fullmatch(value) else None


def read_capability(value: object) -> dict[str, Any] | None:
    """What the site accepts, or None if it does not take requests of this version."""
    if type(value) is not dict or value.get("schema") != REQUEST_SCHEMA:
        return None
    limit = _number(value.get("open_limit"))
    if limit is None:
        return None
    ai = value.get("ai")
    provider = _text(ai.get("provider"), 80) if type(ai) is dict else ""
    return {"schema": REQUEST_SCHEMA, "open_limit": limit, "ai": {
        "provider": provider, "country": _text(ai.get("country"), 40),
        "text_version": _text(ai.get("text_version"), 32)} if provider else None}


def _change(value: object) -> dict[str, Any] | None:
    if type(value) is not dict:
        return None
    sha256, size = _hash(value.get("sha256")), _number(value.get("size"))
    if sha256 is None or size is None or size > MAX_SIGNED_BYTES:
        return None
    return {"sha256": sha256, "size": size, "offered_at": _text(value.get("offered_at"), 40)}


def read_request(value: object) -> dict[str, Any] | None:
    """One request, or None if it cannot be identified. An unknown status stays plain text."""
    if type(value) is not dict:
        return None
    number, sha256 = _number(value.get("number")), _hash(value.get("document_sha256"))
    status, version = _text(value.get("status"), 32), value.get("state_version")
    if number is None or sha256 is None or not status or type(version) is not int or version < 0:
        return None
    kind = value.get("kind")
    return {
        "number": number, "kind": kind if kind in REQUEST_KINDS else "change", "status": status,
        "resolution": _text(value.get("resolution"), 32), "state_version": version,
        "title": _text(value.get("title"), 120), "note": _text(value.get("note"), MAX_NOTE, lines=True),
        "message_id": _number(value.get("message_id")), "document_sha256": sha256,
        "ai_consent": value.get("ai_consent") is True, "feedback": _text(value.get("feedback"), 32),
        "released_version": _text(value.get("released_version"), 64),
        "duplicate_of": _number(value.get("duplicate_of")), "change": _change(value.get("change")),
        "created_at": _text(value.get("created_at"), 40), "updated_at": _text(value.get("updated_at"), 40),
    }


def read_requests(value: object) -> list[dict[str, Any]]:
    known: dict[int, dict[str, Any]] = {}
    items = value[:MAX_REQUESTS] if type(value) is list else []
    for item in items:
        request = read_request(item)
        if request is not None:
            known.setdefault(request["number"], request)
    if len(known) != len(items) or value is not None and type(value) is not list:
        logger.warning("Support chat: %s of %s requests are readable", len(known), len(items))
    return list(known.values())


def clean_requests(thread: dict[str, Any]) -> None:
    """Replace the request keys of an answer in place. A key that an old site omits stays absent."""
    for key, read in (("change_requests", read_capability), ("requests", read_requests),
                      ("deletion_requested_at", lambda value: _text(value, 40))):
        if key in thread:
            thread[key] = read(thread[key])


def consent_terms(capability: dict[str, Any] | None) -> str:
    """Identity of the terms that a consent is given to. Empty: the site processes nothing with AI."""
    ai = capability["ai"] if capability else None
    return " | ".join((ai["provider"], ai["country"], ai["text_version"])) if ai else ""


def possible_actions(request: dict[str, Any], *, ai: bool) -> tuple[str, ...]:
    """What the person can do now. An unknown status offers only to take the consent back."""
    status = request["status"]
    before_result = status in OPEN_STATUSES and status != "ready"
    return tuple(action for action, possible in (
        ("answer", status == "needs_info"),
        ("fits", status == "ready"),
        ("not_it", status in ("ready", "confirmed")),
        ("withdraw", before_result),
        ("consent_on", ai and before_result and not request["ai_consent"]),
        ("consent_off", request["ai_consent"]),
    ) if possible)
