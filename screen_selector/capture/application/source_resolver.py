"""Capture-owned resolution of explicit file and current desktop sources."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from runtime.sources import (
    BackpressurePolicy,
    CoordinateSpace,
    SourceKind,
    SourceResolutionCancelled,
    SourceResolutionError,
    SourceResolver,
    SourceSpec,
    SourceTimingMode,
)
from screph_process.platform_support import supports_screen_capture, default_desktop_capture_backend, screen_capture_unavailable_reason

CAPTURE_SOURCE_RESOLVER_ID = "screph.capture.runtime_source_resolver"

_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".bmp"})
_VIDEO_SUFFIXES = frozenset(
    {".mkv", ".avi", ".mp4", ".mov", ".m4v", ".webm", ".mpeg", ".mpg"}
)

if TYPE_CHECKING:
    from screph_capture.window_capture_session import WindowCaptureSession


class CaptureSourceResolver:
    """Hash and probe files, or snapshot an injected current Capture target."""

    def __init__(
        self,
        *,
        current_source_snapshot: Callable[[], SourceSpec] | None = None,
    ) -> None:
        if current_source_snapshot is not None and not callable(
            current_source_snapshot
        ):
            raise TypeError("current_source_snapshot must be callable")
        self._current_source_snapshot = current_source_snapshot

    @property
    def provider_id(self) -> str:
        return CAPTURE_SOURCE_RESOLVER_ID

    def supported_file_extensions(self) -> tuple[str, ...]:
        return tuple(sorted(_IMAGE_SUFFIXES | _VIDEO_SUFFIXES))

    def resolve_file(
        self,
        path: str,
        *,
        timing: SourceTimingMode,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> SourceSpec:
        try:
            timing_mode = SourceTimingMode(timing)
        except (TypeError, ValueError) as exc:
            raise SourceResolutionError(
                f"unsupported source timing mode: {timing!r}"
            ) from exc
        if timing_mode not in {SourceTimingMode.NATIVE, SourceTimingMode.FASTEST}:
            raise SourceResolutionError(
                "file resolver supports only native or fastest timing"
            )
        source_path = Path(str(path or "").strip())
        if not source_path.is_absolute():
            raise SourceResolutionError(
                "File selection must be an absolute path"
            )
        try:
            source_path = source_path.resolve(strict=True)
        except OSError as exc:
            raise SourceResolutionError(
                f"Source file is unavailable: {source_path}"
            ) from exc
        if not source_path.is_file():
            raise SourceResolutionError(
                f"Source is not a file: {source_path}"
            )
        suffix = source_path.suffix.lower()
        if suffix in _IMAGE_SUFFIXES:
            kind = SourceKind.CURRENT_IMAGE
        elif suffix in _VIDEO_SUFFIXES:
            kind = SourceKind.VIDEO
        else:
            raise SourceResolutionError(
                f"unsupported source extension: {suffix or '<none>'}"
            )

        fingerprint = _fingerprint_file(
            source_path,
            is_cancelled=is_cancelled,
            progress=progress,
        )
        _raise_if_cancelled(is_cancelled)
        width, height, media_details = _probe_media(source_path, kind)
        _raise_if_cancelled(is_cancelled)
        revision = f"sha256:{fingerprint['digest']}"
        source_id = f"capture-file:{fingerprint['digest'][:24]}"
        return SourceSpec(
            source_id=source_id,
            kind=kind,
            source_ref=str(source_path),
            source_revision=revision,
            coordinate_space=CoordinateSpace(
                coordinate_space_id=f"{source_id}.pixels",
                revision=f"{revision}:{width}x{height}",
                width=width,
                height=height,
            ),
            color_space="BGRA",
            timing=timing_mode,
            backpressure=BackpressurePolicy.REJECT,
            details={
                "verification_level": "content_sha256",
                "size_bytes": fingerprint["size_bytes"],
                "modified_ns": fingerprint["modified_ns"],
                **media_details,
            },
        )

    def snapshot_current(self) -> SourceSpec:
        if self._current_source_snapshot is None:
            raise SourceResolutionError(
                "current Capture source is not available in this composition"
            )
        source = self._current_source_snapshot()
        if not isinstance(source, SourceSpec):
            raise SourceResolutionError(
                "Capture current-source resolver returned an invalid spec"
            )
        return source


class CaptureSourceSnapshotService:
    """Freeze the exact current Capture media or desktop selection."""

    def __init__(
        self,
        *,
        frame_manager: object,
        capture_settings: object,
        capture_region_provider: Callable[[], object],
        recording_state_provider: Callable[[], str] | None = None,
        window_session: WindowCaptureSession | None = None,
    ) -> None:
        if not callable(capture_region_provider):
            raise TypeError("capture_region_provider must be callable")
        if recording_state_provider is not None and not callable(
            recording_state_provider
        ):
            raise TypeError("recording_state_provider must be callable")
        self._frame_manager = frame_manager
        self._capture_settings = capture_settings
        self._capture_region_provider = capture_region_provider
        self._recording_state_provider = recording_state_provider
        self._window_session = window_session

    def snapshot_current(self) -> SourceSpec:
        has_external = getattr(self._frame_manager, "has_external_source", None)
        if callable(has_external) and bool(has_external()):
            return self._snapshot_external_media()
        if self._recording_state_provider is not None:
            state = str(self._recording_state_provider() or "").strip().lower()
            if state and state != "stopped":
                raise SourceResolutionError(
                    "Stop the active Capture recording before opening a second "
                    "live source"
                )
        source_settings = getattr(self._capture_settings, "source_settings", None)
        source_type = str(getattr(source_settings, "source_type", "") or "").strip()
        if source_type != "screen":
            raise SourceResolutionError(
                "Current Capture source is neither verified media nor screen capture"
            )
        return self._snapshot_desktop()

    def _snapshot_external_media(self) -> SourceSpec:
        mapping_getter = getattr(
            self._frame_manager,
            "timeline_mapping_service",
            None,
        )
        specs_getter = getattr(
            self._frame_manager,
            "get_timeline_media_source_specs",
            None,
        )
        if not callable(mapping_getter) or not callable(specs_getter):
            raise SourceResolutionError(
                "Capture timeline does not expose exact media identity"
            )
        current_frame = int(getattr(self._frame_manager, "current_frame", 0))
        try:
            placement = mapping_getter().resolve_placement(current_frame)
        except Exception as exc:
            raise SourceResolutionError(
                "Current Capture playhead is not bound to an exact media source"
            ) from exc
        matches = tuple(
            spec
            for spec in tuple(specs_getter())
            if str(getattr(spec, "asset_id", ""))
            == placement.source_frame_ref.asset_id
            and str(getattr(spec, "asset_revision_id", ""))
            == placement.source_frame_ref.asset_revision_id
        )
        if len(matches) != 1:
            raise SourceResolutionError(
                "Current Capture media identity is missing or ambiguous"
            )
        return _source_spec_from_verified_media(matches[0])

    def _snapshot_desktop(self) -> SourceSpec:
        from screen_selector.capture.domain.capture_settings import normalize_capture_scope_mode

        scope = getattr(self._capture_settings, "capture_scope_settings", None)
        mode = normalize_capture_scope_mode(getattr(scope, "mode", ""))
        if mode == "selected_window":
            from .window_source import window_source_snapshot
            return window_source_snapshot(
                self._window_session, target_fps=getattr(self._capture_settings, "fps", 0),
                cursor_capture=getattr(scope, "window_capture_cursor", True),
            )
        if not supports_screen_capture():
            raise SourceResolutionError(
                "Desktop Capture sources are unavailable on this platform: " + screen_capture_unavailable_reason()
            )
        from screph_capture.contracts import PhysicalRect
        from screen_selector.capture.backends.qt_coordinates import (
            qt_logical_rect_to_physical,
        )
        from screph_capture.desktop_targets import (
            get_monitor_by_device_name,
        )
        if mode == "selected_region":
            region = self._capture_region_provider()
            if isinstance(region, PhysicalRect):
                rect = region
            elif region is not None:
                try:
                    rect = qt_logical_rect_to_physical(region)
                except Exception as exc:
                    raise SourceResolutionError(
                        "Selected Capture region cannot be resolved to physical pixels"
                    ) from exc
            else:
                raise SourceResolutionError(
                    "Select a Capture region before using current source"
                )
            kind = SourceKind.REGION
            source_ref = (
                f"region:{rect.left}:{rect.top}:{rect.width}:{rect.height}"
            )
        elif mode == "selected_monitor":
            device_name = str(
                getattr(scope, "monitor_device_name", "") or ""
            ).strip()
            if not device_name:
                raise SourceResolutionError(
                    "Select an exact monitor in Capture settings"
                )
            try:
                monitor = get_monitor_by_device_name(device_name)
            except Exception as exc:
                raise SourceResolutionError(
                    f"Selected monitor is unavailable: {device_name}"
                ) from exc
            rect = monitor.rect
            kind = SourceKind.MONITOR
            source_ref = monitor.device_name
        elif mode == "active_monitor":
            raise SourceResolutionError(
                "Active-monitor scope is ambient and changes when Workbench gains "
                "focus; choose an exact selected_monitor in Capture settings"
            )
        else:
            raise SourceResolutionError(
                f"Capture scope {mode!r} is not supported by source preview"
            )

        target_fps = int(getattr(self._capture_settings, "fps", 0) or 0)
        if target_fps <= 0:
            raise SourceResolutionError(
                "Capture target FPS must be configured explicitly"
            )
        document = {
            "kind": kind.value,
            "source_ref": source_ref,
            "backend_id": default_desktop_capture_backend(),
            "target_fps": target_fps,
            "physical_rect": {
                "left": rect.left,
                "top": rect.top,
                "width": rect.width,
                "height": rect.height,
            },
        }
        digest = hashlib.sha256(
            json.dumps(
                document,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        source_id = f"capture-{kind.value}:{digest[:24]}"
        revision = f"capture-config-sha256:{digest}"
        return SourceSpec(
            source_id=source_id,
            kind=kind,
            source_ref=source_ref,
            source_revision=revision,
            coordinate_space=CoordinateSpace(
                coordinate_space_id=f"{source_id}.local_physical_px",
                revision=revision,
                width=rect.width,
                height=rect.height,
            ),
            color_space="BGRA",
            timing=SourceTimingMode.NATIVE,
            backpressure=BackpressurePolicy.REJECT,
            details=document,
        )


def _source_spec_from_verified_media(spec: object) -> SourceSpec:
    from screen_selector.capture.domain.external_sources import (
        SOURCE_KIND_IMAGE_FILE,
        SOURCE_KIND_VIDEO_FILE,
    )

    source_kind = str(getattr(spec, "kind", "") or "").strip()
    if source_kind == SOURCE_KIND_IMAGE_FILE:
        kind = SourceKind.CURRENT_IMAGE
    elif source_kind == SOURCE_KIND_VIDEO_FILE:
        kind = SourceKind.VIDEO
    else:
        raise SourceResolutionError(
            "Current Capture media kind is not supported by the source resolver"
        )
    algorithm = str(getattr(spec, "fingerprint_algorithm", "") or "").lower()
    digest = str(getattr(spec, "fingerprint_digest", "") or "").lower()
    verification = str(
        getattr(spec, "fingerprint_verification_level", "") or ""
    ).lower()
    if (
        algorithm != "sha256"
        or verification != "content_sha256"
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise SourceResolutionError(
            "Current Capture media needs a completed content SHA-256 fingerprint; "
            "choose the file explicitly in the source selector to resolve it now"
        )
    source_path = Path(str(getattr(spec, "path", "") or ""))
    if not source_path.is_absolute():
        raise SourceResolutionError(
            "Current Capture media path must be absolute"
        )
    try:
        source_path = source_path.resolve(strict=True)
    except OSError as exc:
        raise SourceResolutionError(
            f"Current Capture media is unavailable: {source_path}"
        ) from exc
    width = int(getattr(spec, "width", 0) or 0)
    height = int(getattr(spec, "height", 0) or 0)
    if width <= 0 or height <= 0:
        raise SourceResolutionError(
            "Current Capture media has no exact prepared dimensions"
        )
    asset_id = str(getattr(spec, "asset_id", "") or "").strip()
    asset_revision = str(
        getattr(spec, "asset_revision_id", "") or ""
    ).strip()
    if not asset_id or not asset_revision:
        raise SourceResolutionError(
            "Current Capture media has no exact asset revision"
        )
    details = {
        "verification_level": verification,
        "size_bytes": int(getattr(spec, "fingerprint_size_bytes", 0) or 0),
        "modified_ns": int(getattr(spec, "fingerprint_modified_ns", 0) or 0),
    }
    if kind is SourceKind.VIDEO:
        fps = float(getattr(spec, "fps", 0.0) or 0.0)
        start_frame = int(getattr(spec, "source_start_frame", 0) or 0)
        segment_count = int(getattr(spec, "segment_frame_count", 0) or 0)
        full_count = int(getattr(spec, "frame_count", 0) or 0)
        details.update(
            {
                "timestamp_quality": (
                    "derived_cfr" if fps > 0.0 else "unavailable"
                ),
                "fps": fps,
                "start_frame": start_frame,
                "frame_count": segment_count or full_count,
            }
        )
    revision = f"sha256:{digest}"
    source_id = f"capture-asset:{asset_id}"
    return SourceSpec(
        source_id=source_id,
        kind=kind,
        source_ref=str(source_path),
        source_revision=revision,
        coordinate_space=CoordinateSpace(
            coordinate_space_id=f"{source_id}.pixels",
            revision=asset_revision,
            width=width,
            height=height,
        ),
        color_space="BGRA",
        timing=SourceTimingMode.NATIVE,
        backpressure=BackpressurePolicy.REJECT,
        details=details,
    )


def _fingerprint_file(
    path: Path,
    *,
    is_cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int], None] | None,
) -> dict[str, int | str]:
    stat = path.stat()
    digest = hashlib.sha256()
    processed = 0
    with path.open("rb") as stream:
        while True:
            _raise_if_cancelled(is_cancelled)
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            processed += len(chunk)
            if progress is not None:
                progress(processed, stat.st_size)
    return {
        "digest": digest.hexdigest(),
        "size_bytes": stat.st_size,
        "modified_ns": stat.st_mtime_ns,
    }


def _probe_media(
    path: Path,
    kind: SourceKind,
) -> tuple[int, int, dict[str, object]]:
    import cv2

    if kind is SourceKind.CURRENT_IMAGE:
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None or len(image.shape) < 2:
            raise SourceResolutionError(
                f"OpenCV could not decode image: {path}"
            )
        return int(image.shape[1]), int(image.shape[0]), {}
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise SourceResolutionError(
                f"OpenCV could not open video: {path}"
            )
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if width <= 0 or height <= 0:
            raise SourceResolutionError(
                f"Video has invalid dimensions: {width}x{height}"
            )
        return width, height, {
            "timestamp_quality": "derived_cfr" if fps > 0.0 else "unavailable",
            "fps": fps,
            "frame_count": max(0, frame_count),
            "start_frame": 0,
        }
    finally:
        capture.release()


def _raise_if_cancelled(
    is_cancelled: Callable[[], bool] | None,
) -> None:
    if is_cancelled is not None and is_cancelled():
        raise SourceResolutionCancelled(
            "Source resolution was cancelled"
        )


assert isinstance(CaptureSourceResolver(), SourceResolver)

__all__ = [
    "CAPTURE_SOURCE_RESOLVER_ID",
    "CaptureSourceSnapshotService",
    "CaptureSourceResolver",
]
