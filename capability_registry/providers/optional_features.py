"""Side-effect-free optional-feature configuration projection."""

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


_FEATURES = (
    (
        "optional.account",
        "Account integration",
        ("SCREPH_ACCOUNT_ENABLED",),
    ),
)


class OptionalFeaturesPassiveProvider:
    """Reads flags only; it deliberately never imports optional implementations."""

    provider_id = "optional_features"
    supported_probe_classes = frozenset({ProbeClass.PASSIVE})

    def __init__(self, *, environ=None) -> None:
        self._environ = os.environ if environ is None else environ
        self._definitions = tuple(
            CapabilityDefinition(
                capability_id=capability_id,
                title=title,
                category="optional_feature",
                owner_id=self.provider_id,
                maturity="optional",
                repair_action_ids=("open_optional_features",),
            )
            for capability_id, title, _env_names in _FEATURES
        )

    def definitions(self):
        return self._definitions

    def probe(self, request: ProbeRequest):
        checked_at = utc_now_iso()
        snapshots = []
        for definition, (_capability_id, _title, env_names) in zip(
            self._definitions,
            _FEATURES,
            strict=True,
        ):
            raw = _first_explicit_value(self._environ, env_names)
            explicitly_disabled = (
                raw is not None
                and str(raw).strip().lower() in {"0", "false", "off", "no"}
            )
            if explicitly_disabled:
                state = CapabilityState.UNAVAILABLE
                blockers = (
                    CapabilityBlocker(
                        code="optional_feature_disabled",
                        message="Optional feature is disabled by configuration.",
                        source_id=self.provider_id,
                        repair_action_id="open_optional_features",
                        retryable=True,
                    ),
                )
            else:
                state = CapabilityState.UNKNOWN
                blockers = ()
            snapshots.append(
                CapabilitySnapshot(
                    capability_id=definition.capability_id,
                    provider_id=self.provider_id,
                    state=state,
                    checked_at=checked_at,
                    blockers=blockers,
                    warnings=(
                        ()
                        if explicitly_disabled
                        else ("active_probe_required_for_implementation",)
                    ),
                    evidence=(
                        CapabilityEvidence(
                            probe_id="optional_feature_environment",
                            facts={
                                "explicit_configuration": raw is not None,
                                "configured_enabled": not explicitly_disabled,
                            },
                        ),
                    ),
                    incomplete=not explicitly_disabled,
                )
            )
        return tuple(snapshots)


def _first_explicit_value(environ, names: tuple[str, ...]):
    for name in names:
        if name in environ:
            return environ.get(name)
    return None
