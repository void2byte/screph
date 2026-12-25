"""Thread-safe capability provider registry and passive refresh service."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from threading import RLock
from time import perf_counter
from typing import Iterable

from .contracts import (
    CapabilityDefinition,
    CapabilityProvider,
    CapabilitySnapshot,
    CapabilityState,
    ProbeClass,
    ProbeRequest,
    utc_now_iso,
)


class CapabilityRegistryError(RuntimeError):
    pass


class DuplicateProviderError(CapabilityRegistryError):
    pass


class DuplicateCapabilityError(CapabilityRegistryError):
    pass


@dataclass(frozen=True)
class _ProbeResult:
    provider_id: str
    attempt: int
    snapshots: tuple[CapabilitySnapshot, ...]
    cancelled: bool = False


class CapabilityRegistry:
    """Aggregates owner snapshots without becoming their source of truth."""

    def __init__(self) -> None:
        self._providers: dict[str, CapabilityProvider] = {}
        self._definitions: dict[str, CapabilityDefinition] = {}
        self._provider_capability_ids: dict[str, tuple[str, ...]] = {}
        self._snapshots: dict[str, CapabilitySnapshot] = {}
        self._probe_attempts: dict[str, int] = {}
        self._lock = RLock()

    def register(self, provider: CapabilityProvider) -> None:
        provider_id = str(getattr(provider, "provider_id", "") or "").strip()
        if not provider_id:
            raise CapabilityRegistryError("Capability provider_id must not be empty.")
        definitions = tuple(provider.definitions())
        if not definitions:
            raise CapabilityRegistryError(
                f"Capability provider {provider_id!r} has no definitions."
            )
        ids = tuple(item.capability_id for item in definitions)
        if len(set(ids)) != len(ids):
            raise DuplicateCapabilityError(
                f"Capability provider {provider_id!r} contains duplicate IDs."
            )
        with self._lock:
            if provider_id in self._providers:
                raise DuplicateProviderError(
                    f"Capability provider already registered: {provider_id}."
                )
            conflicts = sorted(set(ids).intersection(self._definitions))
            if conflicts:
                raise DuplicateCapabilityError(
                    "Capability IDs already registered: " + ", ".join(conflicts)
                )
            self._providers[provider_id] = provider
            self._provider_capability_ids[provider_id] = ids
            self._probe_attempts[provider_id] = 0
            self._definitions.update(
                {definition.capability_id: definition for definition in definitions}
            )

    def definitions(self) -> tuple[CapabilityDefinition, ...]:
        with self._lock:
            return tuple(
                self._definitions[key]
                for key in sorted(self._definitions)
            )

    def definition(self, capability_id: str) -> CapabilityDefinition | None:
        with self._lock:
            return self._definitions.get(str(capability_id or "").strip())

    def get_snapshot(self, capability_id: str) -> CapabilitySnapshot | None:
        with self._lock:
            return self._snapshots.get(str(capability_id or "").strip())

    def snapshots(self) -> tuple[CapabilitySnapshot, ...]:
        with self._lock:
            return tuple(
                self._snapshots[key]
                for key in sorted(self._snapshots)
            )

    def probe_provider(
        self,
        provider_id: str,
        *,
        probe_class: ProbeClass = ProbeClass.PASSIVE,
        context: dict[str, object] | None = None,
        is_cancelled=lambda: False,
    ) -> tuple[CapabilitySnapshot, ...]:
        return self._probe_provider_attempt(
            provider_id, probe_class=probe_class, context=context,
            is_cancelled=is_cancelled,
        ).snapshots

    def _probe_provider_attempt(
        self,
        provider_id: str,
        *,
        probe_class: ProbeClass,
        context: dict[str, object] | None = None,
        is_cancelled=lambda: False,
    ) -> _ProbeResult:
        with self._lock:
            provider = self._providers.get(provider_id)
            expected_ids = self._provider_capability_ids.get(provider_id, ())
            if provider is not None:
                attempt = self._probe_attempts[provider_id] + 1
                self._probe_attempts[provider_id] = attempt
        if provider is None:
            raise CapabilityRegistryError(
                f"Unknown capability provider: {provider_id}."
            )
        # Cancellation is arbitrary caller code and must not hold our lock.
        cancelled = bool(is_cancelled())
        if cancelled:
            result = self._unknown_snapshots(provider_id, expected_ids, "probe_cancelled")
        elif probe_class not in provider.supported_probe_classes:
            result = tuple(
                CapabilitySnapshot.unknown(
                    capability_id,
                    provider_id,
                    warning=f"probe_class_not_supported:{probe_class.value}",
                )
                for capability_id in expected_ids
            )
        else:
            started = perf_counter()
            try:
                supplied = tuple(
                    provider.probe(
                        ProbeRequest(
                            probe_class=probe_class,
                            context=dict(context or {}),
                            is_cancelled=is_cancelled,
                        )
                    )
                )
                result = self._normalize_provider_result(
                    provider_id, expected_ids, supplied,
                    duration_ms=(perf_counter() - started) * 1000.0,
                )
            except Exception as exc:
                duration_ms = (perf_counter() - started) * 1000.0
                result = tuple(
                    CapabilitySnapshot(
                        capability_id=capability_id,
                        provider_id=provider_id,
                        state=CapabilityState.ERROR,
                        checked_at=utc_now_iso(),
                        warnings=(f"provider_error:{type(exc).__name__}",),
                        incomplete=True,
                        duration_ms=duration_ms,
                    )
                    for capability_id in expected_ids
                )
        cancelled = cancelled or bool(is_cancelled())
        outcome = _ProbeResult(provider_id, attempt, result, cancelled)
        return self._accept_probe_results((outcome,), cancelled=cancelled)[0]

    def refresh_passive(
        self,
        *,
        max_workers: int = 4,
        is_cancelled=lambda: False,
    ) -> tuple[CapabilitySnapshot, ...]:
        return self.refresh_probe_class(
            ProbeClass.PASSIVE,
            max_workers=max_workers,
            is_cancelled=is_cancelled,
        )

    def refresh_probe_class(
        self,
        probe_class: ProbeClass,
        *,
        max_workers: int = 4,
        is_cancelled=lambda: False,
    ) -> tuple[CapabilitySnapshot, ...]:
        normalized_class = (
            probe_class
            if isinstance(probe_class, ProbeClass)
            else ProbeClass(str(probe_class))
        )
        with self._lock:
            providers = tuple(sorted(self._providers.items()))
        provider_ids = tuple(
            provider_id for provider_id, provider in providers
            if normalized_class in provider.supported_probe_classes
        )
        if not provider_ids:
            return ()
        workers = max(1, min(int(max_workers), len(provider_ids)))
        completed: list[_ProbeResult] = []
        with ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="screph-capability",
        ) as executor:
            futures = {
                executor.submit(
                    self._probe_provider_attempt,
                    provider_id,
                    probe_class=normalized_class,
                    is_cancelled=is_cancelled,
                ): provider_id
                for provider_id in provider_ids
                if not is_cancelled()
            }
            for future in as_completed(futures):
                completed.append(future.result())
        # A completed provider can be superseded while this batch is still
        # waiting for another one. Revalidate every receipt at final return.
        cancelled = bool(is_cancelled())
        accepted = self._accept_probe_results(completed, cancelled=cancelled)
        return tuple(sorted(
            (snapshot for outcome in accepted for snapshot in outcome.snapshots),
            key=lambda item: item.capability_id,
        ))

    def _normalize_provider_result(
        self,
        provider_id: str,
        expected_ids: tuple[str, ...],
        supplied: Iterable[CapabilitySnapshot],
        *,
        duration_ms: float,
    ) -> tuple[CapabilitySnapshot, ...]:
        by_id: dict[str, CapabilitySnapshot] = {}
        for snapshot in supplied:
            if snapshot.provider_id != provider_id:
                raise CapabilityRegistryError(
                    f"Provider {provider_id!r} returned snapshot owned by "
                    f"{snapshot.provider_id!r}."
                )
            if snapshot.capability_id not in expected_ids:
                raise CapabilityRegistryError(
                    f"Provider {provider_id!r} returned unknown capability "
                    f"{snapshot.capability_id!r}."
                )
            if snapshot.capability_id in by_id:
                raise CapabilityRegistryError(
                    f"Provider {provider_id!r} returned duplicate snapshot "
                    f"{snapshot.capability_id!r}."
                )
            by_id[snapshot.capability_id] = replace(
                snapshot,
                duration_ms=duration_ms,
            )
        return tuple(
            by_id.get(capability_id)
            or CapabilitySnapshot.unknown(
                capability_id,
                provider_id,
                warning="provider_snapshot_missing",
            )
            for capability_id in expected_ids
        )

    @staticmethod
    def _unknown_snapshots(
        provider_id: str,
        expected_ids: Iterable[str],
        warning: str,
    ) -> tuple[CapabilitySnapshot, ...]:
        return tuple(
            CapabilitySnapshot.unknown(capability_id, provider_id, warning=warning)
            for capability_id in expected_ids
        )

    def _accept_probe_results(
        self,
        outcomes: Iterable[_ProbeResult],
        *,
        cancelled: bool,
    ) -> tuple[_ProbeResult, ...]:
        # Construct replacement DTOs outside the acceptance lock. The original
        # observations and their evidence remain immutable.
        prepared = []
        for outcome in outcomes:
            capability_ids = tuple(item.capability_id for item in outcome.snapshots)
            prepared.append((
                outcome,
                self._unknown_snapshots(outcome.provider_id, capability_ids, "probe_superseded"),
                self._unknown_snapshots(outcome.provider_id, capability_ids, "probe_cancelled"),
            ))
        accepted = []
        with self._lock:
            for outcome, superseded, cancelled_snapshots in prepared:
                if self._probe_attempts[outcome.provider_id] != outcome.attempt:
                    accepted.append(replace(outcome, snapshots=superseded))
                    continue
                current = (
                    replace(outcome, snapshots=cancelled_snapshots, cancelled=True)
                    if cancelled or outcome.cancelled else outcome
                )
                for snapshot in current.snapshots:
                    self._snapshots[snapshot.capability_id] = snapshot
                accepted.append(current)
        return tuple(accepted)
