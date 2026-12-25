"""Sequential adapter for explicitly headless-compatible frame pipelines."""

from __future__ import annotations

from copy import deepcopy

from screen_selector.capture.application.temporal_reader import DecodedFramePacket
from screen_selector.cv.methods.core.types import CVFrame, is_problem_status
from screen_selector.cv.pipeline.compiler import CompiledLinearPlan, compile_pipeline_spec
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec

from ..contracts import (
    TemporalExecutionCapability,
    TemporalExecutionContext,
    TemporalObservation,
)
from ..output_schema import (
    TemporalOutputAlignment,
    TemporalOutputField,
    TemporalOutputSchema,
    TemporalPresentationKind,
    TemporalValueKind,
)


FRAME_PIPELINE_RESULT_OUTPUT_KIND = "frame_pipeline_result"
FRAME_PIPELINE_RESULT_SCHEMA_VERSION = (
    "screph.temporal.frame_pipeline_result.summary.v1"
)
FRAME_PIPELINE_RESULT_COORDINATE_SPACE = "timeline_frame"
FRAME_PIPELINE_RESULT_CLOCK_DOMAIN = "timeline_frame"
FRAME_PIPELINE_RESULT_UNITS = {
    "trace_steps": "count",
    "contour_count": "count",
}
FRAME_PIPELINE_RESULT_SCHEMA = TemporalOutputSchema(
    output_kind=FRAME_PIPELINE_RESULT_OUTPUT_KIND,
    schema_version=FRAME_PIPELINE_RESULT_SCHEMA_VERSION,
    alignment=TemporalOutputAlignment.FRAME,
    presentation_kinds=(TemporalPresentationKind.TABLE,),
    preferred_presentation=TemporalPresentationKind.TABLE,
    coordinate_space=FRAME_PIPELINE_RESULT_COORDINATE_SPACE,
    clock_domain=FRAME_PIPELINE_RESULT_CLOCK_DOMAIN,
    fields=(
        TemporalOutputField(
            "status",
            "Status",
            TemporalValueKind.TEXT,
            role="status",
        ),
        TemporalOutputField(
            "trace_steps",
            "Trace steps",
            TemporalValueKind.INTEGER,
            unit=FRAME_PIPELINE_RESULT_UNITS["trace_steps"],
        ),
        TemporalOutputField(
            "has_mask",
            "Has mask",
            TemporalValueKind.BOOLEAN,
        ),
        TemporalOutputField(
            "contour_count",
            "Contours",
            TemporalValueKind.INTEGER,
            unit=FRAME_PIPELINE_RESULT_UNITS["contour_count"],
        ),
    ),
)


def validate_headless_frame_plan(plan: CompiledLinearPlan) -> None:
    """Use the same readiness gate in the Sequence catalog and executor."""
    if not plan.compatible:
        raise ValueError("Frame pipeline preflight failed: " + plan.issue_message)
    if not plan.operations:
        raise ValueError("Frame pipeline requires at least one enabled step.")
    issues = [
        f"step {operation.step_type!r} is not headless-compatible"
        for operation in plan.operations
        if not operation.implementation.get_descriptor().supports_headless
    ]
    if issues:
        raise ValueError("Frame pipeline preflight failed: " + "; ".join(issues))


class FramePipelineTemporalProcessor:
    temporal_capability = TemporalExecutionCapability.STATELESS_FRAME

    def __init__(
        self,
        spec: PipelineSpec,
        *,
        processor_id: str = "",
    ) -> None:
        self._spec = deepcopy(spec)
        self._compiled_plan = compile_pipeline_spec(self._spec)
        pipeline_id = str(self._spec.metadata.get("id") or "unnamed")
        self.processor_id = (
            str(processor_id or "").strip()
            or f"screph.frame_pipeline.{pipeline_id}.v1"
        )
        self.execution_provenance = {
            "output_schemas": [
                FRAME_PIPELINE_RESULT_SCHEMA.to_dict()
            ],
            "frame_pipeline": {
                "compiled_plan_digest": self._compiled_plan.plan_digest,
                "compiled_plan": self._compiled_plan.to_digest_payload(),
            },
        }
        self._open = False

    def open(self, context: TemporalExecutionContext) -> None:
        del context
        validate_headless_frame_plan(self._compiled_plan)
        self._open = True

    def process(self, packet: DecodedFramePacket) -> TemporalObservation:
        if not self._open or packet.image is None:
            raise RuntimeError("Frame pipeline requires an open image packet.")
        frame, trace = run_pipeline_on_frame_traced(
            CVFrame.from_roi_image(
                packet.image,
                source_identity=packet.source_frame_ref.to_dict(),
            ),
            self._spec,
            panel=None,
            compiled_plan=self._compiled_plan,
        )
        if is_problem_status(frame.status):
            raise RuntimeError(
                "; ".join(issue.message for issue in frame.issues)
                or "Headless frame pipeline failed."
            )
        return TemporalObservation(
            packet.sequence_number,
            packet.source_frame_ref,
            FRAME_PIPELINE_RESULT_OUTPUT_KIND,
            {
                "schema_version": FRAME_PIPELINE_RESULT_SCHEMA_VERSION,
                "coordinate_space": FRAME_PIPELINE_RESULT_COORDINATE_SPACE,
                "clock_domain": FRAME_PIPELINE_RESULT_CLOCK_DOMAIN,
                "units": dict(FRAME_PIPELINE_RESULT_UNITS),
                "status": frame.status.value,
                "metrics": dict(frame.metrics),
                "trace_steps": len(trace),
                "has_mask": frame.mask is not None,
                "contour_count": len(frame.contours or ()),
            },
        )

    def reset(self, reason: str) -> None:
        del reason

    def close(self, reason: str) -> None:
        del reason
        self._open = False

    def flush(self) -> tuple[TemporalObservation, ...]:
        return ()


__all__ = [
    "FRAME_PIPELINE_RESULT_CLOCK_DOMAIN",
    "FRAME_PIPELINE_RESULT_COORDINATE_SPACE",
    "FRAME_PIPELINE_RESULT_OUTPUT_KIND",
    "FRAME_PIPELINE_RESULT_SCHEMA",
    "FRAME_PIPELINE_RESULT_SCHEMA_VERSION",
    "FRAME_PIPELINE_RESULT_UNITS",
    "FramePipelineTemporalProcessor",
    "validate_headless_frame_plan",
]
