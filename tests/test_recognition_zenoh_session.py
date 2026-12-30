"""A signed bootstrap binds one private recognition channel to one frame mode."""

from contextlib import closing
import hashlib
from unittest.mock import Mock

import pytest

from runtime.program.recognition import BOOTSTRAP, proof, service_client
from runtime.transport import zenoh_link as link
from screph_client import framing, transport, RecognitionError, RecognitionUnavailable
from screph_client.contracts import RECOGNITION_SCHEMA, sign
from tests.test_recognition_lan import KEY, SUBJECT, _frame, served  # noqa: F401


HOST = "127.0.0.1"
JOBS = [{"subject_id": SUBJECT}]


def test_fast_signs_bootstrap_and_http_but_does_not_hash_zenoh_pixels(served, monkeypatch):
    revision = served.client.project("demo", prepare=[SUBJECT]).sha256
    image = framing.freeze_frame(_frame())
    signed, hashed = [], []
    sha256 = hashlib.sha256

    def observe_sign(key, path, stamp, shape, body):
        signed.append(path)
        if path == BOOTSTRAP:
            request, data = framing.unpack(body)
            assert not data and request["schema"] == RECOGNITION_SCHEMA and request["frame_mode"] == "fast"
        return sign(key, path, stamp, shape, body)

    def observe_hash(data=b"", **kwargs):
        if memoryview(data).nbytes >= image.nbytes:
            hashed.append(memoryview(data).nbytes)
        return sha256(data, **kwargs)

    monkeypatch.setattr(transport, "sign", observe_sign)
    with closing(service_client(HOST, served.port, KEY)) as client:
        monkeypatch.setattr(hashlib, "sha256", observe_hash)
        client.evaluate("demo", revision, image, JOBS)
        assert signed == [BOOTSTRAP] and not hashed
        served.client.evaluate("demo", revision, image, JOBS)
        assert signed == [BOOTSTRAP, "/evaluate"]
        assert served.client.last_timing["request_bytes"] in hashed


@pytest.mark.parametrize("field,other", [("frame_mode", "verified"), ("schema", "another-schema")])
@pytest.mark.parametrize("wrong_proof", [False, True])
def test_bootstrap_refuses_a_different_contract_or_its_proof(monkeypatch, field, other, wrong_proof):
    def bootstrap(self, path, body, **kwargs):
        request, _ = framing.unpack(body)
        offer = dict(request, port=47632)
        different = dict(offer, **{field: other})
        # A valid proof for a different contract must fail with either set of returned fields.
        return dict(offer if wrong_proof else different, proof=proof(KEY, request["ticket"], different)), b""

    monkeypatch.setattr(transport.SignedChannel, "request", bootstrap)
    monkeypatch.setattr(link, "Requester", lambda *a, **kw: pytest.fail("opened an unverified peer"))
    with pytest.raises(RecognitionError, match="Unverified"):
        service_client(HOST, 47631, KEY, frame_mode="fast")


@pytest.mark.parametrize("mode,change", [
    ("fast", "serial"), ("fast", "ticket"), ("fast", "expired"), ("fast", "extra_auth"),
    ("verified", "missing_auth"), ("verified", "wrong_auth"),
])
def test_session_rejects_mismatched_header_before_dispatch(served, monkeypatch, mode, change):
    route = Mock()
    monkeypatch.setitem(served.server.routes, "/evaluate", route)
    with closing(service_client(HOST, served.port, KEY, frame_mode=mode)) as client:
        client.status()
        channel = client._channel
        exchange = channel.peer.exchange

        def changed(packet, *args, **kwargs):
            header, data = framing.unpack(packet)
            assert set(header) == {"path", "request", "stamp", "meta"} | ({"auth"} if mode == "verified" else set())
            assert header["request"] == f"{channel.ticket}.2"
            if change == "serial":
                header["request"] = f"{channel.ticket}.1"
            elif change == "ticket":
                header["request"] = "another-ticket.2"
            elif change == "expired":
                header["stamp"] = "0"
            elif change == "missing_auth":
                del header["auth"]
            else:
                header["auth"] = "0" * 64
            return exchange(framing.pack_parts(header, data), *args, **kwargs)

        monkeypatch.setattr(channel.peer, "exchange", changed)
        with pytest.raises(RecognitionUnavailable):
            client.evaluate("demo", "a" * 64, _frame(), JOBS)
        route.assert_not_called()
        assert channel.peer.closed


@pytest.mark.parametrize("mode,other", [("fast", "verified"), ("verified", "fast")])
@pytest.mark.parametrize("upload", [True, False])
def test_frame_mode_cannot_change_on_upload_or_reference(served, monkeypatch, mode, other, upload):
    route = Mock()
    monkeypatch.setitem(served.server.routes, "/evaluate", route)
    with closing(service_client(HOST, served.port, KEY, frame_mode=mode)) as client:
        image = _frame()
        head = dict(project="demo", project_sha256="a" * 64, jobs=JOBS, frame_shape=image.shape, frame_mode=other)
        if other == "verified":
            head["frame_sha256"] = hashlib.sha256(image).hexdigest()
        if upload:
            head["frame"] = 0
        elif other == "fast":
            head["frame_id"] = "b" * 32 + ".1"
        with pytest.raises(RecognitionUnavailable):
            client._ask("/evaluate", head, [image] if upload else [], timeout=5)
        route.assert_not_called()
        assert client._channel.peer.closed
