from __future__ import annotations

import json
from pathlib import Path
import shutil

import numpy as np
import pytest

from screen_selector.cv import demo_images
from scripts.dev import fetch_cv_demo_images
from utils import app_paths
from utils.packaged_layout import write_packaged_layout


ASSET_ROOT = Path(__file__).resolve().parents[1] / "screen_selector/cv/demo_assets"


def test_bundled_examples_decode_offline_and_preserve_pixels(monkeypatch):
    def network_forbidden(*args, **kwargs):
        raise AssertionError("Bundled teaching images must never access the network")

    monkeypatch.setattr("socket.create_connection", network_forbidden)
    entries = demo_images.list_demo_images()
    assert len(entries) == 12
    assert sum(item.size_bytes for item in entries) == 3_181_383
    assert len(demo_images.get_default_demo_image_ids()) == 6
    for entry in entries:
        pixels = demo_images.load_demo_image_bgr(entry.image_id)
        assert pixels.shape == (entry.height, entry.width, 3)
        assert pixels.dtype == np.uint8 and pixels.flags.c_contiguous
        assert demo_images.resolve_demo_image(entry.image_id).is_file()
        if entry.color_mode == "L":
            assert np.array_equal(pixels[:, :, 0], pixels[:, :, 1])
            assert np.array_equal(pixels[:, :, 0], pixels[:, :, 2])
    horse = demo_images.load_demo_image_bgr("horse")
    assert tuple(horse[0, 0]) == (255, 255, 255)
    assert tuple(horse[140, 100]) == (0, 0, 0)
    horse[:] = 57
    assert tuple(demo_images.load_demo_image_bgr("horse")[0, 0]) == (255, 255, 255)
    # Upstream coffee's RGB pixel is (21, 13, 8); OpenCV must receive BGR.
    assert tuple(demo_images.load_demo_image_bgr("coffee")[0, 0]) == (8, 13, 21)


def test_packaged_catalog_uses_installation_root_without_source_fallback(monkeypatch, tmp_path):
    install_root = tmp_path / "installed app"
    assets = install_root / "screen_selector/cv/demo_assets"
    shutil.copytree(ASSET_ROOT, assets)
    executable = install_root / "Screph.exe"
    executable.touch()
    if app_paths.current_platform() == "windows":
        write_packaged_layout(install_root, layout="standalone")
    monkeypatch.setattr(app_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(app_paths.sys, "executable", str(executable))
    monkeypatch.chdir(tmp_path)
    assert demo_images.resolve_demo_image("coffee").is_relative_to(install_root)
    assert demo_images.load_demo_image_bgr("coffee").shape == (400, 600, 3)
    (assets / "images/coffee.png").unlink()
    with pytest.raises(demo_images.CVDemoImageError, match="unavailable"):
        demo_images.load_demo_image_bgr("coffee")


@pytest.mark.parametrize("corruption", ["bytes", "license", "traversal", "dimensions"])
def test_corrupt_catalog_or_asset_is_rejected(monkeypatch, tmp_path, corruption):
    assets = tmp_path / "demo_assets"
    shutil.copytree(ASSET_ROOT, assets)
    monkeypatch.setattr(demo_images, "get_resource_file", lambda *parts: assets)
    if corruption == "bytes":
        path = assets / "images/camera.png"
        original = path.read_bytes()
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    elif corruption == "license":
        (assets / "licenses/CC0-1.0.txt").unlink()
    else:
        manifest_path = assets / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if corruption == "traversal":
            manifest["images"][0]["relative_path"] = "../outside.png"
        else:
            # Plausible dimensions still must agree with the actual file.
            manifest["images"][0]["width"] -= 1
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(demo_images.CVDemoImageError):
        demo_images.load_demo_image_bgr("camera")


def test_selected_image_provenance_carries_portable_notices():
    image = demo_images.get_demo_image("coffee")
    provenance = image.provenance()
    restored = json.loads(json.dumps(provenance))
    assert restored["pack_id"] == "cv-teaching"
    assert restored["pack_version"] == "1.0.0"
    assert restored["sha256"] == image.sha256
    assert restored["source_revision"] in restored["download_url"]
    assert restored["license_id"] == "CC0-1.0"
    assert "Rachel Michetti" in restored["notice"]
    assert "CC0 1.0 Universal" in restored["license_text"]
    assert "scikit-image team" in restored["upstream_notice"]
    assert str(ASSET_ROOT) not in json.dumps(restored)
    public_domain = demo_images.get_demo_image("text").provenance()
    assert public_domain["license_id"] == "LicenseRef-Public-Domain"
    assert public_domain["license_text"] == public_domain["license_statement"]


def test_developer_fetch_rejects_bad_download_before_replacing_asset(monkeypatch, tmp_path):
    assets = tmp_path / "demo_assets"
    shutil.copytree(ASSET_ROOT, assets)
    camera = assets / "images/camera.png"
    original = camera.read_bytes()

    class BadResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def geturl(self):
            return demo_images.get_demo_image("camera").download_url

        def read(self, length):
            return b"corrupt download"

    class BadOpener:
        def open(self, request, timeout):
            return BadResponse()

    monkeypatch.setattr(fetch_cv_demo_images, "build_opener", lambda *args: BadOpener())
    with pytest.raises(ValueError, match="Integrity check failed"):
        fetch_cv_demo_images.reproduce_pack(assets, download=True)
    assert camera.read_bytes() == original


def test_developer_verification_is_offline(monkeypatch):
    monkeypatch.setattr(fetch_cv_demo_images, "build_opener", lambda *args: pytest.fail("network opener"))
    report = fetch_cv_demo_images.reproduce_pack(ASSET_ROOT, download=False)
    assert report == {"images": 12, "image_bytes": 3_181_383, "license_files": 2}
