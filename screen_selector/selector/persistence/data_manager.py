import json
import os
import datetime
import shutil
import uuid
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from screen_selector.selector.persistence.contracts import CanvasControllerLike
from PySide6.QtGui import QPixmap
from PySide6.QtCore import (
    QRect,
    QRunnable,
    QObject,
    Signal,
    QThreadPool,
)

# Импортируем модели и функции сериализации
from screen_selector.selector.domain.models import (
    ScreenElement,
    Edge,
    ElementType,
    EdgeType,
    ImageAnnotationEntry,
)
from screen_selector.selector.persistence.serializers import (
    screen_element_to_dict,
    edge_to_dict,
    image_annotation_entry_to_dict,
    image_annotation_entry_from_dict,
)
from screen_selector.selector.domain.result_models import (
    CvRunOutputs,
    CvRunRecord,
    ExtraOutputRecord,
    ResultManifest,
    SourceSelection,
    StandardOutputBundle,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
    sanitize_artifact_part,
)
from screen_selector.selector.persistence.artifact_store import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import (
    ManifestIndex,
    build_cv_entry_projections_for_element,
    build_base_screenshot_artifact_ref,
    build_cv_metadata_from_manifest_run,
    build_element_view_artifact_ref,
    build_project_artifact_rel_path,
    get_artifact_storage,
    load_result_manifest,
    write_file_to_store,
    write_qimage_png_to_store,
)
from screen_selector.cv.timeline.selection.persistence import (
    snapshot_from_mapping,
    snapshot_to_dict,
)

# Настройка логгера для этого модуля
logger = logging.getLogger(__name__)

AUTO_SAVE_FILENAME = "autosave_session.json"
AUTO_SAVE_PROJECT_NAME = "AutoSave Session"


class DataManager:
    def __init__(
        self,
        canvas_controller: CanvasControllerLike,
        auto_save_base_dir: Optional[str] = None,
    ):
        self.canvas_controller = (
            canvas_controller  # Оставляем для доступа к canvas, если нужно
        )
        self.graph_manager = (
            canvas_controller.graph_manager
        )  # Получаем graph_manager из canvas_controller
        self.auto_save_base_dir = auto_save_base_dir
        self._autosave_running = False

        # Собственные хранилища данных DataManager
        self.elements_data: Dict[str, ScreenElement] = {}
        self.uuid_to_numeric_id: Dict[str, int] = {}
        self.numeric_id_to_uuid: Dict[int, str] = {}
        self.current_project_dir: str = ""
        self.current_artifact_root_rel: str = ""
        self.current_cv_result_manifest_path: str = ""
        self.current_manifest_index: ManifestIndex | None = None

        if self.auto_save_base_dir:
            logger.info(f"Auto-save directory set to: {self.auto_save_base_dir}")
        else:
            logger.warning("Auto-save directory not set. Auto-save will be disabled.")

    def _ensure_dir(self, dir_path: str):
        if dir_path and not os.path.exists(dir_path):
            try:
                os.makedirs(dir_path)
                logger.info(f"Created directory: {dir_path}")
            except OSError as e:
                logger.error(f"Error creating directory {dir_path}: {e}")

    def _reset_current_manifest_state(self) -> None:
        self.current_project_dir = ""
        self.current_artifact_root_rel = ""
        self.current_cv_result_manifest_path = ""
        self.current_manifest_index = None

    def _set_current_manifest_state(
        self,
        *,
        project_dir: str,
        artifact_root_rel: str,
        manifest_rel_path: str,
        manifest_index: ManifestIndex | None,
    ) -> None:
        self.current_project_dir = str(project_dir or "")
        self.current_artifact_root_rel = str(artifact_root_rel or "")
        self.current_cv_result_manifest_path = str(manifest_rel_path or "")
        self.current_manifest_index = manifest_index

    def _reset_artifact_storage(self, artifact_dir_path: str) -> None:
        path = Path(str(artifact_dir_path or "")).resolve()
        if not str(path):
            return
        if not path.name.endswith("_artifacts"):
            raise ValueError(f"Refusing to reset unexpected artifact path: {path}")
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)

    def _get_project_artifact_storage(self, filepath: str) -> Tuple[str, str]:
        return get_artifact_storage(filepath)

    def _cleanup_legacy_project_storage(self, filepath: str) -> None:
        base_path = Path(str(filepath or "")).resolve()
        parent_dir = base_path.parent
        stem = str(base_path.stem or "").strip()
        if not stem:
            return
        for suffix in ("_images", "_cv_metadata"):
            legacy_dir = parent_dir / f"{stem}{suffix}"
            if not legacy_dir.exists():
                continue
            if not legacy_dir.is_dir():
                logger.warning("Skipping unexpected legacy storage path: %s", legacy_dir)
                continue
            try:
                shutil.rmtree(legacy_dir)
            except Exception as e:
                logger.error("Error removing legacy storage directory %s: %s", legacy_dir, e)

    def _project_artifact_rel_path(self, artifact_dir_name: str, artifact_ref: str) -> str:
        return build_project_artifact_rel_path(artifact_dir_name, artifact_ref)

    def _element_bbox_payload(self, element_obj: "ScreenElement") -> Dict[str, Any]:
        return {
            "x": int(getattr(element_obj, "x1", 0) or 0),
            "y": int(getattr(element_obj, "y1", 0) or 0),
            "w": int(getattr(element_obj, "width", 0) or 0),
            "h": int(getattr(element_obj, "height", 0) or 0),
        }

    def _is_cv_series_entry(
        self,
        series_entry_obj: "ImageAnnotationEntry",
        series_entry_data: Dict[str, Any],
    ) -> bool:
        annotation = str(series_entry_data.get("annotation") or "").strip().lower()
        if annotation.startswith("cv_mask") or annotation.startswith("cv_result"):
            return True
        if str(series_entry_data.get("cv_run_id") or "").strip():
            return True
        if str(series_entry_data.get("output_kind") or "").strip():
            return True
        metadata = series_entry_data.get("cv_metadata")
        if not isinstance(metadata, dict) or not metadata:
            metadata = getattr(series_entry_obj, "cv_metadata", {}) or {}
        return isinstance(metadata, dict) and bool(metadata)

    def _infer_cv_output_kind(
        self,
        series_entry_obj: "ImageAnnotationEntry",
        series_entry_data: Dict[str, Any],
        cv_metadata: Dict[str, Any],
    ) -> str:
        for candidate in (
            series_entry_data.get("output_kind"),
            getattr(series_entry_obj, "output_kind", ""),
            cv_metadata.get("primary_output_kind"),
        ):
            text = str(candidate or "").strip()
            if text:
                return text
        annotation = str(series_entry_data.get("annotation") or "").strip().lower()
        if annotation.startswith("cv_mask"):
            return "mask"
        return "cutout"

    def _load_json_file(self, path_value: str) -> Dict[str, Any]:
        abs_path = str(path_value or "").strip()
        if not abs_path or not os.path.exists(abs_path):
            return {}
        try:
            with open(abs_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}

    def _write_regular_entry_projection(
        self,
        series_entry_obj: "ImageAnnotationEntry",
        series_entry_data: Dict[str, Any],
        element_obj: "ScreenElement",
        entry_index: int,
        artifact_dir_name: str,
        artifact_store: ArtifactStore,
        regions_dict: Dict[str, Any],
    ) -> Dict[str, Any]:
        original_image_path = str(getattr(series_entry_obj, "image_path", "") or "")
        if original_image_path and os.path.exists(original_image_path):
            try:
                artifact_ref = build_element_view_artifact_ref(
                    getattr(element_obj, "id", ""),
                    str(series_entry_data.get("annotation", "") or ""),
                    int(entry_index),
                    original_image_path,
                )
                write_file_to_store(
                    artifact_store,
                    artifact_ref,
                    original_image_path,
                    producer="data_manager",
                    metadata={"element_id": getattr(element_obj, "id", "")},
                )
                rel_path = self._project_artifact_rel_path(artifact_dir_name, artifact_ref)
                series_entry_data["image_path"] = rel_path
                series_entry_data["artifact_ref"] = artifact_ref
            except Exception as e:
                logger.error(
                    "Error saving regular image entry for element %s entry %s: %s",
                    getattr(element_obj, "id", "unknown"),
                    entry_index,
                    e,
                )
                series_entry_data["image_path"] = original_image_path
        else:
            series_entry_data["image_path"] = original_image_path

        rid = str(
            series_entry_data.get("region_id")
            or getattr(series_entry_obj, "region_id", "")
            or ""
        ).strip()
        if rid and rid not in regions_dict:
            regions_dict[rid] = {
                "image_path": series_entry_data.get("image_path", original_image_path),
                "annotation": series_entry_data.get("annotation", ""),
                "kind": "element_view",
            }
        series_entry_data.pop("cv_metadata", None)
        return series_entry_data

    def _copy_existing_artifact(
        self,
        artifact_store: ArtifactStore,
        artifact_ref: str,
        *,
        source_root: str = "",
        source_path: str = "",
    ) -> bool:
        if not artifact_ref:
            return False
        candidate_path = ""
        if source_path:
            candidate_path = source_path
        elif source_root:
            candidate_path = str(Path(source_root) / artifact_ref)
        if not candidate_path or not os.path.exists(candidate_path):
            return False
        try:
            write_file_to_store(
                artifact_store,
                artifact_ref,
                candidate_path,
                producer="data_manager",
            )
            return True
        except Exception:
            return False

    def _write_cv_entry_projection(
        self,
        series_entry_obj: "ImageAnnotationEntry",
        series_entry_data: Dict[str, Any],
        element_obj: "ScreenElement",
        entry_index: int,
        artifact_dir_name: str,
        artifact_store: ArtifactStore,
        manifest: ResultManifest,
        selection_ids: set[str],
        run_ids: set[str],
        regions_dict: Dict[str, Any],
    ) -> Dict[str, Any]:
        cv_metadata = series_entry_data.get("cv_metadata")
        if not isinstance(cv_metadata, dict) or not cv_metadata:
            cv_metadata = getattr(series_entry_obj, "cv_metadata", {}) or {}
        cv_metadata = dict(cv_metadata or {})

        run_id = str(
            series_entry_data.get("cv_run_id")
            or getattr(series_entry_obj, "cv_run_id", "")
            or cv_metadata.get("run_id")
            or f"run_{sanitize_artifact_part(str(getattr(element_obj, 'id', '') or ''), fallback='element')}_{int(entry_index):03d}"
        ).strip()
        selection_id = str(
            cv_metadata.get("selection_id")
            or f"sel_{sanitize_artifact_part(str(getattr(element_obj, 'id', '') or ''), fallback='element')}_{int(entry_index):03d}"
        ).strip()
        region_id = str(
            series_entry_data.get("region_id")
            or getattr(series_entry_obj, "region_id", "")
            or cv_metadata.get("region_id")
            or ""
        ).strip()
        config_snapshot = dict(cv_metadata.get("config_snapshot") or {})
        run_kind = str(
            cv_metadata.get("run_kind")
            or config_snapshot.get("run_kind")
            or "single_method"
        ).strip()
        method_key = str(
            cv_metadata.get("method_key")
            or config_snapshot.get("method_key")
            or cv_metadata.get("mode")
            or "cv"
        ).strip()
        runtime_name = str(
            cv_metadata.get("runtime") or config_snapshot.get("runtime") or ""
        ).strip()
        primary_output_kind = self._infer_cv_output_kind(
            series_entry_obj,
            series_entry_data,
            cv_metadata,
        )
        source_kind = str(cv_metadata.get("source_kind") or "").strip() or (
            "element_region" if region_id else "element_view"
        )
        layout = build_run_artifact_layout(
            selection_id=selection_id,
            run_id=run_id,
            source_kind=source_kind,
            element_id=str(getattr(element_obj, "id", "") or ""),
            run_kind=run_kind,
            method_key=method_key,
            runtime=runtime_name,
        )
        source_root = str(cv_metadata.get("artifact_root") or "").strip()
        original_image_path = str(getattr(series_entry_obj, "image_path", "") or "")

        source_image_ref = ""
        if self._copy_existing_artifact(
            artifact_store,
            layout.source_image_ref,
            source_root=source_root,
            source_path=str(cv_metadata.get("source_image_path") or ""),
        ):
            source_image_ref = layout.source_image_ref
        elif original_image_path and os.path.exists(original_image_path):
            try:
                write_file_to_store(
                    artifact_store,
                    layout.source_image_ref,
                    original_image_path,
                    producer="data_manager",
                )
                source_image_ref = layout.source_image_ref
            except Exception:
                source_image_ref = ""

        metrics_payload = dict(cv_metadata.get("metrics") or {})
        if not metrics_payload:
            metrics_payload = self._load_json_file(str(cv_metadata.get("metrics_path") or ""))
        if not metrics_payload and str(cv_metadata.get("metrics_ref") or "").strip():
            metrics_payload = self._load_json_file(
                str(Path(source_root) / str(cv_metadata.get("metrics_ref") or ""))
            )
        try:
            artifact_store.write_json(
                layout.config_snapshot_ref,
                config_snapshot,
                producer="data_manager",
            )
        except Exception:
            pass
        try:
            artifact_store.write_json(
                layout.metrics_ref,
                metrics_payload,
                producer="data_manager",
            )
        except Exception:
            pass

        standard_output_map = cv_metadata.get("standard_outputs")
        if not isinstance(standard_output_map, dict):
            standard_output_map = {}

        copied_standard_refs = {"mask": "", "grayscale": "", "cutout": ""}
        for kind_name, target_ref in (
            ("mask", layout.mask_ref),
            ("grayscale", layout.grayscale_ref),
            ("cutout", layout.cutout_ref),
        ):
            item = standard_output_map.get(kind_name) or {}
            copied = self._copy_existing_artifact(
                artifact_store,
                target_ref,
                source_root=source_root,
                source_path=str(item.get("path") or ""),
            )
            if copied:
                copied_standard_refs[kind_name] = target_ref

        extra_output_records: List[ExtraOutputRecord] = []
        copied_extra_refs: Dict[str, str] = {}
        extra_outputs = cv_metadata.get("extra_outputs")
        if isinstance(extra_outputs, list):
            for item in extra_outputs:
                if not isinstance(item, dict):
                    continue
                kind_name = str(item.get("kind") or "").strip()
                if not kind_name:
                    continue
                raw_artifact_ref = str(item.get("artifact_ref") or "").strip()
                ext = Path(raw_artifact_ref or str(item.get("path") or "")).suffix.lstrip(".") or "json"
                target_ref = layout.extra_output_ref(kind_name, file_ext=ext)
                copied = self._copy_existing_artifact(
                    artifact_store,
                    target_ref,
                    source_root=source_root,
                    source_path=str(item.get("path") or ""),
                )
                if copied:
                    copied_extra_refs[kind_name] = target_ref
                    extra_output_records.append(
                        ExtraOutputRecord(
                            kind=kind_name,
                            artifact_ref=target_ref,
                            mime=str(item.get("mime") or ""),
                            role=str(item.get("role") or ""),
                            label=str(item.get("label") or ""),
                            metadata=dict(item.get("metadata") or {}),
                        )
                    )

        primary_target_ref = {
            "mask": layout.mask_ref,
            "grayscale": layout.grayscale_ref,
            "cutout": layout.cutout_ref,
        }.get(primary_output_kind, "")
        if not primary_target_ref and primary_output_kind:
            primary_ext = Path(original_image_path or "primary.png").suffix.lstrip(".")
            primary_target_ref = layout.extra_output_ref(
                primary_output_kind,
                file_ext=primary_ext or "png",
            )

        if (
            primary_target_ref
            and not copied_standard_refs.get(primary_output_kind)
            and not copied_extra_refs.get(primary_output_kind)
            and original_image_path
            and os.path.exists(original_image_path)
        ):
            try:
                write_file_to_store(
                    artifact_store,
                    primary_target_ref,
                    original_image_path,
                    producer="data_manager",
                )
                if primary_output_kind in {"mask", "grayscale", "cutout"}:
                    copied_standard_refs[primary_output_kind] = primary_target_ref
                else:
                    copied_extra_refs[primary_output_kind] = primary_target_ref
                    extra_output_records.append(
                        ExtraOutputRecord(
                            kind=primary_output_kind,
                            artifact_ref=primary_target_ref,
                            metadata={"derived_from": "primary_image_path"},
                        )
                    )
            except Exception:
                pass

        primary_artifact_ref = copied_standard_refs.get(primary_output_kind, "") or copied_extra_refs.get(
            primary_output_kind, ""
        )
        if not primary_artifact_ref:
            for candidate in ("cutout", "grayscale", "mask"):
                if copied_standard_refs.get(candidate):
                    primary_output_kind = candidate
                    primary_artifact_ref = copied_standard_refs[candidate]
                    break
        if not primary_artifact_ref:
            for entry in extra_output_records:
                if entry.artifact_ref:
                    primary_output_kind = str(entry.kind or primary_output_kind or "")
                    primary_artifact_ref = entry.artifact_ref
                    break

        if selection_id not in selection_ids:
            manifest.selections.append(
                SourceSelection(
                    selection_id=selection_id,
                    source_kind=source_kind,
                    element_id=str(getattr(element_obj, "id", "") or ""),
                    region_id=region_id,
                    bbox=self._element_bbox_payload(element_obj),
                    source_image_artifact_ref=source_image_ref,
                    metadata={
                        "entry_index": int(entry_index),
                        "annotation": str(series_entry_data.get("annotation", "") or ""),
                    },
                )
            )
            selection_ids.add(selection_id)

        if run_id not in run_ids:
            manifest.cv_runs.append(
                CvRunRecord(
                    run_id=run_id,
                    selection_id=selection_id,
                    run_kind=run_kind,
                    method_key=method_key,
                    runtime=runtime_name,
                    config_snapshot_ref=layout.config_snapshot_ref,
                    metrics_ref=layout.metrics_ref,
                    outputs=CvRunOutputs(
                        standard=StandardOutputBundle(
                            mask_ref=copied_standard_refs.get("mask", ""),
                            grayscale_ref=copied_standard_refs.get("grayscale", ""),
                            cutout_ref=copied_standard_refs.get("cutout", ""),
                        ),
                        extra=extra_output_records,
                        primary_output_kind=primary_output_kind,
                    ),
                    created_at=str(
                        series_entry_data.get("timestamp")
                        or getattr(series_entry_obj, "timestamp", "")
                        or datetime.datetime.now().isoformat()
                    ),
                    producer_version="Screph_v_dev",
                    status="saved",
                    metadata={
                        "element_id": str(getattr(element_obj, "id", "") or ""),
                        "annotation_summary": str(
                            cv_metadata.get("annotation_summary")
                            or series_entry_data.get("annotation", "")
                            or ""
                        ),
                        "series_kind": str(cv_metadata.get("series_kind") or ""),
                        "selected_output_modes": list(
                            cv_metadata.get("selected_output_modes") or []
                        ),
                    },
                )
            )
            run_ids.add(run_id)

        if primary_artifact_ref:
            series_entry_data["image_path"] = self._project_artifact_rel_path(
                artifact_dir_name,
                primary_artifact_ref,
            )
            series_entry_data["artifact_ref"] = primary_artifact_ref
        else:
            series_entry_data["image_path"] = original_image_path
        series_entry_data["cv_run_id"] = run_id
        series_entry_data["output_kind"] = primary_output_kind
        series_entry_data["cv_metadata_path"] = self._project_artifact_rel_path(
            artifact_dir_name,
            layout.config_snapshot_ref,
        )
        series_entry_data.pop("cv_metadata", None)

        if region_id:
            regions_dict[region_id] = {
                "image_path": series_entry_data.get("image_path", original_image_path),
                "annotation": series_entry_data.get("annotation", ""),
                "kind": "cv_result",
                "cv_run_id": run_id,
                "output_kind": primary_output_kind,
                "cv_metadata_path": series_entry_data.get("cv_metadata_path", ""),
            }

        return series_entry_data

    def _save_annotations_direct(
        self,
        filepath: str,
        project_name: str,
    ) -> bool:
        base_dir = os.path.dirname(filepath)
        artifact_dir_name, artifact_dir_path = self._get_project_artifact_storage(
            filepath
        )
        self._reset_artifact_storage(artifact_dir_path)
        self._cleanup_legacy_project_storage(filepath)
        artifact_store = ArtifactStore(artifact_dir_path)

        root_dict: Dict[str, Any] = {}
        regions_dict: Dict[str, Any] = {}
        manifest = ResultManifest(schema_version=3)
        selection_ids: set[str] = set()
        run_ids: set[str] = set()

        root_dict["project_info"] = {
            "name": project_name,
            "version": "2.0.0",
            "annotation_timestamp": datetime.datetime.now().isoformat(),
            "annotator_version": "Screph_v_dev",
            "persistence_mode": "artifact_manifest",
        }
        root_dict["artifact_root"] = artifact_dir_name

        base_pixmap = self.canvas_controller.canvas_view.base_pixmap
        base_screenshot_rel_path = ""
        if base_pixmap and not base_pixmap.isNull():
            try:
                try:
                    sm = self.canvas_controller.main_window_logic.settings_manager
                    png_comp = int(sm.get_setting("files.png_compression", 6))
                except Exception:
                    png_comp = 6
                artifact_ref = write_qimage_png_to_store(
                    artifact_store,
                    build_base_screenshot_artifact_ref(),
                    base_pixmap.toImage(),
                    producer="data_manager",
                    png_quality=png_comp,
                )
                base_screenshot_rel_path = self._project_artifact_rel_path(
                    artifact_dir_name,
                    artifact_ref,
                )
            except Exception as e:
                logger.error(f"Error saving base screenshot artifact: {e}")

        screen = self.canvas_controller.canvas_view.screen()
        screen_geom = screen.geometry() if screen else QRect(0, 0, 1920, 1080)

        root_dict["context"] = {
            "screen_resolution": {
                "width": screen_geom.width(),
                "height": screen_geom.height(),
            },
            "base_screenshot_path": base_screenshot_rel_path,
            "active_window_title": "",
        }

        gui_elements_list: List[Dict[str, Any]] = []
        if hasattr(self.canvas_controller, "elements_map"):
            all_elements = self.canvas_controller.elements_map
            for element_obj in all_elements.values():
                if not isinstance(element_obj, ScreenElement):
                    continue
                element_data = screen_element_to_dict(element_obj)
                processed_image_series = []
                for idx, series_entry_obj in enumerate(
                    getattr(element_obj, "image_series", []) or []
                ):
                    series_entry_data = image_annotation_entry_to_dict(series_entry_obj)
                    if self._is_cv_series_entry(series_entry_obj, series_entry_data):
                        self._write_cv_entry_projection(
                            series_entry_obj,
                            series_entry_data,
                            element_obj,
                            idx,
                            artifact_dir_name,
                            artifact_store,
                            manifest,
                            selection_ids,
                            run_ids,
                            regions_dict,
                        )
                        continue
                    else:
                        series_entry_data = self._write_regular_entry_projection(
                            series_entry_obj,
                            series_entry_data,
                            element_obj,
                            idx,
                            artifact_dir_name,
                            artifact_store,
                            regions_dict,
                        )
                    processed_image_series.append(series_entry_data)
                element_data["image_series"] = processed_image_series
                gui_elements_list.append(element_data)
        root_dict["gui_elements"] = gui_elements_list

        edges_list = []
        gm = self.canvas_controller.graph_manager
        if hasattr(gm, "get_all_edges"):
            try:
                for edge_obj in gm.get_all_edges().values():
                    if isinstance(edge_obj, Edge):
                        edges_list.append(edge_to_dict(edge_obj))
            except Exception:
                pass
        elif hasattr(gm, "edge_objects") and isinstance(gm.edge_objects, dict):
            for edge_obj in gm.edge_objects.values():
                if isinstance(edge_obj, Edge):
                    edges_list.append(edge_to_dict(edge_obj))
        root_dict["edges"] = edges_list

        manifest_rel_path = ""
        manifest_index_to_store: ManifestIndex | None = None
        if manifest.selections or manifest.cv_runs:
            manifest_path = artifact_store.write_manifest(
                "result_manifest",
                manifest,
            )
            manifest_rel_path = os.path.join(
                artifact_dir_name,
                "manifests",
                os.path.basename(manifest_path),
            ).replace("\\", "/")
            manifest_index_to_store = ManifestIndex(
                manifest=manifest,
                selections_by_id={
                    entry.selection_id: entry for entry in manifest.selections
                },
                runs_by_id={entry.run_id: entry for entry in manifest.cv_runs},
            )
            root_dict["cv_result_manifest_path"] = manifest_rel_path

        root_dict["regions"] = regions_dict
        root_dict["metadata"] = {"base_screenshot_path": base_screenshot_rel_path}
        timeline_selection = self._get_timeline_selection_snapshot()
        if timeline_selection is not None:
            root_dict["metadata"]["timeline_selection"] = snapshot_to_dict(
                timeline_selection
            )

        try:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(root_dict, f, indent=2, ensure_ascii=False)
            self._set_current_manifest_state(
                project_dir=base_dir,
                artifact_root_rel=artifact_dir_name,
                manifest_rel_path=manifest_rel_path,
                manifest_index=manifest_index_to_store,
            )
            logger.info(f"Annotations saved to {filepath}")
            return True
        except IOError as e:
            logger.error(f"Error saving annotations to {filepath}: {e}")
            return False
        except Exception as e:
            logger.error(f"An unexpected error occurred during saving: {e}")
            return False

    def _enrich_entry_from_manifest(
        self,
        project_dir: str,
        artifact_root_rel: str,
        manifest_index: ManifestIndex | None,
        entry: "ImageAnnotationEntry",
    ) -> None:
        run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
        if not run_id or manifest_index is None:
            return
        output_kind = str(getattr(entry, "output_kind", "") or "").strip()
        metadata = build_cv_metadata_from_manifest_run(
            project_dir=project_dir,
            artifact_root_rel=artifact_root_rel,
            manifest_index=manifest_index,
            run_id=run_id,
            fallback_output_kind=output_kind,
        )
        if not metadata:
            return
        try:
            setattr(entry, "cv_metadata", metadata)
        except Exception:
            pass

        primary_output_kind = str(
            metadata.get("primary_output_kind") or output_kind or ""
        ).strip()
        primary_output_path = str(metadata.get("primary_output_path") or "").strip()
        primary_output_ref = str(
            metadata.get("primary_output_artifact_ref") or ""
        ).strip()
        if primary_output_path:
            try:
                setattr(entry, "image_path", primary_output_path)
            except Exception:
                pass
        if primary_output_kind:
            try:
                setattr(entry, "output_kind", primary_output_kind)
            except Exception:
                pass
        if primary_output_ref:
            try:
                setattr(entry, "artifact_ref", primary_output_ref)
            except Exception:
                pass

        config_snapshot_ref = str(metadata.get("config_snapshot_ref") or "").strip()
        if config_snapshot_ref:
            try:
                setattr(
                    entry,
                    "cv_metadata_path",
                    build_project_artifact_rel_path(artifact_root_rel, config_snapshot_ref),
                )
            except Exception:
                pass

    def _merge_manifest_cv_entries(
        self,
        *,
        project_dir: str,
        artifact_root_rel: str,
        manifest_index: ManifestIndex | None,
        element_obj: "ScreenElement",
    ) -> None:
        if manifest_index is None or element_obj is None:
            return
        existing_series = list(getattr(element_obj, "image_series", []) or [])
        existing_run_ids = {
            str(getattr(entry, "cv_run_id", "") or "").strip()
            for entry in existing_series
            if str(getattr(entry, "cv_run_id", "") or "").strip()
        }
        projected_entries = build_cv_entry_projections_for_element(
            project_dir=project_dir,
            artifact_root_rel=artifact_root_rel,
            manifest_index=manifest_index,
            element_id=str(getattr(element_obj, "id", "") or ""),
        )
        for entry in projected_entries:
            run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
            if run_id and run_id in existing_run_ids:
                continue
            existing_series.append(entry)
            if run_id:
                existing_run_ids.add(run_id)
        try:
            existing_series.sort(key=lambda item: str(getattr(item, "timestamp", "") or ""))
        except Exception:
            pass
        try:
            setattr(element_obj, "image_series", existing_series)
        except Exception:
            pass

    def get_numeric_id_by_uuid(self, uuid_val: str) -> Optional[int]:
        """Возвращает числовой ID элемента по его UUID."""
        return self.uuid_to_numeric_id.get(uuid_val)

    def get_uuid_by_numeric_id(self, numeric_id: int) -> Optional[str]:
        """Возвращает UUID элемента по его числовому ID."""
        return self.numeric_id_to_uuid.get(numeric_id)

    def clear_internal_data(self):
        """Очищает внутренние словари данных DataManager."""
        self.elements_data.clear()
        self.uuid_to_numeric_id.clear()
        self.numeric_id_to_uuid.clear()
        logger.debug("Внутренние данные DataManager очищены.")

    def save_annotations(
        self, filepath: str, project_name: str = "Untitled Project"
    ) -> bool:
        return self._save_annotations_direct(filepath, project_name)

    def trigger_auto_save(self):
        """Triggers the auto-save process if configured."""
        if not self.auto_save_base_dir:
            # logger.debug("Auto-save directory not configured, skipping auto-save.") # Можно раскомментировать для отладки
            return

        if not self.canvas_controller or not hasattr(
            self.canvas_controller, "elements_map"
        ):
            logger.warning(
                "Canvas controller or elements_map not available, skipping auto-save."
            )
            return

        try:
            if self._autosave_running:
                return
            self._ensure_dir(self.auto_save_base_dir)
            autosave_filepath = os.path.join(
                self.auto_save_base_dir, AUTO_SAVE_FILENAME
            )
            logger.info(f"Attempting auto-save to {autosave_filepath}...")
            runnable = _AutoSaveRunnable(self, autosave_filepath)
            runnable.signals.finished.connect(self._on_autosave_finished)
            runnable.signals.error.connect(self._on_autosave_error)
            self._autosave_running = True
            QThreadPool.globalInstance().start(runnable)
        except Exception as e:
            logger.error(f"Exception during auto-save process: {e}", exc_info=True)

    def load_annotations(self, filepath: str) -> Tuple[bool, bool]:
        """Загружает аннотации из JSON-файла.

        Args:
            filepath: Путь к JSON-файлу.

        Returns:
            Кортеж (bool, bool), где первый элемент True, если данные элементов были загружены,
            а второй True, если данные связей были загружены (из явного ключа 'edges' или выведены из children_ids).
        """
        logger.info(f"Загрузка аннотаций из файла: {filepath}")
        elements_data_present_in_file = False
        edges_data_present_in_file = False
        json_id_to_uuid_map: Dict[str, str] = (
            {}
        )  # Карта для сопоставления ID из JSON с UUID

        # Очистка состояния перед загрузкой (GraphManager, Canvas, внутренние структуры)
        try:
            if self.canvas_controller and hasattr(
                self.canvas_controller, "clear_all_data"
            ):
                self.canvas_controller.clear_all_data()
            else:
                # Как минимум очистим внутренние структуры
                self.graph_manager.clear_all_data()
        except Exception as e:
            logger.error(f"Ошибка при очистке состояния перед загрузкой: {e}")
        # Очистим внутренние словари
        self.clear_internal_data()
        self._reset_current_manifest_state()

        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            logger.error(f"Файл не найден: {filepath}")
            return False, False
        except json.JSONDecodeError:
            logger.error(f"Ошибка декодирования JSON в файле: {filepath}")
            return False, False

        project_dir = os.path.dirname(filepath)
        artifact_root_rel = str(data.get("artifact_root") or "").strip()
        manifest_rel_path = str(data.get("cv_result_manifest_path") or "").strip()
        manifest_index: ManifestIndex | None = None
        if manifest_rel_path:
            try:
                manifest_index = load_result_manifest(project_dir, manifest_rel_path)
            except Exception as e:
                logger.error(f"Ошибка при загрузке CV result manifest: {e}")
        self._set_current_manifest_state(
            project_dir=project_dir,
            artifact_root_rel=artifact_root_rel,
            manifest_rel_path=manifest_rel_path,
            manifest_index=manifest_index,
        )

        # Загрузка метаданных (если есть)
        metadata = data.get("metadata", {})
        logger.debug(f"Загружены метаданные: {metadata}")
        regions_data_json = data.get("regions", {})

        # Попытка установить базовый скриншот из "context" или "metadata"
        context = data.get("context", {})
        base_screenshot_rel_path = context.get("base_screenshot_path") or metadata.get(
            "base_screenshot_path"
        )

        def _resolve_series_image_path(img_path: str) -> str:
            if not img_path:
                return img_path
            try:
                norm = os.path.normpath(img_path)
            except Exception:
                norm = img_path

            if os.path.isabs(norm) and os.path.exists(norm):
                return norm

            rel_candidate = None
            if not os.path.isabs(norm):
                rel_candidate = os.path.normpath(os.path.join(project_dir, norm))
                if os.path.exists(rel_candidate):
                    return rel_candidate

            return rel_candidate or norm

        try:
            if base_screenshot_rel_path:
                base_dir = os.path.dirname(filepath)
                base_screenshot_abs_path = os.path.join(
                    base_dir, base_screenshot_rel_path
                )
                pixmap = QPixmap()
                if os.path.exists(base_screenshot_abs_path) and pixmap.load(
                    base_screenshot_abs_path
                ):
                    if self.canvas_controller and hasattr(
                        self.canvas_controller, "set_base_image"
                    ):
                        self.canvas_controller.set_base_image(pixmap)
                        logger.info(
                            f"Установлен базовый скриншот: {base_screenshot_abs_path}"
                        )
                else:
                    logger.warning(
                        f"Базовый скриншот не найден или не загружен: {base_screenshot_abs_path}"
                    )
        except Exception as e:
            logger.error(f"Ошибка при установке базового скриншота: {e}")

        # Загрузка элементов GUI
        elements_data_json = data.get("gui_elements", [])
        if elements_data_json:
            elements_data_present_in_file = True
            logger.info(f"Найдено {len(elements_data_json)} элементов GUI в файле.")
            for element_data in elements_data_json:
                try:
                    # Преобразование bounding_box, если он в старом формате {x, y, width, height}
                    bbox_data = element_data.get("bounding_box", {})
                    x1 = bbox_data.get("x1", bbox_data.get("x"))
                    y1 = bbox_data.get("y1", bbox_data.get("y"))
                    width = bbox_data.get("width")
                    height = bbox_data.get("height")

                    if None in [x1, y1, width, height]:
                        logger.warning(
                            f"Пропущен элемент с неполными данными bounding_box: {element_data.get('id', 'N/A')}"
                        )
                        continue

                    x2 = x1 + width
                    y2 = y1 + height

                    element_type_str = element_data.get("element_type", "generic")
                    element_type = ElementType.from_string(element_type_str)

                    # Получаем или генерируем UUID
                    uuid_val = element_data.get("uuid_val", str(uuid.uuid4()))
                    json_element_id = element_data.get(
                        "id"
                    )  # ID из JSON, например "0", "1"
                    if json_element_id is not None:
                        json_id_to_uuid_map[json_element_id] = uuid_val
                    else:
                        logger.warning(
                            f"Элемент не имеет 'id' в JSON, uuid: {uuid_val}. Связи по children_ids могут быть не построены для него."
                        )

                    screen_element = ScreenElement(
                        x1=x1,
                        y1=y1,
                        x2=x2,
                        y2=y2,
                        id=json_element_id,  # Сохраняем исходный ID из JSON здесь, GraphManager назначит свой числовой
                        uuid_val=uuid_val,
                        display_id=element_data.get("display_id", json_element_id),
                        name=element_data.get("name", f"Элемент_{uuid_val[:4]}"),
                        element_type=element_type,
                        description_human=element_data.get("description_human", ""),
                        description_llm_prompt=element_data.get(
                            "description_llm_prompt", ""
                        ),
                        voice_annotation_text=element_data.get(
                            "voice_annotation_text", ""
                        ),
                        ocr_text=element_data.get("ocr_text", ""),
                        ocr_confidence=element_data.get("ocr_confidence", 0.0),
                        parent_id=element_data.get(
                            "parent_id"
                        ),  # Сохраняем, но для построения графа используем children_ids
                        children_ids=element_data.get("children_ids", []),
                        image_series=[
                            image_annotation_entry_from_dict(entry)
                            for entry in element_data.get("image_series", [])
                        ],
                        properties=element_data.get("properties", {}),
                    )
                    series = getattr(screen_element, "image_series", []) or []
                    for entry in series:
                        img_path = getattr(entry, "image_path", "") or ""
                        try:
                            resolved = _resolve_series_image_path(img_path)
                            setattr(entry, "image_path", resolved)
                        except Exception:
                            pass
                        try:
                            self._enrich_entry_from_manifest(
                                project_dir,
                                artifact_root_rel,
                                manifest_index,
                                entry,
                            )
                        except Exception:
                            pass
                    try:
                        self._merge_manifest_cv_entries(
                            project_dir=project_dir,
                            artifact_root_rel=artifact_root_rel,
                            manifest_index=manifest_index,
                            element_obj=screen_element,
                        )
                    except Exception:
                        pass
                    # Геометрические поля
                    gtype = element_data.get("geometry_type")
                    gdata = element_data.get("geometry_data")
                    if gtype:
                        setattr(screen_element, "geometry_type", gtype)
                    if gdata is not None:
                        setattr(screen_element, "geometry_data", gdata)
                    numeric_id = self.graph_manager.add_element(screen_element)
                    self.elements_data[uuid_val] = screen_element
                    self.uuid_to_numeric_id[uuid_val] = numeric_id
                    self.numeric_id_to_uuid[numeric_id] = uuid_val
                    logger.debug(
                        f"Добавлен элемент: ID={numeric_id}, UUID={uuid_val}, Name='{screen_element.name}'"
                    )

                except KeyError as e:
                    logger.error(
                        f"Отсутствует обязательное поле {e} в данных элемента: {element_data}"
                    )
                except Exception as e:
                    logger.error(
                        f"Ошибка при обработке элемента {element_data.get('id', 'N/A')}: {e}"
                    )
        else:
            logger.info("Данные элементов GUI отсутствуют в файле.")

        if elements_data_present_in_file and regions_data_json:
            try:
                from screen_selector.cv.segmentation.models import (
                    register_region_from_image_file_with_id,
                )

                for element in self.elements_data.values():
                    series = getattr(element, "image_series", []) or []
                    for entry in series:
                        rid = getattr(entry, "region_id", "")
                        if not rid:
                            continue
                        info = regions_data_json.get(rid, {})
                        rel_path = getattr(entry, "image_path", "") or info.get(
                            "image_path", ""
                        )
                        if not rel_path:
                            continue
                        if os.path.isabs(rel_path):
                            img_path = rel_path
                        else:
                            img_path = os.path.join(project_dir, rel_path)
                        kind = info.get("kind", "element_view")
                        register_region_from_image_file_with_id(
                            img_path, rid, kind=kind
                        )
            except Exception as e:
                logger.error(f"Ошибка при восстановлении реестра регионов: {e}")

        # Загрузка связей (явных)
        edges_data_json = data.get("edges", [])
        if edges_data_json:
            edges_data_present_in_file = True
            logger.info(f"Найдено {len(edges_data_json)} связей в файле.")
            for edge_data in edges_data_json:
                try:
                    edge_id = edge_data.get("id", str(uuid.uuid4()))
                    edge_type = EdgeType.from_string(
                        edge_data.get("edge_type", "generic_relationship")
                    )
                    description = edge_data.get("description", "")
                    properties = edge_data.get("properties", {})

                    if (
                        "source_element_uuid" in edge_data
                        and "target_element_uuid" in edge_data
                    ):
                        source_uuid = edge_data.get("source_element_uuid")
                        target_uuid = edge_data.get("target_element_uuid")
                        source_numeric_id = self.get_numeric_id_by_uuid(source_uuid)
                        target_numeric_id = self.get_numeric_id_by_uuid(target_uuid)

                        if (
                            source_numeric_id is not None
                            and target_numeric_id is not None
                        ):
                            self.graph_manager.add_edge(
                                source_id=str(source_numeric_id),
                                target_id=str(target_numeric_id),
                                edge_type=edge_type,
                                edge_id=edge_id,
                                description=description,
                                properties=properties,
                            )
                            logger.debug(
                                f"Добавлена явная связь (UUID): ID={edge_id}, SourceUUID={source_uuid} (NumericID={source_numeric_id}), TargetUUID={target_uuid} (NumericID={target_numeric_id}), Type={edge_type.value}"
                            )
                        else:
                            logger.warning(
                                f"Не удалось добавить связь ID={edge_id}, т.к. один из элементов (SourceUUID={source_uuid}, TargetUUID={target_uuid}) не найден по UUID."
                            )
                    elif (
                        "source_element_id" in edge_data
                        and "target_element_id" in edge_data
                    ):
                        source_id = str(edge_data.get("source_element_id"))
                        target_id = str(edge_data.get("target_element_id"))
                        if source_id and target_id:
                            self.graph_manager.add_edge(
                                source_id=source_id,
                                target_id=target_id,
                                edge_type=edge_type,
                                edge_id=edge_id,
                                description=description,
                                properties=properties,
                            )
                            logger.debug(
                                f"Добавлена явная связь (ID): ID={edge_id}, SourceID={source_id}, TargetID={target_id}, Type={edge_type.value}"
                            )
                        else:
                            logger.warning(
                                f"Не удалось добавить связь ID={edge_id}: отсутствуют корректные source_element_id/target_element_id."
                            )
                    else:
                        logger.warning(
                            "Неверный формат данных связи: отсутствуют ключи 'source_element_uuid'/'target_element_uuid' или 'source_element_id'/'target_element_id'."
                        )
                except KeyError as e:
                    logger.error(
                        f"Отсутствует обязательное поле {e} в данных связи: {edge_data}"
                    )
                except Exception as e:
                    logger.error(f"Ошибка при обработке связи: {e}")
        else:
            logger.info("Явные данные связей ('edges') отсутствуют в файле.")

        # Вывод иерархических связей из children_ids, если не было явных связей или в дополнение
        # (можно настроить логику, чтобы это происходило только если edges_data_json пуст)
        logger.info("Проверка children_ids для вывода иерархических связей...")
        hierarchical_edges_created_count = 0
        if elements_data_present_in_file:  # Только если были загружены элементы
            for parent_uuid_val, parent_element in self.elements_data.items():
                if parent_element.children_ids:
                    parent_numeric_id = self.get_numeric_id_by_uuid(parent_uuid_val)
                    if parent_numeric_id is None:
                        logger.warning(
                            f"Не найден numeric_id для родительского элемента UUID {parent_uuid_val} при создании иерархической связи."
                        )
                        continue

                    for child_json_id in parent_element.children_ids:
                        child_uuid = json_id_to_uuid_map.get(child_json_id)
                        if child_uuid:
                            child_numeric_id = self.get_numeric_id_by_uuid(child_uuid)
                            if child_numeric_id is not None:
                                edge_uuid = str(uuid.uuid4())
                                self.graph_manager.add_edge(
                                    source_id=parent_numeric_id,
                                    target_id=child_numeric_id,
                                    edge_type=EdgeType.HIERARCHY,
                                    edge_id=edge_uuid,
                                    description="Иерархическая связь (выведенная)",
                                    properties={},
                                )
                                logger.debug(
                                    f"Добавлена иерархическая связь: ID={edge_uuid}, ParentUUID={parent_uuid_val} (NumericID={parent_numeric_id}) -> ChildJSON_ID='{child_json_id}' (ChildUUID={child_uuid}, NumericID={child_numeric_id})"
                                )
                                hierarchical_edges_created_count += 1
                            else:
                                logger.warning(
                                    f"Не найден numeric_id для дочернего элемента UUID {child_uuid} (JSON ID: {child_json_id}) при создании иерархической связи от родителя UUID {parent_uuid_val}."
                                )
                        else:
                            logger.warning(
                                f"Не найден UUID для дочернего элемента с JSON ID: '{child_json_id}' при создании иерархической связи от родителя UUID {parent_uuid_val}."
                            )

        if hierarchical_edges_created_count > 0:
            edges_data_present_in_file = (
                True  # Устанавливаем флаг, если были созданы иерархические связи
            )
            logger.info(
                f"Создано {hierarchical_edges_created_count} иерархических связей на основе children_ids."
            )
        else:
            logger.info(
                "Иерархические связи на основе children_ids не созданы (либо children_ids пусты, либо элементы не найдены)."
            )

        # Синхронизация UI и кэша элементов после обновления GraphManager
        try:
            if self.canvas_controller and hasattr(
                self.canvas_controller, "refresh_elements_from_graph_manager"
            ):
                self.canvas_controller.refresh_elements_from_graph_manager()
        except Exception as e:
            logger.error(f"Ошибка при обновлении UI после загрузки: {e}")

        logger.info(
            f"Загрузка аннотаций завершена. Элементы загружены: {elements_data_present_in_file}. Связи загружены/созданы: {edges_data_present_in_file}."
        )
        self._apply_timeline_selection_metadata(metadata.get("timeline_selection"))
        return elements_data_present_in_file, edges_data_present_in_file

    def _get_capture_widget(self):
        main_window_logic = getattr(self.canvas_controller, "main_window_logic", None)
        if main_window_logic is None:
            return None
        return getattr(main_window_logic, "screen_capture_widget", None)

    def _get_timeline_selection_snapshot(self):
        capture_widget = self._get_capture_widget()
        getter = getattr(capture_widget, "get_timeline_selection_snapshot", None)
        if callable(getter):
            return getter()
        return None

    def _apply_timeline_selection_metadata(self, raw_snapshot: object) -> None:
        if raw_snapshot is None:
            return
        capture_widget = self._get_capture_widget()
        applier = getattr(capture_widget, "apply_timeline_selection_snapshot", None)
        if not callable(applier):
            return
        if isinstance(raw_snapshot, dict):
            applier(snapshot_from_mapping(raw_snapshot))
            return
        applier(raw_snapshot)

    def _on_autosave_finished(self, ok: bool, path: str):
        try:
            if ok:
                logger.info(f"Auto-save successful to {path}")
            else:
                logger.error(f"Auto-save failed for {path}")
        finally:
            self._autosave_running = False

    def _on_autosave_error(self, msg: str):
        try:
            logger.error(f"Auto-save error: {msg}")
        finally:
            self._autosave_running = False


class _AutoSaveSignals(QObject):
    finished = Signal(bool, str)
    error = Signal(str)


class _AutoSaveRunnable(QRunnable):
    def __init__(self, data_manager: DataManager, autosave_filepath: str):
        super().__init__()
        self.data_manager = data_manager
        self.autosave_filepath = autosave_filepath
        self.signals = _AutoSaveSignals()
        self.setAutoDelete(True)

    def run(self):
        try:
            ok = self.data_manager.save_annotations(
                self.autosave_filepath, project_name=AUTO_SAVE_PROJECT_NAME
            )
            self.signals.finished.emit(ok, self.autosave_filepath)
        except Exception as e:
            self.signals.error.emit(str(e))


