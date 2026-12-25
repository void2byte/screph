"""Approved pixels, persisted manifest integrity and exact helper delivery."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import runpy
import struct
import sys
from types import ModuleType, SimpleNamespace
import zlib

import pytest

from feedback.draft import FeedbackDraft
from feedback.delivery_store import DeliveryStore
from feedback.store import FeedbackStore
from feedback.media_contract import MediaDescriptor, validate_png
from feedback.media_store import MediaBlobStore
from feedback.media_submission import MediaSubmission, validate_media_wire
from ui_common.context_picker.contracts import Observation, TargetRef, Rect, canonical_bytes


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def png(width=3, height=2, *, extra=b"", color=2, rows=None):
    raw = rows if rows is not None else (b"\0" + b"\x10\x20\x30" * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
            + extra + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


SUPPORT = {"schema": "feedback-submission.v2", "context_schema": "feedback-context.v1",
    "policy_revision": "reviewed-media.v1", "media": True, "content_types": ["image/png"],
    "recipient_scope": "synthetic", "max_observations": 16, "max_context_bytes": 131072,
    "max_media": 8, "max_media_bytes": 8 * 1024 * 1024, "max_pixels": 16 * 1024 * 1024, "max_side": 4096,
    "observation_policies": ["ui-metadata.v1", "selector-feedback.v1", "qt-visual.v1", "editor-feedback.v1"]}


def visual(identifier="visual-1"):
    return Observation(identifier, TargetRef("visual", "own-surface", "region:" + "1" * 32),
        "own-surface", "2026-09-26T12:00:00Z", "Область", Rect(0, 0, 3, 2),
        canonical_bytes({"schema": "qt-visual.v1", "capture_kind": "widget-render",
            "privacy_policy": "qt-fields-masked.v1", "device_pixel_ratio": 1, "mask_count": 1}).decode(), level="visual")


def media_draft(tmp_path):
    store = MediaBlobStore(tmp_path / "media")
    descriptor = store.put_png(png(), "visual-1")
    return FeedbackDraft("Reviewed", observations=(visual(),), media=(descriptor,)), store


def backend(monkeypatch):
    package = ModuleType("media_contract_boundary")
    folder = Path(__file__).parents[1] / "WebSite/src/user_management/profile_support"
    if not folder.is_dir():
        pytest.skip("the website backend is not part of this copy")
    package.__path__ = [str(folder)]
    monkeypatch.setitem(sys.modules, package.__name__, package)
    return runpy.run_path(str(folder / "context_media_contract.py"), run_name=package.__name__ + ".context_media_contract")


@pytest.mark.parametrize("data", [png(extra=chunk(b"tEXt", b"private\0secret")),
    png(extra=chunk(b"eXIf", b"secret")), png(extra=chunk(b"acTL", b"12345678")),
    png(color=6), png(rows=b"\0" * 500), png() + b"trailing", png()[:-3],
    png(width=4097), png(rows=b"\5" + b"\0" * 19)])
def test_png_rejects_hidden_metadata_alpha_overflow_corruption(data):
    with pytest.raises(ValueError):
        validate_png(data)


@pytest.mark.parametrize("field,value", [("width", True), ("height", True), ("byte_length", True),
    ("width", 4097), ("sha256", "../file"), ("id", "../file")])
def test_descriptor_rejects_bool_sizes_and_paths(tmp_path, field, value):
    draft, _ = media_draft(tmp_path)
    with pytest.raises(ValueError):
        replace(draft.media[0], **{field: value})


def test_exact_blob_manifest_and_pending_survive_draft_removal_and_restart(tmp_path, monkeypatch):
    draft, blobs = media_draft(tmp_path)
    descriptor = draft.media[0]
    submission = MediaSubmission.freeze(draft, SUPPORT, "https://example.invalid")
    stored = FeedbackStore(tmp_path / "draft.json")
    stored.save(draft)
    assert stored.load().media == draft.media
    pending = DeliveryStore(tmp_path / "pending.json")
    pending.save(submission)
    draft.remove("visual-1")
    assert not draft.media and not draft.observations
    restored, accepted = pending.load()
    assert not accepted and isinstance(restored, MediaSubmission) and restored.wire_bytes == submission.wire_bytes
    assert blobs.read(descriptor) == png()
    server = backend(monkeypatch)["validate_media_submission"](restored.wire)
    assert server.sha256 == restored.wire["sha256"]
    assert server.payload["media"] == [descriptor.to_dict()]
    pending.archive(restored)
    assert blobs.read(descriptor) == png()


def test_draft_media_changes_are_atomic_and_changed_blob_is_rejected(tmp_path):
    draft, blobs = media_draft(tmp_path)
    revision = draft.revision
    with pytest.raises(ValueError):
        draft.add_observations((visual("other"),), media=(draft.media[0],))
    assert draft.revision == revision and len(draft.observations) == 1
    path = blobs.root / (draft.media[0].sha256 + ".png")
    path.write_bytes(png(rows=(b"\0" + b"\x99\x20\x30" * 3) * 2))
    with pytest.raises(ValueError):
        blobs.read(draft.media[0])
    with pytest.raises(ValueError):
        blobs.put_png(png(), "visual-2")


@pytest.mark.parametrize("field", ["device_pixel_ratio", "mask_count"])
def test_media_policy_rejects_bool_dpr_and_unadvertised_policy(tmp_path, monkeypatch, field):
    draft, _ = media_draft(tmp_path)
    wire = MediaSubmission.freeze(draft, SUPPORT, "https://example.invalid").wire
    item = wire["context"]["observations"][0]
    properties = json.loads(item["properties_json"])
    properties[field] = True
    item["properties_json"] = canonical_bytes(properties).decode()
    wire["sha256"] = hashlib.sha256(canonical_bytes({k: v for k, v in wire.items() if k not in {"sha256", "idempotency_key"}})).hexdigest()
    for validate in (validate_media_wire, backend(monkeypatch)["validate_media_submission"]):
        with pytest.raises(ValueError):
            validate(wire)
    with pytest.raises(ValueError):
        MediaSubmission.freeze(draft, {**SUPPORT, "observation_policies": ["ui-metadata.v1"]}, "https://example.invalid")


def test_helper_posts_exact_bytes_and_never_posts_replaced_blob(tmp_path, monkeypatch):
    from auth.chat.context_media_delivery import submit_media_context
    from auth.chat.api import SupportChatApiError
    draft, store = media_draft(tmp_path)
    wire = MediaSubmission.freeze(draft, SUPPORT, "https://example.invalid").wire
    calls = []
    result = {"receipt": {"schema": "feedback-receipt.v1", "key": wire["idempotency_key"],
        "sha256": wire["sha256"], "recipient_scope": wire["recipient_scope"],
        "status": "accepted", "thread_id": 1, "message_id": 1}, "thread": {"messages": []}}
    def request(*args, **kwargs):
        calls.append(kwargs)
        return result
    client = SimpleNamespace(fetch_thread=lambda auth: {"context_media_support": SUPPORT},
        _request_guest=request, _decode_json_response=lambda response: response)
    assert submit_media_context(client, {"mode": "guest"}, wire, media_store=store)["receipt"] == result["receipt"]
    assert calls[0]["files"][0][1][1] == canonical_bytes(wire)
    assert calls[0]["files"][1][1][1] == png()
    # A lost answer is asked for once more with the same manifest and pixels.
    monkeypatch.setattr("auth.chat.api._sleep_before_retry", lambda attempt: None)
    answers = [SupportChatApiError("lost", code="timeout", retryable=True), result]

    def decode(_response):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    client._decode_json_response = decode
    assert submit_media_context(client, {"mode": "guest"}, wire, media_store=store)["receipt"] == result["receipt"]
    assert len(calls) == 3 and calls[1] == calls[2] == calls[0]
    (store.root / (draft.media[0].sha256 + ".png")).write_bytes(b"changed")
    with pytest.raises(SupportChatApiError) as raised:
        submit_media_context(client, {"mode": "guest"}, wire, media_store=store)
    assert len(calls) == 3 and raised.value.code == "context_not_sent"
