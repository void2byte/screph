"""Protocol v3 frame identity, independent of placement, compression and authentication."""

from contextlib import closing
from dataclasses import replace
import gc
import hashlib
import weakref

import numpy as np
import pytest

from runtime.program.recognition import ServiceChannel, request_auth, service_client
from screph_client import framing, recognition, RecognitionClient, RecognitionError
from screph_client.contracts import sign, valid_frame_id
from tests.test_recognition_lan import KEY, SUBJECT, _boxes, _frame, served  # noqa: F401


JOBS = [{"subject_id": SUBJECT}]


def _immutable():
    pixels = _frame()
    return np.frombuffer(pixels.tobytes(), np.uint8).reshape(pixels.shape)


@pytest.mark.parametrize("transport", ["http", "zstd", "zenoh"])
def test_fast_never_hashes_pixels_for_cache_or_observations(served, monkeypatch, transport):
    if transport == "zstd" and transport not in framing.encodings():
        pytest.skip("zstandard not installed")
    client = (service_client("127.0.0.1", served.port, KEY) if transport == "zenoh" else
              RecognitionClient("127.0.0.1", served.port, KEY,
                                frame_encoding="zstd" if transport == "zstd" else "raw"))
    with closing(client):
        assert client.frame_mode == "fast"
        status = client.status()["recognition"]
        assert status["default_frame_mode"] == "fast" and status["frame_modes"] == ["fast", "verified"]
        rev = client.project("demo", prepare=[SUBJECT]).sha256
        frame = _immutable()

        def unexpected(*args, **kwargs):
            raise AssertionError("frame SHA-256 requested in fast mode")

        monkeypatch.setattr(framing, "frame_digest", unexpected)
        monkeypatch.setattr(recognition, "frame_digest", unexpected)
        first, = client.evaluate("demo", rev, frame, JOBS)
        token = first["frame_id"]
        assert valid_frame_id(token) and "frame_sha256" not in first
        assert _boxes(first) == [(60, 40, 76, 52)]
        first_size = client.last_timing["request_bytes"]
        same, cropped = client.evaluate("demo", rev, frame, JOBS + [
            dict(subject_id=SUBJECT, crop=[40, 20, 110, 80])])
        assert client.last_timing["request_bytes"] < first_size
        assert same["frame_id"] == token
        assert cropped["frame_id"] == token + "/40,20,110,80"
        assert _boxes(cropped) == [(20, 20, 36, 32)]
        for region in cropped["source_regions"]:
            assert region["provenance"]["runtime_frame_id"] == cropped["frame_id"]
            assert "runtime_frame_sha256" not in region["provenance"]


@pytest.mark.parametrize("mode", ["fast", "verified"])
def test_zenoh_zstd_checks_decoded_pixels_and_reuses_the_frame(served, mode):
    """Use the remote codec over an isolated local peer without relying on a LAN host."""
    if "zstd" not in framing.encodings():
        pytest.skip("zstandard not installed")
    address = ("127.0.0.1", served.port, KEY)
    client = RecognitionClient(*address, channel=ServiceChannel(*address, frame_mode=mode), frame_encoding="zstd",
                               frame_mode=mode)
    with closing(client):
        frame = _immutable()
        revision = client.project("demo", prepare=[SUBJECT]).sha256
        first, = client.evaluate("demo", revision, frame, JOBS)
        full = client.last_timing["request_bytes"]
        again, = client.evaluate("demo", revision, frame, JOBS)
        assert _boxes(first) == _boxes(again) == [(60, 40, 76, 52)]
        assert client.last_timing["request_bytes"] < full < frame.nbytes
        if mode == "fast":
            assert first["frame_id"] == again["frame_id"] and "frame_sha256" not in first
        else:
            assert first["frame_sha256"] == again["frame_sha256"] == hashlib.sha256(frame).hexdigest()
            compressed = framing.encode_arrays([frame], encoding="zstd")[1]
            with pytest.raises(RecognitionError, match="frame_sha256_mismatch"):
                client._ask("/evaluate", dict(project="demo", project_sha256=revision, jobs=JOBS,
                                               frame_mode=mode, frame=0, frame_shape=frame.shape,
                                               frame_sha256=hashlib.sha256(compressed).hexdigest()),
                            [frame], timeout=10)


def test_fast_identity_is_one_immutable_object_and_never_owns_it(served):
    cv = served.client
    rev = cv.project("demo").sha256
    image = _immutable()
    first, = cv.evaluate("demo", rev, image, JOBS)
    generation, seq = first["frame_id"].split(".")
    new, = cv.evaluate("demo", rev, _immutable(), JOBS)
    assert new["frame_id"] == f"{generation}.{int(seq) + 1}"
    image.shape = (200, 120, 3)
    changed, = cv.evaluate("demo", rev, image, JOBS)
    assert changed["frame_id"] != first["frame_id"] and _boxes(changed) == []
    ref = weakref.ref(image)
    del image
    gc.collect()
    assert ref() is None

    writable = _frame()
    for pixels in (writable, writable.view()):
        if pixels is not writable:
            pixels.flags.writeable = False
        writable[:] = _frame()
        original, = cv.evaluate("demo", rev, pixels, JOBS)
        writable[:] = _frame(at=(10, 10))
        updated, = cv.evaluate("demo", rev, pixels, JOBS)
        assert _boxes(updated) == [(10, 10, 26, 22)]
        assert updated["frame_id"] != original["frame_id"]


def test_no_cross_session_rebinding_or_mixed_identifiers(served):
    cv = served.client
    rev = cv.project("demo").sha256
    frame = _immutable()
    first, = cv.evaluate("demo", rev, frame, JOBS)
    token = first["frame_id"]
    head = dict(project="demo", project_sha256=rev, jobs=JOBS, frame_mode="fast",
                frame_shape=frame.shape, frame_id=token)

    def rejected(client, fields, code, pixels=()):
        with pytest.raises(RecognitionError) as error:
            client._ask("/evaluate", fields, pixels, timeout=10)
        assert error.value.code == code

    with closing(RecognitionClient("127.0.0.1", served.port, KEY)) as other:
        rejected(other, head, "frame_not_held")
    rejected(cv, dict(head, frame_shape=[200, 120, 3]), "frame_not_held")
    rejected(cv, dict(head, frame=0), "frame_identity_conflict", [_frame(at=(10, 10))])
    rejected(cv, dict(head, frame_sha256="b" * 64), "frame_identity_conflict")
    rejected(cv, dict(head, frame_mode="verified"), "frame_identity_conflict")
    rejected(cv, dict(head, frame_mode="unknown"), "frame_mode_invalid")
    for invalid in (None, 1, True, "", "a" * 32 + ".0", token + "/40,20,110,80"):
        rejected(cv, dict(head, frame_id=invalid), "frame_id_invalid")
    again, = cv.evaluate("demo", rev, frame, JOBS)
    assert again["frame_id"] == token and _boxes(again) == _boxes(first)
    served.recognition._frames.clear()
    fresh, = cv.evaluate("demo", rev, frame, JOBS)
    assert fresh["frame_id"] != token and _boxes(fresh) == _boxes(first)
    rejected(cv, head, "frame_not_held")


def test_raw_verified_signs_the_exact_payload_once_per_side(served, monkeypatch):
    with closing(service_client("127.0.0.1", served.port, KEY, frame_mode="verified")) as cv:
        rev = cv.project("demo", prepare=[SUBJECT]).sha256
        frame = _immutable()
        digest = hashlib.sha256(frame).hexdigest()
        actual, calls = hashlib.sha256, []

        def observe(data=b"", **kwargs):
            if memoryview(data).nbytes == frame.nbytes:
                calls.append(type(data).__name__)
            return actual(data, **kwargs)

        monkeypatch.setattr(hashlib, "sha256", observe)
        result, = cv.evaluate("demo", rev, frame, JOBS)
        assert result["frame_sha256"] == digest and "frame_id" not in result
        assert len(calls) == 2, calls
        cv.evaluate("demo", rev, frame, JOBS)
        assert len(calls) == 2
        # A claimed header digest must never stand in for the actual received body.
        with pytest.raises(RecognitionError, match="frame_sha256_mismatch"):
            cv._ask("/evaluate", dict(project="demo", project_sha256=rev, jobs=JOBS, frame_mode="verified",
                                      frame_shape=frame.shape, frame_sha256="0" * 64, frame=0), [frame], timeout=10)


def test_locally_memoized_body_keeps_the_signed_bytes_and_cannot_follow_a_replacement():
    image = _immutable()
    payload = framing.encode_arrays([image])[1]
    meta = {"frame": 0, "frame_shape": image.shape}
    parts = framing.pack_parts(meta, payload)
    assert parts.contains_exactly(image)
    assert not parts.contains_exactly(image[:, ::-1])
    assert not parts.contains_exactly(_immutable())
    backing = memoryview(b"abcdef")
    overlap = framing.Parts(parts.attachment, backing[1:])
    assert not overlap.contains_exactly(np.frombuffer(backing[:-1], np.uint8))
    parts.reuse_frame_digest(image)
    marker = "req." + hashlib.sha256(framing.pack(meta)).hexdigest()
    expected = sign(KEY, "/evaluate", "23", marker, payload)
    assert request_auth(KEY, "/evaluate", "23", "req", parts) == expected
    other = replace(parts, payload=bytes(len(payload)))
    assert request_auth(KEY, "/evaluate", "23", "req", other) != expected
    assert request_auth(KEY, "/evaluate", "23", "req", replace(parts, attachment=framing.pack({}))) != expected


@pytest.mark.parametrize("mode,crop", [("fast", None), ("verified", None), ("verified", [0, 0, 1, 1])])
def test_mismatched_response_is_rejected_before_caching(monkeypatch, mode, crop):
    token = "b" * 32 + ".1"
    with closing(RecognitionClient("127.0.0.1", 47631, KEY, frame_mode=mode)) as client:
        def reply(path, body, **kwargs):
            fields, payload = framing.unpack(body)
            assert payload
            response = dict(schema=fields["schema"], frame_held=True)
            if mode == "fast":
                response.update(frame_id=token, results=[{"frame_id": token + "/0,0,1,1"}])
            else:
                response["results"] = [{"frame_sha256": ("z" if crop else "0") * 64}]
            return response, b""

        monkeypatch.setattr(client._channel, "request", reply)
        image = _immutable()
        for _ in range(2):
            with pytest.raises(RecognitionError, match="invalid frame"):
                client.evaluate("demo", "a" * 64, image, [dict(subject_id=SUBJECT, crop=crop)])


@pytest.mark.parametrize("host,size,expected_mib", [
    ("127.0.0.1", None, 64),
    ("127.0.0.1", (1920, 1080), 64),
    ("127.0.0.1", (2560, 1440), 128),
    ("127.0.0.1", (3840, 2160), 256),
    ("192.0.2.1", (3840, 2160), None),
])
def test_decoded_frames_size_only_a_local_recognition_sender(monkeypatch, host, size, expected_mib):
    from unittest.mock import Mock
    from runtime.program import recognition as service

    def boot(self, path, body, **kwargs):
        request, _ = framing.unpack(body)
        offer = dict(request, port=47632)
        return dict(offer, proof=service.proof(KEY, request["ticket"], offer)), b""

    peer = Mock()
    monkeypatch.setattr(service.SignedChannel, "request", boot)
    monkeypatch.setattr(service.link, "Requester", peer)
    with closing(service_client(host, 47631, KEY, frame_size_px=size)):
        expected = None if expected_mib is None else expected_mib * 1024**2
        assert peer.call_args.kwargs["image_pool_bytes"] == expected


@pytest.mark.parametrize("size", [(1,), (1, 2, 3), (0, 1), (2, True), "4k"])
def test_frame_size_rejected_before_connection(size):
    with pytest.raises(ValueError, match="invalid_geometry"):
        service_client("127.0.0.1", 47631, KEY, frame_size_px=size)


def test_bad_policy_is_rejected_before_connection_and_factories_select_the_mode(monkeypatch):
    monkeypatch.setattr(recognition, "_CACHE", {})
    for factory in (service_client, RecognitionClient, recognition.recognition_client):
        with pytest.raises(ValueError, match="frame_mode"):
            factory("127.0.0.1", 47631, KEY, frame_mode="silent")
    quick = recognition.recognition_client("127.0.0.1", 47631, KEY)
    assert quick is recognition.recognition_client("127.0.0.1", 47631, KEY, frame_mode="fast")
    checked = recognition.recognition_client("127.0.0.1", 47631, KEY, frame_mode="verified")
    assert checked is not quick and checked.frame_mode == "verified"
    assert quick is recognition.recognition_client("127.0.0.1", 47631, KEY)
    assert checked is recognition.recognition_client("127.0.0.1", 47631, KEY, frame_mode="verified")
    quick.close()
    checked.close()
