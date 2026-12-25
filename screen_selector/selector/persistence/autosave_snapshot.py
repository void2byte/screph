"""Immutable UI-thread snapshots consumed by Selector autosave workers."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, QRect, QThread
from PySide6.QtGui import QImage

from screen_selector.selector.settings_access import SelectorFileSettings
from screen_selector.selector.application.temporal_markup_service import (
    read_temporal_markup_bytes,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from .source_publication import SourcePublication
from utils.json_tree import clone_json_tree


class _FrozenSettingsManager:
    def __init__(self, *, png_compression: int) -> None:
        self._png_compression = int(png_compression)

    def get_setting(self, key, default=None, expected_type=None):
        value = (
            self._png_compression
            if str(key) == "files.png_compression"
            else copy.deepcopy(default)
        )
        return expected_type(value) if expected_type is not None else value


@dataclass(frozen=True)
class FrozenCalibrationLibrary:
    library: dict[str, object]

    def snapshot(self) -> dict[str, object]:
        return copy.deepcopy(self.library)


@dataclass(frozen=True)
class FrozenScreen:
    geometry_value: QRect
    device_pixel_ratio: float
    name_value: str

    def geometry(self) -> QRect:
        return QRect(self.geometry_value)

    def devicePixelRatio(self) -> float:
        return float(self.device_pixel_ratio)

    def name(self) -> str:
        return self.name_value


class FrozenCanvasView:
    def __init__(self, *, base_image: QImage, screen: FrozenScreen) -> None:
        self.base_pixmap = base_image.copy()
        self._screen = screen

    def screen(self) -> FrozenScreen:
        return self._screen


class FrozenCanvasController:
    """Worker-safe Selector projection with no live QObject/widget references."""

    def __init__(
        self,
        *,
        graph_manager: object,
        features_map: Mapping[str, object],
        feature_matches_map: Mapping[str, object],
        markup_groups_map: Mapping[str, object],
        canvas_view: FrozenCanvasView,
        object_state: Mapping[str, object],
        layer_state: Mapping[str, object],
        tree_modules: list[dict[str, object]],
        feature_operation_history: list[dict[str, object]],
        settings: SelectorFileSettings,
        frame_bound_index_service: object | None,
        current_project_file_path: str,
        image_source: CanvasImageSource | None = None,
        source_revision: int = 0,
        project_generation: int = 0,
        geometry_source_revision: str = "",
        camera_calibration: FrozenCalibrationLibrary | None = None,
    ) -> None:
        self.graph_manager = graph_manager
        self.elements_map = getattr(graph_manager, "elements", {})
        self.features_map = dict(features_map)
        self.feature_matches_map = dict(feature_matches_map)
        self.markup_groups_map = dict(markup_groups_map)
        self.canvas_view = canvas_view
        self.view = canvas_view
        self.current_project_file_path = str(current_project_file_path or "")
        self.image_source = image_source
        self.source_revision = int(source_revision)
        self._project_generation = int(project_generation)
        self._geometry_source_revision = str(geometry_source_revision)
        self.camera_calibration_project_service = camera_calibration
        # JSON payloads are cloned directly: this runs on the UI thread for
        # every autosave, and the generic deep copy was most of its pause.
        self._object_state = clone_json_tree(dict(object_state))
        self._layer_state = clone_json_tree(dict(layer_state))
        self._tree_modules = clone_json_tree(list(tree_modules))
        self._feature_operation_history = clone_json_tree(
            list(feature_operation_history)
        )
        self.main_window_logic = SimpleNamespace(
            settings_manager=_FrozenSettingsManager(
                png_compression=settings.png_compression
            ),
            frame_bound_image_series_index_service=frame_bound_index_service,
        )

    def has_source_image(self) -> bool:
        image = self.canvas_view.base_pixmap
        return isinstance(image, QImage) and not image.isNull()

    def geometry_source_revision_token(self) -> str:
        return self._geometry_source_revision

    def set_image_context_from_capture_context(self, payload) -> None:
        if self.image_source is not None:
            self.image_source = self.image_source.with_context(
                CanvasImageContext.from_capture_context(payload)
            )

    def project_canvas_object_state(self) -> dict[str, object]:
        return copy.deepcopy(self._object_state)

    def project_canvas_layer_state(self) -> dict[str, object]:
        return copy.deepcopy(self._layer_state)

    def tree_modules_for_project(self) -> list[dict[str, object]]:
        return copy.deepcopy(self._tree_modules)

    def feature_operation_history_for_project(self) -> list[dict[str, object]]:
        return copy.deepcopy(self._feature_operation_history)


@dataclass(frozen=True)
class SelectorAutosaveSnapshot:
    canvas_controller: FrozenCanvasController
    current_project_id: str
    current_project_dir: str
    current_artifact_root_rel: str
    current_project_payload_snapshot: dict[str, object]
    current_sequence_experiment_library_state: dict[str, object]
    current_named_graph_artifact_library_state: dict[str, object]
    current_save_profile_payload: dict[str, object]
    current_platform_target: dict[str, object]
    current_cv_delivery_profile: dict[str, object]
    current_cv_variant_library_state: dict[str, object]
    current_capture_context: dict[str, object]
    prepared_capture_context: dict[str, object]
    project_timeline_state: object
    timeline_selection_snapshot: object
    temporal_markup_payload: bytes | None


def capture_selector_autosave_snapshot(
    data_manager: object, *, with_timeline: bool = True,
) -> SelectorAutosaveSnapshot:
    """Capture every live Selector/Qt dependency before entering a worker.

    A project that was just loaded has no restored timeline yet; its snapshot
    is taken without one and only serves comparison, never a save.
    """
    application = QCoreApplication.instance()
    if application is not None and QThread.currentThread() is not application.thread():
        raise RuntimeError("Selector autosave snapshot must be captured on the UI thread.")

    canvas = getattr(data_manager, "canvas_controller", None)
    if canvas is None:
        raise RuntimeError("Selector autosave snapshot requires a CanvasController.")
    canvas_view = getattr(canvas, "canvas_view", None)
    if canvas_view is None:
        raise RuntimeError("Selector autosave snapshot requires a Canvas view.")
    base_image = data_manager._qimage_from_source(
        getattr(canvas_view, "base_pixmap", None)
    )
    if base_image is None:
        base_image = QImage()
    else:
        base_image = base_image.copy()
    source_publication = SourcePublication.capture(canvas, base_image, image_digest="")
    prepared_capture_context = clone_json_tree(data_manager.build_capture_context(
        base_image=base_image, source_publication=source_publication,
    ))
    if source_publication is not None:
        source_publication.check_current(canvas)
    screen = canvas_view.screen()
    geometry = QRect(screen.geometry()) if screen is not None else QRect(0, 0, 1920, 1080)
    frozen_screen = FrozenScreen(
        geometry_value=geometry,
        device_pixel_ratio=float(screen.devicePixelRatio()) if screen is not None else 1.0,
        name_value=str(screen.name() or "") if screen is not None else "",
    )
    settings = SelectorFileSettings.load(
        getattr(getattr(canvas, "main_window_logic", None), "settings_manager", None),
        context="DataManager.autosave_snapshot",
        report_missing_backend=True,
    )
    state_bundle = copy.deepcopy(
        {
            "graph_manager": canvas.graph_manager,
            "features_map": getattr(canvas, "features_map", {}),
            "feature_matches_map": getattr(canvas, "feature_matches_map", {}),
            "markup_groups_map": getattr(canvas, "markup_groups_map", {}),
        }
    )
    main_window = getattr(canvas, "main_window_logic", None)
    frame_bound_service = copy.deepcopy(
        getattr(main_window, "frame_bound_image_series_index_service", None)
    )
    calibration = getattr(canvas, "camera_calibration_project_service", None)
    frozen_canvas = FrozenCanvasController(
        graph_manager=state_bundle["graph_manager"],
        features_map=state_bundle["features_map"],
        feature_matches_map=state_bundle["feature_matches_map"],
        markup_groups_map=state_bundle["markup_groups_map"],
        canvas_view=FrozenCanvasView(base_image=base_image, screen=frozen_screen),
        object_state=canvas.project_canvas_object_state(),
        layer_state=canvas.project_canvas_layer_state(),
        tree_modules=list(canvas.tree_modules_for_project()),
        feature_operation_history=list(
            canvas.feature_operation_history_for_project()
        ),
        settings=settings,
        frame_bound_index_service=frame_bound_service,
        current_project_file_path=str(
            getattr(canvas, "current_project_file_path", "") or ""
        ),
        image_source=(
            CanvasImageSource.from_qimage(
                base_image, context=copy.deepcopy(canvas.image_source.context),
                source_ref=canvas.image_source.source_ref,
                frame_ref=canvas.image_source.frame_ref,
            )
            if isinstance(getattr(canvas, "image_source", None), CanvasImageSource)
            else None
        ),
        source_revision=int(getattr(canvas, "source_revision", 0)),
        project_generation=int(getattr(canvas, "_project_generation", 0)),
        geometry_source_revision=(
            canvas.geometry_source_revision_token()
            if callable(getattr(canvas, "geometry_source_revision_token", None))
            else ""
        ),
        camera_calibration=(
            FrozenCalibrationLibrary(copy.deepcopy(calibration.snapshot()))
            if calibration is not None else None
        ),
    )
    project_path = str(getattr(canvas, "current_project_file_path", "") or "")
    temporal_markup_payload = (
        read_temporal_markup_bytes(project_path) if project_path else None
    )
    snapshot = SelectorAutosaveSnapshot(
        canvas_controller=frozen_canvas,
        current_project_id=str(
            getattr(data_manager, "current_project_id", "") or ""
        ),
        current_project_dir=str(getattr(data_manager, "current_project_dir", "") or ""),
        current_artifact_root_rel=str(
            getattr(data_manager, "current_artifact_root_rel", "") or ""
        ),
        current_project_payload_snapshot=clone_json_tree(data_manager.get_current_project_payload_snapshot()),
        current_sequence_experiment_library_state=clone_json_tree(
            dict(
                getattr(
                    data_manager,
                    "current_sequence_experiment_library_state",
                    {},
                )
                or {}
            )
        ),
        current_named_graph_artifact_library_state=clone_json_tree(
            dict(
                getattr(
                    data_manager,
                    "current_named_graph_artifact_library_state",
                    {},
                )
                or {}
            )
        ),
        current_save_profile_payload=clone_json_tree(
            dict(getattr(data_manager, "current_save_profile_payload", {}) or {})
        ),
        current_platform_target=clone_json_tree(
            dict(getattr(data_manager, "current_platform_target", {}) or {})
        ),
        current_cv_delivery_profile=data_manager.get_current_cv_delivery_profile(),
        current_cv_variant_library_state=data_manager.get_current_cv_variant_library_state(),
        current_capture_context=clone_json_tree(
            dict(getattr(data_manager, "current_capture_context", {}) or {})
        ),
        prepared_capture_context=clone_json_tree(
            prepared_capture_context
        ),
        project_timeline_state=copy.deepcopy(
            data_manager._get_project_timeline_state()
        ) if with_timeline else None,
        timeline_selection_snapshot=copy.deepcopy(
            data_manager._get_timeline_selection_snapshot()
        ),
        temporal_markup_payload=temporal_markup_payload,
    )
    if source_publication is not None:
        source_publication.check_current(canvas)
    return snapshot
