"""Freeze in GUI, write existing CV artifacts in a worker, publish in GUI."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import fields, is_dataclass, replace
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from runtime.qt_jobs import JobStatus
from screen_selector.cv.async_ops.original_target import OriginalTargetGuard, editor_identity
from screen_selector.cv.async_ops.work_request import submit_panel_work
from screen_selector.cv.auto_tune.background_contracts import BackgroundCVTarget, canonical_json
from screen_selector.cv.results.persistence_inputs import CVApplyPersistenceAdmission
from screen_selector.selector.application.change_author import changing_as, current_author
from screen_selector.selector.application.background_cv_target import (
    element_processing_identity, element_source_identity, project_identity,
)


def detached(value, memo=None, budget=None):
    """Copy mutable output buffers before the panel can display another run."""
    memo = {} if memo is None else memo
    budget = [128 * 1024 * 1024] if budget is None else budget
    if id(value) in memo:
        return memo[id(value)]
    if isinstance(value, (QImage, np.ndarray)):
        budget[0] -= value.sizeInBytes() if isinstance(value, QImage) else value.nbytes
        if budget[0] < 0:
            raise ValueError("CV save snapshot exceeds 128 MiB")
    if isinstance(value, QImage):
        result = value.copy()
        memo[id(value)] = result
        return result
    if isinstance(value, np.ndarray):
        result = np.array(value, copy=True)
        result.setflags(write=False)
        memo[id(value)] = result
        return result
    if isinstance(value, Mapping):
        return {key: detached(item, memo, budget) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(detached(item, memo, budget) for item in value)
    if is_dataclass(value):
        return replace(value, **{field.name: detached(getattr(value, field.name), memo, budget)
                                 for field in fields(value) if field.init})
    return deepcopy(value)


def capture_save_guard(panel, inputs):
    context = panel.current_selection_context_token()
    element = panel.mw.selection_manager.get_element_by_id(context.element_id)
    if element is None:
        raise ValueError("CV save target is unavailable")
    generation, project_ref, session = project_identity(panel.mw)
    target = BackgroundCVTarget(
        uuid4().hex, element.id, element.uuid_val, generation, project_ref, session,
        canonical_json(context.to_dict()), canonical_json(element.geometry_v1.to_payload()),
        element_source_identity(element), element_processing_identity(element), editor_identity(panel),
    )
    admission = CVApplyPersistenceAdmission(target, None, inputs.canonical_image, "")
    guard = OriginalTargetGuard(panel, SimpleNamespace(
        persistence_admission=admission, roi_input_token=lambda: inputs.raster.input_token,
    ))
    try:
        guard.validate()
    except Exception:
        guard.release()
        raise
    return guard, context.stable_key


def save_archive_async(panel, session_id):
    from . import cv_saver as saver
    from screen_selector.cv.panel.constants import get_current_algo_mode_key
    mode = get_current_algo_mode_key(panel)
    output = saver._resolve_output_selection_state(panel, mode, series_kind="cv_result")
    inputs = saver._capture_cv_bundle_for_panel(
        panel, series_kind="cv_result", primary_output_kind=output["primary_output_kind"],
        primary_preview_qimg=getattr(panel, "last_preview_qimg", None),
    )
    roi = saver._legacy_roi_info_from_panel(panel)
    if inputs is None or roi is None:
        return False
    inputs = detached(inputs)
    guard, revision = capture_save_guard(panel, inputs)

    def current_revision():
        try:
            guard.validate()
            return revision
        except (ValueError, RuntimeError):
            return ""

    def write(token):
        token.checkpoint()
        metadata = saver._persist_cv_bundle(inputs, checkpoint=token.checkpoint)
        token.checkpoint()
        if not metadata:
            raise RuntimeError("CV bundle was not written")
        report = {}
        saved = saver.export_legacy_archive_from_cv_run(
            None, session_id, metadata, roi_info=roi, report_sink=report,
        )
        token.checkpoint()
        if not saved:
            raise RuntimeError("CV archive was not written")
        saver._update_recent_cv_sessions(session_id)
        return {"path": saved, "report": report}

    def finished(result):
        accepted = False
        try:
            if result.status is not JobStatus.SUCCEEDED:
                return
            guard.validate()
            accepted = True
            if (result.value["report"]
                    and panel.current_selection_context_token().stable_key == revision
                    and editor_identity(panel) == guard.request.persistence_admission.target.editor_before_json):
                saver._store_legacy_export_report_on_panel(
                    panel, result.value["report"], meta_path=result.value["path"],
                )
            if hasattr(panel, "_load_recent_sessions"):
                panel._load_recent_sessions()
        except (ValueError, RuntimeError):
            return
        finally:
            from screen_selector.cv.async_ops.original_target import report_job_outcome
            report_job_outcome(panel, result,
                               element_id=guard.request.persistence_admission.target.element_id,
                               accepted=accepted)
            guard.release()

    try:
        accepted = submit_panel_work(panel.context_ports.jobs, panel, write, finished,
                                     revision=revision, revision_check=current_revision,
                                     on_discard=guard.release)
    except Exception:
        guard.release()
        raise
    if not accepted:
        guard.release()
    return accepted


def save_series_async(panel, *, series_kind, primary_output_kind, preview=None,
                      result_frame=None, overwrite=False, annotation="", replace_image_path="",
                      target_element=None):
    from . import cv_saver as saver
    inputs = saver._capture_cv_bundle_for_panel(
        panel, series_kind=series_kind, primary_output_kind=primary_output_kind,
        primary_preview_qimg=preview, result_frame=result_frame,
    )
    if inputs is None:
        return False
    inputs = detached(inputs)
    guard, revision = capture_save_guard(panel, inputs)
    element = guard.validate()
    element_id = str(element.id)
    if target_element is not None and target_element.id != element.id:
        guard.release()
        raise ValueError("CV save target differs from its captured source owner")
    if overwrite and not replace_image_path:
        replace_image_path = next((entry.image_path for entry in reversed(element.image_series)
                                   if str(entry.annotation or "").startswith(series_kind)), "")

    def current_revision():
        try:
            guard.validate()
            return revision
        except (ValueError, RuntimeError):
            return ""

    def write(token):
        token.checkpoint()
        metadata = saver._persist_cv_bundle(inputs, checkpoint=token.checkpoint)
        token.checkpoint()
        if not metadata:
            raise RuntimeError("CV bundle was not written")
        view = saver.CvMetadataView.from_mapping(metadata)
        entry = saver.ImageAnnotationEntry(
            image_path=view.primary_output_path,
            annotation=annotation or metadata.get("annotation_summary") or series_kind,
        )
        entry.cv_metadata, entry.cv_run_id = metadata, view.run_id
        entry.artifact_ref, entry.output_kind = view.primary_output_artifact_ref, view.primary_output_kind
        from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
        region_rgba = ImageArtifactReader().rgba(entry.image_path) if entry.image_path else None
        if region_rgba is not None:
            region_rgba.setflags(write=False)
        saver.ensure_image_series_annotation_target_id(element_id, entry)
        saver.refresh_image_series_annotation_state(entry, origin="auto")
        token.checkpoint()
        return {"metadata": metadata, "entry": entry, "region_rgba": region_rgba}

    author = current_author()

    def finished(result):
        accepted = False
        try:
            if result.status is not JobStatus.SUCCEEDED:
                return
            from screen_selector.selector.application.background_cv_publication import publish_prepared_cv_series
            with changing_as(author):
                publish_prepared_cv_series(panel.mw, guard=guard, entry=result.value["entry"],
                                           replace_image_path=replace_image_path,
                                           region_rgba=result.value["region_rgba"], series_kind=series_kind)
            saver._emit_result_persisted(panel, result.value["metadata"])
            accepted = True
        except (ValueError, RuntimeError):
            return
        finally:
            from screen_selector.cv.async_ops.original_target import report_job_outcome
            report_job_outcome(panel, result, element_id=inputs.element_id, accepted=accepted)
            guard.release()

    try:
        accepted = submit_panel_work(panel.context_ports.jobs, panel, write, finished,
                                     revision=revision, revision_check=current_revision,
                                     on_discard=guard.release)
    except Exception:
        guard.release()
        raise
    if not accepted:
        guard.release()
    return accepted
