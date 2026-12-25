from __future__ import annotations

from ui_common import notifications

import logging
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog, QWidget

logger = logging.getLogger(__name__)

_IMAGE_SOURCE_EXTENSIONS = {
    ".bmp",
    ".dib",
    ".jpeg",
    ".jpg",
    ".jp2",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}
_VIDEO_SOURCE_EXTENSIONS = {
    ".avi",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".webm",
}


def _refresh_uav_workspace(panel: object) -> None:
    from screen_selector.cv.panel.uav_workspace import refresh_uav_cv_workspace

    refresh_uav_cv_workspace(panel)


def apply_uav_source_import(panel: object, result: object) -> object:
    source_bundle = getattr(result, "source_bundle", None)
    inputs = getattr(result, "inputs", None)
    if source_bundle is None or inputs is None:
        raise ValueError(
            "UAV source import result must expose source_bundle and inputs."
        )
    setattr(panel, "uav_cv_source_import", result)
    setattr(panel, "uav_cv_source_bundle", source_bundle)
    setattr(panel, "uav_cv_input_bundle", inputs)
    _clear_uav_preflight(panel)
    _clear_uav_run(panel)
    _refresh_uav_workspace(panel)
    return result


def import_uav_source_spec(panel: object, spec: Mapping[str, Any]) -> object:
    from screen_selector.cv.uav.sources.importer import import_uav_source

    result = import_uav_source(spec, return_result=True)
    return apply_uav_source_import(panel, result)


def import_uav_source_file(panel: object, path: object) -> object:
    source_path = Path(path)
    suffix = source_path.suffix.lower()
    if suffix in _IMAGE_SOURCE_EXTENSIONS:
        return import_uav_source_spec(
            panel,
            {
                "source_kind": "image_file",
                "path": str(source_path),
                "source_id": source_path.stem,
                "source_ref": source_path.stem,
            },
        )
    if suffix in _VIDEO_SOURCE_EXTENSIONS:
        return import_uav_source_spec(
            panel,
            {
                "source_kind": "video_file",
                "path": str(source_path),
                "source_id": source_path.stem,
            },
        )
    raise ValueError(
        QCoreApplication.translate(
            "UavCvWorkspace",
            "UAV source file import supports only image and video files.",
        )
    )


def import_uav_source_folder(panel: object, path: object) -> object:
    source_path = Path(path)
    return import_uav_source_spec(
        panel,
        {
            "source_kind": "frame_sequence",
            "path": str(source_path),
            "source_id": source_path.name,
        },
    )


def import_uav_telemetry_file(panel: object, path: object) -> object:
    from pathlib import Path

    from screen_selector.cv.uav.sources.telemetry import (
        import_uav_telemetry_csv,
        import_uav_telemetry_jsonl,
    )

    telemetry_path = Path(path)
    suffix = telemetry_path.suffix.lower()
    if suffix == ".jsonl":
        bundle = import_uav_telemetry_jsonl(telemetry_path)
    elif suffix == ".csv":
        bundle = import_uav_telemetry_csv(telemetry_path)
    else:
        raise ValueError("UAV telemetry import supports only .jsonl and .csv files.")
    setattr(panel, "uav_cv_telemetry_bundle", bundle)
    _clear_uav_preflight(panel)
    _clear_uav_run(panel)
    _refresh_uav_workspace(panel)
    return bundle


def import_uav_calibration_file(panel: object, path: object) -> object:
    from screen_selector.cv.uav.sources.calibration import (
        import_uav_camera_calibration_json,
    )

    bundle = import_uav_camera_calibration_json(path)
    setattr(panel, "uav_cv_calibration_bundle", bundle)
    _clear_uav_preflight(panel)
    _clear_uav_run(panel)
    _refresh_uav_workspace(panel)
    return bundle


def import_uav_source_file_from_dialog(
    panel: object,
    *,
    parent: QWidget | None = None,
) -> object | None:
    path, _selected_filter = QFileDialog.getOpenFileName(
        parent or _panel_widget(panel),
        QCoreApplication.translate("UavCvWorkspace", "Import UAV source file"),
        "",
        QCoreApplication.translate(
            "UavCvWorkspace",
            "Images and videos (*.bmp *.dib *.jpeg *.jpg *.jp2 *.png *.tif *.tiff *.webp *.avi *.m4v *.mkv *.mov *.mp4 *.mpeg *.mpg *.webm);;Images (*.bmp *.dib *.jpeg *.jpg *.jp2 *.png *.tif *.tiff *.webp);;Videos (*.avi *.m4v *.mkv *.mov *.mp4 *.mpeg *.mpg *.webm);;All Files (*)",
        ),
    )
    if not path:
        return None
    try:
        return import_uav_source_file(panel, path)
    except Exception as exc:
        _show_uav_import_error(
            parent or _panel_widget(panel),
            QCoreApplication.translate("UavCvWorkspace", "UAV source import failed"),
            exc,
        )
        return None


def import_uav_source_folder_from_dialog(
    panel: object,
    *,
    parent: QWidget | None = None,
) -> object | None:
    path = QFileDialog.getExistingDirectory(
        parent or _panel_widget(panel),
        QCoreApplication.translate("UavCvWorkspace", "Import UAV source folder"),
        "",
    )
    if not path:
        return None
    try:
        return import_uav_source_folder(panel, path)
    except Exception as exc:
        _show_uav_import_error(
            parent or _panel_widget(panel),
            QCoreApplication.translate("UavCvWorkspace", "UAV source import failed"),
            exc,
        )
        return None


def import_uav_telemetry_file_from_dialog(
    panel: object,
    *,
    parent: QWidget | None = None,
) -> object | None:
    path, _selected_filter = QFileDialog.getOpenFileName(
        parent or _panel_widget(panel),
        QCoreApplication.translate("UavCvWorkspace", "Import UAV telemetry"),
        "",
        QCoreApplication.translate(
            "UavCvWorkspace",
            "Telemetry (*.jsonl *.csv);;JSON Lines (*.jsonl);;CSV (*.csv);;All Files (*)",
        ),
    )
    if not path:
        return None
    try:
        return import_uav_telemetry_file(panel, path)
    except Exception as exc:
        _show_uav_import_error(
            parent or _panel_widget(panel),
            QCoreApplication.translate("UavCvWorkspace", "UAV telemetry import failed"),
            exc,
        )
        return None


def import_uav_calibration_file_from_dialog(
    panel: object,
    *,
    parent: QWidget | None = None,
) -> object | None:
    path, _selected_filter = QFileDialog.getOpenFileName(
        parent or _panel_widget(panel),
        QCoreApplication.translate("UavCvWorkspace", "Import UAV camera calibration"),
        "",
        QCoreApplication.translate(
            "UavCvWorkspace",
            "Camera calibration (*.json);;JSON (*.json);;All Files (*)",
        ),
    )
    if not path:
        return None
    try:
        return import_uav_calibration_file(panel, path)
    except Exception as exc:
        _show_uav_import_error(
            parent or _panel_widget(panel),
            QCoreApplication.translate(
                "UavCvWorkspace",
                "UAV camera calibration import failed",
            ),
            exc,
        )
        return None


def _clear_uav_preflight(panel: object) -> None:
    for attr in ("uav_cv_preflight_report", "uav_preflight_report"):
        if hasattr(panel, attr):
            setattr(panel, attr, None)
    if hasattr(panel, "uav_cv_preflight_outcome"):
        setattr(panel, "uav_cv_preflight_outcome", None)


def _clear_uav_run(panel: object) -> None:
    for attr in (
        "uav_cv_run",
        "uav_run",
        "uav_cv_run_result",
        "uav_cv_stored_run",
        "uav_cv_markup_links",
        "uav_cv_markup_links_outcome",
        "uav_cv_selected_markup_candidate_id",
        "uav_cv_review_draft",
        "uav_review_draft",
        "uav_cv_review_decision",
        "uav_review_decision",
        "uav_cv_markup_promotion_patch",
        "uav_cv_markup_promotion_patch_outcome",
        "uav_cv_markup_promotion_result",
        "uav_cv_export_draft",
        "uav_export_draft",
        "uav_cv_export_manifest",
        "uav_export_manifest",
    ):
        if hasattr(panel, attr):
            setattr(panel, attr, None)


def _show_uav_import_error(parent: QWidget | None, title: str, exc: Exception) -> None:
    _show_uav_workspace_error(parent, title, exc)


def _show_uav_workspace_error(
    parent: QWidget | None, title: str, exc: Exception
) -> None:
    logger.exception("%s: %s", title, exc)
    notifications.warning(
        parent,
        title,
        QCoreApplication.translate("UavCvWorkspace", "{title}: {error}").format(
            title=title,
            error=str(exc),
        ),
    )


def _panel_widget(panel: object) -> QWidget | None:
    return panel if isinstance(panel, QWidget) else None
