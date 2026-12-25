"""Read-only dataset image preview that never replaces the shared Canvas."""

from __future__ import annotations

from .ui_translations import UiTranslations

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from project_core import ArtifactStore
from screen_selector.cv.pipeline.stage_gallery import StageImageView


class DatasetSamplePreviewError(RuntimeError):
    pass


class DatasetSamplePreviewDialog(QDialog):
    """Independent, non-editing preview for one managed dataset sample."""

    def __init__(
        self,
        store,
        artifacts: ArtifactStore,
        sample_id: str,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self._ui_translations = UiTranslations(self, "DatasetSamplePreviewDialog")
        sample = store.get_sample(sample_id)
        path = artifacts.resolve_ref(sample.artifact_ref)
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            raise DatasetSamplePreviewError(
                QCoreApplication.translate(
                    "DatasetSamplePreviewDialog",
                    "Не удалось открыть {name}: {error}",
                ).format(
                    name=sample.original_name,
                    error=reader.errorString(),
                )
            )
        if image.width() != sample.width or image.height() != sample.height:
            raise DatasetSamplePreviewError(
                QCoreApplication.translate(
                    "DatasetSamplePreviewDialog",
                    "Размер изображения образца не совпадает с записью датасета: "
                    "{actual_w}×{actual_h} вместо {stored_w}×{stored_h}.",
                ).format(
                    actual_w=image.width(),
                    actual_h=image.height(),
                    stored_w=sample.width,
                    stored_h=sample.height,
                )
            )

        self.sample_id = sample.sample_id
        self.setObjectName("learningDatasetSamplePreview")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(
            QCoreApplication.translate(
                "DatasetSamplePreviewDialog",
                "Изображение образца · {name}",
            ).format(name=sample.original_name)
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        summary = QLineEdit(
            QCoreApplication.translate(
                "DatasetSamplePreviewDialog",
                "{name} · {width}×{height} px · только просмотр",
            ).format(
                name=sample.original_name,
                width=sample.width,
                height=sample.height,
            ),
            self,
        )
        summary.setObjectName("learningDatasetSamplePreviewSummary")
        summary.setReadOnly(True)
        summary.setFrame(False)
        summary.setCursorPosition(0)
        summary.setToolTip(summary.text())
        layout.addWidget(summary)

        self.image_view = StageImageView(self)
        self.image_view.setObjectName("learningDatasetSamplePreviewImage")
        self.image_view.set_image(image)
        layout.addWidget(self.image_view, 1)

        controls = QHBoxLayout()
        fit_button = QPushButton(
            QCoreApplication.translate(
                "DatasetSamplePreviewDialog",
                "Вместить",
            ),
            self,
        )
        self._ui_translations.bind_compact(fit_button, "Вместить", glyph="fit")
        fit_button.clicked.connect(self.image_view.fit_image)
        controls.addWidget(fit_button)
        actual_button = QPushButton(
            QCoreApplication.translate(
                "DatasetSamplePreviewDialog",
                "Исходный размер (100%)",
            ),
            self,
        )
        self._ui_translations.bind_compact(actual_button, "Исходный размер (100%)", glyph="actual-size")
        actual_button.clicked.connect(self.image_view.actual_size)
        controls.addWidget(actual_button)
        controls.addStretch(1)
        close_button = QPushButton(
            QCoreApplication.translate(
                "DatasetSamplePreviewDialog",
                "Закрыть",
            ),
            self,
        )
        close_button.clicked.connect(self.close)
        controls.addWidget(close_button)
        layout.addLayout(controls)

        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(
                max(560, sample.width + 80),
                max(1, int(available.width() * 0.8)),
            )
            height = min(
                max(520, sample.height + 140),
                max(1, int(available.height() * 0.8)),
            )
            self.resize(width, height)


__all__ = [
    "DatasetSamplePreviewDialog",
    "DatasetSamplePreviewError",
]
