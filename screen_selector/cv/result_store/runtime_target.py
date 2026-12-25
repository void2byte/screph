"""Read-only Run and inspect target for exact Temporal Result Store runs."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping

from runtime.control import (
    InProcessRuntimeControlClient,
    RuntimeTargetDescriptor,
)
from runtime.inspection import (
    ArtifactPayloadRef,
    BoundedEphemeralPayloadRegistry,
    InProcessRuntimeInspectionHub,
    RuntimeChannelDescriptor,
    RuntimeChannelKind,
    RuntimeChannelSample,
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

from .runtime_evidence_contracts import (
    TEMPORAL_RUNTIME_EVIDENCE_SCHEMA,
    TemporalEvidenceCatalogPage,
    TemporalRunEvidenceRef,
    TemporalRunEvidenceSnapshot,
)

TEMPORAL_RESULT_PROVIDER_ID = "screph.cv.temporal"
TEMPORAL_RESULT_TARGET_ID = "screph.cv.temporal_result"
TEMPORAL_RESULT_TARGET_VERSION = "1.0"
TEMPORAL_RESULT_STATE_SCHEMA = "screph.cv.temporal-result.state.v1"

TEMPORAL_OWNER_REF_CHANNEL = "temporal.run.owner_ref"
TEMPORAL_SUMMARY_CHANNEL = "temporal.run.summary"
TEMPORAL_OUTPUTS_CHANNEL = "temporal.run.outputs"
TEMPORAL_ENTITIES_CHANNEL = "temporal.run.entities"
TEMPORAL_ISSUES_CHANNEL = "temporal.run.issues"


def _channels() -> tuple[RuntimeChannelDescriptor, ...]:
    return (
        RuntimeChannelDescriptor(
            channel_id=TEMPORAL_OWNER_REF_CHANNEL,
            owner_id=TEMPORAL_RESULT_PROVIDER_ID,
            display_name="Temporal run · owner evidence",
            kind=RuntimeChannelKind.ARTIFACT,
            schema_version=TEMPORAL_RUNTIME_EVIDENCE_SCHEMA,
            durability=RuntimePayloadDurability.ARTIFACT,
        ),
        RuntimeChannelDescriptor(
            channel_id=TEMPORAL_SUMMARY_CHANNEL,
            owner_id=TEMPORAL_RESULT_PROVIDER_ID,
            display_name="Temporal run · summary",
            kind=RuntimeChannelKind.TABLE,
            schema_version="screph.cv.temporal-summary.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TEMPORAL_OUTPUTS_CHANNEL,
            owner_id=TEMPORAL_RESULT_PROVIDER_ID,
            display_name="Temporal run · output channels",
            kind=RuntimeChannelKind.TABLE,
            schema_version="screph.cv.temporal-output-catalog.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TEMPORAL_ENTITIES_CHANNEL,
            owner_id=TEMPORAL_RESULT_PROVIDER_ID,
            display_name="Temporal run · entities",
            kind=RuntimeChannelKind.TABLE,
            schema_version="screph.cv.temporal-entity-catalog.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TEMPORAL_ISSUES_CHANNEL,
            owner_id=TEMPORAL_RESULT_PROVIDER_ID,
            display_name="Temporal run · issues",
            kind=RuntimeChannelKind.TABLE,
            schema_version="screph.cv.temporal-issue-catalog.v1",
            durability=RuntimePayloadDurability.INLINE,
            problem_projection=RuntimeProblemProjection(
                collection_field="items",
                message_field="message_preview",
                default_severity="info",
            ),
        ),
    )


def _publish_evidence(
    hub: InProcessRuntimeInspectionHub,
    snapshot: TemporalRunEvidenceSnapshot,
    session_id: str,
) -> None:
    owner_ref = snapshot.evidence_ref
    artifact_ref = ArtifactPayloadRef(
        owner_id=owner_ref.owner_id,
        artifact_id=owner_ref.run_id,
        artifact_revision=owner_ref.commit_revision,
        digest=owner_ref.commit_revision,
        schema_version=snapshot.schema_version,
        media_type="application/vnd.screph.temporal-run+json",
        metadata={
            "status": snapshot.status,
            "document_revisions": _mutable_json(snapshot.document_revisions),
        },
    )
    hub.publish(
        RuntimeChannelSample(
            session_id=session_id,
            channel_id=TEMPORAL_OWNER_REF_CHANNEL,
            sequence=1,
            payload_ref=artifact_ref,
            inline_payload={
                "run_id": owner_ref.run_id,
                "commit_revision": owner_ref.commit_revision,
                "owner_id": owner_ref.owner_id,
            },
        )
    )
    hub.publish(
        RuntimeChannelSample(
            session_id=session_id,
            channel_id=TEMPORAL_SUMMARY_CHANNEL,
            sequence=2,
            inline_payload={
                **_mutable_json(snapshot.summary),
                "document_revisions": _mutable_json(
                    snapshot.document_revisions
                ),
            },
        )
    )
    by_section = {catalog.section: catalog for catalog in snapshot.catalogs}
    for sequence, (section, channel_id) in enumerate(
        (
            ("outputs", TEMPORAL_OUTPUTS_CHANNEL),
            ("entities", TEMPORAL_ENTITIES_CHANNEL),
            ("issues", TEMPORAL_ISSUES_CHANNEL),
        ),
        start=3,
    ):
        hub.publish(
            RuntimeChannelSample(
                session_id=session_id,
                channel_id=channel_id,
                sequence=sequence,
                inline_payload=_catalog_payload(by_section[section]),
            )
        )


def _catalog_payload(page: TemporalEvidenceCatalogPage) -> dict:
    return {
        "section": page.section,
        "items": _mutable_json(page.items),
        "shown_count": len(page.items),
        "total_count": page.total_count,
        "next_cursor": page.next_cursor,
        "truncated": page.truncated,
    }


def _mutable_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _mutable_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_mutable_json(item) for item in value]
    return value


class TemporalResultRuntimeTargetProvider:
    def __init__(self, evidence_ref: TemporalRunEvidenceRef | None = None) -> None:
        if evidence_ref is not None and not isinstance(
            evidence_ref,
            TemporalRunEvidenceRef,
        ):
            raise TypeError("evidence_ref must be a TemporalRunEvidenceRef")
        self._evidence_ref = evidence_ref

    @property
    def provider_id(self) -> str:
        return TEMPORAL_RESULT_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        mode_ids = ("general", "industrial", "uav")
        mode_supported = context.program_mode in mode_ids
        ready = mode_supported and self._evidence_ref is not None
        if not mode_supported:
            blocking_reason = (
                "Temporal results are unavailable in mode "
                f"{context.program_mode}"
            )
        elif self._evidence_ref is None:
            blocking_reason = "Open Runtime from an exact Temporal Result Store run"
        else:
            blocking_reason = None
        metadata: dict[str, object] = {
            "read_only": True,
            "executes_temporal_runner": False,
            "result_owner": "screph.cv.temporal_store",
        }
        if self._evidence_ref is not None:
            metadata.update(
                {
                    "run_id": self._evidence_ref.run_id,
                    "commit_revision": self._evidence_ref.commit_revision,
                }
            )
        return (
            RunInspectionTargetDescriptor(
                target_id=TEMPORAL_RESULT_TARGET_ID,
                provider_id=self.provider_id,
                target_version=TEMPORAL_RESULT_TARGET_VERSION,
                display_name="Temporal result",
                description=(
                    "Read-only bounded view of one exact committed Temporal "
                    "Result Store run."
                ),
                mode_ids=mode_ids,
                risk_class=RuntimeRiskClass.READ_ONLY,
                channel_kinds=(
                    RuntimeChannelKind.ARTIFACT,
                    RuntimeChannelKind.TABLE,
                ),
                actions=(),
                available=mode_supported,
                ready=ready,
                blocking_reason=blocking_reason,
                display_order=6,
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
            request.target_id != TEMPORAL_RESULT_TARGET_ID
            or request.provider_id != self.provider_id
            or request.target_version != TEMPORAL_RESULT_TARGET_VERSION
        ):
            raise WorkbenchContractError("Temporal result target identity mismatch")
        if request.configuration or request.source is not None or request.subjects:
            raise WorkbenchContractError(
                "Temporal result accepts only its owner-bound exact evidence ref"
            )
        if not descriptor.available or not descriptor.ready or self._evidence_ref is None:
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "Temporal result is unavailable"
            )

        from screen_selector.cv.result_store.runtime_evidence_adapter import (
            load_temporal_run_evidence,
        )
        from screen_selector.cv.result_store.temporal_retention import (
            acquire_temporal_run_reader_lease,
        )

        lease = acquire_temporal_run_reader_lease(
            self._evidence_ref.store_root,
            self._evidence_ref.run_id,
        )
        try:
            snapshot = load_temporal_run_evidence(self._evidence_ref)
            registry = BoundedEphemeralPayloadRegistry(
                max_payloads=1,
                max_total_bytes=1,
            )
            hub = InProcessRuntimeInspectionHub(registry)
            target_instance_id = (
                "temporal-result-"
                + hashlib.sha256(
                    (
                        self._evidence_ref.run_id
                        + "\x1f"
                        + self._evidence_ref.commit_revision
                    ).encode("utf-8")
                ).hexdigest()[:24]
                + "-"
                + uuid.uuid4().hex[:8]
            )
            control_target = RuntimeTargetDescriptor(
                target_kind=TEMPORAL_RESULT_TARGET_ID,
                target_instance_id=target_instance_id,
                owner_id=TEMPORAL_RESULT_PROVIDER_ID,
                display_name="Temporal result",
                state_schema_version=TEMPORAL_RESULT_STATE_SCHEMA,
                capabilities=(),
                metadata={
                    "read_only": True,
                    "executes_temporal_runner": False,
                    "run_id": snapshot.evidence_ref.run_id,
                    "commit_revision": snapshot.evidence_revision,
                },
            )
            backend = FrozenInspectionControlBackend(
                target=control_target,
                state={
                    "state": "loaded",
                    "read_only": True,
                    "executes_temporal_runner": False,
                    "run_id": snapshot.evidence_ref.run_id,
                    "commit_revision": snapshot.evidence_revision,
                    "status": snapshot.status,
                    "coverage": _mutable_json(
                        snapshot.summary.get("coverage") or {}
                    ),
                },
                inspection_hub=hub,
                channels=_channels(),
                publish_snapshot=lambda session_id: _publish_evidence(
                    hub,
                    snapshot,
                    session_id,
                ),
            )
            client = InProcessRuntimeControlClient(backend, close_backend=True)
        except Exception:
            lease.close()
            raise

        def close_target() -> None:
            try:
                client.close()
            finally:
                try:
                    hub.close()
                finally:
                    lease.close()

        return OwnedRuntimeTargetHandle(
            descriptor=descriptor,
            control_client=client,
            inspection_port=hub,
            close_callback=close_target,
        )


class TemporalRuntimeTargetProvider:
    """One catalog provider for durable evidence and optional stream execution."""

    def __init__(
        self,
        evidence_ref: TemporalRunEvidenceRef | None = None,
        *,
        stream_provider: object | None = None,
    ) -> None:
        self._result_provider = TemporalResultRuntimeTargetProvider(evidence_ref)
        if stream_provider is not None and (
            str(getattr(stream_provider, "provider_id", "") or "")
            != TEMPORAL_RESULT_PROVIDER_ID
        ):
            raise ValueError("Temporal stream provider owner identity mismatch")
        self._stream_provider = stream_provider

    @property
    def provider_id(self) -> str:
        return TEMPORAL_RESULT_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        result = self._result_provider.descriptors(context)
        if self._stream_provider is None:
            return result
        return (*result, *tuple(self._stream_provider.descriptors(context)))

    def open_target(
        self,
        request: RuntimeOpenRequest,
        context: RuntimeCatalogContext,
    ) -> OwnedRuntimeTargetHandle:
        if request.target_id == TEMPORAL_RESULT_TARGET_ID:
            return self._result_provider.open_target(request, context)
        if self._stream_provider is not None:
            return self._stream_provider.open_target(request, context)
        raise WorkbenchContractError(
            f"unknown Temporal Runtime target: {request.target_id}"
        )


__all__ = [
    "TEMPORAL_ENTITIES_CHANNEL",
    "TEMPORAL_ISSUES_CHANNEL",
    "TEMPORAL_OUTPUTS_CHANNEL",
    "TEMPORAL_OWNER_REF_CHANNEL",
    "TEMPORAL_RESULT_PROVIDER_ID",
    "TEMPORAL_RESULT_STATE_SCHEMA",
    "TEMPORAL_RESULT_TARGET_ID",
    "TEMPORAL_RESULT_TARGET_VERSION",
    "TEMPORAL_SUMMARY_CHANNEL",
    "TemporalRuntimeTargetProvider",
    "TemporalResultRuntimeTargetProvider",
]
