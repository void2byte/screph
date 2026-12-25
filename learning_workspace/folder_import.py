"""Plan and materialize managed image imports outside the GUI thread."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import mimetypes
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from PySide6.QtGui import QImageReader

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
    MediaSourceKind,
    ImageClassDefinition,
    ImageSampleImport,
    inspect_dataset_draft,
)
from project_core import ArtifactRecord, ArtifactStore
from learning_data.image_draft import MAX_IMAGE_PIXELS
from screph_process.messages import translate

MAX_IMAGE_FILE_BYTES = 512 * 1024 * 1024
_HASH_CHUNK_BYTES = 1024 * 1024
_CLASS_COLORS = (
    "#2563eb",
    "#dc2626",
    "#16a34a",
    "#9333ea",
    "#ea580c",
    "#0891b2",
    "#c026d3",
    "#4f46e5",
    "#65a30d",
)


class ImageImportError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ImportRejection:
    relative_path: str
    reason: str


@dataclass(frozen=True, slots=True)
class PlannedImage:
    source_path: Path
    relative_path: str
    content_sha256: str
    size_bytes: int
    width: int
    height: int
    media_type: str
    file_ext: str
    suggested_class_name: str | None


@dataclass(frozen=True, slots=True)
class ImageImportPlan:
    source_kind: MediaSourceKind
    source_description: str
    images: tuple[PlannedImage, ...]
    new_classes: tuple[ImageClassDefinition, ...]
    class_ids_by_name_key: tuple[tuple[str, str], ...]
    duplicate_count: int
    rejections: tuple[ImportRejection, ...]


@dataclass(frozen=True, slots=True)
class MaterializedImageImport:
    samples: tuple[ImageSampleImport, ...]
    reused_artifact_count: int


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _decode_size(path: Path) -> tuple[int, int]:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if not size.isValid():
        image = reader.read()
        if image.isNull():
            raise ImageImportError(reader.errorString() or "unsupported image")
        size = image.size()
    width, height = int(size.width()), int(size.height())
    transformation = reader.transformation()
    if transformation.value & 4:
        width, height = height, width
    if width < 1 or height < 1 or width * height > MAX_IMAGE_PIXELS:
        raise ImageImportError(f"unsupported decoded size {width}×{height}")
    return width, height


def supported_image_extensions() -> tuple[str, ...]:
    """Return extensions decoded by the Qt runtime used by the GUI."""

    return tuple(
        sorted(
            {
                f".{bytes(value).decode('ascii').lower()}"
                for value in QImageReader.supportedImageFormats()
            }
        )
    )


def _plan_image_import(
    candidates: tuple[tuple[Path, str], ...],
    *,
    source_kind: MediaSourceKind,
    source_description: str,
    infer_classes_from_directories: bool,
    draft_database_path: str | Path,
    draft_id: str,
    existing_classes: tuple[tuple[str, str], ...],
    initial_rejections: tuple[ImportRejection, ...] = (),
) -> ImageImportPlan:
    class_ids = {name.casefold(): class_id for name, class_id in existing_classes}
    planned: list[PlannedImage] = []
    rejections = list(initial_rejections)
    seen_digests: set[str] = set()
    duplicate_count = 0

    identity = inspect_dataset_draft(draft_database_path)
    if identity.draft_id != draft_id:
        raise ImageImportError("Learning draft identity changed before import planning")
    if identity.task_ref == CLASSIFICATION_TASK_REF:
        store_type = ClassificationDraftStore
    elif identity.task_ref == DETECTION_TASK_REF:
        store_type = DetectionDraftStore
    elif identity.task_ref == INSTANCE_SEGMENTATION_TASK_REF:
        store_type = SegmentationDraftStore
    else:
        raise ImageImportError(f"Unsupported Learning task: {identity.task_ref}")

    with store_type.open(draft_database_path) as draft:
        prepared: list[tuple[Path, str, str, int, int, int, str, str, str | None]] = []
        for path, relative in candidates:
            try:
                size_bytes = path.stat().st_size
                if size_bytes > MAX_IMAGE_FILE_BYTES:
                    raise ImageImportError("encoded file is larger than 512 MiB")
                digest = _sha256_file(path)
                width, height = _decode_size(path)
            except (OSError, ImageImportError) as error:
                rejections.append(ImportRejection(relative, str(error)))
                continue
            if digest in seen_digests:
                duplicate_count += 1
                continue
            seen_digests.add(digest)
            parts = Path(relative).parts
            class_name = (
                parts[0] if infer_classes_from_directories and len(parts) > 1 else None
            )
            file_ext = path.suffix.lower().lstrip(".")
            media_type = (
                mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            )
            prepared.append(
                (
                    path,
                    relative,
                    digest,
                    size_bytes,
                    width,
                    height,
                    media_type.lower(),
                    file_ext,
                    class_name,
                )
            )

        existing_digests = draft.existing_media_digests(item[2] for item in prepared)

    for item in prepared:
        (
            path,
            relative,
            digest,
            size_bytes,
            width,
            height,
            media_type,
            file_ext,
            class_name,
        ) = item
        if digest in existing_digests:
            duplicate_count += 1
            continue
        if class_name is not None:
            name_key = class_name.casefold()
            class_ids.setdefault(
                name_key,
                f"class:{uuid5(NAMESPACE_URL, f'{draft_id}:{name_key}').hex}",
            )
        planned.append(
            PlannedImage(
                source_path=path,
                relative_path=relative,
                content_sha256=digest,
                size_bytes=size_bytes,
                width=width,
                height=height,
                media_type=media_type,
                file_ext=file_ext,
                suggested_class_name=class_name,
            )
        )

    existing_keys = {name.casefold() for name, _class_id in existing_classes}
    suggested_names_by_key: dict[str, str] = {}
    for item in planned:
        if item.suggested_class_name is None:
            continue
        suggested_names_by_key.setdefault(
            item.suggested_class_name.casefold(),
            item.suggested_class_name,
        )
    new_classes = tuple(
        ImageClassDefinition(
            class_id=class_ids[name_key],
            name=name,
            color=_CLASS_COLORS[index % len(_CLASS_COLORS)],
        )
        for index, (name_key, name) in enumerate(suggested_names_by_key.items())
        if name_key not in existing_keys
    )
    return ImageImportPlan(
        source_kind=source_kind,
        source_description=source_description,
        images=tuple(planned),
        new_classes=new_classes,
        class_ids_by_name_key=tuple(sorted(class_ids.items())),
        duplicate_count=duplicate_count,
        rejections=tuple(rejections),
    )


def plan_folder_import(
    folder: str | Path,
    *,
    draft_database_path: str | Path,
    draft_id: str,
    existing_classes: tuple[tuple[str, str], ...],
) -> ImageImportPlan:
    root = Path(folder).resolve(strict=True)
    if not root.is_dir() or root.is_symlink():
        raise ImageImportError("Import root must be a real directory")
    extensions = frozenset(supported_image_extensions())
    candidates = tuple(
        (path, path.relative_to(root).as_posix())
        for path in sorted(root.rglob("*"), key=lambda item: item.as_posix().casefold())
        if path.is_file()
        and not path.is_symlink()
        and path.suffix.lower() in extensions
    )
    if not candidates:
        raise ImageImportError(translate(
            "LearningMessages",
            "В выбранной папке нет поддерживаемых изображений",
        ))
    return _plan_image_import(
        candidates,
        source_kind=MediaSourceKind.FOLDER,
        source_description=str(root),
        infer_classes_from_directories=True,
        draft_database_path=draft_database_path,
        draft_id=draft_id,
        existing_classes=existing_classes,
    )


def plan_image_file_import(
    files: tuple[str | Path, ...],
    *,
    draft_database_path: str | Path,
    draft_id: str,
    existing_classes: tuple[tuple[str, str], ...],
) -> ImageImportPlan:
    if not files:
        raise ImageImportError(translate("LearningMessages", "Не выбрано ни одного изображения"))
    extensions = frozenset(supported_image_extensions())
    candidates: list[tuple[Path, str]] = []
    rejections: list[ImportRejection] = []
    for value in files:
        supplied = Path(value).expanduser()
        display_name = supplied.name or str(supplied)
        try:
            path = supplied.resolve(strict=True)
        except OSError as error:
            rejections.append(ImportRejection(display_name, str(error)))
            continue
        if not path.is_file():
            rejections.append(ImportRejection(display_name, "not a regular file"))
            continue
        if path.suffix.lower() not in extensions:
            rejections.append(
                ImportRejection(display_name, "unsupported image file extension")
            )
            continue
        candidates.append((path, display_name))
    return _plan_image_import(
        tuple(candidates),
        source_kind=MediaSourceKind.FILE,
        source_description=f"{len(files)} selected file(s)",
        infer_classes_from_directories=False,
        draft_database_path=draft_database_path,
        draft_id=draft_id,
        existing_classes=existing_classes,
        initial_rejections=tuple(rejections),
    )


def materialize_image_import(
    plan: ImageImportPlan,
    *,
    artifact_root: str | Path,
    dataset_token: str,
    assign_initial_classes: bool = True,
) -> MaterializedImageImport:
    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    class_ids = dict(plan.class_ids_by_name_key)
    samples: list[ImageSampleImport] = []
    reused = 0
    for item in plan.images:
        digest_hex = item.content_sha256.removeprefix("sha256:")
        suffix = f".{item.file_ext}" if item.file_ext else ""
        artifact_ref = f"datasets/{dataset_token}/media/{digest_hex}{suffix}"
        if artifacts.has_artifact(artifact_ref):
            if artifacts.current_digest(artifact_ref) != item.content_sha256:
                raise ImageImportError(
                    f"Managed artifact identity conflict: {artifact_ref}"
                )
            reused += 1
            artifact = ArtifactRecord(
                artifact_ref=artifact_ref,
                content_sha256=item.content_sha256,
                size_bytes=item.size_bytes,
                media_type=item.media_type,
                file_ext=item.file_ext,
                created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                producer="learning.image_import",
                metadata={"original_name": item.source_path.name},
            )
        else:
            artifact = artifacts.write_file(
                artifact_ref,
                item.source_path,
                expected_source_digest=item.content_sha256,
                max_bytes=MAX_IMAGE_FILE_BYTES,
                media_type=item.media_type,
                file_ext=item.file_ext,
                producer="learning.image_import",
                metadata={"original_name": item.source_path.name},
            )
        label_id = (
            class_ids[item.suggested_class_name.casefold()]
            if assign_initial_classes and item.suggested_class_name is not None
            else None
        )
        samples.append(
            ImageSampleImport(
                sample_id=f"sample:{digest_hex}",
                artifact=artifact,
                width=item.width,
                height=item.height,
                original_name=item.source_path.name,
                source_kind=plan.source_kind,
                source_ref=f"{plan.source_kind.value}:{item.relative_path}",
                initial_class_id=label_id,
            )
        )
    return MaterializedImageImport(tuple(samples), reused)


__all__ = [
    "ImageImportError",
    "ImageImportPlan",
    "ImportRejection",
    "MaterializedImageImport",
    "PlannedImage",
    "materialize_image_import",
    "plan_folder_import",
    "plan_image_file_import",
    "supported_image_extensions",
]
