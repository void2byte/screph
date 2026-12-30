"""Direct ownership across Python, Zenoh, capture and recognition. No desktop or input."""

from dataclasses import replace
import gc
from types import SimpleNamespace

import numpy as np
import pytest
from xxhash import xxh3_128_hexdigest

from runtime.transport import zenoh_link as link
from runtime.host_capture import publisher
from runtime.host_execution.session import NodeExecutor
from runtime.inspection import FrameReference
from runtime.program.history import RunHistory
from runtime.sources import contracts
from screph_capture import bgr as packing
from screph_client import framing


def frame(pixels):
    ref = FrameReference("session", "camera", "1", 1, "v2", 100)
    return contracts.SourceFrame(ref, 2, 2, 6, "bgr8", pixels)


@pytest.mark.parametrize("width,height,mib", [
    (1, 1, 64), (1920, 1080, 64), (2560, 1440, 128), (3840, 2160, 256), (5120, 2880, 256),
])
def test_capture_budget_is_bounded_per_opening(width, height, mib):
    assert link.frame_pool_bytes(width, height) == mib * 1024**2


@pytest.mark.parametrize("host,pool", [
    (link.LOOPBACK, True), (link.LOOPBACK, 0), (link.LOOPBACK, 256 * 1024**2 + 1),
    ("192.0.2.1", 64 * 1024**2),
])
def test_reject_an_invalid_or_remote_image_pool_before_opening_zenoh(host, pool):
    with pytest.raises(link.LinkError, match="invalid_image_pool"):
        link._open(host, 12345, dict(certificate_base64="", private_key_base64=""), "trust",
                   listen=True, image_pool_bytes=pool)


def test_native_send_borrows_immutable_bytes_only():
    z = link._lib()
    source = bytes(range(256)) * 2048
    native = z.ZBytes(source)
    view = memoryview(native)
    assert view.obj is native and view.readonly and view.c_contiguous and view.format == "B"
    assert np.shares_memory(np.frombuffer(source, np.uint8), np.frombuffer(view, np.uint8))
    mutable = bytearray(b"abc")
    copied = memoryview(z.ZBytes(mutable))
    mutable[0] = 100
    assert copied == b"abc"
    del source, native
    gc.collect()
    assert view[-3:] == b"\xfd\xfe\xff"
    with pytest.raises(TypeError):
        view[0] = 1
    assert not memoryview(z.ZBytes(b""))


@pytest.mark.parametrize("channels, padding", [(3, 0), (3, 7), (4, 0), (4, 7)])
def test_raw_publication_borrows_dense_source_or_final_conversion_buffer(channels, padding, monkeypatch):
    width, height = 37, 19
    stride = width * channels + padding
    source = np.random.default_rng(815).bytes(height * stride)
    packet = replace(frame(source), width=width, height=height, stride=stride,
                     pixel_format="bgr8" if channels == 3 else "bgra8")
    allocated = []

    class TrackedStorage(packing.BytesIO):
        def getbuffer(self):
            export = super().getbuffer()
            allocated.append(np.frombuffer(export, np.uint8).__array_interface__["data"][0])
            return export

    monkeypatch.setattr(packing, "BytesIO", TrackedStorage)
    bgr = publisher._bgr(packet)
    _, body = framing.encode_arrays([bgr])
    assert type(body) is bytes and not bgr.flags.writeable
    expected = np.frombuffer(source, np.uint8).reshape(height, stride)[:, :width * channels]
    assert np.array_equal(bgr, expected.reshape(height, width, channels)[:, :, :3])
    if channels == 3 and not padding:
        assert body is source and not allocated
    else:
        assert allocated == [bgr.__array_interface__["data"][0]]
    assert np.shares_memory(bgr, np.frombuffer(link._lib().ZBytes(body), np.uint8))


def test_embedded_cv_and_service_client_share_the_same_frozen_frame_and_digest(monkeypatch, tmp_path):
    from automation_runtime import project_cv
    from tests.test_automation_project_cv import _fake_ocr, _project

    monkeypatch.setattr("screen_selector.cv.methods.text_anchor_region.method.run_text_ocr", _fake_ocr)
    project = _project(tmp_path)
    native = link._lib().ZBytes(bytes(160 * 200 * 3))
    image = np.frombuffer(memoryview(native), np.uint8).reshape(160, 200, 3)
    assert project_cv.freeze_frame(image) is project_cv._frame_pixels(image) is image
    original = framing.hashlib.sha256
    passes = []

    def sha(*args, **kwargs):
        if args and isinstance(args[0], memoryview) and args[0].nbytes == image.nbytes:
            passes.append(args[0].obj)
        return original(*args, **kwargs)

    monkeypatch.setattr(framing.hashlib, "sha256", sha)
    first = project_cv.evaluate_project_cv(project, "area-1", image)
    second = project_cv.evaluate_project_cv(project, "area-1", image)
    assert first.frame_sha256 == second.frame_sha256 == framing.frame_digest(image)
    assert len(passes) == 1 and np.shares_memory(passes[0], image)


def test_invalidated_shm_is_rejected_even_after_digest_and_readonly_crop(monkeypatch):
    z = link._lib()
    native = z.ZBytes(bytes(48))
    array = np.frombuffer(memoryview(native), np.uint8).reshape(4, 4, 3)
    crop = array[1:3, 1:3]
    assert framing.frame_valid(crop) and framing.frame_digest(array)
    assert link._valid_bytes(SimpleNamespace(as_shm=lambda: None))
    assert not link._valid_bytes(SimpleNamespace(as_shm=lambda: SimpleNamespace(is_valid=lambda: False)))
    assert not link._valid_bytes(SimpleNamespace())
    monkeypatch.setattr(framing, "native_payload_valid", lambda owner: owner is not native)
    assert not framing.frame_valid(crop)
    for encoding in framing.encodings():
        with pytest.raises(framing.RecognitionError, match="frame_expired"):
            framing.encode_arrays([crop], encoding=encoding)
    monkeypatch.setattr(link, "pixel_owner_valid", lambda owner: owner is not native)
    with pytest.raises(link.LinkError, match="invalid_buffer"):
        link._fields(framing.Parts(framing.pack({}), memoryview(native)))


def test_shared_buffer_survives_reply_and_passes_through_numpy_without_copy():
    z = link._lib()
    provider = z.shm.ShmProvider.default_backend(1024 * 1024)
    slot = provider.alloc(32768)
    data = bytes(range(256)) * 128
    slot[:] = data
    native = z.ZBytes(slot)
    assert native.as_shm() is not None
    head = framing.pack({"id": 1})
    sample = SimpleNamespace(payload=native, attachment=z.ZBytes(head))
    received = link._received(sample, len(head) + len(data))
    assert received.payload.obj is native
    assert framing.unpack(received)[1] is received.payload
    desc = [{"shape": [128, 256], "length": len(data), "encoding": "raw"}]
    pixels, = framing.decode_arrays(desc, received.payload)
    assert np.shares_memory(pixels, np.frombuffer(native, np.uint8))
    assert framing.frozen_array(pixels)
    with pytest.raises(ValueError):
        pixels.setflags(write=True)
    descriptors, forwarded = framing.encode_arrays([pixels])
    assert descriptors == desc
    assert link._fields(framing.Parts(head, forwarded))["payload"] is native
    _, cropped = framing.encode_arrays([pixels[1:2]])
    assert type(cropped) is bytes and cropped == data[256:512]
    with pytest.raises(link.LinkError, match="invalid_buffer"):
        link._fields(framing.Parts(head, received.payload[256:512]))
    del native, slot, sample, received, forwarded, provider
    gc.collect()
    assert pixels.tobytes() == data


@pytest.mark.parametrize("view", [
    memoryview(bytearray(12)), memoryview(bytearray(12)).toreadonly(),
    memoryview(bytes(24))[::2], memoryview(bytes(24)).cast("H"),
])
def test_unstable_or_non_byte_views_cannot_enter_frames(view):
    with pytest.raises(contracts.SourceContractError):
        frame(view)
    with pytest.raises(framing.RecognitionError):
        framing.pack_parts({}, view)
    with pytest.raises(framing.RecognitionError):
        framing.unpack(framing.Parts(framing.pack({}), view))
    with pytest.raises(link.LinkError, match="invalid_buffer"):
        link._fields(framing.Parts(b"", view))


def test_cached_checksum_is_bound_to_immutable_frame_not_copied_with_replaced_pixels(monkeypatch):
    hashed = []

    def measure(data):
        hashed.append(data)
        return xxh3_128_hexdigest(data)

    monkeypatch.setattr(contracts, "frame_checksum", measure)
    packet = frame(memoryview(link._lib().ZBytes(bytes(12))))
    expected = xxh3_128_hexdigest(bytes(12))
    assert packet.pixel_checksum == expected
    executor = SimpleNamespace(_state=0)
    NodeExecutor._remember(executor, packet)
    history = SimpleNamespace(_fields=(), append=lambda *a, **k: k)
    row = RunHistory.observe(history, "step", packet, None, command_id=None, elapsed_ns=1)
    assert row["frame"]["xxh3_128"] == expected
    assert expected in executor._current[1].values()
    assert len(hashed) == 1
    other = replace(packet, pixels=bytes(range(12)), metadata={"xxh3_128": expected})
    assert other.pixel_checksum == xxh3_128_hexdigest(other.pixels) != expected
    assert len(hashed) == 2
