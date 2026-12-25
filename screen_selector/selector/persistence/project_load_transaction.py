"""One live document replacement, with a prepared inverse and explicit commit."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, fields
from pathlib import Path
import uuid

from PySide6.QtCore import QSignalBlocker

from screen_selector.cv.segmentation.models import register_region_payload_with_id
from screen_selector.selector.application.undo.snapshot_values import snapshot_values_equal
from .current_project_lock import current_project_lock
from .project_domain_payload_loader import ProjectDomainLoadReport
from .project_load_contracts import PreparedProjectMetadata, ProjectLoadReceipt, ProjectLoadResult
from .project_load_preparation import ProjectLoadPreparationError, prepare_project_load
from .project_location import read_project_document, resolve_project_location


_DOMAIN_MAPS = ("elements_data", "features_data", "feature_matches_data",
                "uuid_to_numeric_id", "numeric_id_to_uuid")


def _metadata(manager):
    values = {field.name: getattr(manager, field.name) for field in fields(PreparedProjectMetadata)
              if field.name != "current_cv_delivery_profile"}
    values["current_cv_delivery_profile"] = manager.get_current_cv_delivery_profile()
    return PreparedProjectMetadata(**values)


def _replace_metadata(manager, metadata):
    for field in fields(metadata):
        if field.name != "current_cv_delivery_profile":
            setattr(manager, field.name, getattr(metadata, field.name))
    # The observable owner is preserved. Its projection is emitted only after
    # canonical acceptance, never while A can still be restored.
    blocker = QSignalBlocker(manager.cv_delivery_state)
    try:
        manager.set_current_cv_delivery_profile(metadata.current_cv_delivery_profile)
    finally:
        blocker.unblock()


@dataclass
class _DataManagerCheckpoint:
    metadata: PreparedProjectMetadata
    mappings: dict
    baseline: object

    @classmethod
    def capture(cls, manager):
        metadata = _metadata(manager)
        mappings = {name: dict(getattr(manager, name)) for name in _DOMAIN_MAPS}
        return cls(metadata, mappings, deepcopy((metadata, mappings)))

    def check_current(self, manager):
        current = (_metadata(manager), {name: getattr(manager, name) for name in _DOMAIN_MAPS})
        if not snapshot_values_equal(current, self.baseline):
            raise RuntimeError("project_load_origin_changed")

    def restore(self, manager):
        _replace_metadata(manager, self.metadata)
        for name, values in self.mappings.items():
            target = getattr(manager, name)
            target.clear()
            target.update(values)
        self.check_current(manager)


def _apply_metadata(manager, prepared):
    _replace_metadata(manager, prepared.metadata)
    domain = prepared.domain
    for name, values in zip(_DOMAIN_MAPS, (
        domain.elements_data, domain.features, domain.feature_matches,
        domain.uuid_to_numeric_id, domain.numeric_id_to_uuid,
    )):
        target = getattr(manager, name)
        target.clear()
        target.update(values)


def _verify_input(prepared, expected_entry_sha256=None):
    read = prepared.read_result
    if expected_entry_sha256 is not None:
        with current_project_lock(read.entry_project_path):
            _entry, entry_digest = read_project_document(Path(read.entry_project_path))
        if entry_digest != expected_entry_sha256:
            raise RuntimeError("project_load_entry_changed")
    location = resolve_project_location(read.entry_project_path)
    if location.canonical_path != Path(read.canonical_project_path).resolve():
        raise RuntimeError("project_load_input_changed")
    with current_project_lock(read.canonical_project_path):
        _payload, digest = read_project_document(Path(read.canonical_project_path))
    if digest != read.canonical_content_sha256:
        raise RuntimeError("project_load_input_changed")


def _failed_report(code, error):
    report = ProjectDomainLoadReport.create()
    report.error(code, error=str(error))
    return report.to_dict()


def _warning(report, projection, error):
    report["warnings"].append({"message": "project_load_projection_failed", "projection": projection,
                               "error_type": type(error).__name__})
    report["warnings_count"] = len(report["warnings"])
    if not report["errors"]:
        report["status"] = "partial"


def load_project_transaction(manager, filepath: str, *, expected_entry_sha256=None) -> ProjectLoadResult:
    if manager._project_load_active:
        # A reentrant notification cannot replace the successful outer attempt's
        # report, receipt, project path or active preparation.
        return ProjectLoadResult(False, False, False, _failed_report("project_load_busy", "load already active"))
    manager._project_load_active = True
    canvas = manager.canvas_controller
    checkpoint = manager_checkpoint = prepared = None
    accepted = False
    rerun_autosave = False
    result = None
    try:
        manager.require_project_mutation_allowed()
        canvas.require_project_load_admission(filepath)
        checkpoint = canvas.capture_project_load_checkpoint()
        manager_checkpoint = _DataManagerCheckpoint.capture(manager)
        options = ({"expected_entry_sha256": expected_entry_sha256}
                   if expected_entry_sha256 is not None else {})
        prepared = prepare_project_load(filepath, attempt_id=str(uuid.uuid4()), **options)
        checkpoint.check_current()
        manager_checkpoint.check_current(manager)
        _verify_input(prepared, expected_entry_sha256)
        canvas.require_project_load_admission(filepath)
        manager._project_load_applying = True
        # Cancel obsolete staging BEFORE waiting for its lock. A started durable
        # publication still completes its own commit/rollback under that lock.
        schedule = manager._focus_autosave_schedule
        rerun_autosave = bool(schedule is not None and schedule.pending)
        manager._cancel_focus_autosave()
        manager._autosave_generation += 1
        manager._autosave_superseded_before = manager._autosave_generation
        # A running or requested autosave would not save the document that
        # survives here: repeat it after the load.
        rerun_autosave = rerun_autosave or bool(manager.autosave_in_progress
                              or manager._autosave_transaction_pending)
        with manager._save_lock:
            checkpoint.check_current()
            manager_checkpoint.check_current(manager)
            _verify_input(prepared, expected_entry_sha256)
            canvas.require_project_load_admission(filepath)
            if manager._autosave_completion is not None:
                manager._autosave_completion.dispose()
            manager._autosave_running = False
            manager._autosave_rerun_requested = False
            manager._autosave_transaction_pending = False
            try:
                canvas.apply_prepared_project_load(prepared)
                _apply_metadata(manager, prepared)
                canvas.verify_prepared_project_load(prepared)
                expected_metadata = (prepared.metadata, {name: getattr(prepared.domain, attr) for name, attr in zip(
                    _DOMAIN_MAPS, ("elements_data", "features", "feature_matches", "uuid_to_numeric_id", "numeric_id_to_uuid"))})
                if not snapshot_values_equal((_metadata(manager), {name: getattr(manager, name) for name in _DOMAIN_MAPS}), expected_metadata):
                    raise RuntimeError("project_load_metadata_postcondition_failed")
                # Allocate the complete receipt/result before the final silent swap.
                # Accepted paths perform no fallible receipt property reads.
                receipt = ProjectLoadReceipt(
                    prepared.attempt_id, prepared.metadata.current_project_id,
                    canvas._project_generation + 1, prepared.read_result.entry_project_path,
                    prepared.read_result.canonical_project_path,
                    canvas._source_revision + 1, canvas._context_revision + 1,
                )
                report = deepcopy(prepared.report)
                result = ProjectLoadResult(True, prepared.elements_loaded, prepared.edges_loaded, report, receipt)
                canvas.accept_project_load(prepared)
                accepted = True  # The sole irreversible canonical boundary.
            except BaseException:
                errors = []
                try:
                    canvas.restore_project_load_checkpoint(checkpoint)
                except Exception as exc:
                    errors.append(exc)
                try:
                    manager_checkpoint.restore(manager)
                except Exception as exc:
                    errors.append(exc)
                if errors:
                    manager._project_load_quarantine = "project_load_rollback_incomplete"
                    try:
                        canvas.quarantine_project_load(manager._project_load_quarantine)
                    except Exception as exc:
                        errors.append(exc)
                    raise ExceptionGroup("project_load_rollback_incomplete", errors)
                raise
        manager.current_load_report = report
        manager.current_load_result = result
        for region in prepared.regions:
            try:
                register_region_payload_with_id(region.rgba, region.region_id, region.image_path, region.kind)
            except Exception as exc:
                _warning(report, "region_cache", exc)
        try:
            manager._apply_timeline_selection_snapshot(prepared.timeline_selection)
        except Exception as exc:
            _warning(report, "timeline_selection", exc)
        try:
            manager.cv_delivery_state.changed.emit(manager.cv_delivery_state.profile)
        except Exception as exc:
            _warning(report, "cv_delivery", exc)
        return result
    except Exception as exc:
        if accepted:
            # A postcommit observer/receipt error never reports that A survived.
            report = result.report if result is not None else deepcopy(prepared.report)
            _warning(report, "postcommit", exc)
        else:
            report = exc.report if isinstance(exc, ProjectLoadPreparationError) else _failed_report("project_load_failed", exc)
            result = ProjectLoadResult(False, False, False, report)
        manager.current_load_report = report
        manager.current_load_result = result
        return result
    finally:
        if accepted:
            # Mandatory terminal publication releases the accepted history plans,
            # even if another postcommit projection unexpectedly failed.
            try:
                warnings = canvas.publish_project_load(prepared)
                result.report["warnings"].extend(warnings)
                result.report["warnings_count"] = len(result.report["warnings"])
                if result.report["warnings"]:
                    result.report["status"] = "partial"
            except Exception as exc:
                _warning(result.report, "canvas", exc)
        if checkpoint is not None and not accepted:
            try:
                checkpoint.discard()
            except Exception as exc:
                manager._project_load_quarantine = "project_load_checkpoint_cleanup_failed"
                try:
                    canvas.quarantine_project_load(manager._project_load_quarantine)
                except Exception as quarantine_error:
                    if result is not None:
                        _warning(result.report, "quarantine", quarantine_error)
                if result is not None:
                    _warning(result.report, "checkpoint_cleanup", exc)
        rerun_autosave = rerun_autosave or manager._autosave_rerun_requested
        manager._project_load_applying = False
        manager._project_load_active = False
        if rerun_autosave and not manager._project_load_quarantine:
            try:
                manager.trigger_auto_save()
            except Exception as exc:
                if result is not None:
                    _warning(result.report, "autosave_resume", exc)
