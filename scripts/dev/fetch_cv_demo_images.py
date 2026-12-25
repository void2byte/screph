"""Reproduce or verify the small, pinned offline CV teaching-image pack.

Only this developer command downloads assets. The application catalog never
imports this script and has no network path. No scikit-image installation is
required; image verification uses the existing Pillow dependency.
"""

from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener


ASSET_SOURCE = Path(__file__).resolve().parents[2] / "screen_selector/cv/demo_assets"
ALLOWED_HOSTS = {"raw.githubusercontent.com", "gitlab.com"}
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_PACK_BYTES = 20 * 1024 * 1024


def _https_source(url: str) -> str:
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS
            or parsed.username or parsed.password or parsed.port not in (None, 443)):
        raise ValueError(f"Undeclared download origin: {url}")
    return url


class _PinnedSourceRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        _https_source(newurl)
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def _destination(root: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if (not name or "\\" in name or relative.is_absolute()
            or relative.as_posix() != name
            or any(p in (".", "..") or ":" in p for p in relative.parts)):
        raise ValueError(f"Invalid asset path: {name}")
    path = root.joinpath(*relative.parts).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Asset path escapes output directory: {name}")
    return path


def _verify_bytes(record: dict, data: bytes) -> None:
    if len(data) != record["size_bytes"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise ValueError(f"Integrity check failed: {record['relative_path']}")
    if "image_id" in record:
        from PIL import Image

        with Image.open(BytesIO(data)) as image:
            if (image.size != (record["width"], record["height"])
                    or image.mode != record["color_mode"] or image.format != record["image_format"]):
                raise ValueError(f"Image metadata mismatch: {record['image_id']}")
            image.verify()
    else:
        data.decode("utf-8")


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cv-demo-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def reproduce_pack(output_dir: Path, *, download: bool) -> dict[str, int]:
    root = output_dir.resolve()
    manifest_data = (ASSET_SOURCE / "manifest.json").read_bytes()
    manifest = json.loads(manifest_data)
    if manifest["schema"] != "screph.cv.demo-images/1":
        raise ValueError("Unsupported CV demo manifest")
    images = manifest["images"]
    if not 1 <= len(images) <= 20 or sum(item["size_bytes"] for item in images) > MAX_PACK_BYTES:
        raise ValueError("CV demo pack exceeds its image budget")
    records = [*images, *manifest["licenses"]]
    opener = build_opener(HTTPSHandler(), _PinnedSourceRedirects()) if download else None
    for record in records:
        expected_size = record["size_bytes"]
        if type(expected_size) is not int or not 0 < expected_size <= MAX_FILE_BYTES:
            raise ValueError("Invalid declared download size")
        path = _destination(root, record["relative_path"])
        if download:
            url = _https_source(record["download_url"])
            if record["source_revision"] not in url:
                raise ValueError(f"Download URL must pin its revision: {url}")
            request = Request(url, headers={"User-Agent": "Screph-CV-Demo-Fetch/1"})
            with opener.open(request, timeout=30) as response:
                _https_source(response.geturl())
                data = response.read(expected_size + 1)
            _verify_bytes(record, data)
            _write_atomic(path, data)
        else:
            with path.open("rb") as stream:
                data = stream.read(expected_size + 1)
            _verify_bytes(record, data)
    # Local explanatory material is versioned with this developer tool. A fresh
    # output directory receives exactly the manifest and notices reviewed here.
    for filename, data in (("manifest.json", manifest_data),
                           ("NOTICE.md", (ASSET_SOURCE / "NOTICE.md").read_bytes())):
        path = _destination(root, filename)
        if download:
            _write_atomic(path, data)
        elif path.read_bytes() != data:
            raise ValueError(f"Local pack metadata differs from source: {filename}")
    return {"images": len(images), "image_bytes": sum(item["size_bytes"] for item in images),
            "license_files": len(manifest["licenses"])}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("fetch", "verify"), help="fetch uses HTTPS; verify is offline")
    parser.add_argument("--output-dir", type=Path, default=ASSET_SOURCE)
    args = parser.parse_args()
    result = reproduce_pack(args.output_dir, download=args.action == "fetch")
    print(json.dumps({"action": args.action, **result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
