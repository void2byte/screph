from __future__ import annotations

import datetime
import hashlib
import logging
import mimetypes
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, List

from PySide6.QtGui import QImage

from screen_selector.selector.domain.features import FeatureMatch, ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import is_geometry_only_selection_area
from project_core.paths import validate_artifact_ref
from project_core.storage import ArtifactStore, AtomicStoreError
from project_core.storage_import import ImmutableImport
from screen_selector.selector.persistence.project_cv_store import (
    build_base_screenshot_artifact_ref,
    build_project_artifact_rel_path,
    build_source_context_image_artifact_ref,
    qimage_to_png_bytes,
)
from screen_selector.selector.persistence.write_report import WriteReport
from screen_selector.selector.settings_access import (
    png_compression_level_to_qt_quality,
    selector_file_settings_for_canvas_controller,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SourceImageContextWriteResult:
    base_screenshot_rel_path: str
    source_image_hash: str
    source_images: List[Dict[str, Any]]
    write_report: Dict[str, Any]


def clean_source_image_usage(payload: Dict[str, Any] | None) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    if not isinstance(payload, dict):
        return result
    for key, value in payload.items():
        if isinstance(value, (list, tuple, set)):
            cleaned = sorted(
                {str(item) for item in value if str(item or "").strip()}
            )
            if cleaned:
                result[str(key)] = cleaned
        elif value not in ("", None, {}, []):
            result[str(key)] = value
    return result


def build_source_image_usage(canvas_controller, *, source_publication) -> Dict[str, Any]:
    """Describe only this publication's source, never the entire document.

    A frame token identifies membership across equivalent PNG representations;
    rebasing authored hashes still requires SourcePublication.matches_subject.
    """
    if source_publication is None:
        return {}

    def belongs_to_source(subject) -> bool:
        frame_ref = str((subject.properties or {}).get("geometry_source_frame_ref") or "")
        if source_publication.frame_ref or frame_ref:
            return bool(frame_ref and frame_ref == source_publication.frame_ref)
        if isinstance(subject, FeatureMatch):
            identity = subject.source_image or subject.coordinate_contract
            return bool(
                identity.get("source_image_sha256") == source_publication.old_sha256
                and identity.get("source_image_ref") == source_publication.old_ref
            )
        return source_publication.matches_subject(subject)

    usage: Dict[str, list[str]] = {
        "image_feature_ids": [],
        "feature_match_ids": [],
        "element_ids": [],
        "region_ids": [],
        "cv_run_ids": [],
    }

    features_map = getattr(canvas_controller, "features_map", None)
    if isinstance(features_map, dict):
        usage["image_feature_ids"] = [
            str(getattr(feature, "id", feature_id) or feature_id)
            for feature_id, feature in features_map.items()
            if isinstance(feature, ImagePrimitiveFeature) and belongs_to_source(feature)
        ]

    feature_matches_map = getattr(canvas_controller, "feature_matches_map", None)
    if isinstance(feature_matches_map, dict):
        usage["feature_match_ids"] = [
            str(getattr(match, "id", match_id) or match_id)
            for match_id, match in feature_matches_map.items()
            if isinstance(match, FeatureMatch) and belongs_to_source(match)
        ]

    elements_map = getattr(canvas_controller, "elements_map", None)
    if isinstance(elements_map, dict):
        for element_id, element in elements_map.items():
            if not isinstance(element, ScreenElement):
                continue
            if is_geometry_only_selection_area(element):
                continue
            if not belongs_to_source(element):
                continue
            usage["element_ids"].append(
                str(getattr(element, "id", element_id) or element_id)
            )
            for entry in getattr(element, "image_series", []) or []:
                region_id = str(getattr(entry, "region_id", "") or "").strip()
                if region_id:
                    usage["region_ids"].append(region_id)
                cv_run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
                if cv_run_id:
                    usage["cv_run_ids"].append(cv_run_id)

    return clean_source_image_usage(usage)


def _source_file_digest(path: Path | None) -> tuple[str, str]:
    """SHA-256 of one source file, or an empty digest with the read error."""
    if path is None:
        return "", ""
    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            return (digest if stream.tell() else ""), ""
    except OSError as exc:
        return "", str(exc)


class SourceImageContextWriter:
    """Writes full source images used as context for project code generation."""

    def __init__(
        self,
        *,
        canvas_controller,
        artifact_dir_name: str,
        artifact_store: ArtifactStore,
        settings_context: str = "DataManager.base_screenshot_artifact",
        producer: str = "data_manager",
    ) -> None:
        self.canvas_controller = canvas_controller
        self.artifact_dir_name = str(artifact_dir_name or "")
        self.artifact_store = artifact_store
        self.settings_context = str(settings_context or "SourceImageContextWriter")
        self.producer = str(producer or "data_manager")

    @staticmethod
    def snapshot_existing_source_images(
        capture_context: Dict[str, Any] | None,
        *,
        source_project_dir: str,
        source_artifact_root_rel: str,
    ) -> List[Dict[str, Any]]:
        """Locate and digest the declared source images; their bytes stay on disk.

        ``write`` copies exactly the bytes digested here: a file that changes
        in between fails the copy instead of entering the package.
        """
        payloads = source_image_payloads_from_context(capture_context)
        paths = [
            resolve_existing_source_image_path(
                payload,
                source_project_dir=source_project_dir,
                source_artifact_root_rel=source_artifact_root_rel,
            )
            for payload in payloads
        ]
        with ThreadPoolExecutor(
            max_workers=8, thread_name_prefix="source-digest"
        ) as pool:
            digests = list(pool.map(_source_file_digest, paths))
        source_root = Path(str(source_project_dir or "")) / str(
            source_artifact_root_rel or ""
        )
        return [
            {
                "payload": dict(payload),
                "sha256": digest,
                "file_ext": (path.suffix.lstrip(".") if path else "") or "png",
                "media_type": (
                    (mimetypes.guess_type(str(path))[0] if path else "")
                    or "image/png"
                ),
                "source_path": str(path or ""),
                "source_root": str(source_root),
                "read_error": read_error,
            }
            for payload, path, (digest, read_error) in zip(payloads, paths, digests)
        ]

    def write(
        self, *, base_image: QImage | None,
        existing_source_snapshots: List[Dict[str, Any]], used_by: Dict[str, Any],
        check_current: Callable[[], None] | None = None,
    ) -> SourceImageContextWriteResult:
        write_report = WriteReport.create()
        # Unchanged images of the source package: decided one by one below,
        # copied together afterwards by one bulk import of the store owner.
        retained: Dict[str, tuple[Path, ImmutableImport]] = {}
        with self.artifact_store.pinned_batch():
            result = self._write(base_image=base_image,
                existing_source_snapshots=existing_source_snapshots, used_by=used_by,
                write_report=write_report, retained=retained)
        try:
            for root in {root for root, _item in retained.values()}:
                self.artifact_store.import_files(
                    root, [item for owner, item in retained.values() if owner == root],
                    producer=self.producer, check_current=check_current,
                )
        except (ValueError, OSError, AtomicStoreError) as exc:
            # Every entry already names its material: an incomplete copy must
            # fail the save, never publish a package without the image.
            write_report.error("frame_source_image_preservation_failed", error=str(exc))
        return replace(result, write_report=write_report.to_dict())

    def _retain(
        self,
        retained: Dict[str, tuple[Path, ImmutableImport]],
        artifact_ref: str,
        snapshot: Dict[str, Any],
        *,
        metadata: Dict[str, Any] | None = None,
    ) -> None:
        """Schedule the bulk copy, or copy a file outside the source package now."""
        path = Path(snapshot["source_path"]).resolve(strict=True)
        digest = "sha256:" + snapshot["sha256"]
        try:
            root = Path(snapshot["source_root"]).resolve(strict=True)
            source_ref = validate_artifact_ref(path.relative_to(root).as_posix())
        except (OSError, ValueError):
            self.artifact_store.write_file(
                artifact_ref, path, expected_source_digest=digest,
                media_type=snapshot["media_type"], file_ext=snapshot["file_ext"],
                producer=self.producer, metadata=metadata,
            )
            return
        retained[artifact_ref.casefold()] = (root, ImmutableImport(
            artifact_ref, source_ref, digest, media_type=snapshot["media_type"],
            file_ext=snapshot["file_ext"], metadata=metadata or {},
        ))

    def _stored_digest(
        self,
        retained: Dict[str, tuple[Path, ImmutableImport]],
        artifact_ref: str,
    ) -> str:
        """Digest the package holds, or will hold, under this ref; empty if free."""
        scheduled = retained.get(artifact_ref.casefold())
        digest = (scheduled[1].expected_digest if scheduled is not None
                  else self.artifact_store.current_digest(artifact_ref))
        return str(digest or "").removeprefix("sha256:")

    def _write(
        self,
        *,
        base_image: QImage | None,
        existing_source_snapshots: List[Dict[str, Any]],
        used_by: Dict[str, Any],
        write_report: WriteReport,
        retained: Dict[str, tuple[Path, ImmutableImport]],
    ) -> SourceImageContextWriteResult:
        source_images: List[Dict[str, Any]] = []
        seen_hashes: set[str] = set()
        seen_refs: set[str] = set()
        created_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        base_screenshot_rel_path = ""
        source_image_hash = ""

        def _append_entry(entry: Dict[str, Any]) -> None:
            image_hash = str(entry.get("sha256") or "").strip()
            artifact_ref = str(
                entry.get("artifact_ref") or entry.get("ref") or ""
            ).strip()
            if image_hash and image_hash in seen_hashes:
                return
            if artifact_ref and artifact_ref in seen_refs:
                return
            if image_hash:
                seen_hashes.add(image_hash)
            if artifact_ref:
                seen_refs.add(artifact_ref)
            source_images.append(entry)

        if base_image is not None and not base_image.isNull():
            try:
                png_comp = selector_file_settings_for_canvas_controller(
                    self.canvas_controller,
                    context=self.settings_context,
                ).png_compression
                encoded = qimage_to_png_bytes(base_image, png_quality=png_compression_level_to_qt_quality(png_comp))
                record = self.artifact_store.write_bytes(
                    build_base_screenshot_artifact_ref(),
                    encoded,
                    media_type="image/png",
                    file_ext="png",
                    producer=self.producer,
                    metadata={"role": "base_screenshot"},
                )
                artifact_ref = record.artifact_ref
                base_screenshot_rel_path = self._project_artifact_rel_path(
                    artifact_ref,
                )
                source_image_hash = record.content_sha256.removeprefix("sha256:")
                source_id = (
                    f"shot_{source_image_hash[:12]}" if source_image_hash else ""
                )
                entry = self._source_image_context_entry(
                    source_image_id=source_id,
                    role="base_screenshot",
                    source_kind="canvas",
                    artifact_ref=artifact_ref,
                    mime="image/png",
                    sha256=source_image_hash,
                    size_px=image_size_from_qimage(base_image),
                    used_by=used_by,
                    is_primary=True,
                    created_at=created_at,
                )
                _append_entry(entry)
                write_report.add_artifact(
                    "full_source_image",
                    record=record,
                    path=base_screenshot_rel_path,
                    role="base_screenshot",
                )
            except Exception as exc:
                logger.error("Error saving base screenshot artifact: %s", exc)
                write_report.error("base_screenshot_write_failed", error=str(exc))

        for index, snapshot in enumerate(existing_source_snapshots, start=1):
            payload = dict(snapshot.get("payload") or {})
            file_hash = str(snapshot.get("sha256") or "")
            raw_hash = str(
                payload.get("sha256")
                or payload.get("source_image_hash")
                or payload.get("source_image_sha256")
                or ""
            ).strip()
            payload_hash = file_hash or raw_hash
            # A Capture frame is a durable identity, even when another frame
            # has identical bytes. Retain its exact material and typed mapping.
            frame_field = next((key for key in ("source_frame_ref", "source_frame_origin") if key in payload), "")
            if frame_field:
                from screen_selector.capture.domain.temporal_identity import SourceFrameRef
                try:
                    frame_ref = SourceFrameRef.from_dict(payload[frame_field])
                    if not file_hash or payload_hash != raw_hash:
                        raise ValueError("Frame source bytes are missing or changed")
                    artifact_ref = str(payload.get("artifact_ref") or payload.get("ref") or "")
                    if not artifact_ref:
                        raise ValueError("Frame source requires an artifact ref")
                    stored = self._stored_digest(retained, artifact_ref)
                    if stored and stored != file_hash:
                        # The primary PNG may be re-encoded at its standard
                        # path. Retain the earlier exact representation by
                        # content identity before publishing the new one.
                        artifact_ref = build_source_context_image_artifact_ref(
                            "frame_" + payload_hash,
                            file_ext=str(snapshot.get("file_ext") or "png"))
                        stored = self._stored_digest(retained, artifact_ref)
                    if stored:
                        if stored != file_hash:
                            raise ValueError("Frame source artifact identity conflict")
                    else:
                        self._retain(retained, artifact_ref, snapshot)
                    entry = deepcopy(payload)
                    entry[frame_field] = frame_ref.to_dict()
                    entry.update(path=self._project_artifact_rel_path(artifact_ref),
                                 artifact_ref=artifact_ref, ref=artifact_ref, is_primary=not source_images)
                    if isinstance(entry.get("coordinate_contract"), dict):
                        entry["coordinate_contract"]["source_image_ref"] = entry["path"]
                    source_images.append(entry)
                    seen_hashes.add(payload_hash)
                    seen_refs.add(artifact_ref)
                    if not base_screenshot_rel_path:
                        base_screenshot_rel_path, source_image_hash = entry["path"], payload_hash
                except (ValueError, OSError, AtomicStoreError) as exc:
                    write_report.error("frame_source_image_preservation_failed", error=str(exc))
                continue
            if payload_hash and payload_hash in seen_hashes:
                continue
            if not file_hash:
                read_error = str(snapshot.get("read_error") or "")
                write_report.warn(
                    (
                        "source_image_context_read_failed"
                        if read_error
                        else "source_image_context_unavailable"
                    ),
                    source_image_id=str(
                        payload.get("id")
                        or payload.get("source_screenshot_id")
                        or ""
                    ),
                    source_path=str(snapshot.get("source_path") or ""),
                    error=read_error,
                )
                continue

            source_id = str(
                payload.get("id")
                or payload.get("source_screenshot_id")
                or payload.get("source_image_id")
                or ""
            ).strip()
            if not source_id:
                source_id = (
                    f"shot_{payload_hash[:12]}"
                    if payload_hash
                    else f"source_{index:03d}"
                )
            if source_id in {str(entry.get("id") or "") for entry in source_images}:
                source_id = f"{source_id}_{index:03d}"

            file_ext = (
                str(snapshot.get("file_ext") or "png").strip().lstrip(".") or "png"
            )
            media_type = str(snapshot.get("media_type") or "").strip()
            if not media_type:
                media_type = (
                    mimetypes.guess_type(f"full_image.{file_ext}")[0]
                    or "image/png"
                )
            try:
                artifact_ref = build_source_context_image_artifact_ref(
                    source_id,
                    file_ext=file_ext,
                )
                if self._stored_digest(retained, artifact_ref):
                    raise FileExistsError(f"immutable artifact already exists: {artifact_ref}")
                self._retain(retained, artifact_ref, snapshot, metadata={
                    "role": str(payload.get("role") or "source_image_context"),
                    "source_path": str(snapshot.get("source_path") or ""),
                })
                rel_path = self._project_artifact_rel_path(artifact_ref)
                entry = self._source_image_context_entry(
                    source_image_id=source_id,
                    role=str(payload.get("role") or "source_image_context"),
                    source_kind=str(payload.get("source_kind") or "canvas"),
                    artifact_ref=artifact_ref,
                    mime=media_type,
                    sha256=file_hash,
                    size_px=dict(payload.get("size_px") or {})
                    or image_size_from_bytes(Path(snapshot["source_path"]).read_bytes()),
                    used_by=(
                        dict(payload.get("used_by") or {})
                        if isinstance(payload.get("used_by"), dict)
                        else {}
                    ),
                    is_primary=not source_images,
                    created_at=created_at,
                )
                _append_entry(entry)
                write_report.add_artifact(
                    "full_source_image",
                    artifact_ref=artifact_ref,
                    path=rel_path,
                    role=str(payload.get("role") or "source_image_context"),
                    mime=media_type,
                    sha256=file_hash,
                )
                if not base_screenshot_rel_path:
                    base_screenshot_rel_path = rel_path
                    source_image_hash = file_hash
            except Exception as exc:
                write_report.warn(
                    "source_image_context_write_failed",
                    source_image_id=source_id,
                    error=str(exc),
                )

        return SourceImageContextWriteResult(
            base_screenshot_rel_path=base_screenshot_rel_path,
            source_image_hash=source_image_hash,
            source_images=source_images,
            write_report=write_report.to_dict(),
        )

    def _source_image_context_entry(
        self,
        *,
        source_image_id: str,
        role: str,
        source_kind: str,
        artifact_ref: str,
        mime: str,
        sha256: str,
        size_px: Dict[str, Any],
        used_by: Dict[str, Any],
        is_primary: bool,
        created_at: str,
    ) -> Dict[str, Any]:
        rel_path = self._project_artifact_rel_path(artifact_ref)
        source_id = str(source_image_id or "").strip()
        entry = {
            "id": source_id,
            "source_screenshot_id": source_id,
            "kind": "full_source_image",
            "role": str(role or "source_image"),
            "source_kind": str(source_kind or "canvas"),
            "ref": artifact_ref,
            "artifact_ref": artifact_ref,
            "path": rel_path,
            "mime": str(mime or "image/png"),
            "sha256": str(sha256 or ""),
            "size_px": dict(size_px or {}),
            "coordinate_contract": {
                "space": "screenshot_raw_px",
                "units": "px",
                "origin": "top_left",
                "source_screenshot_id": source_id,
                "source_image_ref": rel_path,
                "source_image_sha256": str(sha256 or ""),
                "raw_size_px": dict(size_px or {}),
            },
            "used_by": clean_source_image_usage(used_by),
            "is_primary": bool(is_primary),
            "created_at": created_at,
        }
        return {
            key: value
            for key, value in entry.items()
            if value not in ("", None, {}, [])
        }

    def _project_artifact_rel_path(self, artifact_ref: str) -> str:
        return build_project_artifact_rel_path(
            self.artifact_dir_name,
            artifact_ref,
        )


def source_image_payloads_from_context(
    capture_context: Dict[str, Any] | None,
) -> List[Dict[str, Any]]:
    context = dict(capture_context or {})
    payloads: List[Dict[str, Any]] = []
    raw_source_images = context.get("source_images")
    if isinstance(raw_source_images, dict):
        raw_source_images = [raw_source_images]
    if isinstance(raw_source_images, list):
        for raw in raw_source_images:
            if isinstance(raw, dict):
                payloads.append(dict(raw))

    legacy_ref = str(
        context.get("source_image_ref")
        or context.get("base_screenshot_path")
        or ""
    ).strip()
    legacy_hash = str(
        context.get("source_image_hash")
        or context.get("source_image_sha256")
        or ""
    ).strip()
    legacy_id = str(
        context.get("source_screenshot_id")
        or context.get("screenshot_id")
        or ""
    ).strip()
    if legacy_ref or legacy_hash or legacy_id:
        payloads.append(
            {
                "id": legacy_id,
                "source_screenshot_id": legacy_id,
                "role": "base_screenshot",
                "source_kind": "canvas",
                "path": legacy_ref,
                "source_image_ref": legacy_ref,
                "sha256": legacy_hash,
            }
        )

    unique: List[Dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for payload in payloads:
        key = (
            str(payload.get("id") or payload.get("source_screenshot_id") or ""),
            str(payload.get("sha256") or payload.get("source_image_hash") or ""),
            str(
                payload.get("artifact_ref")
                or payload.get("ref")
                or payload.get("path")
                or ""
            ),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(payload)
    return unique


def resolve_existing_source_image_path(
    payload: Dict[str, Any],
    *,
    source_project_dir: str,
    source_artifact_root_rel: str,
) -> Path | None:
    project_dir = Path(str(source_project_dir or ""))
    artifact_root = str(source_artifact_root_rel or "").strip()

    def _candidate_paths(text: str) -> List[Path]:
        raw = str(text or "").strip()
        if not raw:
            return []
        candidate = Path(raw)
        if candidate.is_absolute():
            return [candidate]
        paths: List[Path] = []
        if str(project_dir):
            paths.append(project_dir / raw)
            raw_norm = raw.replace("\\", "/")
            artifact_root_norm = artifact_root.replace("\\", "/")
            if artifact_root and not raw_norm.startswith(f"{artifact_root_norm}/"):
                paths.append(project_dir / artifact_root / raw)
        return paths

    for key in (
        "path",
        "source_image_path",
        "base_screenshot_path",
        "source_image_ref",
    ):
        for candidate in _candidate_paths(str(payload.get(key) or "")):
            if candidate.exists() and candidate.is_file():
                return candidate

    artifact_ref = str(
        payload.get("artifact_ref")
        or payload.get("ref")
        or payload.get("source_image_artifact_ref")
        or ""
    ).strip()
    for candidate in _candidate_paths(artifact_ref):
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


def image_size_from_qimage(image: QImage | None) -> Dict[str, int]:
    if image is None or image.isNull():
        return {}
    return {"w": int(image.width()), "h": int(image.height())}


def image_size_from_bytes(payload: bytes) -> Dict[str, int]:
    image = QImage()
    try:
        if payload and image.loadFromData(bytes(payload)):
            return {"w": int(image.width()), "h": int(image.height())}
    except Exception as exc:
        logger.debug("Could not inspect source image size from bytes: %s", exc)
    return {}
