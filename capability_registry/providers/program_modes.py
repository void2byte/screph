"""Passive projection of program-mode support and workflow readiness."""

from __future__ import annotations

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


class ProgramModesPassiveProvider:
    provider_id = "program_modes"
    supported_probe_classes = frozenset({ProbeClass.PASSIVE})

    def __init__(self) -> None:
        from screen_selector.program_mode import ProgramMode

        self._mode_values = tuple(mode.value for mode in ProgramMode)
        self._definitions = tuple(
            CapabilityDefinition(
                capability_id=f"program.mode.{mode}",
                title=mode.replace("_", " ").title(),
                category="program_mode",
                owner_id=self.provider_id,
                maturity="declared_by_owner",
                repair_action_ids=(f"open_program_mode:{mode}",),
            )
            for mode in self._mode_values
        )

    def definitions(self):
        return self._definitions

    def probe(self, request: ProbeRequest):
        from screen_selector.program_mode import program_mode_profile

        checked_at = utc_now_iso()
        snapshots = []
        for mode, definition in zip(
            self._mode_values,
            self._definitions,
            strict=True,
        ):
            if request.is_cancelled():
                break
            profile = program_mode_profile(mode)
            if not profile.selectable:
                state = CapabilityState.UNAVAILABLE
            elif profile.blocking_reasons or not profile.workflow_ready:
                state = CapabilityState.BLOCKED
            else:
                state = CapabilityState.READY
            blockers = tuple(
                CapabilityBlocker(
                    code=_safe_reason_code(
                        item.get("code"),
                        fallback="program_mode_workflow_not_ready",
                    ),
                    message=(
                        f"{mode}: {item.get('source') or 'workflow'} "
                        "is not ready"
                    ),
                    source_id=self.provider_id,
                    repair_action_id=f"open_program_mode:{mode}",
                    retryable=True,
                )
                for item in profile.blocking_reasons
            )
            if not profile.selectable and not blockers:
                blockers = (
                    CapabilityBlocker(
                        code="program_mode_unavailable",
                        message=profile.availability_reason or f"{mode} unavailable",
                        source_id=self.provider_id,
                        repair_action_id=f"open_program_mode:{mode}",
                        retryable=False,
                    ),
                )
            snapshots.append(
                CapabilitySnapshot(
                    capability_id=definition.capability_id,
                    provider_id=self.provider_id,
                    state=state,
                    checked_at=checked_at,
                    blockers=blockers,
                    evidence=(
                        CapabilityEvidence(
                            probe_id="program_mode_profile",
                            facts={
                                "mode": mode,
                                "selectable": profile.selectable,
                                "workflow_ready": profile.workflow_ready,
                                "maturity": profile.maturity,
                                "blocker_count": len(profile.blocking_reasons),
                            },
                        ),
                    ),
                )
            )
        return tuple(snapshots)


def _safe_reason_code(value: object, *, fallback: str) -> str:
    text = str(value or "").strip().lower()
    normalized = "".join(
        character if character.isalnum() or character in "._:-" else "_"
        for character in text
    ).strip("_")
    return normalized or fallback
