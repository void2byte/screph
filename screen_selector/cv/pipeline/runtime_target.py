"""Read-only Run and inspect projection of an already computed CV trace."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from runtime.control import (
    InProcessRuntimeControlClient,
    RuntimeTargetDescriptor,
)
from runtime.inspection import (
    BoundedEphemeralPayloadRegistry,
    InProcessRuntimeInspectionHub,
    RuntimeChannelDescriptor,
    RuntimeChannelKind,
    RuntimeChannelSample,
    FrameReference,
    RuntimePayloadDurability,
    RuntimeProblemProjection,
)
from runtime.workbench import (
    OwnedRuntimeTargetHandle,
    RuntimeCatalogContext,
    RuntimeOpenRequest,
    RuntimeRiskClass,
    RunInspectionTargetDescriptor,
    WorkbenchContractError,
    WorkbenchTargetUnavailableError,
)
from runtime.workbench.frozen_inspection import FrozenInspectionControlBackend

from .runtime_trace_contracts import (
    MAX_TRACE_TOTAL_IMAGE_BYTES,
    CvRuntimeTraceSnapshot,
    CvTracePortPayload,
    CvTraceStage,
)

CV_TRACE_PROVIDER_ID = "screph.cv"
CV_TRACE_TARGET_ID = "screph.cv.runtime_trace"
CV_TRACE_TARGET_VERSION = "1.0"
CV_TRACE_STATE_SCHEMA = "screph.cv.runtime-trace.state.v1"


def _identity_digest(*parts: str) -> str:
    value = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _stage_preview_channel_id(stage_id: str) -> str:
    return f"cv.stage.{_identity_digest(stage_id)[:24]}.preview"


def _stage_detail_channel_id(stage_id: str) -> str:
    return f"cv.stage.{_identity_digest(stage_id)[:24]}.details"


def _port_channel_id(stage_id: str, payload: CvTracePortPayload) -> str:
    digest = _identity_digest(stage_id, payload.direction, payload.port_key)
    return f"cv.stage.{digest[:24]}.port"


def _payload_channel_kind(kind: str) -> RuntimeChannelKind:
    normalized = str(kind or "").strip().lower()
    return {
        "image": RuntimeChannelKind.DERIVED_FRAME,
        "preview": RuntimeChannelKind.DERIVED_FRAME,
        "mask": RuntimeChannelKind.MASK,
        "contours": RuntimeChannelKind.OVERLAY,
        "detections": RuntimeChannelKind.DETECTIONS,
        "elements": RuntimeChannelKind.TABLE,
        "text": RuntimeChannelKind.TEXT,
    }.get(normalized, RuntimeChannelKind.TABLE)


class CvRuntimeTraceControlBackend(FrozenInspectionControlBackend):
    """Attach to one immutable trace and publish it without executing CV."""

    def __init__(
        self,
        *,
        snapshot: CvRuntimeTraceSnapshot,
        inspection_hub: InProcessRuntimeInspectionHub,
        target_instance_id: str | None = None,
    ) -> None:
        if not isinstance(snapshot, CvRuntimeTraceSnapshot):
            raise TypeError("snapshot must be a CvRuntimeTraceSnapshot")
        self._snapshot_value = snapshot
        self._inspection_hub = inspection_hub
        instance_id = (
            target_instance_id
            or f"cv-trace-{snapshot.trace_revision[7:31]}-{uuid.uuid4().hex[:8]}"
        )
        target = RuntimeTargetDescriptor(
            target_kind=CV_TRACE_TARGET_ID,
            target_instance_id=instance_id,
            owner_id=CV_TRACE_PROVIDER_ID,
            display_name="CV execution trace",
            state_schema_version=CV_TRACE_STATE_SCHEMA,
            capabilities=(),
            metadata={
                "read_only": True,
                "executes_pipeline": False,
                "trace_id": self._snapshot_value.trace_id,
                "trace_revision": self._snapshot_value.trace_revision,
                "runtime_kind": self._snapshot_value.runtime_kind,
            },
        )
        warning_count = sum(len(stage.warnings) for stage in snapshot.stages)
        super().__init__(
            target=target,
            state={
                "state": "loaded",
                "read_only": True,
                "executes_pipeline": False,
                "trace_id": snapshot.trace_id,
                "trace_revision": snapshot.trace_revision,
                "runtime_kind": snapshot.runtime_kind,
                "stage_count": len(snapshot.stages),
                "warning_count": warning_count,
                "image_bytes": snapshot.total_image_bytes,
            },
            inspection_hub=inspection_hub,
            channels=self._inspection_channels(),
            publish_snapshot=self._publish_trace,
        )

    def _inspection_channels(self) -> tuple[RuntimeChannelDescriptor, ...]:
        channels: list[RuntimeChannelDescriptor] = []
        for stage in self._snapshot_value.stages:
            stage_metadata = {
                "stage_id": stage.stage_id,
                "stage_type": stage.stage_type,
                "stage_order": stage.order,
                "status": stage.status,
            }
            if stage.image is not None:
                channels.append(
                    RuntimeChannelDescriptor(
                        channel_id=_stage_preview_channel_id(stage.stage_id),
                        owner_id=CV_TRACE_PROVIDER_ID,
                        display_name=f"{stage.title} · preview",
                        kind=RuntimeChannelKind.DERIVED_FRAME,
                        schema_version="screph.cv.stage-preview.v1",
                        durability=RuntimePayloadDurability.EPHEMERAL,
                        stage_id=stage.stage_id,
                        coordinate_space=(
                            f"{self._snapshot_value.trace_id}.stage."
                            f"{_identity_digest(stage.stage_id)[:16]}.pixels"
                        ),
                        metadata=stage_metadata,
                    )
                )
            channels.append(
                RuntimeChannelDescriptor(
                    channel_id=_stage_detail_channel_id(stage.stage_id),
                    owner_id=CV_TRACE_PROVIDER_ID,
                    display_name=f"{stage.title} · details",
                    kind=RuntimeChannelKind.TABLE,
                    schema_version="screph.cv.stage-details.v1",
                    durability=RuntimePayloadDurability.INLINE,
                    stage_id=stage.stage_id,
                    problem_projection=RuntimeProblemProjection(
                        collection_field="warnings",
                    ),
                    metadata=stage_metadata,
                )
            )
            for payload in stage.payloads:
                channels.append(
                    RuntimeChannelDescriptor(
                        channel_id=_port_channel_id(stage.stage_id, payload),
                        owner_id=CV_TRACE_PROVIDER_ID,
                        display_name=(
                            f"{stage.title} · {payload.direction} · {payload.label}"
                        ),
                        kind=_payload_channel_kind(payload.kind),
                        schema_version="screph.cv.stage-port-summary.v1",
                        durability=RuntimePayloadDurability.INLINE,
                        stage_id=stage.stage_id,
                        metadata={
                            **stage_metadata,
                            "direction": payload.direction,
                            "port_key": payload.port_key,
                            "payload_kind": payload.kind,
                        },
                    )
                )
        return tuple(channels)

    def _publish_trace(self, session_id: str) -> None:
        sequence = 0
        for stage in self._snapshot_value.stages:
            frame_ref = self._frame_ref(session_id, stage)
            if stage.image is not None:
                channel_id = _stage_preview_channel_id(stage.stage_id)
                handle = self._inspection_hub.payload_registry.publish(
                    session_id=session_id,
                    channel_id=channel_id,
                    payload=stage.image.pixels,
                    media_type="application/x-screph-bgra8",
                    frame_ref=frame_ref,
                )
                sequence += 1
                self._inspection_hub.publish(
                    RuntimeChannelSample(
                        session_id=session_id,
                        channel_id=channel_id,
                        sequence=sequence,
                        frame_ref=frame_ref,
                        payload_ref=handle,
                        inline_payload={
                            "width": stage.image.width,
                            "height": stage.image.height,
                            "stride": stage.image.stride,
                            "pixel_format": stage.image.pixel_format,
                            "content_digest": stage.image.content_digest,
                            "stage_id": stage.stage_id,
                        },
                    )
                )
            sequence += 1
            self._inspection_hub.publish(
                RuntimeChannelSample(
                    session_id=session_id,
                    channel_id=_stage_detail_channel_id(stage.stage_id),
                    sequence=sequence,
                    frame_ref=frame_ref,
                    inline_payload=self._stage_detail_payload(stage),
                )
            )
            for payload in stage.payloads:
                sequence += 1
                self._inspection_hub.publish(
                    RuntimeChannelSample(
                        session_id=session_id,
                        channel_id=_port_channel_id(stage.stage_id, payload),
                        sequence=sequence,
                        frame_ref=frame_ref,
                        inline_payload={
                            "stage_id": stage.stage_id,
                            "direction": payload.direction,
                            "port_key": payload.port_key,
                            "label": payload.label,
                            "kind": payload.kind,
                            "available": payload.available,
                            "summary": payload.summary,
                            "debug": dict(payload.debug),
                            "table": dict(payload.table),
                        },
                    )
                )

    def _frame_ref(self, session_id: str, stage: CvTraceStage) -> FrameReference:
        image_revision = (
            stage.image.content_digest
            if stage.image is not None
            else self._snapshot_value.trace_revision
        )
        return FrameReference(
            session_id=session_id,
            source_id=self._snapshot_value.trace_id,
            frame_id=f"{self._snapshot_value.trace_id}:frame:0",
            sequence=0,
            coordinate_space_revision=image_revision,
            metadata={
                "stage_id": stage.stage_id,
                "stage_type": stage.stage_type,
                "trace_revision": self._snapshot_value.trace_revision,
            },
        )

    @staticmethod
    def _stage_detail_payload(stage: CvTraceStage) -> dict[str, Any]:
        return {
            "stage_id": stage.stage_id,
            "stage_type": stage.stage_type,
            "title": stage.title,
            "order": stage.order,
            "status": stage.status,
            "execution_ms": stage.execution_ms,
            "mask_coverage": stage.mask_coverage,
            "warnings": list(stage.warnings),
            "details": dict(stage.details),
            "payload_count": len(stage.payloads),
        }

class CvRuntimeTraceTargetProvider:
    def __init__(self, snapshot: CvRuntimeTraceSnapshot | None = None) -> None:
        if snapshot is not None and not isinstance(snapshot, CvRuntimeTraceSnapshot):
            raise TypeError("snapshot must be a CvRuntimeTraceSnapshot")
        self._snapshot = snapshot

    @property
    def provider_id(self) -> str:
        return CV_TRACE_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        mode_ids = ("general", "gui_automation", "industrial", "uav")
        mode_supported = context.program_mode in mode_ids
        ready = mode_supported and self._snapshot is not None
        if not mode_supported:
            blocking_reason = (
                f"CV execution trace is unavailable in mode {context.program_mode}"
            )
        elif self._snapshot is None:
            blocking_reason = "Open Runtime from an existing CV pipeline trace"
        else:
            blocking_reason = None
        channel_kinds: list[RuntimeChannelKind] = []
        if self._snapshot is not None:
            for channel in self._channel_kinds(self._snapshot):
                if channel not in channel_kinds:
                    channel_kinds.append(channel)
        metadata: dict[str, object] = {
            "read_only": True,
            "executes_pipeline": False,
        }
        if self._snapshot is not None:
            metadata.update(
                {
                    "trace_id": self._snapshot.trace_id,
                    "trace_revision": self._snapshot.trace_revision,
                    "runtime_kind": self._snapshot.runtime_kind,
                    "stage_count": len(self._snapshot.stages),
                }
            )
        return (
            RunInspectionTargetDescriptor(
                target_id=CV_TRACE_TARGET_ID,
                provider_id=self.provider_id,
                target_version=CV_TRACE_TARGET_VERSION,
                display_name="CV execution trace",
                description=(
                    "Read-only inspection of the already computed CV stages; "
                    "the pipeline is not executed again."
                ),
                mode_ids=mode_ids,
                risk_class=RuntimeRiskClass.READ_ONLY,
                channel_kinds=tuple(channel_kinds),
                actions=(),
                available=mode_supported,
                ready=ready,
                blocking_reason=blocking_reason,
                display_order=5,
                metadata=metadata,
            ),
        )

    def open_target(
        self,
        request: RuntimeOpenRequest,
        context: RuntimeCatalogContext,
    ) -> OwnedRuntimeTargetHandle:
        descriptor = self.descriptors(context)[0]
        if (
            request.target_id != CV_TRACE_TARGET_ID
            or request.provider_id != self.provider_id
            or request.target_version != CV_TRACE_TARGET_VERSION
        ):
            raise WorkbenchContractError("CV execution trace target identity mismatch")
        if request.configuration or request.source is not None or request.subjects:
            raise WorkbenchContractError(
                "CV execution trace target accepts only its owner-bound frozen snapshot"
            )
        if not descriptor.available or not descriptor.ready or self._snapshot is None:
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "CV execution trace is unavailable"
            )
        registry = BoundedEphemeralPayloadRegistry(
            max_payloads=max(1, len(self._snapshot.stages)),
            max_total_bytes=max(
                1,
                min(
                    MAX_TRACE_TOTAL_IMAGE_BYTES,
                    max(self._snapshot.total_image_bytes, 1),
                ),
            ),
        )
        hub = InProcessRuntimeInspectionHub(registry)
        backend = CvRuntimeTraceControlBackend(
            snapshot=self._snapshot,
            inspection_hub=hub,
        )
        client = InProcessRuntimeControlClient(backend, close_backend=True)

        def close_target() -> None:
            try:
                client.close()
            finally:
                hub.close()

        return OwnedRuntimeTargetHandle(
            descriptor=descriptor,
            control_client=client,
            inspection_port=hub,
            close_callback=close_target,
        )

    @staticmethod
    def _channel_kinds(
        snapshot: CvRuntimeTraceSnapshot,
    ) -> tuple[RuntimeChannelKind, ...]:
        kinds: list[RuntimeChannelKind] = [RuntimeChannelKind.TABLE]
        if any(stage.image is not None for stage in snapshot.stages):
            kinds.insert(0, RuntimeChannelKind.DERIVED_FRAME)
        for stage in snapshot.stages:
            for payload in stage.payloads:
                kind = _payload_channel_kind(payload.kind)
                if kind not in kinds:
                    kinds.append(kind)
        return tuple(kinds)


__all__ = [
    "CV_TRACE_PROVIDER_ID",
    "CV_TRACE_STATE_SCHEMA",
    "CV_TRACE_TARGET_ID",
    "CV_TRACE_TARGET_VERSION",
    "CvRuntimeTraceControlBackend",
    "CvRuntimeTraceTargetProvider",
]
