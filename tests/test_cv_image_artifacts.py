"""Pixel identity, portability and integrity of the CV image-reference boundary."""

from pathlib import Path
import json

import cv2
import numpy as np
import pytest
from jsonschema import Draft202012Validator

from project_core.serialization import canonical_json_bytes
from project_core.storage import ArtifactStore
from screen_selector.cv.image_artifacts.contracts import ImageView, SUFFIX
from screen_selector.cv.image_artifacts.reader import ImageArtifactReader, sha256
from screen_selector.cv.image_artifacts.writer import (
    ImageArtifactWriter,
    copy_image_artifact,
    encode_png,
    expand_image_refs,
    materialize_png,
)


@pytest.fixture
def source(tmp_path):
    pixels = np.random.default_rng(123).integers(0, 256, (240, 320, 4), dtype=np.uint8)
    pixels[:, :, 3] = 255
    store = ArtifactStore(tmp_path / "original")
    writer = ImageArtifactWriter(store, producer="test")
    record = writer.raster(encode_png(pixels))
    return store, writer, record, pixels


def _crop(source, *, alpha=False, mode="rgba"):
    store, writer, record, pixels = source
    crop = pixels[31:181, 47:227].copy()
    if mode == "grayscale":
        crop[:, :, :3] = cv2.cvtColor(crop[:, :, :3], cv2.COLOR_RGB2GRAY)[:, :, None]
    if alpha:
        crop[:, :, 3] = np.random.default_rng(27).integers(
            0, 256, crop.shape[:2], dtype=np.uint8
        )
        crop[10:40, 30:75, 3] = 0  # Hidden RGB remains part of exact pixel identity.
    result = writer.derived(
        encode_png(crop),
        source=record,
        window_px=(47, 31, 180, 150),
        color_mode=mode,
        replace_alpha=alpha,
    )
    return result, crop


@pytest.mark.parametrize(
    "alpha,mode", [(False, "rgba"), (True, "rgba"), (True, "grayscale")]
)
def test_reconstructs_exact_pixels_and_stores_one_source(source, alpha, mode):
    store, writer, record, pixels = source
    repeated = writer.raster(encode_png(pixels))
    assert repeated.artifact_ref == record.artifact_ref
    result, crop = _crop(source, alpha=alpha, mode=mode)
    assert result.artifact_ref.endswith(SUFFIX)
    data = store.read_bytes(result.artifact_ref)
    schema = json.loads(
        (
            Path(__file__).parents[1] / "schemas/screph-image-view-1.0.0.schema.json"
        ).read_text()
    )
    Draft202012Validator(schema).validate(json.loads(data))
    assert len(data) < len(encode_png(crop)) / 20
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(store.resolve_ref(result.artifact_ref), verify=True),
        crop,
    )
    assert (
        sum(
            p.name == Path(record.artifact_ref).name
            for p in store.root_dir.rglob("*.png")
        )
        == 1
    )


def test_processed_pixels_and_tiny_images_keep_physical_raster(source):
    store, writer, record, pixels = source
    crop = pixels[31:181, 47:227].copy()
    crop[:, :, 0] ^= 255
    result = writer.derived(
        encode_png(crop), source=record, window_px=(47, 31, 180, 150)
    )
    assert result.artifact_ref.endswith(".png")
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(store.resolve_ref(result.artifact_ref)), crop
    )
    tiny = writer.derived(
        encode_png(pixels[:1, :1]), source=record, window_px=(0, 0, 1, 1)
    )
    assert tiny.artifact_ref.endswith(".png")


def test_copy_closure_and_materialize_survive_original_removal(source, tmp_path):
    store, _, _, _ = source
    result, crop = _crop(source, alpha=True, mode="grayscale")
    target = ArtifactStore(tmp_path / "relocated")
    copied = copy_image_artifact(
        store.resolve_ref(result.artifact_ref), target, producer="test"
    )
    assert copied.artifact_ref == result.artifact_ref
    closure = expand_image_refs(target, {copied.artifact_ref})
    assert len(closure) == 3
    # Rename the original owner: cold readers cannot accidentally use its paths.
    store.root_dir.rename(tmp_path / "inaccessible-original")
    path = target.resolve_ref(copied.artifact_ref)
    np.testing.assert_array_equal(ImageArtifactReader().rgba(path, verify=True), crop)
    exported = materialize_png(path, tmp_path / "export")
    np.testing.assert_array_equal(
        cv2.cvtColor(
            cv2.imread(str(exported), cv2.IMREAD_UNCHANGED), cv2.COLOR_BGRA2RGBA
        ),
        crop,
    )
    assert set(target.root_dir.rglob("*.png")) and len(closure) == len(
        list((target.root_dir / "image_objects").iterdir())
    )


def test_cached_preview_rejects_changed_source_and_missing_mask(source):
    store, _, record, _ = source
    result, crop = _crop(source, alpha=True)
    path = store.resolve_ref(result.artifact_ref)
    reader = ImageArtifactReader()
    np.testing.assert_array_equal(reader.rgba(path), crop)
    source_path = store.resolve_ref(record.artifact_ref)
    original = source_path.read_bytes()
    source_path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    with pytest.raises(ValueError, match="SHA-256"):
        reader.rgba(path)
    source_path.write_bytes(original)
    view = ImageView.from_dict(json.loads(path.read_bytes()))
    (path.parent / view.alpha.file).unlink()
    with pytest.raises((OSError, ValueError)):
        copy_image_artifact(
            path, ArtifactStore(store.root_dir.parent / "broken-copy"), producer="test"
        )


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["source"].update(file="../escape.png"),
        lambda p: p["window_px"].update(x=-1),
        lambda p: p["window_px"].update(w=True),
        lambda p: p.update(color_mode="arbitrary-code"),
        lambda p: p.update(extra="unknown"),
    ],
)
def test_closed_descriptor_rejects_ambiguous_or_unsafe_contract(source, change):
    store, _, _, _ = source
    result, _ = _crop(source)
    payload = json.loads(store.read_bytes(result.artifact_ref))
    change(payload)
    with pytest.raises(ValueError):
        ImageView.from_dict(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("window_px", {"x": 300, "y": 30, "w": 180, "h": 150}),
        ("rgba_sha256", "sha256:" + "0" * 64),
    ],
)
def test_valid_hash_cannot_hide_wrong_geometry_or_wrong_pixels(source, field, value):
    store, _, _, _ = source
    result, _ = _crop(source)
    payload = json.loads(store.read_bytes(result.artifact_ref))
    payload[field] = value
    data = canonical_json_bytes(payload)
    ref = "image_objects/" + sha256(data).removeprefix("sha256:") + SUFFIX
    store.write_bytes(ref, data)
    with pytest.raises(ValueError):
        ImageArtifactReader().rgba(store.resolve_ref(ref), verify=True)


def test_shared_source_decode_cache_is_bounded_and_not_mutable(source, monkeypatch):
    from screen_selector.cv.image_artifacts import reader as module

    store, _, record, pixels = source
    decode = module.decode_image
    calls = []
    monkeypatch.setattr(
        module, "decode_image", lambda data: (calls.append(1), decode(data))[1]
    )
    reader = ImageArtifactReader(cache_bytes=pixels.nbytes)
    path = store.resolve_ref(record.artifact_ref)
    image = reader.read(path)
    image[:] = 0
    np.testing.assert_array_equal(reader.rgba(path), pixels)
    assert len(calls) == 1
    assert reader._bytes <= pixels.nbytes
    reader.clear()
    reader.read(path)
    assert len(calls) == 2


def test_repeated_views_flatten_before_exceeding_reader_depth(source):
    store, writer, record, pixels = source
    physical = []
    for _ in range(12):
        h, w = pixels.shape[:2]
        pixels = pixels[1 : h - 1, 1 : w - 1].copy()
        record = writer.derived(
            encode_png(pixels), source=record, window_px=(1, 1, w - 2, h - 2)
        )
        physical.append(record.artifact_ref.endswith(".png"))
        np.testing.assert_array_equal(
            ImageArtifactReader().rgba(store.resolve_ref(record.artifact_ref)), pixels
        )
    assert any(physical)


def test_high_bit_depth_processed_pixels_remain_exact_rasters(tmp_path):
    store = ArtifactStore(tmp_path / "high-depth")
    writer = ImageArtifactWriter(store, producer="test")
    pixels = np.random.default_rng(2).integers(0, 65536, (80, 90), dtype=np.uint16)
    source = writer.raster(encode_png(pixels))
    crop = pixels[3:60, 9:70]
    record = writer.derived(encode_png(crop), source=source, window_px=(9, 3, 61, 57))
    assert record.artifact_ref.endswith(".png")
    np.testing.assert_array_equal(
        ImageArtifactReader().read(store.resolve_ref(record.artifact_ref)), crop
    )
    from screen_selector.cv.image_artifacts.qt import load_qimage

    assert not load_qimage(store.resolve_ref(record.artifact_ref), verify=True).isNull()


def test_concurrent_publication_reuses_verified_object(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    pixels = np.random.default_rng(3).integers(0, 256, (80, 90, 4), dtype=np.uint8)
    encoded = encode_png(pixels)
    store = ArtifactStore(tmp_path / "concurrent")

    def publish(_index):
        return ImageArtifactWriter(store, producer="concurrent").raster(encoded)

    with ThreadPoolExecutor(max_workers=2) as pool:
        records = list(pool.map(publish, range(4)))
    assert len({record.artifact_ref for record in records}) == 1
    assert store.current_digest(records[0].artifact_ref) == sha256(encoded)


def test_project_validator_checks_reconstructed_pixels_not_only_file_hash(source):
    from screen_selector.selector.persistence.artifact_index_validator import (
        ArtifactIndexValidator,
    )

    store, _, _, _ = source
    result, _ = _crop(source)
    payload = json.loads(store.read_bytes(result.artifact_ref))
    payload["rgba_sha256"] = "sha256:" + "0" * 64
    data = canonical_json_bytes(payload)
    ref = "image_objects/" + sha256(data).removeprefix("sha256:") + SUFFIX
    store.write_bytes(ref, data)
    validator = ArtifactIndexValidator(
        project_dir=str(store.root_dir.parent),
        artifact_dir_name=store.root_dir.name,
        artifact_store=store,
    )
    report = validator.validate_project_payload(
        {
            "source_images": [
                {"artifact_ref": ref, "sha256": sha256(data).removeprefix("sha256:")}
            ]
        }
    )
    assert report["status"] == "partial"
    assert any("pixels" in issue["error"] for issue in report["read_errors"])
