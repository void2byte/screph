"""Owner-backed publication of one exact typed Sequence result slice."""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from typing import Protocol

from screen_selector.cv.temporal.export import (
    TEMPORAL_EVIDENCE_HANDOFF_MAX_FRAMES,
    TemporalEvidenceHandoffReceipt,
    TemporalEvidenceHandoffRequest,
)
from screen_selector.cv.temporal.output_schema import TemporalOutputSchema

from ..contracts import (
    SequenceContext,
    SequenceFramePairRef,
    SequenceOutputPresentation,
    SequencePresentationStatus,
    SequenceResultPresentation,
    SequenceRunDetail,
    SequenceSelection,
    SequenceTaskProfileSnapshot,
    SequenceWindowRef,
)


class SequenceEvidenceQueryLike(Protocol):
    def get_context_output_schemas(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> tuple[TemporalOutputSchema, ...]: ...

    def query_context_presentation(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        max_points: int = 200,
        viewport: tuple[int, int] | None = None,
        selection: SequenceSelection | None = None,
    ) -> SequenceResultPresentation: ...


class TemporalEvidenceExportLike(Protocol):
    def export_evidence_handoff(
        self,
        request: TemporalEvidenceHandoffRequest,
        path: str | Path,
    ) -> TemporalEvidenceHandoffReceipt: ...


class SequenceEvidenceHandoffAdapter:
    """Revalidates the typed projection before delegating publication."""

    def __init__(
        self,
        run_query: SequenceEvidenceQueryLike,
        export_service: TemporalEvidenceExportLike,
    ) -> None:
        self._run_query = run_query
        self._export_service = export_service

    def export(
        self,
        context: SequenceContext,
        profile: SequenceTaskProfileSnapshot,
        run_detail: SequenceRunDetail,
        selection: SequenceSelection,
        presentation: SequenceResultPresentation,
        path: str | Path,
    ) -> TemporalEvidenceHandoffReceipt:
        if profile.canonical_mapping_available:
            raise ValueError(
                "Mapped Sequence output must use its owner-backed "
                "review/apply path."
            )
        if (
            run_detail.project_ref != context.project_ref
            or run_detail.timeline_id != context.timeline_id
            or run_detail.timeline_revision != context.timeline_revision
            or run_detail.status != "completed"
            or run_detail.stale
        ):
            raise ValueError(
                "Evidence handoff requires a completed non-stale run in "
                "the exact Sequence context."
            )
        if (
            selection.context_digest != context.digest
            or selection.run_id != run_detail.run_id
            or presentation.context_digest != context.digest
            or presentation.run_id != run_detail.run_id
        ):
            raise ValueError(
                "Sequence evidence selection/presentation identity mismatch."
            )
        start_frame, end_frame, anchor_frame, selection_kind = (
            _selection_identity(selection)
        )
        frame_count = end_frame - start_frame + 1
        if frame_count > TEMPORAL_EVIDENCE_HANDOFF_MAX_FRAMES:
            raise ValueError(
                "Sequence evidence selection exceeds the bounded export "
                "contract."
            )
        current_output = _ready_output(presentation)

        exact = self._run_query.query_context_presentation(
            context,
            run_detail.run_id,
            max_points=frame_count,
            viewport=(start_frame, end_frame),
            selection=selection,
        )
        if (
            exact.context_digest != context.digest
            or exact.run_id != run_detail.run_id
            or exact.anchor_frame != anchor_frame
            or exact.status is not SequencePresentationStatus.READY
            or exact.run_status != "completed"
            or exact.downsampled
            or exact.viewport_start != start_frame
            or exact.viewport_end != end_frame
        ):
            raise ValueError(
                "Exact bounded Sequence evidence re-query is not ready."
            )
        exact_output = _ready_output(exact)
        if (
            exact_output.output_kind != current_output.output_kind
            or exact_output.schema_version
            != current_output.schema_version
            or exact_output.alignment != current_output.alignment
            or exact_output.coordinate_space
            != current_output.coordinate_space
            or exact_output.clock_domain != current_output.clock_domain
            or exact_output.view_kind != current_output.view_kind
            or exact_output.input_kind != selection_kind
            or exact_output.input_start_frame != start_frame
            or exact_output.input_end_frame != end_frame
            or exact_output.anchor_frame != anchor_frame
        ):
            raise ValueError(
                "Sequence typed output contract changed before export."
            )

        schemas = self._run_query.get_context_output_schemas(
            context,
            run_detail.run_id,
        )
        matching = tuple(
            item
            for item in schemas
            if item.output_kind == exact_output.output_kind
        )
        if len(matching) != 1:
            raise ValueError(
                "Sequence evidence requires one exact persisted output "
                "schema."
            )
        schema = matching[0]
        if (
            schema.schema_version != exact_output.schema_version
            or schema.alignment.value != exact_output.alignment
            or schema.coordinate_space != exact_output.coordinate_space
            or schema.clock_domain != exact_output.clock_domain
            or schema.preferred_presentation.value
            != exact_output.view_kind.value
        ):
            raise ValueError(
                "Sequence presentation/persisted schema mismatch."
            )
        schema_digest = hashlib.sha256(
            json.dumps(
                schema.to_dict(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        request = TemporalEvidenceHandoffRequest(
            run_id=run_detail.run_id,
            processor_id=run_detail.processor_id,
            project_ref=context.project_ref,
            project_revision=context.project_revision,
            timeline_id=context.timeline_id,
            timeline_revision=context.timeline_revision,
            input_snapshot_hash=run_detail.input_snapshot_hash,
            config_hash=run_detail.config_hash,
            recipe_hash=run_detail.recipe_hash,
            implementation_id=run_detail.implementation_id,
            runtime_id=run_detail.runtime_id,
            selection_kind=selection_kind,
            start_frame=start_frame,
            end_frame=end_frame,
            anchor_frame=anchor_frame,
            output_kind=exact_output.output_kind,
            output_schema_version=exact_output.schema_version,
            output_schema_digest=schema_digest,
            alignment=exact_output.alignment,
            coordinate_space=exact_output.coordinate_space,
            clock_domain=exact_output.clock_domain,
            view_kind=exact_output.view_kind.value,
            typed_presentation=asdict(exact_output),
        )
        return self._export_service.export_evidence_handoff(request, path)


def _selection_identity(
    selection: SequenceSelection,
) -> tuple[int, int, int, str]:
    input_ref = selection.input_ref
    if isinstance(input_ref, SequenceFramePairRef):
        return (
            input_ref.reference.timeline_frame_index,
            input_ref.target.timeline_frame_index,
            input_ref.anchor.timeline_frame_index,
            "pair",
        )
    if isinstance(input_ref, SequenceWindowRef):
        return (
            input_ref.first.timeline_frame_index,
            input_ref.last.timeline_frame_index,
            input_ref.anchor.timeline_frame_index,
            "window",
        )
    raise ValueError(
        "Sequence evidence handoff requires an exact pair or window."
    )


def _ready_output(
    presentation: SequenceResultPresentation,
) -> SequenceOutputPresentation:
    output = presentation.output_presentation
    if (
        presentation.status is not SequencePresentationStatus.READY
        or output is None
        or output.status is not SequencePresentationStatus.READY
        or output.issue_codes
    ):
        raise ValueError(
            "Only a ready schema-valid typed output can be exported."
        )
    return output


__all__ = [
    "SequenceEvidenceHandoffAdapter",
    "SequenceEvidenceQueryLike",
    "TemporalEvidenceExportLike",
]
