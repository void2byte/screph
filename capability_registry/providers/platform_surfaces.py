"""Passive readiness for the new catalog and data-governance surfaces."""

from __future__ import annotations

import os

from capability_registry.contracts import (
    CapabilityBlocker,
    CapabilityDefinition,
    CapabilityEvidence,
    CapabilitySnapshot,
    CapabilityState,
    ProbeClass,
    ProbeRequest,
    utc_now_iso,
)


_COMPILED_SURFACES = (
    (
        "platform.data_privacy_center",
        "Data & Privacy Center",
        "data_privacy",
    ),
    (
        "cv.task_catalog",
        "CV task and recipe catalog",
        "cv.catalog",
    ),
    (
        "cv.task_catalog.user_manifests",
        "Local user CV catalog manifests",
        "cv.catalog",
    ),
)

_FLAGGED_SURFACES = (
    (
        "data.cleanup.agent_sessions",
        "Agent session cleanup",
        "SCREPH_DPC_AGENT_SESSION_CLEANUP_ENABLED",
    ),
    (
        "data.cleanup.agent_history",
        "Agent action-history cleanup",
        "SCREPH_DPC_AGENT_HISTORY_CLEANUP_ENABLED",
    ),
    (
        "data.cleanup.llm_usage",
        "LLM usage cleanup",
        "SCREPH_DPC_LLM_USAGE_CLEANUP_ENABLED",
    ),
    (
        "data.cleanup.crash_reports",
        "Crash report cleanup",
        "SCREPH_DPC_CRASH_REPORT_CLEANUP_ENABLED",
    ),
    (
        "data.cleanup.rotated_logs",
        "Rotated application log cleanup",
        "SCREPH_DPC_ROTATED_LOG_CLEANUP_ENABLED",
    ),
    (
        "data.cleanup.cv.static_results",
        "Static CV result cleanup",
        "SCREPH_DPC_CV_RESULT_CLEANUP_ENABLED",
    ),
    (
        "data.cleanup.cv.temporal_runs",
        "Temporal CV run cleanup",
        "SCREPH_DPC_TEMPORAL_CV_CLEANUP_ENABLED",
    ),
    (
        "data.cleanup.capture_autosaves",
        "Capture autosave cleanup",
        "SCREPH_DPC_CAPTURE_AUTOSAVE_CLEANUP_ENABLED",
    ),
)


class PlatformSurfacesPassiveProvider:
    provider_id = "platform_surfaces"
    supported_probe_classes = frozenset({ProbeClass.PASSIVE})

    def __init__(self, *, environ=None) -> None:
        self._environ = os.environ if environ is None else environ
        self._definitions = tuple(
            CapabilityDefinition(
                capability_id=capability_id,
                title=title,
                category=category,
                owner_id=self.provider_id,
                maturity="active",
                repair_action_ids=("open_data_privacy_center",),
            )
            for capability_id, title, category in _COMPILED_SURFACES
        ) + tuple(
            CapabilityDefinition(
                capability_id=capability_id,
                title=title,
                category="data_privacy.cleanup",
                owner_id=self.provider_id,
                maturity="active",
                required_capability_ids=(
                    "platform.data_privacy_center",
                ),
                repair_action_ids=("open_data_privacy_center",),
            )
            for capability_id, title, _flag_name in _FLAGGED_SURFACES
        )

    def definitions(self):
        return self._definitions

    def probe(self, request: ProbeRequest):
        checked_at = utc_now_iso()
        snapshots: list[CapabilitySnapshot] = []
        for capability_id, _title, _category in _COMPILED_SURFACES:
            if request.is_cancelled():
                return tuple(snapshots)
            snapshots.append(
                CapabilitySnapshot(
                    capability_id=capability_id,
                    provider_id=self.provider_id,
                    state=CapabilityState.READY,
                    checked_at=checked_at,
                    evidence=(
                        CapabilityEvidence(
                            probe_id="compiled_surface",
                            facts={"compiled_in": True},
                        ),
                    ),
                )
            )
        for capability_id, _title, flag_name in _FLAGGED_SURFACES:
            if request.is_cancelled():
                break
            enabled, explicit = _flag_state(
                self._environ,
                flag_name,
                default=True,
            )
            blockers = (
                ()
                if enabled
                else (
                    CapabilityBlocker(
                        code="capability_disabled_by_configuration",
                        message=(
                            "This owner cleanup adapter is disabled "
                            "by configuration."
                        ),
                        source_id=self.provider_id,
                        repair_action_id="open_data_privacy_center",
                        retryable=True,
                    ),
                )
            )
            snapshots.append(
                CapabilitySnapshot(
                    capability_id=capability_id,
                    provider_id=self.provider_id,
                    state=(
                        CapabilityState.READY
                        if enabled
                        else CapabilityState.UNAVAILABLE
                    ),
                    checked_at=checked_at,
                    blockers=blockers,
                    evidence=(
                        CapabilityEvidence(
                            probe_id="cleanup_feature_flag",
                            facts={
                                "enabled": enabled,
                                "explicit_override": explicit,
                            },
                        ),
                    ),
                )
            )
        return tuple(snapshots)


def _flag_state(
    environ,
    name: str,
    *,
    default: bool,
) -> tuple[bool, bool]:
    if name not in environ:
        return default, False
    raw = str(environ.get(name, "") or "").strip().lower()
    return raw not in {"0", "false", "off", "no"}, True


__all__ = ["PlatformSurfacesPassiveProvider"]
