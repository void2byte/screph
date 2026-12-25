"""Annotation io.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from learning_data import (
    DetectionDraftStore,
    DetectionFormatError,
    SegmentationDraftStore,
    SegmentationFormatError,
    export_detection_yolo,
    import_detection_coco,
    import_detection_yolo,
    import_segmentation_coco,
    write_detection_coco,
    write_segmentation_coco,
)
from project_core import ArtifactStore

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def choose_detection_annotation_import(workspace: LearningWorkspaceCoordinator) -> None:
    if not workspace._dataset_mutation_available():
        return
    mutation_context = workspace._dataset_mutation_context()
    store = workspace._store
    if (
        not isinstance(store, DetectionDraftStore)
        or workspace._job_controller.is_running
    ):
        return
    formats = (
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "COCO Detection (JSON)",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "YOLO + Screph manifest (папка)",
        ),
    )
    selected, accepted = QInputDialog.getItem(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Импорт разметки",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Формат аннотаций:",
        ),
        formats,
        0,
        False,
    )
    if not accepted:
        return
    if str(selected) == formats[0]:
        source, _selected_filter = QFileDialog.getOpenFileName(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Файл COCO Detection",
            ),
            "",
            "COCO JSON (*.json);;JSON (*.json)",
        )
        format_name = "coco"
    else:
        source = QFileDialog.getExistingDirectory(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Папка YOLO с screph-yolo-manifest.json",
            ),
        )
        format_name = "yolo"
    if not source:
        return
    answer = QMessageBox.question(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Сопоставление изображений",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Screph сопоставит аннотации с уже добавленными изображениями по "
            "стабильному ID или точному имени и размеру. На совпавших "
            "изображениях не должно быть существующих рамок. Продолжить?",
        ),
    )
    if answer != QMessageBox.StandardButton.Yes:
        return
    workspace.detection_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Импортируем разметку…",
    ))
    try:
        workspace._require_dataset_mutation("annotation.import." + format_name, context=mutation_context)
        if format_name == "coco":
            import_detection_coco(
                store,
                source,
                expected_revision=store.revision,
            )
        else:
            import_detection_yolo(
                store,
                source,
                expected_revision=store.revision,
            )
        workspace.detection_panel.set_busy(False)
        workspace.detection_panel.refresh_after_import()
        workspace.detection_canvas.reload_current_sample()
        workspace._register_history()
        workspace.detection_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Разметка импортирована и показана на Canvas.",
            )
        )
    except DetectionFormatError as error:
        workspace.detection_panel.set_busy(False)
        workspace._show_operation_failure(str(error))
    except Exception as error:
        workspace.detection_panel.set_busy(False)
        logger.exception("Detection annotation import failed")
        workspace._show_operation_failure(str(error))


def choose_detection_annotation_export(workspace: LearningWorkspaceCoordinator) -> None:
    store = workspace._store
    if (
        not isinstance(store, DetectionDraftStore)
        or workspace._job_controller.is_running
        or workspace._artifacts is None
    ):
        return
    formats = (
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "COCO Detection (JSON)",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "YOLO (изображения, labels и data.yaml)",
        ),
    )
    selected, accepted = QInputDialog.getItem(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Экспорт датасета",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Формат:",
        ),
        formats,
        0,
        False,
    )
    if not accepted:
        return
    if str(selected) == formats[0]:
        destination, _selected_filter = QFileDialog.getSaveFileName(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Сохранить COCO Detection",
            ),
            f"{store.draft_id.split(':', 1)[-1]}-coco.json",
            "COCO JSON (*.json)",
        )
        format_name = "coco"
    else:
        destination = QFileDialog.getExistingDirectory(
            workspace._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Выберите новую или пустую папку для YOLO",
            ),
        )
        format_name = "yolo"
    if not destination:
        return
    workspace._job_kind = "detection-format-export"
    workspace.detection_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Экспортируем датасет…",
    ))
    database = str(store.database_path)
    artifact_root = str(workspace._artifacts.root_dir)
    try:
        workspace._job_controller.start(
            "learning.detection.export",
            lambda _request, token: workspace._export_detection_annotations_job(
                format_name,
                database,
                artifact_root,
                destination,
                token,
            ),
            context_revision=workspace._job_context_revision(),
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace.detection_panel.set_busy(False)
        workspace._show_operation_failure(str(error))


def export_detection_annotations_job(
    format_name,
    database,
    artifact_root,
    destination,
    token,
):
    token.checkpoint()
    with DetectionDraftStore.open(database) as store:
        if format_name == "coco":
            path = write_detection_coco(store, destination)
            result = {"format": "coco", "path": str(path)}
        elif format_name == "yolo":
            exported = export_detection_yolo(
                store,
                ArtifactStore(artifact_root),
                destination,
            )
            result = {"format": "yolo", "path": exported.directory}
        else:
            raise ValueError(f"Unsupported detection export format: {format_name}")
    token.checkpoint()
    return result


def choose_segmentation_annotation_import(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    if not workspace._dataset_mutation_available():
        return
    mutation_context = workspace._dataset_mutation_context()
    store = workspace._store
    if (
        not isinstance(store, SegmentationDraftStore)
        or workspace._job_controller.is_running
    ):
        return
    source, _selected_filter = QFileDialog.getOpenFileName(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Файл COCO Instance Segmentation",
        ),
        "",
        "COCO JSON (*.json);;JSON (*.json)",
    )
    if not source:
        return
    polygon_answer = QMessageBox.question(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Полигонные маски COCO",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "RLE-маски импортируются пиксель-в-пиксель. Разрешить также "
            "полигонные маски? Они будут необратимо растеризованы в "
            "пиксели исходного изображения. Выберите «Нет» для строгого "
            "импорта только без потерь.",
        ),
        QMessageBox.StandardButton.Yes
        | QMessageBox.StandardButton.No
        | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.No,
    )
    if polygon_answer == QMessageBox.StandardButton.Cancel:
        return
    polygon_policy = (
        "rasterize" if polygon_answer == QMessageBox.StandardButton.Yes else "reject"
    )
    answer = QMessageBox.question(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Сопоставление изображений",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Screph сопоставит маски с уже добавленными изображениями по "
            "стабильному ID либо по единственному точному имени и размеру. "
            "На совпавших изображениях не должно быть существующих масок. "
            "Продолжить?",
        ),
    )
    if answer != QMessageBox.StandardButton.Yes:
        return
    workspace.segmentation_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Импортируем маски…",
    ))
    try:
        workspace._require_dataset_mutation("annotation.import.coco", context=mutation_context)
        import_segmentation_coco(
            store,
            source,
            expected_revision=store.revision,
            polygon_policy=polygon_policy,
        )
        workspace.segmentation_panel.set_busy(False)
        workspace.segmentation_panel.refresh_after_import()
        workspace.segmentation_canvas.reload_current_sample()
        workspace._register_history()
        workspace.segmentation_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Маски импортированы и показаны на Canvas.",
            )
        )
    except SegmentationFormatError as error:
        workspace.segmentation_panel.set_busy(False)
        workspace._show_operation_failure(str(error))
    except Exception as error:
        workspace.segmentation_panel.set_busy(False)
        logger.exception("Segmentation annotation import failed")
        workspace._show_operation_failure(str(error))


def choose_segmentation_annotation_export(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    store = workspace._store
    if (
        not isinstance(store, SegmentationDraftStore)
        or workspace._job_controller.is_running
    ):
        return
    destination, _selected_filter = QFileDialog.getSaveFileName(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Сохранить COCO Instance Segmentation",
        ),
        f"{store.draft_id.split(':', 1)[-1]}-coco-segmentation.json",
        "COCO JSON (*.json)",
    )
    if not destination:
        return
    workspace._job_kind = "segmentation-format-export"
    workspace.segmentation_panel.set_busy(True, QCoreApplication.translate(
        "LearningMessages",
        "Экспортируем точные маски…",
    ))
    try:
        workspace._job_controller.start(
            "learning.segmentation.export",
            lambda _request, token: workspace._export_segmentation_annotations_job(
                str(store.database_path),
                destination,
                token,
            ),
            context_revision=workspace._job_context_revision(),
        )
    except Exception as error:
        workspace._job_kind = ""
        workspace.segmentation_panel.set_busy(False)
        workspace._show_operation_failure(str(error))


def export_segmentation_annotations_job(database, destination, token):
    token.checkpoint()
    with SegmentationDraftStore.open(database) as store:
        path = write_segmentation_coco(store, destination)
    token.checkpoint()
    return {"format": "coco-segmentation", "path": str(path)}
