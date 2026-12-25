"""Segment export receipts; these diagnostics do not grant replay authority."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
from typing import Callable

from screen_selector.shared.selection_context import SelectionContextToken


class BundleStatus(str, Enum):
    FAILED = "failed"
    SAVED = "saved"
    PARTIAL = "partial"


class AttachmentStatus(str, Enum):
    NOT_REQUESTED = "not_requested"
    PENDING = "pending"
    ATTACHED = "attached"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class SegmentTarget:
    context: SelectionContextToken
    project_generation: int
    element_uuid: str
    artifact_root: str
    region_id: str = ""
    # Ephemeral authority, deliberately excluded from the diagnostic document.
    canvas_owner: Callable[[], object] = field(default=lambda: None, repr=False, compare=False)

    def to_dict(self) -> dict:
        return {"selection_context": self.context.to_dict(),
                "project_generation": self.project_generation,
                "element_uuid": self.element_uuid, "artifact_root": self.artifact_root,
                "region_id": self.region_id}


@dataclass(frozen=True)
class SegmentArtifact:
    artifact_ref: str
    sha256: str

    def to_dict(self) -> dict:
        return {"artifact_ref": self.artifact_ref, "sha256": self.sha256}


@dataclass(frozen=True)
class SegmentSaveReceipt:
    operation_id: str
    target: SegmentTarget
    bundle_status: BundleStatus
    attachment_status: AttachmentStatus
    metadata_json: str = "{}"
    artifacts: tuple[SegmentArtifact, ...] = ()
    error_code: str = ""
    error_detail: str = ""
    feedback_error: str = ""
    receipt_error: str = ""
    receipt_sha256: str = ""

    @property
    def metadata(self) -> dict:
        return json.loads(self.metadata_json)

    @property
    def image_path(self) -> str:
        return str(self.metadata.get("primary_output_path") or "")

    @property
    def receipt_ref(self) -> str:
        return f"segment_receipts/{self.operation_id}.json"

    @property
    def can_retry_attachment(self) -> bool:
        return self.bundle_status != BundleStatus.FAILED and self.attachment_status in {
            AttachmentStatus.PENDING, AttachmentStatus.FAILED, AttachmentStatus.BLOCKED}

    @property
    def complete(self) -> bool:
        return (self.bundle_status == BundleStatus.SAVED
                and self.attachment_status == AttachmentStatus.ATTACHED
                and not self.feedback_error and not self.receipt_error)

    def to_dict(self) -> dict:
        return {"format": "screph.cv-segment-save.v1", "operation_id": self.operation_id,
                "target": self.target.to_dict(), "bundle_status": self.bundle_status.value,
                "attachment_status": self.attachment_status.value,
                "bundle_metadata": self.metadata,
                "artifacts": [item.to_dict() for item in self.artifacts],
                "error_code": self.error_code, "error_detail": self.error_detail,
                "feedback_error": self.feedback_error,
                "qualification": "segment bundle and live project attachment; not completed project autosave"}
