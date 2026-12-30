import copy
import os
import datetime
import logging
import hashlib
import json
import math
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from time import monotonic
from typing import Dict, Any, Mapping, Optional, Tuple
from screen_selector.selector.persistence.contracts import CanvasControllerLike
from PySide6.QtGui import (
    QImage,
)
from PySide6.QtCore import (
    QRect,
    QObject,
    QThreadPool,
    QCoreApplication,
    QT_TRANSLATE_NOOP,
)
from .autosave_receipt import AutosaveContent, AutosaveReceipt, autosave_content
from .autosave_worker import AutoSaveCompletion, AutoSaveResult, AutoSaveWorker
from .save_cancellation import AutosaveSuperseded
from .source_material_identity import IMAGE_IDENTITY_SCHEME, image_identity
from .project_load_contracts import PROJECT_PAYLOAD_SECTION_KEYS, ProjectLoadResult
from .project_load_transaction import load_project_transaction

# Import the models and serialization functions
from screen_selector.selector.domain.models import (
    ScreenElement,
)
from screen_selector.selector.domain.features import FeatureMatch, ImagePrimitiveFeature
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.persistence.serializers import (
    PROJECT_JSON_ROLE_CANONICAL,
    PROJECT_SCHEMA_URI,
    PROJECT_SCHEMA_VERSION,
    image_primitive_feature_to_dict,
)
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.feature_output_projection_builder import (
    FeatureOutputProjectionBuilder,
)
from screen_selector.selector.persistence.feature_artifact_writer import (
    FeatureArtifactWriter,
    qimage_from_source,
)
from screen_selector.selector.persistence.project_cv_store import (
    ElementCvResourcePurgeReport,
    ManifestIndex,
    get_artifact_storage,
    qimage_to_png_bytes,
    purge_cv_resources_for_element,
)
from screen_selector.selector.persistence.project_artifact_storage_preparer import (
    ProjectArtifactStoragePreparer,
)
from screen_selector.selector.persistence.project_domain_payload_builder import (
    ProjectDomainPayloadBuilder,
    write_feature_artifact_projection,
)
from screen_selector.selector.persistence.project_package_writer import (
    CanonicalSaveReceipt,
    ProjectPackageWriter,
)
from screen_selector.selector.persistence.tree_module_writer import follow_copied_modules
from screen_selector.selector.persistence.sequence_experiment_artifacts import (
    SEQUENCE_EXPERIMENT_PROJECT_FIELD,
    write_sequence_experiment_project_artifact,
)
from screen_selector.selector.persistence.named_graph_artifacts import (
    NAMED_GRAPH_LIBRARY_PROJECT_FIELD,
    write_named_graph_project_artifact,
)
from screen_selector.selector.persistence.quality_record_artifacts import (
    QualityRecordProjectBindingError,
    preserve_linked_quality_records,
)
from screen_selector.selector.persistence.temporal_tracking_review import (
    TemporalTrackingReviewPreservationError,
    preserve_temporal_tracking_review,
)
from screen_selector.selector.application.temporal_markup_service import (
    TEMPORAL_MARKUP_PROJECT_FIELD,
    build_temporal_markup_project_ref,
    read_temporal_markup_bytes,
)
from screen_selector.selector.persistence.source_image_context_writer import (
    SourceImageContextWriter,
    build_source_image_usage,
)
from screen_selector.selector.persistence.source_publication import (
    SourcePublication, SourcePublicationError,
)
from screen_selector.selector.settings_access import (
    png_compression_level_to_qt_quality,
    selector_file_settings_for_canvas_controller,
)
from screen_selector.cv.timeline.selection.persistence import (
    snapshot_from_mapping,
    snapshot_to_dict,
)
from screen_selector.capture.domain.project_timeline_state import (
    ProjectTimelineStateError,
    normalize_project_timeline_state,
    prepare_project_timeline_state,
    write_project_timeline_state,
)
from screen_selector.capture.domain.frame_bound_image_series_index import (
    FrameBoundImageSeriesIndexError,
)
from screen_selector.selector.application.undo.artifact_project_commands import (
    FileSetProjectCommand,
    record_applied_file_set,
)
from screen_selector.selector.application.undo.canvas_project_state import (
    capture_canvas_project_state,
    restore_canvas_project_state,
)

# Logger setup for this module
logger = logging.getLogger(__name__)

_TEMPORAL_MARKUP_PAYLOAD_UNSET = object()


@dataclass(frozen=True)
class FeatureAssetRefreshResult:
    ok: bool
    feature_id: str = ""
    source_image_hash: str = ""
    artifact_refs: tuple[str, ...] = field(default_factory=tuple)
    report: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def __bool__(self) -> bool:
        return bool(self.ok)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "feature_id": str(self.feature_id or ""),
            "source_image_hash": str(self.source_image_hash or ""),
            "artifact_refs": list(self.artifact_refs),
            "report": dict(self.report or {}),
            "error": str(self.error or ""),
        }


@dataclass(frozen=True)
class SourceImageSnapshotRefreshResult:
    ok: bool
    source_image_hash: str = ""
    source_images: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    report: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def __bool__(self) -> bool:
        return bool(self.ok)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "source_image_hash": str(self.source_image_hash or ""),
            "source_images": [dict(item) for item in self.source_images],
            "report": dict(self.report or {}),
            "error": str(self.error or ""),
        }


AUTO_SAVE_FILENAME = "autosave_session.json"
AUTO_SAVE_PROJECT_NAME = "AutoSave Session"

def _project_payload_sections(payload: Dict[str, Any] | None) -> Dict[str, Any]:
    source = dict(payload or {})
    return {
        key: source.get(key, [])
        for key in PROJECT_PAYLOAD_SECTION_KEYS
        if key in source
    }


class DataManager:
    def __init__(
        self,
        canvas_controller: CanvasControllerLike,
        auto_save_base_dir: Optional[str] = None,
    ):
        self.canvas_controller = (
            canvas_controller  # Kept for access to canvas, if needed
        )
        self.graph_manager = (
            canvas_controller.graph_manager
        )  # Get graph_manager from canvas_controller
        self.auto_save_base_dir = auto_save_base_dir
        self._autosave_running = False
        self._autosave_completion = None
        self._autosave_closed = False
        self._focus_autosave_schedule = None
        self._autosave_started_at = None
        self._last_autosave_seconds = 0.0
        # When the recovery copy of the open document was written; None without one.
        self.last_autosave_at: datetime.datetime | None = None
        self._autosave_transaction_depth = 0
        self._autosave_transaction_pending = False
        self._autosave_rerun_requested = False
        self._autosave_generation = 0
        self._autosave_superseded_before = 0
        # Content digest of the background save in progress: None when idle,
        # empty while it is not known.
        self._autosave_writing: str | None = None
        self._autosave_receipt: AutosaveReceipt | None = None
        self._save_lock = RLock()
        self._project_load_active = False
        self._project_load_applying = False
        self._project_load_quarantine = ""
        self.current_load_result: ProjectLoadResult | None = None

        # DataManager's own data stores
        self.elements_data: Dict[str, ScreenElement] = {}
        self.features_data: Dict[str, ImagePrimitiveFeature] = {}
        self.feature_matches_data: Dict[str, FeatureMatch] = {}
        self.uuid_to_numeric_id: Dict[str, int] = {}
        self.numeric_id_to_uuid: Dict[int, str] = {}
        self.current_project_dir: str = ""
        self.current_project_id: str = str(uuid.uuid4())
        self.current_artifact_root_rel: str = ""
        self.current_cv_result_manifest_path: str = ""
        self.current_manifest_index: ManifestIndex | None = None
        self.current_save_profile_payload: Dict[str, Any] = {}
        self.current_platform_target: Dict[str, Any] = {}
        from screen_selector.selector.application.cv_delivery_state import CVDeliveryState

        self.cv_delivery_state = CVDeliveryState()
        self.current_capture_context: Dict[str, Any] = {}
        self.current_load_report: Dict[str, Any] = {}
        self.current_save_diagnostics: Dict[str, Any] = {}
        self.current_project_payload_snapshot: Dict[str, Any] = {}
        self.current_sequence_experiment_library_state: Dict[str, Any] = {
            "payload": {},
            "artifact_ref": "",
            "content_hash": "",
            "error": "",
        }
        self.current_named_graph_artifact_library_state: Dict[str, Any] = {
            "payload": {},
            "artifact_ref": "",
            "content_hash": "",
            "error": "",
        }
        self._clear_current_cv_variant_library_state()

        if self.auto_save_base_dir:
            logger.info(f"Auto-save directory set to: {self.auto_save_base_dir}")
        else:
            # Snapshot serializers intentionally use a short-lived DataManager
            # without an autosave destination.  A missing directory is only an
            # error when an autosave operation is actually requested.
            logger.debug("DataManager created without an auto-save directory.")

    @property
    def project_load_blocked(self) -> bool:
        return self._project_load_applying or bool(self._project_load_quarantine)

    def require_project_mutation_allowed(self) -> None:
        if self._project_load_quarantine:
            raise RuntimeError("project_load_quarantined")
        if self._project_load_applying:
            raise RuntimeError("project_load_applying")

    def record_project_load_projection_warning(self, kind: str, error_type: str) -> None:
        result = self.current_load_result
        if not (self._project_load_active and result is not None and result.committed):
            return
        report = result.report
        report["warnings"].append({"message": "project_load_projection_failed",
                                   "projection": str(kind), "error_type": str(error_type)})
        report["warnings_count"] = len(report["warnings"])
        report["status"] = "partial"

    def _ensure_dir(self, dir_path: str):
        if dir_path and not os.path.exists(dir_path):
            try:
                os.makedirs(dir_path)
                logger.info(f"Created directory: {dir_path}")
            except OSError as e:
                logger.error(f"Error creating directory {dir_path}: {e}")

    def _reset_current_manifest_state(self) -> None:
        self.current_project_dir = ""
        self.current_project_id = str(uuid.uuid4())
        self.current_artifact_root_rel = ""
        self.current_cv_result_manifest_path = ""
        self.current_manifest_index = None
        self.current_project_payload_snapshot = {}
        self.current_platform_target = {}
        self.cv_delivery_state.reset()
        self._clear_current_sequence_experiment_library_state()
        self._clear_current_named_graph_artifact_library_state()

        self._clear_current_cv_variant_library_state()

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

    def set_current_save_profile_payload(self, payload: Dict[str, Any] | None) -> None:
        self.current_save_profile_payload = dict(payload or {})

    def get_current_cv_delivery_profile(self) -> Dict[str, Any]:
        return self.cv_delivery_state.profile.to_dict()

    def set_current_cv_delivery_profile(self, payload: Mapping[str, Any]) -> None:
        self.cv_delivery_state.restore(dict(payload))

    def get_current_save_profile_payload(self) -> Dict[str, Any]:
        return dict(self.current_save_profile_payload or {})

    def _clear_current_sequence_experiment_library_state(self) -> None:
        self.current_sequence_experiment_library_state = {
            "payload": {},
            "artifact_ref": "",
            "content_hash": "",
            "error": "",
        }

    def set_current_sequence_experiment_library_state(
        self,
        *,
        payload: Mapping[str, Any] | None = None,
        artifact_ref: str = "",
        content_hash: str = "",
        error: str = "",
    ) -> None:
        """Accept the validated project-owned Sequence artifact projection."""

        self.current_sequence_experiment_library_state = {
            "payload": copy.deepcopy(dict(payload or {})),
            "artifact_ref": str(artifact_ref or "").strip(),
            "content_hash": str(content_hash or "").strip(),
            "error": str(error or "").strip(),
        }

    def get_current_sequence_experiment_library_state(
        self,
    ) -> Dict[str, Any]:
        return copy.deepcopy(dict(self.current_sequence_experiment_library_state or {}))

    def _clear_current_named_graph_artifact_library_state(self) -> None:
        self.current_named_graph_artifact_library_state = {
            "payload": {},
            "artifact_ref": "",
            "content_hash": "",
            "error": "",
        }

    def set_current_named_graph_artifact_library_state(
        self,
        *,
        payload: Mapping[str, Any] | None = None,
        artifact_ref: str = "",
        content_hash: str = "",
        error: str = "",
    ) -> None:
        """Accept the validated project-owned named graph projection."""

        self.current_named_graph_artifact_library_state = {
            "payload": copy.deepcopy(dict(payload or {})),
            "artifact_ref": str(artifact_ref or "").strip(),
            "content_hash": str(content_hash or "").strip(),
            "error": str(error or "").strip(),
        }

    def get_current_named_graph_artifact_library_state(
        self,
    ) -> Dict[str, Any]:
        return copy.deepcopy(
            dict(self.current_named_graph_artifact_library_state or {})
        )

    def _clear_current_cv_variant_library_state(self) -> None:
        self.current_cv_variant_library_state = {
            "payload": {}, "artifact_ref": "", "content_hash": "", "error": ""
        }

    def set_current_cv_variant_library_state(
        self, *, payload: Mapping[str, Any] | None = None,
        artifact_ref: str = "", content_hash: str = "", error: str = "",
    ) -> None:
        self.current_cv_variant_library_state = {
            "payload": copy.deepcopy(dict(payload or {})),
            "artifact_ref": str(artifact_ref),
            "content_hash": str(content_hash),
            "error": str(error),
        }

    def get_current_cv_variant_library_state(self) -> Dict[str, Any]:
        return copy.deepcopy(self.current_cv_variant_library_state)

    def purge_element_cv_resources(
        self,
        element_id: str,
    ) -> ElementCvResourcePurgeReport:
        """Cascade-delete persisted CV resources owned by a canvas element."""
        from .image_asset_inventory import retained_project_image_refs

        try:
            protected_refs = retained_project_image_refs(
                snapshot=self.get_current_project_payload_snapshot(),
                elements=getattr(self.canvas_controller, "elements_map", {}) or {},
                features=getattr(self.canvas_controller, "features_map", {}) or {},
                deleted_element_id=str(element_id or ""),
                project_dir=str(self.current_project_dir or ""),
                artifact_root_rel=str(self.current_artifact_root_rel or ""),
            )
        except (ValueError, OSError) as exc:
            logger.error("Could not validate retained project image references: %s", exc)
            return ElementCvResourcePurgeReport(
                element_id=str(element_id or ""),
                errors=(f"retained_image_validation_failed: {exc}",),
            )
        updated_index, report = purge_cv_resources_for_element(
            project_dir=str(self.current_project_dir or ""),
            artifact_root_rel=str(self.current_artifact_root_rel or ""),
            manifest_index=self.current_manifest_index,
            element_id=str(element_id or ""),
            retained_artifact_refs=tuple(protected_refs),
        )
        if updated_index is not None:
            self.current_manifest_index = updated_index
        if report.success:
            logger.info(
                "Purged CV resources for element id=%s runs=%s selections=%s paths=%s",
                element_id,
                len(report.run_ids),
                len(report.selection_ids),
                len(report.deleted_paths),
            )
        else:
            logger.error(
                "Failed to fully purge CV resources for element id=%s errors=%s",
                element_id,
                list(report.errors),
            )
        return report

    def get_current_project_payload_snapshot(self) -> Dict[str, Any]:
        return dict(self.current_project_payload_snapshot or {})

    def set_current_capture_context(
        self, payload: Dict[str, Any] | None, *, sync_canvas: bool = True
    ) -> None:
        self.current_capture_context = dict(payload or {})
        if not sync_canvas:
            return
        try:
            setter = getattr(
                self.canvas_controller,
                "set_image_context_from_capture_context",
                None,
            )
            if callable(setter):
                setter(self.current_capture_context)
        except Exception:
            logger.debug("Failed to sync canvas image context", exc_info=True)

    def get_current_capture_context(self) -> Dict[str, Any]:
        return dict(self.current_capture_context or {})

    def get_current_load_report(self) -> Dict[str, Any]:
        return dict(self.current_load_report or {})

    def get_current_save_diagnostics(self) -> Dict[str, Any]:
        return dict(self.current_save_diagnostics or {})

    @staticmethod
    def build_coordinate_contract(
        capture_context: Dict[str, Any] | None,
    ) -> Dict[str, Any]:
        return CanvasImageContext.from_capture_context(
            capture_context,
        ).coordinate_contract()

    @staticmethod
    def _project_capture_context_payload(
        capture_context: Dict[str, Any] | None,
    ) -> Dict[str, Any]:
        payload = dict(capture_context or {})
        payload.pop("source_images", None)
        payload.pop("source_images_write_report", None)
        return payload

    def _current_feature_output_profile(self) -> Dict[str, Any]:
        payload = dict(self.current_save_profile_payload or {})
        return dict(payload.get("feature_output_profile") or {})

    def build_feature_output_projection(
        self,
        output_profile: Dict[str, Any] | None = None,
        capture_context: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """Build an explicit export view for primitive features.

        The returned payload is a projection for code generation and external tools.
        It is not the canonical project representation and is not written as a
        separate file by DataManager.
        """
        return FeatureOutputProjectionBuilder(
            canvas_controller=self.canvas_controller,
        ).build(
            output_profile=(
                dict(output_profile)
                if output_profile is not None
                else self._current_feature_output_profile()
            ),
            capture_context=(
                dict(capture_context)
                if capture_context is not None
                else self.get_current_capture_context()
            ),
        )

    def build_feature_output_projection_for_feature(
        self,
        feature_obj: ImagePrimitiveFeature | None,
        output_profile: Dict[str, Any] | None = None,
        capture_context: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        if not isinstance(feature_obj, ImagePrimitiveFeature):
            return {}
        context = (
            dict(capture_context)
            if capture_context is not None
            else self.get_current_capture_context()
        )
        return FeatureOutputProjectionBuilder.build_for_feature(
            feature_obj,
            output_profile=(
                dict(output_profile)
                if output_profile is not None
                else self._current_feature_output_profile()
            ),
            capture_context=context,
            source_payload=(
                FeatureOutputProjectionBuilder.feature_source_from_capture_context(
                    context
                )
            ),
        )

    def _get_project_artifact_storage(self, filepath: str) -> Tuple[str, str]:
        """The folder that holds the materials of a saved project now."""
        return get_artifact_storage(filepath)

    def _source_snapshot_history_boundary(
        self,
        artifact_root: str | Path,
        artifact_store: ArtifactStore,
        existing_snapshots: list[dict[str, Any]],
    ):
        """Capture source-artifact files and runtime context for one repair."""

        canvas = self.canvas_controller
        window = getattr(canvas, "main_window_logic", None)
        service = getattr(window, "project_undo_service", None)
        if service is None:
            return None
        root = Path(artifact_root).resolve()
        paths: set[Path] = set()

        def add_path(candidate: object) -> None:
            if not candidate:
                return
            try:
                path = Path(str(candidate)).resolve()
                path.relative_to(root)
            except (TypeError, ValueError, OSError):
                return
            paths.add(path)

        for snapshot in list(existing_snapshots or []):
            add_path(snapshot.get("source_path"))
            payload = dict(snapshot.get("payload") or {})
            for key in ("artifact_ref", "ref", "path"):
                value = payload.get(key)
                if value:
                    try:
                        add_path(artifact_store.resolve_ref(str(value)))
                    except (TypeError, ValueError, OSError):
                        pass
        context = self.get_current_capture_context()
        for key in ("base_screenshot_path", "source_image_ref"):
            value = context.get(key)
            if value:
                try:
                    add_path(artifact_store.resolve_ref(str(value)))
                except (TypeError, ValueError, OSError):
                    pass

        before_files = {path: path.read_bytes() for path in paths if path.is_file()}
        return {
            "service": service,
            "root": root,
            "artifact_store": artifact_store,
            "paths": paths,
            "before_files": before_files,
            "before_state": {
                "canvas": capture_canvas_project_state(canvas),
                "capture_context": copy.deepcopy(context),
                "project_dir": str(self.current_project_dir or ""),
                "artifact_root_rel": str(self.current_artifact_root_rel or ""),
            },
        }

    def _source_snapshot_files(
        self,
        boundary,
        report: Mapping[str, Any] | None = None,
    ) -> dict[Path, bytes | None]:
        if not boundary:
            return {}
        paths = set(boundary.get("paths") or set())
        store = boundary.get("artifact_store")
        for item in list(dict(report or {}).get("artifacts_written") or []):
            if not isinstance(item, dict):
                continue
            ref = str(item.get("artifact_ref") or item.get("ref") or "").strip()
            if ref and store is not None:
                try:
                    paths.add(store.resolve_ref(ref).resolve())
                except (TypeError, ValueError, OSError):
                    pass
        root = Path(boundary["root"]).resolve()
        current: dict[Path, bytes | None] = {}
        for path in paths:
            try:
                path = Path(path).resolve()
                path.relative_to(root)
            except (TypeError, ValueError, OSError):
                continue
            current[path] = path.read_bytes() if path.is_file() else None
        return current

    def _restore_source_snapshot_history_boundary(self, boundary, state) -> None:
        if not boundary:
            return
        current = self._source_snapshot_files(boundary, boundary.get("after_report"))
        target = dict(boundary.get("before_files") or {})
        for path in current:
            target.setdefault(path, None)
        FileSetProjectCommand._restore_files(target)
        self._restore_source_snapshot_state(state)

    def _restore_source_snapshot_state(self, state) -> None:
        payload = dict(state or {})
        self.set_current_capture_context(payload.get("capture_context"))
        self.current_project_dir = str(payload.get("project_dir") or "")
        self.current_artifact_root_rel = str(payload.get("artifact_root_rel") or "")
        restore_canvas_project_state(self.canvas_controller, payload.get("canvas"))

    def _record_source_snapshot_history_boundary(
        self,
        boundary,
        after_report: Mapping[str, Any] | None,
        after_state: dict[str, Any],
    ) -> None:
        if not boundary:
            return
        boundary["after_report"] = dict(after_report or {})
        after_files = self._source_snapshot_files(boundary, after_report)
        before_files = dict(boundary.get("before_files") or {})
        changed_before: dict[Path, bytes | None] = {}
        changed_after: dict[Path, bytes | None] = {}
        for path in set(before_files) | set(after_files):
            before = before_files.get(path)
            after = after_files.get(path)
            if before != after:
                changed_before[path] = before
                changed_after[path] = after
        if not changed_before:
            try:
                state_unchanged = bool(boundary["before_state"] == after_state)
            except (TypeError, ValueError):
                state_unchanged = repr(boundary["before_state"]) == repr(after_state)
            if state_unchanged:
                return
        result = record_applied_file_set(
            boundary["service"],
            changed_before,
            changed_after,
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Восстановить исходные изображения"),
            restore_state=self._restore_source_snapshot_state,
            before_state=boundary["before_state"],
            after_state=after_state,
        )
        if result is not None and not result.ok:
            self._restore_source_snapshot_history_boundary(
                boundary,
                boundary["before_state"],
            )
            raise RuntimeError(result.message or "source image history command failed")

    def refresh_source_image_snapshots(
        self,
        filepath: str | None = None,
    ) -> SourceImageSnapshotRefreshResult:
        """Rewrite source image snapshots in the active artifact store.

        This is an explicit repair operation for project source-image artifacts.
        It updates the in-memory capture context so subsequent feature asset repair
        uses the repaired source metadata, but it does not rewrite the canonical
        project JSON until the normal save flow is executed.
        """
        project_path = str(
            filepath
            or getattr(self.canvas_controller, "current_project_file_path", "")
            or ""
        ).strip()
        if not project_path:
            return SourceImageSnapshotRefreshResult(
                ok=False,
                error="project_path_missing",
                report={
                    "status": "failed",
                    "errors": [{"message": "project_path_missing"}],
                    "warnings": [],
                    "artifacts_written": [],
                },
            )

        try:
            project_dir = os.path.dirname(project_path)
            artifact_dir_name, artifact_dir_path = self._get_project_artifact_storage(
                project_path
            )
            Path(artifact_dir_path).mkdir(parents=True, exist_ok=True)
            artifact_store = ArtifactStore(artifact_dir_path)
            base_image = self._qimage_from_source(
                getattr(self.canvas_controller.canvas_view, "base_pixmap", None)
            )
            existing_capture_context = self.get_current_capture_context()
            source_project_dir = (
                str(self.current_project_dir or "").strip() or project_dir
            )
            source_artifact_root_rel = (
                str(self.current_artifact_root_rel or "").strip() or artifact_dir_name
            )
            existing_source_snapshots = (
                SourceImageContextWriter.snapshot_existing_source_images(
                    existing_capture_context,
                    source_project_dir=source_project_dir,
                    source_artifact_root_rel=source_artifact_root_rel,
                )
            )
            history_boundary = self._source_snapshot_history_boundary(
                artifact_dir_path,
                artifact_store,
                existing_source_snapshots,
            )
            source_image_result = SourceImageContextWriter(
                canvas_controller=self.canvas_controller,
                artifact_dir_name=artifact_dir_name,
                artifact_store=artifact_store,
                settings_context="DataManager.source_image_snapshot_repair",
                producer="data_manager.source_image.repair",
            ).write(
                base_image=base_image,
                existing_source_snapshots=existing_source_snapshots,
                used_by=build_source_image_usage(self.canvas_controller,
                    source_publication=SourcePublication.capture(
                        self.canvas_controller, base_image, image_digest="")),
            )
            source_images = tuple(
                dict(item)
                for item in list(source_image_result.source_images or [])
                if isinstance(item, dict)
            )
            report = dict(source_image_result.write_report or {})
            ok = bool(source_images)
            error = ""
            if not ok:
                issue = self._first_write_report_issue(report)
                error = str(
                    issue.get("message")
                    or issue.get("kind")
                    or "source_image_snapshot_refresh_failed"
                )
            if ok:
                capture_context = self.build_capture_context(
                    base_image=base_image,
                    base_screenshot_rel_path=source_image_result.base_screenshot_rel_path,
                )
                primary_source = dict(source_images[0])
                capture_context["primary_source_image_id"] = str(
                    primary_source.get("id") or ""
                )
                capture_context["source_image_ref"] = str(
                    primary_source.get("path")
                    or source_image_result.base_screenshot_rel_path
                    or ""
                )
                capture_context["raw_size_px"] = dict(
                    primary_source.get("size_px")
                    or capture_context.get("raw_size_px")
                    or {}
                )
                capture_context["source_images"] = [
                    dict(item) for item in source_images
                ]
                if source_image_result.source_image_hash:
                    capture_context["source_image_hash"] = (
                        source_image_result.source_image_hash
                    )
                    capture_context["source_screenshot_id"] = (
                        f"shot_{source_image_result.source_image_hash[:12]}"
                    )
                self.set_current_capture_context(capture_context)
                self.current_project_dir = project_dir
                self.current_artifact_root_rel = artifact_dir_name
                self._record_source_snapshot_history_boundary(
                    history_boundary,
                    report,
                    {
                        "canvas": capture_canvas_project_state(self.canvas_controller),
                        "capture_context": copy.deepcopy(capture_context),
                        "project_dir": project_dir,
                        "artifact_root_rel": artifact_dir_name,
                    },
                )
            elif history_boundary:
                history_boundary["after_report"] = report
                self._restore_source_snapshot_history_boundary(
                    history_boundary,
                    history_boundary["before_state"],
                )
            logger.info(
                "Source image snapshot refresh result ok=%s count=%s error=%s",
                ok,
                len(source_images),
                error,
            )
            return SourceImageSnapshotRefreshResult(
                ok=ok,
                source_image_hash=source_image_result.source_image_hash,
                source_images=source_images,
                report=report,
                error=error,
            )
        except Exception as e:
            try:
                boundary = locals().get("history_boundary")
                if boundary:
                    self._restore_source_snapshot_history_boundary(
                        boundary,
                        boundary["before_state"],
                    )
            except Exception:
                logger.exception("Failed to roll back source image repair")
            logger.error(
                "Error refreshing source image snapshots: %s", e, exc_info=True
            )
            return SourceImageSnapshotRefreshResult(
                ok=False,
                error=str(e) or "source_image_snapshot_refresh_exception",
                report={
                    "status": "failed",
                    "errors": [
                        {
                            "message": "source_image_snapshot_refresh_exception",
                            "error": str(e),
                        }
                    ],
                    "warnings": [],
                    "artifacts_written": [],
                },
            )

    @staticmethod
    def _first_write_report_issue(report: Mapping[str, Any] | None) -> dict[str, Any]:
        payload = dict(report or {})
        for key in ("errors", "warnings"):
            for item in list(payload.get(key) or []):
                if isinstance(item, dict):
                    return item
        return {}

    @staticmethod
    def _sha256_bytes(payload: bytes) -> str:
        return hashlib.sha256(bytes(payload or b"")).hexdigest()

    @staticmethod
    def _rect_payload(rect) -> Dict[str, int] | None:
        if rect is None:
            return None
        try:
            return {
                "x": int(rect.x()),
                "y": int(rect.y()),
                "w": int(rect.width()),
                "h": int(rect.height()),
            }
        except Exception:
            return None

    @staticmethod
    def _capture_context_matches_source_image(
        context: Mapping[str, Any] | None,
        *,
        source_image_hash: str,
    ) -> bool:
        payload = dict(context or {}) if isinstance(context, Mapping) else {}
        if not payload:
            return False
        expected_hash = str(
            payload.get("source_image_hash") or payload.get("source_image_sha256") or ""
        ).strip()
        actual_hash = str(source_image_hash or "").strip()
        return bool(expected_hash and actual_hash and expected_hash == actual_hash)

    def build_capture_context(
        self,
        *,
        base_image: QImage | None = None,
        base_screenshot_rel_path: str = "",
        prepared_image_digest: str | None = None,
        capture_metadata: Mapping[str, Any] | None = None,
        source_publication: SourcePublication | None = None,
    ) -> Dict[str, Any]:
        if source_publication is not None:
            source_publication.check_current(self.canvas_controller)
            source_publication.check_saved_image(base_image)
            bound_context = source_publication.bound_capture_context()
            if bound_context is not None:
                # Coordinates/provenance belong to the captured source/frame,
                # even when the live Capture widget now displays another one.
                bound_context["source_image_ref"] = str(base_screenshot_rel_path or "")
                bound_context["timestamp"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                return bound_context
        image = (
            base_image
            if base_image is not None
            else self._qimage_from_source(
                getattr(self.canvas_controller.canvas_view, "base_pixmap", None)
            )
        )
        raw_width = (
            int(image.width()) if image is not None and not image.isNull() else 0
        )
        raw_height = (
            int(image.height()) if image is not None and not image.isNull() else 0
        )

        screen = None
        try:
            screen = self.canvas_controller.canvas_view.screen()
        except Exception:
            screen = None

        logical_screen_rect = self._rect_payload(screen.geometry()) if screen else None
        try:
            dpr = float(screen.devicePixelRatio()) if screen else 1.0
        except Exception:
            dpr = 1.0
        if dpr <= 0:
            dpr = 1.0

        screen_physical_rect = None
        if logical_screen_rect is not None:
            screen_physical_rect = {
                "x": int(round(logical_screen_rect["x"] * dpr)),
                "y": int(round(logical_screen_rect["y"] * dpr)),
                "w": int(round(logical_screen_rect["w"] * dpr)),
                "h": int(round(logical_screen_rect["h"] * dpr)),
            }

        capture_region = None
        capture_widget = self._get_capture_widget()
        try:
            controller = getattr(capture_widget, "controller", None)
            recording_controller = getattr(controller, "recording_controller", None)
            capture_region = getattr(recording_controller, "_capture_region", None)
        except Exception:
            capture_region = None

        capture_region_payload = self._rect_payload(capture_region)
        # A live preview supplies the digest computed from its detached image by
        # CapturePreviewPreparer. Never hash the newer timeline frame here.
        source_image_hash = prepared_image_digest or ""
        if prepared_image_digest is None and image is not None and not image.isNull():
            try:
                source_image_hash = image_identity(image)
            except Exception:
                source_image_hash = ""

        existing_context = dict(self.current_capture_context or {})
        capture_hint = (
            dict(capture_metadata)
            if capture_metadata is not None
            else self._capture_context_hint_for_image(
                capture_widget, source_image_hash=source_image_hash
            )
        )
        existing_context_matches_source = self._capture_context_matches_source_image(
            existing_context,
            source_image_hash=source_image_hash,
        )
        if not existing_context_matches_source:
            # Saved PNG bytes can have a different compression/hash from the
            # in-memory encoding. The published source still identifies these
            # exact pixels and their coordinates; another image must not inherit
            # that context just because it has the same dimensions.
            source = getattr(self.canvas_controller, "image_source", None)
            existing_context_matches_source = bool(
                source is not None
                and source.context.source_image_sha256
                and source.context.source_image_sha256
                == existing_context.get("source_image_hash")
                and image is not None
                and source.image == image.convertToFormat(source.image.format())
            )
        frame_dpr = capture_hint.get("device_pixel_ratio")
        if frame_dpr is None and existing_context_matches_source:
            frame_dpr = existing_context.get("device_pixel_ratio")
        if (isinstance(frame_dpr, (int, float)) and not isinstance(frame_dpr, bool)
                and math.isfinite(frame_dpr) and frame_dpr > 0):
            dpr = float(frame_dpr)
        hint_origin = capture_hint.get("capture_origin")
        existing_origin = (
            existing_context.get("capture_origin")
            if existing_context_matches_source
            else None
        )
        if isinstance(hint_origin, Mapping):
            capture_origin = {
                "x": int(hint_origin.get("x", 0) or 0),
                "y": int(hint_origin.get("y", 0) or 0),
            }
        elif isinstance(existing_origin, Mapping):
            capture_origin = {
                "x": int(existing_origin.get("x", 0) or 0),
                "y": int(existing_origin.get("y", 0) or 0),
            }
        elif capture_region_payload is not None:
            capture_origin = {
                "x": int(round(capture_region_payload["x"] * dpr)),
                "y": int(round(capture_region_payload["y"] * dpr)),
            }
        elif screen_physical_rect is not None:
            capture_origin = {
                "x": int(screen_physical_rect["x"]),
                "y": int(screen_physical_rect["y"]),
            }
        else:
            capture_origin = {"x": 0, "y": 0}

        source_settings = None
        try:
            source_settings = getattr(
                getattr(getattr(capture_widget, "controller", None), "model", None),
                "capture_settings",
                None,
            )
        except Exception:
            source_settings = None

        logical_window_rect = capture_hint.get(
            "logical_window_rect"
        ) or (existing_context.get("logical_window_rect") if existing_context_matches_source else None)
        window_client_logical_rect = capture_hint.get(
            "window_client_logical_rect"
        ) or (existing_context.get("window_client_logical_rect") if existing_context_matches_source else None)

        payload = {
            "source_screenshot_id": (
                f"shot_{source_image_hash[:12]}" if source_image_hash else ""
            ),
            "source_image_ref": str(base_screenshot_rel_path or ""),
            "source_image_hash": source_image_hash,
            "raw_size_px": {"w": raw_width, "h": raw_height},
            "device_pixel_ratio": dpr,
            "display_scale_factor": dpr,
            "coordinate_origin": "top_left",
            "capture_origin": capture_origin,
            "capture_region_logical": capture_region_payload,
            "logical_window_rect": logical_window_rect,
            "window_client_logical_rect": window_client_logical_rect,
            "screen_logical_rect": logical_screen_rect,
            "screen_physical_rect_px": screen_physical_rect,
            "monitor_id": str(screen.name() if screen else ""),
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        # These declarations belong to the whole project, including features
        # from other frames. A preview replaces the displayed image context,
        # but must not discard its saved source material registry.
        if "source_images" in existing_context:
            payload["source_images"] = list(existing_context["source_images"])
        for key in (
            "capture_provenance",
            "capture_scope_mode",
            "capture_target",
            "live_source",
            "capture_timeline_placement",
        ):
            value = capture_hint.get(key)
            if not value and existing_context_matches_source:
                value = existing_context.get(key)
            if value:
                payload[key] = dict(value) if isinstance(value, Mapping) else value
        if image is None or image.isNull():
            payload["source_mode"] = "geometry_only"
        if source_settings is not None:
            try:
                payload["capture_source_type"] = str(
                    source_settings.source_settings.source_type or ""
                )
            except Exception:
                pass
        return payload

    def _capture_context_hint_for_image(
        self,
        capture_widget,
        *,
        source_image_hash: str,
    ) -> Dict[str, Any]:
        frame_hint: Dict[str, Any] = {}
        try:
            frame_getter = getattr(capture_widget, "get_current_frame", None)
            metadata_getter = getattr(
                capture_widget,
                "get_current_frame_metadata",
                None,
            )
            if callable(frame_getter) and callable(metadata_getter):
                frame_image = self._qimage_from_source(frame_getter())
                frame_hash = ""
                if frame_image is not None and not frame_image.isNull():
                    frame_hash = image_identity(frame_image)
                if frame_hash and frame_hash == source_image_hash:
                    candidate = metadata_getter()
                    if isinstance(candidate, dict):
                        frame_hint = dict(candidate)
        except Exception:
            logger.exception("Failed to match capture metadata to the canvas image")
        if frame_hint:
            return frame_hint

        try:
            screenshot_service = getattr(
                getattr(self.canvas_controller, "main_window_logic", None),
                "screenshot_service",
                None,
            )
            pixmap_getter = getattr(
                screenshot_service,
                "get_last_capture_pixmap",
                None,
            )
            hint_getter = getattr(
                screenshot_service,
                "get_last_capture_context_hint",
                None,
            )
            candidate = hint_getter() if callable(hint_getter) else {}
            if callable(pixmap_getter) and callable(hint_getter):
                screenshot_image = self._qimage_from_source(pixmap_getter())
                screenshot_hash = ""
                if screenshot_image is not None and not screenshot_image.isNull():
                    screenshot_hash = image_identity(screenshot_image)
                if screenshot_hash and screenshot_hash == source_image_hash:
                    if isinstance(candidate, dict):
                        return dict(candidate)
        except Exception:
            logger.exception("Failed to match screenshot metadata to the canvas image")
        return {}

    def _write_feature_artifact_projection(
        self,
        feature_obj: ImagePrimitiveFeature,
        feature_data: Dict[str, Any],
        artifact_dir_name: str,
        artifact_store: ArtifactStore,
        source_image_hash: str = "",
    ) -> None:
        write_feature_artifact_projection(
            canvas_controller=self.canvas_controller,
            feature_obj=feature_obj,
            feature_data=feature_data,
            artifact_dir_name=artifact_dir_name,
            artifact_store=artifact_store,
            source_image_hash=source_image_hash,
            settings_context="DataManager.feature_artifact",
            producer="data_manager.feature",
        )

    def build_feature_asset_preview_bundle(
        self,
        feature_obj: ImagePrimitiveFeature | None,
    ) -> Dict[str, QImage]:
        return FeatureArtifactWriter(
            canvas_controller=self.canvas_controller,
            save_profile_payload=self.current_save_profile_payload,
            settings_context="DataManager.feature_asset_preview",
            producer="data_manager.feature",
        ).build_preview_bundle(feature_obj)

    def _feature_asset_history_boundary(self, artifact_root: str | Path):
        """Capture only the derived asset tree for a reversible repair."""

        canvas = self.canvas_controller
        window = getattr(canvas, "main_window_logic", None)
        service = getattr(window, "project_undo_service", None)
        if service is None:
            return None
        root = Path(artifact_root).resolve()
        files: dict[Path, bytes | None] = {}
        if root.exists():
            for path in root.rglob("*"):
                if path.is_file():
                    files[path.resolve()] = path.read_bytes()
        return {
            "service": service,
            "root": root,
            "before_files": files,
            "before_state": capture_canvas_project_state(canvas),
        }

    @staticmethod
    def _feature_asset_files(root: Path) -> dict[Path, bytes | None]:
        files: dict[Path, bytes | None] = {}
        if root.exists():
            for path in root.rglob("*"):
                if path.is_file():
                    files[path.resolve()] = path.read_bytes()
        return files

    def _restore_feature_asset_history_boundary(self, boundary) -> None:
        if not boundary:
            return
        current_files = self._feature_asset_files(Path(boundary["root"]))
        target_files = dict(boundary["before_files"])
        for path in current_files:
            target_files.setdefault(path, None)
        FileSetProjectCommand._restore_files(target_files)
        restore_canvas_project_state(
            self.canvas_controller,
            boundary["before_state"],
        )

    def _record_feature_asset_history_boundary(self, boundary, *, label: str) -> None:
        if not boundary:
            return
        root = Path(boundary["root"])
        after_files = self._feature_asset_files(root)
        # Keep only files touched by this repair.  This avoids retaining every
        # unrelated source image in the project history command.
        before_files = boundary["before_files"]
        changed_before = {}
        changed_after = {}
        for path in set(before_files) | set(after_files):
            before = before_files.get(path)
            after = after_files.get(path)
            if before != after:
                changed_before[path] = before
                changed_after[path] = after
        after_state = capture_canvas_project_state(self.canvas_controller)
        if not changed_before:
            try:
                state_unchanged = bool(boundary["before_state"] == after_state)
            except (TypeError, ValueError):
                state_unchanged = repr(boundary["before_state"]) == repr(after_state)
            if state_unchanged:
                return
            from screen_selector.selector.application.undo.snapshot_project_commands import (
                SnapshotProjectMutationGateway,
            )

            SnapshotProjectMutationGateway(
                boundary["service"],
                restore_callback=lambda state: restore_canvas_project_state(
                    self.canvas_controller,
                    state,
                ),
            ).record_applied(
                boundary["before_state"],
                after_state,
                label=label,
            )
            return
        result = record_applied_file_set(
            boundary["service"],
            changed_before,
            changed_after,
            label=label,
            restore_state=lambda state: restore_canvas_project_state(
                self.canvas_controller,
                state,
            ),
            before_state=boundary["before_state"],
            after_state=after_state,
        )
        if result is not None and not result.ok:
            self._restore_feature_asset_history_boundary(boundary)
            raise RuntimeError(result.message or "feature asset history command failed")

    def write_reviewed_feature_assets(
        self,
        feature_obj: ImagePrimitiveFeature,
        *,
        source_image: QImage,
        source_rgba_sha256: str,
        create: bool,
    ) -> None:
        """Create or refresh one feature's bitmap assets in one undoable transition.

        The caller freezes and verifies the explicit source frame first. This
        boundary writes through FeatureArtifactWriter, then records the Canvas
        state and changed files together. Any failed write restores both.
        """
        from .current_project_lock import current_project_lock

        canvas = self.canvas_controller
        project_path = str(getattr(canvas, "current_project_file_path", "") or "").strip()
        if not project_path or not Path(project_path).is_file():
            raise RuntimeError("pattern_saved_project_required")
        if canvas._project_mutation_gateway() is None:
            raise RuntimeError("pattern_history_unavailable")
        existing = canvas.features_cache.get(feature_obj.id)
        if create and existing is not None:
            raise RuntimeError("pattern_feature_already_exists")
        if not create and existing is not feature_obj:
            raise RuntimeError("pattern_feature_not_current")
        required = {"crop"} | {key for key, meta in (feature_obj.asset_meta or {}).items()
                               if key in {"mask", "preview"} and meta}
        if source_image is None or source_image.isNull():
            raise RuntimeError("pattern_source_image_missing")
        rgba = source_image.convertToFormat(QImage.Format.Format_RGBA8888)
        if hashlib.sha256(bytes(rgba.constBits())).hexdigest() != source_rgba_sha256:
            raise RuntimeError("pattern_source_pixels_changed")
        from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import CanvasPixelLayer

        resolver = getattr(canvas, "canvas_pixel_source_resolver", None)
        resolution = resolver.resolve(CanvasPixelLayer.RAW, require_canvas_mapping=True) if resolver else None
        canonical_source = getattr(getattr(resolution, "source", None), "image", None)
        if (resolution is None or not resolution.available or canonical_source is None
                or canonical_source.isNull()):
            raise RuntimeError("pattern_source_image_missing")
        canonical_rgba = canonical_source.convertToFormat(QImage.Format.Format_RGBA8888)
        if hashlib.sha256(bytes(canonical_rgba.constBits())).hexdigest() != source_rgba_sha256:
            raise RuntimeError("pattern_source_pixels_changed")
        png_comp = selector_file_settings_for_canvas_controller(
            canvas, context="DataManager.agent_feature_create",
        ).png_compression
        source_png_sha256 = self._sha256_bytes(
            qimage_to_png_bytes(canonical_source, png_quality=png_compression_level_to_qt_quality(png_comp))
        )
        expected_feature = copy.deepcopy((
            feature_obj.kind, feature_obj.name, feature_obj.description_human,
            feature_obj.geometry, feature_obj.point, feature_obj.target_point,
            feature_obj.target_offset, feature_obj.pattern, feature_obj.source,
        ))
        with current_project_lock(project_path):
            artifact_dir_name, artifact_dir_path = self._get_project_artifact_storage(project_path)
            boundary = self._feature_asset_history_boundary(artifact_dir_path)
            if boundary is None:
                raise RuntimeError("pattern_history_unavailable")
            try:
                with self.auto_save_transaction():
                    Path(artifact_dir_path).mkdir(parents=True, exist_ok=True)
                    store = ArtifactStore(artifact_dir_path)
                    if create:
                        canvas._add_feature_without_history(feature_obj, select=False)
                    writer = FeatureArtifactWriter(
                        canvas_controller=canvas,
                        artifact_dir_name=artifact_dir_name,
                        artifact_store=store,
                        save_profile_payload=self.current_save_profile_payload,
                        settings_context="DataManager.agent_feature_create",
                        producer="data_manager.agent_feature",
                        source_image=canonical_source,
                    )
                    feature_data = image_primitive_feature_to_dict(feature_obj)
                    if not writer.write_projection(
                        feature_obj, feature_data, source_image_hash=source_png_sha256,
                    ):
                        raise RuntimeError("pattern_asset_write_failed")
                    actual = canvas.features_cache.get(feature_obj.id)
                    if (actual is not feature_obj or not feature_obj.asset_ref or
                            not dict(feature_obj.asset_meta or {}).get("crop")):
                        raise RuntimeError("pattern_asset_postcondition_failed")
                    actual_feature = (
                        actual.kind, actual.name, actual.description_human,
                        actual.geometry, actual.point, actual.target_point,
                        actual.target_offset, actual.pattern, actual.source,
                    )
                    if actual_feature != expected_feature:
                        raise RuntimeError("pattern_feature_changed_during_apply")
                    for slot in required:
                        meta = actual.asset_meta.get(slot) or {}
                        if (not meta.get("ref") or meta.get("stale") or
                                meta.get("created_from_screenshot_sha256") != source_png_sha256 or
                                not store.resolve_ref(meta["ref"]).is_file()):
                            raise RuntimeError("pattern_asset_missing_after_write")
                    canvas.mark_canonical_markup_dirty()
                    self._record_feature_asset_history_boundary(
                        boundary, label=(
                            QT_TRANSLATE_NOOP("HistoryEntry", "Создать шаблонный признак") if create else
                            QT_TRANSLATE_NOOP("HistoryEntry", "Пересохранить артефакты признака")
                        ),
                    )
            except BaseException:
                self._restore_feature_asset_history_boundary(boundary)
                raise

    def refresh_feature_assets(
        self,
        feature_obj: ImagePrimitiveFeature | None,
        filepath: str | None = None,
    ) -> FeatureAssetRefreshResult:
        """Rewrite persisted bitmap assets for one feature without resetting the project store."""
        feature_id = str(getattr(feature_obj, "id", "") or "").strip()
        if not isinstance(feature_obj, ImagePrimitiveFeature):
            return FeatureAssetRefreshResult(
                ok=False,
                feature_id=feature_id,
                error="feature_missing",
                report={
                    "status": "failed",
                    "errors": [{"message": "feature_missing"}],
                    "warnings": [],
                    "artifacts_written": [],
                },
            )
        project_path = str(
            filepath
            or getattr(self.canvas_controller, "current_project_file_path", "")
            or ""
        ).strip()
        if not project_path:
            return FeatureAssetRefreshResult(
                ok=False,
                feature_id=feature_id,
                error="project_path_missing",
                report={
                    "status": "failed",
                    "errors": [{"message": "project_path_missing"}],
                    "warnings": [],
                    "artifacts_written": [],
                },
            )

        try:
            artifact_dir_name, artifact_dir_path = self._get_project_artifact_storage(
                project_path
            )
            history_boundary = self._feature_asset_history_boundary(artifact_dir_path)
            Path(artifact_dir_path).mkdir(parents=True, exist_ok=True)
            artifact_store = ArtifactStore(artifact_dir_path)
            feature_data = image_primitive_feature_to_dict(feature_obj)
            previous_meta = dict(getattr(feature_obj, "asset_meta", {}) or {})
            source_image_hash = str(
                dict(self.current_capture_context or {}).get("source_image_hash") or ""
            )
            if not source_image_hash:
                base_image = self._qimage_from_source(
                    getattr(self.canvas_controller.canvas_view, "base_pixmap", None)
                )
                if base_image is not None and not base_image.isNull():
                    png_comp = selector_file_settings_for_canvas_controller(
                        self.canvas_controller,
                        context="DataManager.feature_asset_refresh",
                    ).png_compression
                    source_image_hash = self._sha256_bytes(
                        qimage_to_png_bytes(base_image, png_quality=png_compression_level_to_qt_quality(png_comp))
                    )
            writer = FeatureArtifactWriter(
                canvas_controller=self.canvas_controller,
                artifact_dir_name=artifact_dir_name,
                artifact_store=artifact_store,
                save_profile_payload=self.current_save_profile_payload,
                settings_context="DataManager.feature_asset_refresh",
                producer="data_manager.feature.repair",
            )
            wrote = bool(
                writer.write_projection(
                    feature_obj,
                    feature_data,
                    source_image_hash=source_image_hash,
                )
            )
            report = writer.write_report.to_dict()
            current_meta = dict(getattr(feature_obj, "asset_meta", {}) or {})
            refreshed = wrote and (
                current_meta != previous_meta
                or any(
                    bool((meta or {}).get("ref"))
                    and not bool((meta or {}).get("stale"))
                    for meta in current_meta.values()
                    if isinstance(meta, dict)
                )
            )
            artifact_refs = tuple(
                str(item.get("artifact_ref") or item.get("ref") or "")
                for item in list(report.get("artifacts_written") or [])
                if isinstance(item, dict)
                and str(item.get("artifact_ref") or item.get("ref") or "").strip()
            )
            error = ""
            if not refreshed:
                errors = list(report.get("errors") or [])
                warnings = list(report.get("warnings") or [])
                first_issue = next(
                    (item for item in [*errors, *warnings] if isinstance(item, dict)),
                    {},
                )
                error = str(
                    first_issue.get("message")
                    or first_issue.get("kind")
                    or "feature_asset_refresh_failed"
                )
            if refreshed:
                self._record_feature_asset_history_boundary(
                    history_boundary,
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Пересохранить артефакты признака"),
                )
            elif history_boundary:
                # A writer may have produced files even when metadata did not
                # satisfy the refresh predicate; do not leak that partial
                # repair outside the operation boundary.
                self._restore_feature_asset_history_boundary(history_boundary)
            logger.info(
                "Feature asset refresh result feature=%s ok=%s refs=%s error=%s",
                feature_id,
                refreshed,
                artifact_refs,
                error,
            )
            return FeatureAssetRefreshResult(
                ok=refreshed,
                feature_id=feature_id,
                source_image_hash=source_image_hash,
                artifact_refs=artifact_refs,
                report=report,
                error=error,
            )
        except Exception as e:
            try:
                self._restore_feature_asset_history_boundary(
                    locals().get("history_boundary")
                )
            except Exception:
                logger.exception("Failed to roll back feature asset repair")
            logger.error(
                "Error refreshing feature assets %s: %s",
                feature_id,
                e,
                exc_info=True,
            )
            return FeatureAssetRefreshResult(
                ok=False,
                feature_id=feature_id,
                error=str(e) or "feature_asset_refresh_exception",
                report={
                    "status": "failed",
                    "errors": [
                        {
                            "message": "feature_asset_refresh_exception",
                            "error": str(e),
                        }
                    ],
                    "warnings": [],
                    "artifacts_written": [],
                },
            )

    def refresh_feature_assets_batch(
        self,
        feature_objs: list[ImagePrimitiveFeature] | tuple[ImagePrimitiveFeature, ...],
        filepath: str | None = None,
    ) -> dict[str, Any]:
        results: list[FeatureAssetRefreshResult] = []
        seen: set[str] = set()
        for feature_obj in list(feature_objs or []):
            feature_id = str(getattr(feature_obj, "id", "") or "").strip()
            if not feature_id or feature_id in seen:
                continue
            seen.add(feature_id)
            results.append(self.refresh_feature_assets(feature_obj, filepath))

        ok_count = sum(1 for result in results if result.ok)
        failed = [result for result in results if not result.ok]
        first_error = next(
            (str(result.error or "").strip() for result in failed if result.error),
            "",
        )
        return {
            "status": "ok" if not failed else ("failed" if not ok_count else "partial"),
            "total": len(results),
            "ok_count": ok_count,
            "failed_count": len(failed),
            "first_error": first_error,
            "results": [result.as_dict() for result in results],
        }

    @staticmethod
    def _qimage_from_source(source) -> QImage | None:
        return qimage_from_source(source)

    def _save_annotations_direct(self, filepath, project_name, **kwargs) -> bool:
        from .current_project_lock import current_project_lock
        from .material_sidecar_transaction import recover_temporal_material

        with current_project_lock(filepath), ExitStack() as cleanup:
            recover_temporal_material(Path(filepath))
            try:
                return self._save_annotations_locked(
                    filepath, project_name, cleanup=cleanup, **kwargs,
                )
            except SourcePublicationError as exc:
                self.current_save_diagnostics = {
                    "status": "failed", "issue_code": "source_publication_invalid",
                    "error": str(exc),
                }
                return False

    def _save_annotations_locked(
        self,
        filepath: str,
        project_name: str,
        *,
        cleanup: ExitStack,
        check_current=None,
        temporal_markup_payload: bytes | None | object = _TEMPORAL_MARKUP_PAYLOAD_UNSET,
        canonical_save: CanonicalSaveReceipt | None = None,
    ) -> bool:
        if check_current is not None:
            check_current()
        if canonical_save is not None:
            try:
                canonical_save.capture_before(Path(filepath))
            except (OSError, ValueError) as exc:
                self.current_save_diagnostics = {
                    "status": "failed", "canonical_written": False,
                    "issue_code": "canonical_snapshot_failed", "error": str(exc),
                }
                return False
        from mode_plugins.project_target import validate_target_state
        try:
            target_state = validate_target_state(self.current_platform_target)
        except (TypeError, ValueError, KeyError) as exc:
            self.current_save_diagnostics = {
                "status": "failed", "issue_code": "platform_target_invalid", "error": str(exc),
            }
            return False
        source_project_path = str(
            getattr(self.canvas_controller, "current_project_file_path", "") or ""
        ).strip()
        payload_is_overridden = (
            temporal_markup_payload is not _TEMPORAL_MARKUP_PAYLOAD_UNSET
        )
        if payload_is_overridden:
            source_temporal_markup = temporal_markup_payload
        else:
            try:
                source_temporal_markup = (
                    read_temporal_markup_bytes(source_project_path)
                    if source_project_path
                    else None
                )
            except (OSError, TypeError, ValueError) as exc:
                logger.exception(
                    "Temporal markup sidecar is invalid; refusing project save: %s",
                    source_project_path,
                )
                self.current_save_diagnostics = {
                    "status": "failed",
                    "error": str(exc),
                    "issue_code": "temporal_markup_sidecar_unavailable",
                }
                return False
        try:
            temporal_markup_project_ref = build_temporal_markup_project_ref(
                filepath,
                source_temporal_markup,
            )
        except (OSError, TypeError, ValueError) as exc:
            logger.exception(
                "Temporal markup sidecar cannot be referenced by project save: %s",
                filepath,
            )
            self.current_save_diagnostics = {
                "status": "failed",
                "error": str(exc),
                "issue_code": "temporal_markup_sidecar_unavailable",
            }
            return False
        try:
            project_timeline_state = self._get_project_timeline_state()
            from screen_selector.selector.persistence.project_location import (
                resolve_project_location,
            )
            project_timeline_state = prepare_project_timeline_state(
                filepath,
                project_timeline_state,
                # A first save has no project document to resolve yet. Recorded
                # assets live below the canonical document's own directory.
                resource_root=os.path.dirname(os.path.abspath(filepath)),
            )
        except Exception as exc:
            logger.exception(
                "Could not prepare project timeline state before save: %s",
                filepath,
            )
            self.current_save_diagnostics = {
                "status": "failed",
                "error": str(exc),
                "canonical_written": False,
                "issue_code": "project_timeline_preparation_failed",
            }
            return False

        base_dir = os.path.dirname(filepath)
        artifact_dir_name, _artifact_dir_path = (
            ProjectArtifactStoragePreparer.artifact_storage_for_project(filepath)
        )
        base_pixmap = self.canvas_controller.canvas_view.base_pixmap
        base_image = self._qimage_from_source(base_pixmap)
        source_publication = SourcePublication.capture(
            self.canvas_controller, base_image, image_digest="",
        )
        if (base_image is not None and (source_publication is None
                or source_publication.bound_capture_context() is None)):
            fallback_digest = self.build_capture_context(base_image=base_image).get(
                "source_image_hash", ""
            )
            if source_publication is not None:
                source_publication.check_current(self.canvas_controller)
            source_publication = SourcePublication.capture(
                self.canvas_controller, base_image, image_digest=fallback_digest,
            )
        external_check_current = check_current
        subject_plan = None
        history_plan = None

        def check_current():
            if external_check_current is not None:
                external_check_current()
            if source_publication is not None:
                source_publication.check_current(self.canvas_controller)
            if subject_plan is not None:
                subject_plan.check_current()
            if history_plan is not None:
                try:
                    history_plan.check_current()
                except Exception as exc:
                    raise SourcePublicationError("Project history changed during save") from exc

        existing_capture_context = self.get_current_capture_context()
        source_project_dir = str(self.current_project_dir or "").strip() or base_dir
        source_artifact_root_rel = (
            str(self.current_artifact_root_rel or "").strip() or artifact_dir_name
        )
        existing_source_snapshots = (
            SourceImageContextWriter.snapshot_existing_source_images(
                existing_capture_context,
                source_project_dir=source_project_dir,
                source_artifact_root_rel=source_artifact_root_rel,
            )
        )
        prepared_storage = ProjectArtifactStoragePreparer.prepare_for_save(filepath)
        cleanup.callback(
            ProjectArtifactStoragePreparer.discard_prepared_storage, prepared_storage,
        )
        artifact_store = prepared_storage.artifact_store
        try:
            preserve_temporal_tracking_review(
                source_project_dir=source_project_dir,
                source_artifact_root_ref=source_artifact_root_rel,
                project_id=self.current_project_id,
                destination_store=artifact_store,
            )
        except TemporalTrackingReviewPreservationError as exc:
            ProjectArtifactStoragePreparer.discard_prepared_storage(prepared_storage)
            self.current_save_diagnostics = {
                "status": "failed",
                "error": str(exc),
                "issue_code": ("temporal_tracking_review_preservation_failed"),
            }
            return False

        root_dict: Dict[str, Any] = {}
        root_dict["$schema"] = PROJECT_SCHEMA_URI
        root_dict["json_role"] = PROJECT_JSON_ROLE_CANONICAL
        root_dict["schema_version"] = PROJECT_SCHEMA_VERSION
        root_dict["image_identity_scheme"] = IMAGE_IDENTITY_SCHEME

        root_dict["project_info"] = {
            "project_id": self.current_project_id,
            "name": project_name,
            "version": "2.0.0",
            "annotation_timestamp": datetime.datetime.now().isoformat(),
            "annotator_version": "Screph_v_dev",
            "persistence_mode": "artifact_manifest",
        }
        root_dict["artifact_root"] = artifact_dir_name
        from .project_merge.preservation import preserve_project_import_materials, relocate_imported_timeline

        try:
            import_reference = preserve_project_import_materials(
                self.get_current_project_payload_snapshot().get("project_import"),
                source_project_dir=source_project_dir,
                source_artifact_root=source_artifact_root_rel,
                destination_store=artifact_store,
                destination_artifact_root=artifact_dir_name,
                check_current=external_check_current,
            )
            if import_reference is not None:
                root_dict["project_import"] = import_reference
                project_timeline_state = relocate_imported_timeline(
                    project_timeline_state,
                    source_root=Path(source_project_dir) / source_artifact_root_rel,
                    destination_root=Path(base_dir) / artifact_dir_name,
                    destination_store=artifact_store,
                )
        except (OSError, ValueError) as exc:
            self.current_save_diagnostics = {
                "status": "failed", "canonical_written": False,
                "issue_code": "project_import_material_preservation_failed", "error": str(exc),
            }
            return False
        root_dict["cv_delivery"] = self.get_current_cv_delivery_profile()
        root_dict[TEMPORAL_MARKUP_PROJECT_FIELD] = temporal_markup_project_ref

        used_by_source_image = build_source_image_usage(
            self.canvas_controller, source_publication=source_publication)
        source_image_result = SourceImageContextWriter(
            canvas_controller=self.canvas_controller,
            artifact_dir_name=artifact_dir_name,
            artifact_store=artifact_store,
        ).write(
            base_image=base_image,
            existing_source_snapshots=existing_source_snapshots,
            used_by=used_by_source_image,
            check_current=external_check_current,
        )
        base_screenshot_rel_path = source_image_result.base_screenshot_rel_path
        source_image_hash = source_image_result.source_image_hash
        source_images = source_image_result.source_images
        source_images_write_report = source_image_result.write_report
        if any(row.get("message") == "frame_source_image_preservation_failed"
               for row in source_images_write_report.get("errors", [])):
            self.current_save_diagnostics = {
                "status": "failed", "canonical_written": False,
                "issue_code": "frame_source_image_preservation_failed",
                "source_images_write_report": source_images_write_report,
            }
            return False

        screen = self.canvas_controller.canvas_view.screen()
        screen_geom = screen.geometry() if screen else QRect(0, 0, 1920, 1080)
        capture_context = self.build_capture_context(
            base_image=base_image,
            base_screenshot_rel_path=base_screenshot_rel_path,
            source_publication=source_publication,
        )
        if source_images:
            primary_source = dict(source_images[0])
            capture_context["primary_source_image_id"] = str(
                primary_source.get("id") or ""
            )
            capture_context["source_image_ref"] = str(
                primary_source.get("path") or base_screenshot_rel_path or ""
            )
            capture_context["raw_size_px"] = dict(
                primary_source.get("size_px")
                or capture_context.get("raw_size_px")
                or {}
            )
            capture_context["source_images"] = list(source_images)
        if source_image_hash:
            capture_context["source_image_hash"] = source_image_hash
            capture_context.pop("source_image_sha256", None)
            capture_context["source_screenshot_id"] = f"shot_{source_image_hash[:12]}"
        if source_publication is not None:
            if not source_images or not source_image_hash:
                raise SourcePublicationError("Canvas source artifact was not saved")
            source_publication = source_publication.with_artifact(
                store=artifact_store, source=dict(source_images[0]),
                project_ref=filepath,
            )
            source_publication = source_publication.publish_frame_material(store=artifact_store, source_images=source_images)
            capture_context["source_images"] = list(source_images)
            source_publication = source_publication.with_published_context(capture_context)
            subject_plan = source_publication.prepare_subjects(self.canvas_controller)
            history = getattr(
                getattr(self.canvas_controller, "main_window_logic", None),
                "project_undo_service", None,
            )
            if history is not None:
                try:
                    history_plan = history.prepare_source_remap(source_publication.apply_subject)
                except Exception as exc:
                    raise SourcePublicationError("Project history cannot publish source metadata") from exc

        root_dict["context"] = {
            "screen_resolution": {
                "width": screen_geom.width(),
                "height": screen_geom.height(),
            },
            "base_screenshot_path": base_screenshot_rel_path,
        }
        root_dict["source_images"] = list(source_images)
        root_dict["capture_context"] = self._project_capture_context_payload(
            capture_context
        )
        root_dict["coordinate_contract"] = self.build_coordinate_contract(
            capture_context
        )

        # Validate the complete source/subject/history snapshot at phase
        # boundaries. Per-object checkpoints only cancel obsolete autosaves;
        # rescanning every subject and every source pixel per object is quadratic.
        check_current()
        domain_payload = ProjectDomainPayloadBuilder(
            canvas_controller=self.canvas_controller,
            artifact_dir_name=artifact_dir_name,
            artifact_store=artifact_store,
            source_image_hash=source_image_hash,
            source_images=source_images,
            base_screenshot_rel_path=base_screenshot_rel_path,
            capture_context=capture_context,
            source_publication=source_publication,
            source_project_dir=source_project_dir,
            source_artifact_root_rel=source_artifact_root_rel,
            check_current=external_check_current,
        ).build()
        check_current()
        root_dict.update(domain_payload.sections)
        if prepared_storage.earlier_dir_name and "tree_modules" in root_dict:
            root_dict["tree_modules"] = follow_copied_modules(
                root_dict["tree_modules"],
                store=artifact_store,
                earlier_root=prepared_storage.earlier_dir_name,
                root=artifact_dir_name,
            )
        sequence_experiment_state = self.get_current_sequence_experiment_library_state()
        sequence_experiment_project_ref = None
        sequence_experiment_error = str(
            sequence_experiment_state.get("error") or ""
        ).strip()
        if sequence_experiment_error:
            ProjectArtifactStoragePreparer.discard_prepared_storage(prepared_storage)
            self.current_save_diagnostics = {
                "status": "failed",
                "error": sequence_experiment_error,
                "issue_code": ("sequence_experiment_library_integrity_failed"),
            }
            return False
        sequence_experiment_payload = sequence_experiment_state.get("payload")
        if sequence_experiment_payload:
            try:
                preserve_linked_quality_records(
                    library_payload=sequence_experiment_payload,
                    source_project_dir=source_project_dir,
                    source_artifact_root_ref=source_artifact_root_rel,
                    destination_store=artifact_store,
                )
                sequence_experiment_project_ref = (
                    write_sequence_experiment_project_artifact(
                        artifact_store=artifact_store,
                        library_payload=sequence_experiment_payload,
                        project_id=self.current_project_id,
                    )
                )
            except QualityRecordProjectBindingError as exc:
                ProjectArtifactStoragePreparer.discard_prepared_storage(
                    prepared_storage
                )
                self.current_save_diagnostics = {
                    "status": "failed",
                    "error": str(exc),
                    "issue_code": ("quality.project_linked_record_preservation_failed"),
                }
                return False
            except Exception as exc:
                ProjectArtifactStoragePreparer.discard_prepared_storage(
                    prepared_storage
                )
                self.current_save_diagnostics = {
                    "status": "failed",
                    "error": str(exc),
                    "issue_code": ("sequence_experiment_library_write_failed"),
                }
                return False
            root_dict[SEQUENCE_EXPERIMENT_PROJECT_FIELD] = (
                sequence_experiment_project_ref
            )
        named_graph_state = self.get_current_named_graph_artifact_library_state()
        named_graph_project_ref = None
        named_graph_error = str(named_graph_state.get("error") or "").strip()
        if named_graph_error:
            ProjectArtifactStoragePreparer.discard_prepared_storage(prepared_storage)
            self.current_save_diagnostics = {
                "status": "failed",
                "error": named_graph_error,
                "issue_code": ("named_graph_artifact_library_integrity_failed"),
            }
            return False
        named_graph_payload = named_graph_state.get("payload")
        if named_graph_payload:
            try:
                named_graph_project_ref = write_named_graph_project_artifact(
                    artifact_store=artifact_store,
                    library_payload=named_graph_payload,
                    project_id=self.current_project_id,
                )
            except Exception as exc:
                ProjectArtifactStoragePreparer.discard_prepared_storage(
                    prepared_storage
                )
                self.current_save_diagnostics = {
                    "status": "failed",
                    "error": str(exc),
                    "issue_code": ("named_graph_artifact_library_write_failed"),
                }
                return False
            root_dict[NAMED_GRAPH_LIBRARY_PROJECT_FIELD] = named_graph_project_ref
        variant_state = self.get_current_cv_variant_library_state()
        variant_project_ref = None
        if variant_state["error"] or variant_state["payload"]:
            try:
                if variant_state["error"]:
                    raise ValueError(variant_state["error"])
                from .cv_variant_artifacts import write_cv_variant_project_artifact

                variant_project_ref = write_cv_variant_project_artifact(
                    artifact_store=artifact_store,
                    library_payload=variant_state["payload"],
                    project_id=self.current_project_id,
                )
                root_dict["cv_variant_library"] = variant_project_ref
            except Exception as exc:
                ProjectArtifactStoragePreparer.discard_prepared_storage(prepared_storage)
                self.current_save_diagnostics = {
                    "status": "failed", "error": str(exc),
                    "issue_code": "cv_variant_library_write_failed",
                }
                return False
        timeline_selection_payload = None
        timeline_selection = self._get_timeline_selection_snapshot()
        if timeline_selection is not None:
            timeline_selection_payload = snapshot_to_dict(timeline_selection)

        from .material_sidecar_transaction import (
            publish_temporal_material,
            recover_temporal_material,
        )

        if target_state:
            root_dict["platform_target"] = target_state
        write_result = ProjectPackageWriter(
            filepath=filepath,
            project_dir=base_dir,
            artifact_dir_name=artifact_dir_name,
            artifact_store=artifact_store,
            check_current=check_current,
            save_profile_payload=self.current_save_profile_payload,
            publish_artifacts=lambda canonical_tmp_path: (
                ProjectArtifactStoragePreparer.publish_prepared_storage(
                    prepared_storage,
                    canonical_tmp_path=canonical_tmp_path,
                )
            ),
            commit_artifacts=lambda _publication: (
                ProjectArtifactStoragePreparer.commit_published_storage(
                    prepared_storage
                ),
                recover_temporal_material(Path(filepath)),
            ),
            rollback_artifacts=lambda _publication: (
                ProjectArtifactStoragePreparer.rollback_published_storage(
                    prepared_storage
                ),
                recover_temporal_material(Path(filepath)),
            ),
            prepare_canonical_commit=lambda _publication, canonical_tmp_path: (
                ProjectArtifactStoragePreparer.update_publication_canonical_digest(
                    prepared_storage, canonical_tmp_path
                ),
                publish_temporal_material(
                    Path(filepath), canonical_tmp_path, source_temporal_markup
                ),
            ),
            post_publish_artifact_store_factory=lambda: ArtifactStore(
                prepared_storage.artifact_dir_path
            ),
        ).finalize_and_write(
            root_dict=root_dict,
            manifest=domain_payload.manifest,
            regions_dict=domain_payload.regions,
            source_images_write_report=source_images_write_report,
            domain_write_report=domain_payload.write_report,
            timeline_selection_payload=timeline_selection_payload,
            canonical_save=canonical_save,
        )
        if write_result.ok:
            if prepared_storage.earlier_dir_name and "tree_modules" in root_dict:
                # The next save writes this list again; it must name the new folder.
                self.canvas_controller.set_tree_modules_for_project(root_dict["tree_modules"])
            try:
                # A superseding autosave cannot cancel an already published
                # snapshot. Only source/history identity guards still apply.
                if source_publication is not None:
                    source_publication.check_current(self.canvas_controller)
                if history_plan is not None:
                    try:
                        history_plan.check_current()
                    except Exception as exc:
                        raise SourcePublicationError("Project history changed during publication") from exc
                if subject_plan is not None:
                    subject_plan.commit()
                try:
                    if history_plan is not None:
                        history_plan.commit()
                except Exception as exc:
                    if subject_plan is not None:
                        subject_plan.rollback()
                    raise SourcePublicationError("Saved source history commit failed") from exc
                self.set_current_capture_context(
                    source_publication.capture_context_after_publication(capture_context)
                    if source_publication is not None else capture_context
                )
                if source_publication is not None:
                    source_publication.check_published(self.canvas_controller)
                self.current_project_payload_snapshot = _project_payload_sections(root_dict)
            except SourcePublicationError as exc:
                self.current_save_diagnostics = {
                    "status": "failed", "canonical_written": True,
                    "issue_code": "saved_source_sync_failed", "error": str(exc),
                }
                return False
            try:
                timeline_state_path = write_project_timeline_state(
                    filepath,
                    project_timeline_state,
                    resource_root=resolve_project_location(filepath).workspace_root,
                )
            except (ProjectTimelineStateError, ValueError) as exc:
                logger.exception(
                    "Project JSON was written, but timeline state save failed: %s",
                    filepath,
                )
                self.current_save_diagnostics = {
                    "status": "failed",
                    "error": str(exc),
                    "canonical_written": True,
                    "issue_code": "project_timeline_publication_failed",
                }
                return False
            try:
                main_window = getattr(self.canvas_controller, "main_window_logic", None)
                frame_bound_service = getattr(
                    main_window,
                    "frame_bound_image_series_index_service",
                    None,
                )
                if frame_bound_service is not None:
                    frame_bound_service.save(filepath)
            except FrameBoundImageSeriesIndexError as exc:
                logger.exception(
                    "Project JSON was written, but frame-bound index save failed: %s",
                    filepath,
                )
                self.current_save_diagnostics = {
                    "status": "failed",
                    "error": str(exc),
                }
                return False
            self.current_save_diagnostics = dict(root_dict.get("metadata") or {})
            self.current_save_diagnostics["timeline_state"] = {
                "status": "saved" if project_timeline_state is not None else "absent",
                "path": str(timeline_state_path),
            }
            self._set_current_manifest_state(
                project_dir=base_dir,
                artifact_root_rel=artifact_dir_name,
                manifest_rel_path=write_result.manifest_rel_path,
                manifest_index=write_result.manifest_index,
            )
            if sequence_experiment_project_ref is not None:
                self.set_current_sequence_experiment_library_state(
                    payload=sequence_experiment_payload,
                    artifact_ref=str(
                        sequence_experiment_project_ref.get("artifact_ref") or ""
                    ),
                    content_hash=str(
                        sequence_experiment_project_ref.get("content_hash") or ""
                    ),
                )
            if named_graph_project_ref is not None:
                self.set_current_named_graph_artifact_library_state(
                    payload=named_graph_payload,
                    artifact_ref=str(named_graph_project_ref.get("artifact_ref") or ""),
                    content_hash=str(named_graph_project_ref.get("content_hash") or ""),
                )
            if variant_project_ref is not None:
                self.set_current_cv_variant_library_state(
                    payload=variant_state["payload"],
                    artifact_ref=variant_project_ref["artifact_ref"],
                    content_hash=variant_project_ref["content_hash"],
                )
            return True
        ProjectArtifactStoragePreparer.discard_prepared_storage(prepared_storage)
        self.current_save_diagnostics = {
            "status": "failed",
            "error": write_result.error,
        }
        return False

    def get_numeric_id_by_uuid(self, uuid_val: str) -> Optional[int]:
        """Returns the numeric ID of an element by its UUID."""
        return self.uuid_to_numeric_id.get(uuid_val)

    def get_uuid_by_numeric_id(self, numeric_id: int) -> Optional[str]:
        """Returns the UUID of an element by its numeric ID."""
        return self.numeric_id_to_uuid.get(numeric_id)

    def clear_internal_data(self):
        """Clears the internal data dictionaries of DataManager."""
        self.elements_data.clear()
        self.features_data.clear()
        self.feature_matches_data.clear()
        self.uuid_to_numeric_id.clear()
        self.numeric_id_to_uuid.clear()
        self.current_project_payload_snapshot = {}
        self._clear_current_sequence_experiment_library_state()
        self._clear_current_named_graph_artifact_library_state()
        self._clear_current_cv_variant_library_state()
        setter = getattr(self.canvas_controller, "set_tree_modules_for_project", None)
        if callable(setter):
            setter([])
        logger.debug("DataManager internal data was cleared.")

    def reset_for_new_project(self) -> None:
        """Reset loaded-project runtime state before creating a fresh project."""
        self.require_project_mutation_allowed()
        self._cancel_focus_autosave()
        # Serialize the project boundary with any autosave already writing.  A
        # queued snapshot from the previous project is invalidated by the
        # generation bump and must never publish after the fresh autosave.
        with self._save_lock:
            self._autosave_generation += 1
            self._autosave_transaction_pending = False
            self._autosave_rerun_requested = False
            # The fresh project has its own, still unknown, autosave cost and no copy yet.
            self._last_autosave_seconds = 0.0
            self.last_autosave_at = None
            self.clear_internal_data()
            self._reset_current_manifest_state()
            self.current_capture_context = {}
            self.current_load_report = {}
            self.current_save_diagnostics = {}
            self.current_save_profile_payload = {}
        logger.info("DataManager runtime state reset for a new selector project.")

    def save_annotations(
        self,
        filepath: str,
        project_name: str = "Untitled Project",
        *,
        check_current=None,
        temporal_markup_payload: bytes | None | object = _TEMPORAL_MARKUP_PAYLOAD_UNSET,
        canonical_save: CanonicalSaveReceipt | None = None,
    ) -> bool:
        self.require_project_mutation_allowed()
        with self._save_lock:
            self.require_project_mutation_allowed()
            self.current_save_diagnostics = {}
            ok = self._save_annotations_direct(
                filepath,
                project_name,
                check_current=check_current,
                temporal_markup_payload=temporal_markup_payload,
                canonical_save=canonical_save,
            )
            if not ok:
                if canonical_save is not None:
                    self.current_save_diagnostics["canonical_written"] = canonical_save.published is not None
                    if canonical_save.conflict:
                        self.current_save_diagnostics["issue_code"] = "canonical_save_conflict"
                # Several preservation checks return False rather than raising.
                # Keep their first cause in the ordinary application log too;
                # lifecycle/worker callers otherwise report only "write failed".
                logger.error(
                    "Selector project save failed: path=%s diagnostics=%s",
                    filepath,
                    json.dumps(self.current_save_diagnostics, ensure_ascii=False,
                               default=str)[:4000],
                )
            return ok

    def capture_auto_save_snapshot(self):
        self.require_project_mutation_allowed()
        from screen_selector.selector.persistence.autosave_snapshot import (
            capture_selector_autosave_snapshot,
        )

        return capture_selector_autosave_snapshot(self)

    def save_annotations_from_snapshot(
        self,
        snapshot,
        filepath: str,
        *,
        project_name: str = "Untitled Project",
        expected_autosave_generation: int | None = None,
    ) -> bool:
        """Serialize a frozen UI-thread projection without touching live Canvas."""
        self.require_project_mutation_allowed()
        with self._save_lock:
            self.require_project_mutation_allowed()
            if (
                expected_autosave_generation is not None
                and expected_autosave_generation != self._autosave_generation
            ):
                logger.info(
                    "Skipping obsolete selector autosave snapshot: "
                    "snapshot_generation=%s current_generation=%s",
                    expected_autosave_generation,
                    self._autosave_generation,
                )
                return True

            snapshot_manager = DataManager(snapshot.canvas_controller)
            snapshot_manager.current_project_id = snapshot.current_project_id
            snapshot_manager.current_project_dir = snapshot.current_project_dir
            snapshot_manager.current_artifact_root_rel = (
                snapshot.current_artifact_root_rel
            )
            snapshot_manager.current_project_payload_snapshot = copy.deepcopy(snapshot.current_project_payload_snapshot)
            snapshot_manager.current_sequence_experiment_library_state = copy.deepcopy(
                snapshot.current_sequence_experiment_library_state
            )
            snapshot_manager.current_named_graph_artifact_library_state = copy.deepcopy(
                getattr(
                    snapshot,
                    "current_named_graph_artifact_library_state",
                    {},
                )
            )
            snapshot_manager.current_save_profile_payload = copy.deepcopy(
                snapshot.current_save_profile_payload
            )
            snapshot_manager.current_platform_target = copy.deepcopy(snapshot.current_platform_target)
            snapshot_manager.set_current_cv_delivery_profile(
                snapshot.current_cv_delivery_profile
            )
            snapshot_manager.current_cv_variant_library_state = copy.deepcopy(
                snapshot.current_cv_variant_library_state
            )
            snapshot_manager.current_capture_context = copy.deepcopy(
                snapshot.current_capture_context
            )
            snapshot_manager._get_project_timeline_state = lambda: copy.deepcopy(
                snapshot.project_timeline_state
            )
            snapshot_manager._get_timeline_selection_snapshot = lambda: copy.deepcopy(
                snapshot.timeline_selection_snapshot
            )

            def frozen_capture_context(
                *,
                base_image: QImage | None = None,
                base_screenshot_rel_path: str = "",
                prepared_image_digest: str | None = None,
                capture_metadata: Mapping[str, Any] | None = None,
                source_publication: SourcePublication | None = None,
            ) -> Dict[str, Any]:
                del base_image, prepared_image_digest, capture_metadata
                if source_publication is not None:
                    source_publication.check_current(snapshot.canvas_controller)
                payload = copy.deepcopy(snapshot.prepared_capture_context)
                payload["source_image_ref"] = str(base_screenshot_rel_path or "")
                return payload

            snapshot_manager.build_capture_context = frozen_capture_context
            def check_current():
                if (expected_autosave_generation is not None
                        and expected_autosave_generation < self._autosave_superseded_before):
                    raise AutosaveSuperseded()

            content = None
            if expected_autosave_generation is not None:
                self._autosave_writing = ""
                # Before the save, which updates the snapshot it publishes.
                self._autosave_writing = content = self._autosave_content(snapshot)
            try:
                ok = snapshot_manager.save_annotations(
                    filepath,
                    project_name=project_name,
                    check_current=check_current,
                    temporal_markup_payload=getattr(
                        snapshot, "temporal_markup_payload", None,
                    ),
                )
                # The worker's detached manager owns the write report. Expose it
                # on the live owner only while this snapshot still belongs to
                # the current document/generation (no Qt calls from the worker).
                if (self.current_project_id == snapshot.current_project_id
                        and (expected_autosave_generation is None
                             or expected_autosave_generation == self._autosave_generation)):
                    self.current_save_diagnostics = copy.deepcopy(
                        snapshot_manager.current_save_diagnostics)
                # The save gives the base path to the image shown now and moves the earlier ones.
                # A document read from the same directory must learn where they are: the next save
                # looks for them there and drops what it does not find.
                directory = os.path.dirname(os.path.abspath(filepath))
                contents = (content,)
                rows = snapshot_manager.current_capture_context.get("source_images")
                if (rows is not None and self.current_project_id == snapshot.current_project_id
                        and os.path.abspath(self.current_project_dir or directory) == directory):
                    self.current_capture_context["source_images"] = copy.deepcopy(rows)
                    if content:
                        contents = (content, content.with_image_rows(rows))
                if ok and content:
                    self._remember_autosave(filepath, contents, snapshot)
                return ok
            except AutosaveSuperseded:
                logger.info("Discarded obsolete selector autosave staging: %s", filepath)
                return True
            finally:
                self._autosave_writing = None

    @staticmethod
    def _autosave_content(snapshot) -> AutosaveContent | None:
        try:
            return autosave_content(snapshot)
        except Exception:
            logger.warning("Selector autosave content cannot be compared", exc_info=True)
            return None

    def _remember_autosave(self, filepath: str, contents: tuple[AutosaveContent, ...], snapshot) -> None:
        try:
            self._autosave_receipt = AutosaveReceipt.take(filepath, contents, snapshot)
        except Exception:
            logger.warning("Selector autosave files cannot be compared", exc_info=True)
            self._autosave_receipt = None

    def _autosave_is_current(self, autosave_filepath: str) -> bool:
        """Whether the stored autosave provably holds the open project."""
        try:
            snapshot = self.capture_auto_save_snapshot()
            content = self._autosave_content(snapshot)
            if not content or self._autosave_writing not in (None, content):
                return False  # Never wait for a writer of an older document.
            with self._save_lock:
                receipt = self._autosave_receipt
                return receipt is not None and receipt.covers(
                    autosave_filepath, content, snapshot)
        except Exception:
            logger.warning("Selector autosave cannot be compared; saving it in full",
                           exc_info=True)
            return False

    def get_auto_save_filepath(self) -> str:
        """Return the canonical selector autosave project path."""
        if not self.auto_save_base_dir:
            raise RuntimeError("Auto-save directory is not configured.")
        return os.path.join(self.auto_save_base_dir, AUTO_SAVE_FILENAME)

    def save_auto_save_now(self, *, skip_unchanged: bool = False) -> Tuple[bool, str]:
        """Synchronously write the autosave project.

        Used for lifecycle points where a background QRunnable can be too late,
        especially while closing the selector window. A save always rewrites
        every material, so closing passes ``skip_unchanged``: nothing is
        written when the stored autosave provably holds the open project.
        Callers that need the publication itself must not pass it.
        """
        self.require_project_mutation_allowed()
        autosave_filepath = self.get_auto_save_filepath()
        self._ensure_dir(self.auto_save_base_dir or "")
        self._cancel_focus_autosave()
        # Invalidate before waiting: an in-flight writer can discard its
        # staging at a checkpoint instead of completing an obsolete large save.
        self._autosave_generation += 1
        if skip_unchanged and self._autosave_is_current(autosave_filepath):
            self._autosave_rerun_requested = False
            logger.info("Selector autosave already holds the open project: %s", autosave_filepath)
            return True, autosave_filepath
        self._autosave_superseded_before = self._autosave_generation
        logger.info("Writing selector autosave synchronously to %s", autosave_filepath)
        with self._save_lock:
            ok = self.save_annotations(
                autosave_filepath, project_name=AUTO_SAVE_PROJECT_NAME
            )
        if ok:
            self._autosave_rerun_requested = False
            self.last_autosave_at = datetime.datetime.now()
        if not ok:
            logger.error("Selector autosave write failed for %s", autosave_filepath)
        return ok, autosave_filepath

    def load_auto_save(self) -> Tuple[bool, str]:
        """Load the canonical selector autosave project if it exists."""
        autosave_filepath = self.get_auto_save_filepath()
        try:
            written = os.stat(autosave_filepath).st_mtime
        except FileNotFoundError:
            logger.info("Selector autosave project not found: %s", autosave_filepath)
            return False, autosave_filepath
        logger.info("Loading selector autosave project from %s", autosave_filepath)
        result = self.load_annotations(autosave_filepath)
        if not result.committed:
            raise RuntimeError(f"Selector autosave could not be restored: {result.report.get('errors', [])}")
        self.last_autosave_at = datetime.datetime.fromtimestamp(written)
        self._remember_loaded_autosave(autosave_filepath)
        base_image_loaded = self._canvas_has_loaded_base_image()
        # A valid empty project and a timeline without a base PNG still own
        # their sidecars. False means only that no autosave exists at all.
        if base_image_loaded and not (result.elements_loaded or result.edges_loaded):
            logger.info(
                "Selector autosave restored a base screenshot without domain objects: %s",
                autosave_filepath,
            )
        return True, autosave_filepath

    def _remember_loaded_autosave(self, autosave_filepath: str) -> None:
        """The accepted document is what the autosave holds; see it unchanged at close."""
        from .autosave_snapshot import capture_selector_autosave_snapshot

        self._autosave_receipt = None
        try:
            snapshot = capture_selector_autosave_snapshot(self, with_timeline=False)
        except Exception:
            logger.warning("Loaded selector autosave cannot be compared", exc_info=True)
            return
        content = self._autosave_content(snapshot)
        if content:
            self._remember_autosave(autosave_filepath, (content,), snapshot)

    def _canvas_has_loaded_base_image(self) -> bool:
        canvas_view = getattr(self.canvas_controller, "canvas_view", None)
        if canvas_view is None:
            canvas_view = getattr(self.canvas_controller, "view", None)
        base_image = getattr(canvas_view, "base_pixmap", None)
        if base_image is None:
            return False
        is_null = getattr(base_image, "isNull", None)
        if callable(is_null):
            try:
                return not bool(is_null())
            except Exception:
                logger.exception("Failed to inspect loaded canvas base image.")
                return False
        return True

    @contextmanager
    def auto_save_transaction(self):
        """Defer autosave until a canonical mutation transaction commits.

        Autosave requests made inside a failed transaction are discarded. Nested
        transactions preserve requests that existed before the inner scope.
        """
        pending_before = self._autosave_transaction_pending
        self._autosave_transaction_depth += 1
        try:
            yield
        except BaseException:
            self._autosave_transaction_depth -= 1
            self._autosave_transaction_pending = pending_before
            raise
        else:
            self._autosave_transaction_depth -= 1
            if (
                self._autosave_transaction_depth == 0
                and self._autosave_transaction_pending
            ):
                self._autosave_transaction_pending = False
                self.trigger_auto_save()

    def schedule_focus_auto_save(self):
        """Remember the latest ROI after a brief pause; close/save still flushes."""
        if self.project_load_blocked:
            self.trigger_auto_save()
            return
        if self._autosave_closed or not self.auto_save_base_dir:
            return
        if self._autosave_transaction_depth:
            self.trigger_auto_save()  # The transaction owns commit/rollback.
            return
        if self._focus_autosave_schedule is None:
            from .autosave_schedule import FocusAutosaveSchedule
            parent = self.canvas_controller if isinstance(self.canvas_controller, QObject) else None
            self._focus_autosave_schedule = FocusAutosaveSchedule(self.trigger_auto_save, parent)
        self._focus_autosave_schedule.request(self._last_autosave_seconds)

    def _cancel_focus_autosave(self):
        if self._focus_autosave_schedule is not None:
            self._focus_autosave_schedule.cancel()

    @property
    def autosave_in_progress(self) -> bool:
        """A requested autosave has not been published yet.

        Covers the worker and a repeat requested behind it. A reader of the
        autosave file and a project load must treat both as pending.
        """
        return bool(self._autosave_running or self._autosave_rerun_requested)

    def trigger_auto_save(self):
        """Triggers the auto-save process if configured."""
        if self._project_load_applying and not self._project_load_quarantine:
            self._autosave_rerun_requested = True
            return
        self.require_project_mutation_allowed()
        self._cancel_focus_autosave()
        if self._autosave_closed or not self.auto_save_base_dir:
            # logger.debug("Auto-save directory not configured; skipping auto-save.")
            return

        if not self.canvas_controller or not hasattr(
            self.canvas_controller, "elements_map"
        ):
            logger.warning(
                "Canvas controller or elements_map not available, skipping auto-save."
            )
            return

        if self._autosave_transaction_depth > 0:
            self._autosave_transaction_pending = True
            return

        try:
            if self._autosave_running:
                self._autosave_rerun_requested = True
                return
            self._ensure_dir(self.auto_save_base_dir)
            autosave_filepath = self.get_auto_save_filepath()
            logger.info(f"Attempting auto-save to {autosave_filepath}...")
            self._autosave_started_at = monotonic()
            snapshot = self.capture_auto_save_snapshot()
            result = AutoSaveResult()
            runnable = AutoSaveWorker(
                self, autosave_filepath, snapshot, self._autosave_generation, result,
                project_name=AUTO_SAVE_PROJECT_NAME,
            )
            self._autosave_completion = AutoSaveCompletion(self, autosave_filepath, result, generation=self._autosave_generation)
            self._autosave_running = True
            QThreadPool.globalInstance().start(runnable)
            self._autosave_completion.start()
        except Exception as e:
            if self._autosave_completion is not None:
                self._autosave_completion.dispose()
            self._autosave_running = False
            logger.error(f"Exception during auto-save process: {e}", exc_info=True)

    def load_annotations(self, filepath: str, *, expected_entry_sha256: str | None = None) -> ProjectLoadResult:
        """Prepare and atomically accept a replacement document."""
        return load_project_transaction(self, filepath, expected_entry_sha256=expected_entry_sha256)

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

    def _get_project_timeline_state(self):
        window = getattr(self.canvas_controller, "main_window_logic", None)
        service = getattr(window, "frame_service", None)
        if bool(getattr(service, "startup_pending", False)):
            raise RuntimeError("Selector project restoration is still pending.")
        capture_widget = self._get_capture_widget()
        if capture_widget is None:
            return None
        getter = getattr(capture_widget, "get_project_timeline_state", None)
        if not callable(getter):
            raise RuntimeError(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Виджет захвата не предоставляет состояние таймлайна проекта.",
                )
            )
        return normalize_project_timeline_state(getter())

    def _apply_timeline_selection_snapshot(self, raw_snapshot: object) -> None:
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

    def stop_auto_save(self) -> None:
        """Close the UI owner; queued snapshots and late reruns are obsolete.

        An in-flight worker may finish its detached snapshot. Only a replacing
        lifecycle save cancels that work; merely retiring must not drop it.
        The final synchronous save, when required, runs before this close barrier.
        """
        if self._autosave_closed:
            return
        self._cancel_focus_autosave()
        self._autosave_closed = True
        self._autosave_generation += 1
        self._autosave_transaction_pending = False
        self._autosave_rerun_requested = False

    def _on_autosave_finished(self, ok: bool, path: str):
        rerun_requested = self._autosave_rerun_requested
        try:
            if ok:
                if self._autosave_started_at is not None:
                    # Snapshot plus worker time: what one more autosave costs.
                    self._last_autosave_seconds = max(
                        0.0, monotonic() - self._autosave_started_at
                    )
                self.last_autosave_at = datetime.datetime.now()
                logger.info(f"Auto-save successful to {path}")
            else:
                logger.error(f"Auto-save failed for {path}")
        finally:
            self._autosave_running = False
            self._autosave_rerun_requested = False
        if rerun_requested:
            self.trigger_auto_save()

    def _on_autosave_superseded(self) -> None:
        """The finished worker saved a document that has since been replaced.

        Nothing of its outcome applies here. A save requested for the current
        document while that worker was still writing could not start then.
        """
        rerun_requested = self._autosave_rerun_requested
        self._autosave_rerun_requested = False
        if rerun_requested and not self._autosave_closed:
            self.trigger_auto_save()

    def _on_autosave_error(self, msg: str):
        rerun_requested = self._autosave_rerun_requested
        try:
            logger.error(f"Auto-save error: {msg}")
        finally:
            self._autosave_running = False
            self._autosave_rerun_requested = False
        if rerun_requested:
            self.trigger_auto_save()
