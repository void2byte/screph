"""Open managed dataset samples on the one existing Screph Canvas."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtGui import QImageReader

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
)
from learning_data.split_groups import source_split_group_id
from project_core import ArtifactStore
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource


class LearningCanvasSourceError(RuntimeError):
    """A managed sample cannot be decoded with its recorded identity."""


class LearningCanvasAdapter(QObject):
    sample_opened = Signal(str, object)

    def __init__(self, canvas_controller, *, parent=None) -> None:
        super().__init__(parent)
        self._canvas_controller = canvas_controller
        self._store: (
            ClassificationDraftStore
            | DetectionDraftStore
            | SegmentationDraftStore
            | None
        ) = None
        self._artifacts: ArtifactStore | None = None
        self._active = False
        self._previous_source: CanvasImageSource | None = None
        self._current_sample_id = ""

    @property
    def current_sample_id(self) -> str:
        return self._current_sample_id

    def bind(
        self,
        store: ClassificationDraftStore | DetectionDraftStore | SegmentationDraftStore,
        artifacts: ArtifactStore,
    ) -> None:
        self._store = store
        self._artifacts = artifacts
        self._current_sample_id = ""

    def activate(self) -> None:
        if self._active:
            return
        source = getattr(self._canvas_controller, "image_source", None)
        self._previous_source = (
            source if isinstance(source, CanvasImageSource) else None
        )
        self._active = True

    def deactivate(self) -> None:
        if not self._active:
            return
        previous = self._previous_source
        self._previous_source = None
        self._current_sample_id = ""
        if previous is None:
            self._canvas_controller.set_base_image(None)
        else:
            self._canvas_controller.set_image_source(previous)
        self._active = False

    def rebase_selector_source(self) -> None:
        """Keep Learning active after the underlying Selector project changed."""

        if not self._active:
            return
        source = getattr(self._canvas_controller, "image_source", None)
        self._previous_source = (
            source if isinstance(source, CanvasImageSource) else None
        )
        self._current_sample_id = ""

    def open_sample(self, sample_id: str) -> CanvasImageSource:
        if not self._active:
            raise RuntimeError("Learning Canvas context is not active")
        if self._store is None or self._artifacts is None:
            raise RuntimeError("Learning dataset is not bound")

        sample = self._store.get_sample(sample_id)
        path = self._artifacts.resolve_ref(sample.artifact_ref)
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            raise LearningCanvasSourceError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Не удалось открыть {original_name}: {errorstring}",
                ).format(original_name=sample.original_name, errorstring=reader.errorString())
            )
        if image.width() != sample.width or image.height() != sample.height:
            raise LearningCanvasSourceError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Размер декодированного изображения не совпадает с импортированным "
                    "receipt: {width}×{height} != {width2}×{height2}",
                ).format(
                    width=image.width(),
                    height=image.height(),
                    width2=sample.width,
                    height2=sample.height,
                )
            )

        capture_context = {
            "source_image_ref": sample.artifact_ref,
            "source_image_sha256": sample.content_sha256,
            "source_split_group_id": source_split_group_id(
                sample_id=sample.sample_id,
                source_ref=sample.source_ref,
            ),
            "source_mode": "learning",
            "dataset_id": self._store.draft_id,
            "sample_id": sample.sample_id,
            "task_ref": self._store.summary().task_ref,
        }
        context = CanvasImageContext.from_image_size(
            width=sample.width,
            height=sample.height,
            capture_context=capture_context,
        )
        source = CanvasImageSource.from_qimage(
            image,
            context=context,
            source_ref=sample.artifact_ref,
        )
        self._canvas_controller.set_image_source(source)
        self._current_sample_id = sample.sample_id
        self.sample_opened.emit(sample.sample_id, sample)
        return source

    def open_preview_image(self, image_path: str | Path) -> CanvasImageSource:
        """Open an external image for ephemeral model preview on the same Canvas."""

        if not self._active:
            raise RuntimeError("Learning Canvas context is not active")
        path = Path(image_path).expanduser().resolve(strict=True)
        reader = QImageReader(str(path))
        # The inference worker consumes raw Pillow pixels, so the Canvas must show
        # the same orientation for detection boxes to remain spatially exact.
        reader.setAutoTransform(False)
        image = reader.read()
        if image.isNull():
            raise LearningCanvasSourceError(
                QCoreApplication.translate(
                    "LearningMessages",
                    "Не удалось открыть {name}: {errorstring}",
                ).format(name=path.name, errorstring=reader.errorString())
            )

        context = CanvasImageContext.from_image_size(
            width=image.width(),
            height=image.height(),
            capture_context={
                "source_image_ref": str(path),
                "source_mode": "learning_inference_preview",
                "preview_only": True,
            },
        )
        source = CanvasImageSource.from_qimage(
            image,
            context=context,
            source_ref=str(path),
        )
        self._canvas_controller.set_image_source(source)
        self._current_sample_id = ""
        return source
