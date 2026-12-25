"""Managed non-wheel runtime asset catalog.

These entries describe runtime payloads that are not Python wheels: external
tools, language data, and speech/model archives. They are intentionally pinned
like installer artifacts before the installer is allowed to unpack them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping

from utils.app_paths import get_project_root, get_resource_file, get_runtime_file
from screph_process import platform_support


class RuntimeManagedAssetLockError(RuntimeError):
    pass


@dataclass(frozen=True)
class RuntimeManagedAssetPin:
    id: str
    component_id: str
    filename: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class RuntimeManagedAssetSpec:
    id: str
    component_id: str
    title: str
    kind: str
    filename: str
    sha256: str
    size_bytes: int
    resource_path_parts: tuple[str, ...]
    target_path_parts: tuple[str, ...]
    required_files: tuple[str, ...] = ()
    source_url: str = ""
    license_name: str = ""
    description: str = ""
    strip_single_root: bool = True

    @property
    def is_pinned(self) -> bool:
        return bool(self.sha256.strip()) and self.size_bytes > 0

    def resolve_archive(self) -> Path:
        return get_resource_file(*self.resource_path_parts)

    def resolve_target(self) -> Path:
        return get_runtime_file(*self.target_path_parts)

    def with_pin(self, pin: RuntimeManagedAssetPin) -> "RuntimeManagedAssetSpec":
        if pin.filename and pin.filename != self.filename:
            raise RuntimeManagedAssetLockError(
                f"Managed asset lock filename mismatch for {self.id}: "
                f"expected {self.filename}, got {pin.filename}"
            )
        if pin.component_id and pin.component_id != self.component_id:
            raise RuntimeManagedAssetLockError(
                f"Managed asset lock component mismatch for {self.id}: "
                f"expected {self.component_id}, got {pin.component_id}"
            )
        return replace(
            self,
            sha256=pin.sha256,
            size_bytes=pin.size_bytes,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "component_id": self.component_id,
            "title": self.title,
            "kind": self.kind,
            "filename": self.filename,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "resource_path_parts": list(self.resource_path_parts),
            "archive_path": str(self.resolve_archive()),
            "target_path_parts": list(self.target_path_parts),
            "target_path": str(self.resolve_target()),
            "required_files": list(self.required_files),
            "source_url": self.source_url,
            "license_name": self.license_name,
            "description": self.description,
            "strip_single_root": self.strip_single_root,
            "pinned": self.is_pinned,
        }


def default_asset_lock_candidates() -> tuple[Path, ...]:
    return (
        get_resource_file("dependencies", "locks", "assets.lock.json"),
        get_project_root()
        / "requirements"
        / "runtime"
        / "dependencies"
        / "assets.lock.json",
    )


def load_managed_asset_pins(
    lock_path: str | Path | None = None,
) -> dict[str, RuntimeManagedAssetPin]:
    candidates = (
        (Path(lock_path),)
        if lock_path is not None
        else default_asset_lock_candidates()
    )
    existing = [path for path in candidates if path.is_file()]
    if not existing:
        return {}
    path = existing[0]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeManagedAssetLockError(
            f"Failed to load managed asset lock file {path}: {exc}"
        ) from exc
    return _parse_asset_lock_payload(payload, path=path)


def _parse_asset_lock_payload(
    payload: Any,
    *,
    path: Path,
) -> dict[str, RuntimeManagedAssetPin]:
    if not isinstance(payload, Mapping):
        raise RuntimeManagedAssetLockError(
            f"Managed asset lock root must be an object: {path}"
        )
    assets = payload.get("assets", {})
    if not isinstance(assets, Mapping):
        raise RuntimeManagedAssetLockError(
            f"Managed asset lock 'assets' must be an object: {path}"
        )
    pins: dict[str, RuntimeManagedAssetPin] = {}
    for asset_id, raw_pin in assets.items():
        if not isinstance(raw_pin, Mapping):
            raise RuntimeManagedAssetLockError(
                f"Managed asset lock entry must be an object: {asset_id}"
            )
        asset_id = str(asset_id)
        component_id = str(raw_pin.get("component_id") or "")
        filename = str(raw_pin.get("filename") or "")
        sha256 = str(raw_pin.get("sha256") or "").strip().lower()
        try:
            size_bytes = int(raw_pin.get("size_bytes") or 0)
        except Exception as exc:
            raise RuntimeManagedAssetLockError(
                f"Managed asset lock size_bytes must be an integer: {asset_id}"
            ) from exc
        if len(sha256) != 64 or any(ch not in "0123456789abcdef" for ch in sha256):
            raise RuntimeManagedAssetLockError(
                "Managed asset lock sha256 must be a 64-char lowercase "
                f"hex value: {asset_id}"
            )
        if size_bytes <= 0:
            raise RuntimeManagedAssetLockError(
                f"Managed asset lock size_bytes must be positive: {asset_id}"
            )
        pins[asset_id] = RuntimeManagedAssetPin(
            id=asset_id,
            component_id=component_id,
            filename=filename,
            sha256=sha256,
            size_bytes=size_bytes,
        )
    return pins


def _apply_asset_pins(
    specs: tuple[RuntimeManagedAssetSpec, ...],
    *,
    asset_lock_path: str | Path | None = None,
) -> tuple[RuntimeManagedAssetSpec, ...]:
    pins = load_managed_asset_pins(asset_lock_path)
    if not pins:
        return specs
    return tuple(
        spec.with_pin(pins[spec.id]) if spec.id in pins else spec
        for spec in specs
    )


def managed_asset_specs_for_component(
    component_id: str,
    *,
    asset_lock_path: str | Path | None = None,
    apply_locks: bool = True,
) -> tuple[RuntimeManagedAssetSpec, ...]:
    if platform_support.current_platform() != "windows":
        return ()
    if component_id == "ocr.neural.runtime":
        from .ocr_assets import neural_ocr_asset_specs

        specs = neural_ocr_asset_specs()
        return (_apply_asset_pins(specs, asset_lock_path=asset_lock_path)
                if apply_locks else specs)
    if component_id == "ocr.runtime":
        specs = (
            RuntimeManagedAssetSpec(
                id="tesseract.ocr.win64.portable",
                component_id=component_id,
                title="Tesseract OCR Windows x64 portable runtime",
                kind="zip",
                filename="tesseract-ocr-w64-5.5.0.20241111-portable.zip",
                sha256="",
                size_bytes=0,
                resource_path_parts=(
                    "dependencies",
                    "artifacts",
                    "ocr",
                    "tesseract-ocr-w64-5.5.0.20241111-portable.zip",
                ),
                target_path_parts=("deps", "ocr", "tesseract"),
                required_files=(
                    "tesseract.exe",
                ),
                source_url=(
                    "https://github.com/tesseract-ocr/tesseract/releases/"
                    "download/5.5.0/"
                    "tesseract-ocr-w64-setup-5.5.0.20241111.exe"
                ),
                license_name="Apache-2.0",
                description=(
                    "Portable OCR executable extracted locally under "
                    "ScrephData without running the upstream installer or "
                    "changing PATH."
                ),
            ),
            RuntimeManagedAssetSpec(
                id="tesseract.ocr.tessdata.eng.fast",
                component_id=component_id,
                title="Tesseract English fast traineddata",
                kind="file",
                filename="eng.traineddata",
                sha256="",
                size_bytes=0,
                resource_path_parts=(
                    "dependencies",
                    "artifacts",
                    "ocr",
                    "tessdata",
                    "eng.traineddata",
                ),
                target_path_parts=(
                    "deps",
                    "ocr",
                    "tesseract",
                    "tessdata",
                    "eng.traineddata",
                ),
                source_url=(
                    "https://raw.githubusercontent.com/tesseract-ocr/"
                    "tessdata_fast/main/eng.traineddata"
                ),
                license_name="Apache-2.0",
                description=(
                    "Default English OCR language data for the local "
                    "Tesseract runtime."
                ),
                strip_single_root=False,
            ),
            RuntimeManagedAssetSpec(
                id="tesseract.ocr.tessdata.rus.fast",
                component_id=component_id,
                title="Tesseract Russian fast traineddata",
                kind="file",
                filename="rus.traineddata",
                sha256="",
                size_bytes=0,
                resource_path_parts=(
                    "dependencies",
                    "artifacts",
                    "ocr",
                    "tessdata",
                    "rus.traineddata",
                ),
                target_path_parts=(
                    "deps",
                    "ocr",
                    "tesseract",
                    "tessdata",
                    "rus.traineddata",
                ),
                source_url=(
                    "https://raw.githubusercontent.com/tesseract-ocr/"
                    "tessdata_fast/main/rus.traineddata"
                ),
                license_name="Apache-2.0",
                description=(
                    "Default Russian OCR language data for the local "
                    "Tesseract runtime."
                ),
                strip_single_root=False,
            ),
        )
        return (
            _apply_asset_pins(specs, asset_lock_path=asset_lock_path)
            if apply_locks
            else specs
        )
    if component_id == "video.runtime":
        specs = (
            RuntimeManagedAssetSpec(
                id="ffmpeg.video.win64.essentials",
                component_id=component_id,
                title="FFmpeg Windows x64 essentials runtime",
                kind="zip",
                filename="ffmpeg-release-essentials.zip",
                sha256="",
                size_bytes=0,
                resource_path_parts=(
                    "dependencies",
                    "artifacts",
                    "video",
                    "ffmpeg-release-essentials.zip",
                ),
                target_path_parts=("deps", "video", "ffmpeg"),
                required_files=("bin/ffmpeg.exe",),
                source_url=(
                    "https://www.gyan.dev/ffmpeg/builds/"
                    "ffmpeg-release-essentials.zip"
                ),
                license_name=(
                    "GPL/LGPL depending on upstream FFmpeg build configuration"
                ),
                description=(
                    "Portable FFmpeg binary used by Screph video timeline "
                    "editing and frame-accurate cut operations."
                ),
            ),
        )
        return (
            _apply_asset_pins(specs, asset_lock_path=asset_lock_path)
            if apply_locks
            else specs
        )
    if component_id == "voice.local":
        specs = (
            RuntimeManagedAssetSpec(
                id="vosk.model.small.ru.0.22",
                component_id=component_id,
                title="Vosk small Russian speech model",
                kind="zip",
                filename="vosk-model-small-ru-0.22.zip",
                sha256="",
                size_bytes=0,
                resource_path_parts=(
                    "dependencies",
                    "artifacts",
                    "vosk",
                    "vosk-model-small-ru-0.22.zip",
                ),
                target_path_parts=("model", "vosk-model-small-ru-0.22"),
                required_files=(
                    "am/final.mdl",
                    "conf/model.conf",
                ),
                source_url=(
                    "https://alphacephei.com/vosk/models/"
                    "vosk-model-small-ru-0.22.zip"
                ),
                license_name="See upstream model license",
                description=(
                    "Default offline speech model used by the local Vosk "
                    "recognizer."
                ),
            ),
        )
        return (
            _apply_asset_pins(specs, asset_lock_path=asset_lock_path)
            if apply_locks
            else specs
        )
    return ()
