"""Stable typed failures for the v2 handoff boundary."""

from __future__ import annotations


class AgentHandoffError(RuntimeError):
    code = "agent_handoff_error"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(str(message or self.code))
        if code:
            self.code = str(code)


class CanonicalRevisionChangedError(AgentHandoffError):
    code = "canonical_revision_changed"


class SnapshotNotPublishedError(AgentHandoffError):
    code = "snapshot_not_published"


class ManifestHashMismatchError(AgentHandoffError):
    code = "manifest_hash_mismatch"


class ResourceMissingError(AgentHandoffError):
    code = "resource_missing"


class ResourceHashMismatchError(AgentHandoffError):
    code = "resource_hash_mismatch"


class ResourceOutOfRootError(AgentHandoffError):
    code = "resource_out_of_root"


class SchemaVersionUnsupportedError(AgentHandoffError):
    code = "schema_version_unsupported"


class AdapterVersionUnsupportedError(AgentHandoffError):
    code = "adapter_version_unsupported"


class CapabilityMissingError(AgentHandoffError):
    code = "capability_missing"


class DirtyTargetConflictError(AgentHandoffError):
    code = "dirty_target_conflict"


class LiveContextExpiredError(AgentHandoffError):
    code = "live_context_expired"


class UnsupportedTargetError(AgentHandoffError):
    code = "unsupported_target"


class DuplicateSubmissionRiskError(AgentHandoffError):
    code = "duplicate_submission_risk"


class TransportAcceptUnknownError(AgentHandoffError):
    code = "transport_accept_unknown"


class ResultUnobservedError(AgentHandoffError):
    code = "result_unobserved"


class VerificationUnavailableError(AgentHandoffError):
    code = "verification_unavailable"


class ControlStoreUnavailableError(AgentHandoffError):
    code = "control_store_unavailable"


class InvalidContractError(AgentHandoffError):
    code = "invalid_contract"
