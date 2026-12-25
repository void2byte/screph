"""Frozen image delivery preserves single-source geometry and its admission gates."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
import pytest

from ai_agent.chat import image_payload
from ai_agent.chat.contracts import AgentAttachmentContext, AgentChatRequest
from ai_agent.chat.image_payload import AgentImageError, prepare_image_payload
from ai_agent.chat.tool_session import ToolCallCancelled
from ai_agent.chat.transient_images import AgentTransientImage


def _request(refs, frames=(), **attachment):
    return AgentChatRequest("image-request", "image-session", "Describe image",
        attachment_context=AgentAttachmentContext(mode="text_with_images", allow_images=True,
            artifact_consent_granted=True, image_refs=tuple(refs), **attachment),
        transient_images=tuple(frames))


def _frame(width=7, height=5):
    size = width * height * 4
    rgba = (bytes(range(256)) * ((size + 255) // 256))[:size]
    return AgentTransientImage("approved-frame", width, height, rgba,
        source={"source_ref": "source-1", "frame_ref": "frame-1", "revision": 3}, label="Source")


def _file(tmp_path, size=(9, 5), *, orientation=None):
    path = tmp_path / "source.png"
    pixels = Image.new("RGB", size)
    pixels.putdata([(x % 256, (x * 7) % 256, (x * 23) % 256) for x in range(size[0] * size[1])])
    if orientation is None:
        pixels.save(path)
    else:
        exif = Image.Exif()
        exif[274] = orientation
        pixels.save(path, exif=exif)
    reference = {"id": "file-1", "path": str(path), "expected_sha256": sha256(path.read_bytes()).hexdigest()}
    return path, pixels, reference


@pytest.fixture
def temporary_directories(monkeypatch):
    created = []

    def tracked_directory(**kwargs):
        directory = TemporaryDirectory(**kwargs)
        created.append(Path(directory.name))
        return directory

    monkeypatch.setattr(image_payload, "TemporaryDirectory", tracked_directory)
    return created


@pytest.mark.parametrize("size", [(1407, 792), (2101, 3)])
def test_single_memory_delivers_exact_native_rgba_without_offset_or_scale(size, temporary_directories):
    frame = _frame(*size)
    with prepare_image_payload(_request([frame.reference()], [frame])) as (path, manifest):
        with Image.open(path) as delivered:
            assert delivered.size == size and delivered.mode == "RGBA"
            assert delivered.tobytes() == frame.rgba
            assert not delivered.getexif()
        assert manifest["format"] == "single_source_image"
        assert manifest["size"] == list(size)
        item = manifest["items"][0]
        assert item["original_size"] == item["delivered_size"] == list(size)
        assert "sheet_rect" not in item
        assert item["coordinate_rule"] == manifest["coordinate_rule"]
        assert "no scale or offset" in item["coordinate_rule"]
        assert item["source"] == frame.reference()["source"]
        assert item["sha256"] == sha256(frame.rgba).hexdigest()
        assert item["sha256_kind"] == "rgba_pixels"
        assert Path(path).parent == temporary_directories[0]
    assert not Path(path).exists() and not temporary_directories[0].exists()


def test_single_file_uses_original_resolution_and_verified_encoded_digest(tmp_path):
    path, source, ref = _file(tmp_path, (2101, 4))
    with prepare_image_payload(_request([ref])) as (target, manifest):
        with Image.open(target) as delivered:
            assert delivered.size == source.size
            assert delivered.tobytes() == source.tobytes()
        item = manifest["items"][0]
        assert item["original_size"] == item["delivered_size"] == [2101, 4]
        assert item["sha256"] == sha256(path.read_bytes()).hexdigest()
        assert "sheet_rect" not in item
    assert path.exists() and not Path(target).exists()


def test_single_file_preserves_existing_exif_owner_orientation_without_padding(tmp_path):
    _, source, ref = _file(tmp_path, (3, 2), orientation=6)
    expected = source.transpose(Image.Transpose.ROTATE_270)
    with prepare_image_payload(_request([ref])) as (target, manifest):
        with Image.open(target) as delivered:
            assert delivered.size == (2, 3)
            assert delivered.tobytes() == expected.tobytes()
            assert delivered.getexif().get(274) is None
        item = manifest["items"][0]
        assert item["original_size"] == [3, 2] and item["delivered_size"] == [2, 3]
        assert "EXIF-oriented" in item["coordinate_rule"]


@pytest.mark.parametrize("gate", ["allow_images", "consent", "mode", "training"])
def test_denied_images_do_not_read_files_or_allocate_temp(gate, monkeypatch, temporary_directories):
    request = _request([{"path": "missing.png"}])
    attachment = request.as_dict()["attachment_context"]
    if gate == "allow_images":
        attachment["allow_images"] = False
    elif gate == "consent":
        attachment["artifact_consent_granted"] = False
    elif gate == "mode":
        attachment["mode"] = "text_only"
    else:
        request = replace(request, invocation_context={"competence": "model_training"})
    request = replace(request, attachment_context=attachment)
    monkeypatch.setattr(Path, "open", lambda *_args, **_kwargs: pytest.fail("Denied image read"))
    with prepare_image_payload(request) as payload:
        assert payload == (None, {})
    assert not temporary_directories


@pytest.mark.parametrize("changed", ["sha256", "source", "expected_sha256"])
def test_memory_digest_and_source_provenance_are_rechecked(changed, temporary_directories):
    frame = _frame()
    reference = frame.reference()
    reference[changed] = {"source_ref": "other"} if changed == "source" else "0" * 64
    with pytest.raises(AgentImageError, match="agent.image_changed"):
        with prepare_image_payload(_request([reference], [frame])):
            pytest.fail("Changed approved source admitted")
    assert not temporary_directories


def test_changed_file_digest_blocks_and_closes_source_handle(tmp_path, temporary_directories):
    path, _, reference = _file(tmp_path)
    Image.new("RGB", (9, 5), "blue").save(path)
    with pytest.raises(AgentImageError, match="agent.image_changed"):
        with prepare_image_payload(_request([reference])):
            pytest.fail("Changed file admitted")
    path.unlink()
    assert not temporary_directories


@pytest.mark.parametrize("case,code", [
    ("count", "image_count_limit"), ("duplicate", "image_duplicate_id"),
    ("memory_pixels", "image_pixel_limit"), ("file_pixels", "image_pixel_limit"),
    ("bytes", "image_byte_limit"), ("missing_memory", "image_memory_source_missing"),
])
def test_admission_limits_remain_fail_closed(case, code, tmp_path, monkeypatch, temporary_directories):
    frame = _frame()
    request = _request([frame.reference()], [frame])
    if case == "count":
        request = _request([frame.reference()] * (image_payload.MAX_IMAGE_COUNT + 1), [frame])
    elif case == "duplicate":
        request = _request([frame.reference()], [frame, frame])
    elif case == "memory_pixels":
        monkeypatch.setattr(image_payload, "MAX_IMAGE_PIXELS", frame.width * frame.height - 1)
    elif case in {"file_pixels", "bytes"}:
        _, _, reference = _file(tmp_path)
        request = _request([reference])
        monkeypatch.setattr(image_payload, "MAX_IMAGE_PIXELS" if case == "file_pixels" else "MAX_IMAGE_BYTES", 3)
    else:
        request = _request([frame.reference()])
    with pytest.raises(AgentImageError, match=f"agent.{code}"):
        with prepare_image_payload(request):
            pytest.fail("Invalid image admitted")
    assert not temporary_directories


@pytest.mark.parametrize("path", ["relative.png", "//remote/share/image.png"])
def test_local_absolute_file_boundary_is_preserved(path):
    with pytest.raises(AgentImageError, match="agent.image_local_path_required"):
        with prepare_image_payload(_request([{"path": path}])):
            pytest.fail("Non-local image admitted")


def test_file_sequences_still_require_explicit_frame(tmp_path):
    path = tmp_path / "sequence.gif"
    Image.new("RGB", (3, 2), "red").save(path, save_all=True, append_images=[Image.new("RGB", (3, 2), "blue")])
    with pytest.raises(AgentImageError, match="agent.image_sequence_requires_frame"):
        with prepare_image_payload(_request([{"path": str(path)}])):
            pytest.fail("Sequence admitted")


@pytest.mark.parametrize("error", [RuntimeError, ToolCallCancelled])
def test_provider_error_or_cancellation_removes_frozen_file(error, temporary_directories):
    frame = _frame()
    with pytest.raises(error):
        with prepare_image_payload(_request([frame.reference()], [frame])) as (path, _):
            assert Path(path).exists()
            raise error("Provider unwound")
    assert not Path(path).exists() and not temporary_directories[0].exists()


def test_cancellation_after_encoding_removes_unpublished_file(temporary_directories):
    frame = _frame()
    checks = []

    def should_stop():
        checks.append(True)
        return len(checks) == 3

    with pytest.raises(ToolCallCancelled):
        with prepare_image_payload(_request([frame.reference()], [frame]), should_stop=should_stop):
            pytest.fail("Cancelled payload published")
    assert len(checks) == 3 and len(temporary_directories) == 1
    assert not temporary_directories[0].exists()


def test_encoding_error_removes_partial_temporary_file(monkeypatch, temporary_directories):
    frame = _frame()

    def failed_save(_image, path, **_kwargs):
        Path(path).write_bytes(b"partial")
        raise OSError("Image encoding failed")

    monkeypatch.setattr(Image.Image, "save", failed_save)
    with pytest.raises(OSError, match="encoding failed"):
        with prepare_image_payload(_request([frame.reference()], [frame])):
            pytest.fail("Invalid PNG published")
    assert len(temporary_directories) == 1 and not temporary_directories[0].exists()


def test_oversized_encoded_single_memory_png_blocks_without_resize_and_cleans_temp(monkeypatch, temporary_directories):
    frame = _frame()
    monkeypatch.setattr(image_payload, "MAX_IMAGE_BYTES", 8)
    with pytest.raises(AgentImageError, match="agent.image_byte_limit"):
        with prepare_image_payload(_request([frame.reference()], [frame])):
            pytest.fail("Oversized encoded image published")
    assert len(temporary_directories) == 1 and not temporary_directories[0].exists()


def test_multiple_images_keep_numbered_contact_sheet_geometry(tmp_path):
    _, _, first = _file(tmp_path, (9, 5))
    second_path = tmp_path / "second.png"
    Image.new("RGB", (5, 7), "blue").save(second_path)
    with prepare_image_payload(_request([first, {"id": "second", "path": str(second_path)}])) as (path, manifest):
        assert manifest["format"] == "numbered_contact_sheet" and manifest["size"] == [2048, 2048]
        assert manifest["items"][0]["sheet_rect"] == [0, 24, 9, 5]
        assert manifest["items"][1]["sheet_rect"] == [1024, 24, 5, 7]
        assert "delivered_size" not in manifest["items"][0]
        with Image.open(path) as sheet:
            assert sheet.getpixel((1024, 24)) == (0, 0, 255)
