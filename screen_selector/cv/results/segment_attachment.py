"""Exact-target segment attachment through the existing canonical mutation owner."""
from __future__ import annotations

from dataclasses import replace
import json
import logging
from pathlib import Path
from uuid import uuid4
from weakref import ref

from project_core.serialization import (
    MAX_CANONICAL_JSON_BYTES, parse_canonical_json_bytes, sha256_bytes,
)
from project_core.storage import ArtifactStore, AtomicStoreConflictError
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
from .segment_receipt import AttachmentStatus, BundleStatus, SegmentArtifact, SegmentSaveReceipt, SegmentTarget

logger = logging.getLogger(__name__)


class SegmentAttachmentBlocked(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def capture_segment_target(panel) -> SegmentTarget:
    canvas = panel.mw.canvas_controller
    context = panel.current_selection_context_token()
    if not isinstance(context, SelectionContextToken) or not context.project_ref:
        raise ValueError("Segment export requires the current SelectionContextToken")
    session = panel.mw.screenshot_manager.session_data_path
    if not session:
        raise ValueError("Segment export requires a session artifact root")
    element = panel.mw.selection_manager.get_element_by_id(context.element_id) if context.element_id else None
    return SegmentTarget(context, int(canvas._project_generation),
                         str(getattr(element, "uuid_val", "") or ""),
                         str((Path(session) / "cv_artifacts").resolve()),
                         str((getattr(element, "properties", {}) or {}).get("primary_region_id", "")),
                         ref(canvas))


def _validate_target(panel, target: SegmentTarget):
    canvas = panel.mw.canvas_controller
    if target.canvas_owner() is not canvas or int(canvas._project_generation) != target.project_generation:
        raise SegmentAttachmentBlocked("project_changed")
    session = panel.mw.screenshot_manager.session_data_path
    if not session or str((Path(session) / "cv_artifacts").resolve()) != target.artifact_root:
        raise SegmentAttachmentBlocked("artifact_root_changed")
    current = panel.current_selection_context_token()
    if not isinstance(current, SelectionContextToken):
        raise SegmentAttachmentBlocked("selection_context_unavailable")
    reason = target.context.stale_reason_against(current)
    if reason:
        raise SegmentAttachmentBlocked(reason)
    subject = canvas.selection_subject
    if str(getattr(subject, "id", "") or "") != target.context.element_id:
        raise SegmentAttachmentBlocked("selection_changed")
    element = panel.mw.selection_manager.get_element_by_id(target.context.element_id)
    if element is None:
        raise SegmentAttachmentBlocked("element_missing")
    if not target.element_uuid or element.uuid_val != target.element_uuid:
        raise SegmentAttachmentBlocked("element_replaced")
    if str(getattr(panel, "_selection_context_status", "current")) != "current":
        raise SegmentAttachmentBlocked("selection_context_not_current")
    return element


def _verify_artifacts(receipt: SegmentSaveReceipt) -> None:
    store = ArtifactStore(receipt.target.artifact_root)
    if not receipt.artifacts:
        raise ValueError("Segment bundle has no verified artifacts")
    for item in receipt.artifacts:
        if store.current_digest(item.artifact_ref) != item.sha256:
            raise ValueError(f"Segment artifact missing or changed: {item.artifact_ref}")
    metadata = receipt.metadata
    primary = str(metadata.get("primary_output_artifact_ref") or "")
    path = store.resolve_ref(primary)
    if str(path) != receipt.image_path:
        raise ValueError("Segment primary path does not match its artifact reference")
    digest = next(item.sha256 for item in receipt.artifacts if item.artifact_ref == primary)
    # The primary may be an image view; validate its transitive pixel dependencies.
    ImageArtifactReader(cache_bytes=0).read(path, expected_sha256=digest, verify=True)


def make_segment_receipt(target, metadata, *, error="") -> SegmentSaveReceipt:
    metadata = dict(metadata or {})
    report = metadata.get("write_report", {})
    failed = bool(error or report.get("errors") or not metadata.get("primary_output_artifact_ref"))
    status = BundleStatus.FAILED if failed else BundleStatus.PARTIAL if report.get("warnings") else BundleStatus.SAVED
    artifacts = []
    try:
        store = ArtifactStore(target.artifact_root)
        records = list(report.get("artifacts_written", ())) + list(metadata.get("assets", ()))
        known = {}
        for record in records:
            artifact_ref = str(record.get("artifact_ref") or record.get("ref") or "")
            if not artifact_ref:
                continue
            expected = str(record.get("sha256") or record.get("content_hash") or "")
            digest = store.current_digest(artifact_ref)
            if not digest or (expected and digest != "sha256:" + expected.removeprefix("sha256:")):
                raise ValueError(f"Segment artifact read-back failed: {artifact_ref}")
            known[artifact_ref] = digest
        artifacts = [SegmentArtifact(key, value) for key, value in sorted(known.items())]
    except Exception as exc:
        status, error = BundleStatus.FAILED, str(exc)
    try:
        metadata_json = json.dumps(metadata, ensure_ascii=False, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        # Keep every serializable identity/ref after a late serialization failure.
        # Never stringify invalid canonical data and call the bundle successful.
        retained, invalid = {}, []
        for key, value in metadata.items():
            try:
                json.dumps(value, allow_nan=False)
            except (TypeError, ValueError):
                invalid.append(key)
            else:
                retained[key] = value
        retained["invalid_metadata_fields"] = invalid
        metadata_json = json.dumps(retained, ensure_ascii=False, sort_keys=True, allow_nan=False)
        status, error = BundleStatus.FAILED, f"Metadata serialization failed: {exc}"
    receipt = SegmentSaveReceipt(
        uuid4().hex, target, status,
        AttachmentStatus.PENDING if target.context.element_id and status != BundleStatus.FAILED else AttachmentStatus.NOT_REQUESTED,
        metadata_json, tuple(artifacts),
        "bundle_failed" if status == BundleStatus.FAILED else "", error)
    if status != BundleStatus.FAILED:
        try:
            _verify_artifacts(receipt)
        except Exception as exc:
            receipt = replace(receipt, bundle_status=BundleStatus.FAILED,
                              attachment_status=AttachmentStatus.NOT_REQUESTED,
                              error_code="bundle_verification_failed", error_detail=str(exc))
    return persist_segment_receipt(receipt)


def _assert_receipt_identity(previous: dict, document: dict) -> None:
    for key in ("format", "operation_id", "target", "bundle_metadata", "artifacts"):
        if previous.get(key) != document[key]:
            raise SegmentAttachmentBlocked("receipt_identity_changed")


def _read_expected_receipt(store: ArtifactStore, receipt: SegmentSaveReceipt) -> dict:
    """Verify the exact last acknowledged version, not only immutable identity fields."""
    if not receipt.receipt_sha256:
        raise SegmentAttachmentBlocked("receipt_not_saved")
    try:
        data = store.read_bytes(receipt.receipt_ref, max_bytes=MAX_CANONICAL_JSON_BYTES)
    except FileNotFoundError as exc:
        raise SegmentAttachmentBlocked("receipt_version_conflict") from exc
    if sha256_bytes(data) != receipt.receipt_sha256:
        raise SegmentAttachmentBlocked("receipt_version_conflict")
    # Parse those same verified bytes; a second path read could observe another version.
    document = parse_canonical_json_bytes(data, max_bytes=MAX_CANONICAL_JSON_BYTES)
    _assert_receipt_identity(document, receipt.to_dict())
    return document


def _publish_segment_receipt(receipt: SegmentSaveReceipt) -> SegmentSaveReceipt:
    """Only an acknowledged own write advances the expected diagnostic version."""
    store = ArtifactStore(receipt.target.artifact_root)
    document = receipt.to_dict()
    try:
        if not receipt.receipt_sha256:
            # No acknowledged version means create-only, even after a failed write.
            record = store.write_json(receipt.receipt_ref, document, producer="segment_saver")
        else:
            _read_expected_receipt(store, receipt)
            record = store.replace_json(
                receipt.receipt_ref, document,
                expected_current_digest=receipt.receipt_sha256, producer="segment_saver")
    except (FileExistsError, AtomicStoreConflictError) as exc:
        raise SegmentAttachmentBlocked("receipt_version_conflict") from exc
    return replace(receipt, receipt_error="", receipt_sha256=record.content_sha256)


def persist_segment_receipt(receipt: SegmentSaveReceipt) -> SegmentSaveReceipt:
    """Retain committed output and the previous expected version on publication failure."""
    try:
        return _publish_segment_receipt(receipt)
    except Exception as exc:
        logger.exception("Cannot persist segment save receipt %s", receipt.operation_id)
        return replace(receipt, receipt_error=str(exc))


def _matching_entry(element, receipt):
    metadata = receipt.metadata
    candidates = [entry for entry in element.image_series
                  if str(getattr(entry, "cv_run_id", "")) == metadata["run_id"]]
    if not candidates:
        return None
    if len(candidates) != 1:
        raise SegmentAttachmentBlocked("attachment_identity_conflict")
    entry = candidates[0]
    if (str(getattr(entry, "artifact_ref", "")) != metadata["primary_output_artifact_ref"]
            or str(getattr(entry, "output_kind", "")) != metadata["primary_output_kind"]
            or str(getattr(entry, "image_path", "")) != receipt.image_path):
        raise SegmentAttachmentBlocked("attachment_identity_conflict")
    return entry


def retry_segment_attachment(panel, receipt: SegmentSaveReceipt) -> SegmentSaveReceipt:
    """Retry only the original attachment. Never render or write another bundle."""
    from utils.qt_threading import require_qt_gui_thread
    from PySide6.QtCore import QCoreApplication
    from .cv_saver import append_image_to_element_series

    if not require_qt_gui_thread("attach saved CV segment", logger):
        raise RuntimeError("Segment attachment requires the GUI thread")
    if receipt.bundle_status == BundleStatus.FAILED or not receipt.target.context.element_id:
        return receipt
    # Retry also verifies already-attached receipts; it never reconstructs a lost authority.
    try:
        element = _validate_target(panel, receipt.target)
        _verify_artifacts(receipt)
        if not receipt.receipt_sha256:
            receipt = _publish_segment_receipt(receipt)
        _read_expected_receipt(ArtifactStore(receipt.target.artifact_root), receipt)
        canvas = panel.mw.canvas_controller
        gateway = canvas._project_mutation_gateway()
        if gateway is None:
            raise SegmentAttachmentBlocked("project_history_unavailable")
        existing = _matching_entry(element, receipt)
        created = existing is None
        metadata = receipt.metadata
        if existing is None:
            def attach():
                current = _validate_target(panel, receipt.target)
                _read_expected_receipt(ArtifactStore(receipt.target.artifact_root), receipt)
                entry = append_image_to_element_series(
                    panel.mw, current, receipt.image_path, metadata["annotation_full"],
                    metadata["series_kind"], cv_metadata=metadata,
                    select_element_id=receipt.target.context.element_id,
                    record_project_history=False, request_voice_annotation=False)
                # The legacy helper can swallow append errors. Verify canonical membership.
                current = _validate_target(panel, receipt.target)
                if entry is None or _matching_entry(current, receipt) is not entry:
                    raise RuntimeError("Image-series attachment was not applied")
                from screen_selector.selector.application.annotation_requirement_policy import (
                    ACTION_CV_RESULT_SAVED, TARGET_KIND_IMAGE_SERIES_ENTRY)
                entry.annotation_request_action = ACTION_CV_RESULT_SAVED
                entry.annotation_request_target_kind = TARGET_KIND_IMAGE_SERIES_ENTRY
                return entry
            existing = gateway.run_element_mutation(
                (receipt.target.context.element_id,), attach, label=QCoreApplication.translate("SegmentSaveFeedback", "Прикрепить сохранённый сегмент"))
        result = replace(receipt, attachment_status=AttachmentStatus.ATTACHED,
                         error_code="", error_detail="", feedback_error="")
    except SegmentAttachmentBlocked as exc:
        result = replace(receipt, attachment_status=AttachmentStatus.BLOCKED,
                         error_code=exc.code, error_detail=str(exc))
        if exc.code in {"receipt_version_conflict", "receipt_identity_changed"}:
            # Do not publish even a conflict status over somebody else's diagnostic.
            return replace(result, receipt_error=str(exc))
    except Exception as exc:
        logger.exception("Segment attachment failed; saved bundle retained: %s", receipt.operation_id)
        result = replace(receipt, attachment_status=AttachmentStatus.FAILED,
                         error_code="attachment_failed", error_detail=str(exc))
    else:
        try:
            if created:
                from screen_selector.selector.application.annotation_requirement_policy import (
                    ACTION_CV_RESULT_SAVED, TARGET_KIND_IMAGE_SERIES_ENTRY, request_voice_annotation_on_canvas)
                request_voice_annotation_on_canvas(
                    canvas, target_id=existing.annotation_target_id,
                    target_kind=TARGET_KIND_IMAGE_SERIES_ENTRY, action=ACTION_CV_RESULT_SAVED,
                    has_existing_annotation=bool(str(existing.annotation or "").strip()),
                    metadata={"element_id": receipt.target.context.element_id,
                              "kind": metadata["series_kind"], "cv_run_id": metadata["run_id"]}, logger=logger)
            canvas.trigger_auto_save()
        except Exception as exc:
            # Attachment is already committed. This is not a missing image-series entry.
            result = replace(result, feedback_error=str(exc))
    return persist_segment_receipt(result)
