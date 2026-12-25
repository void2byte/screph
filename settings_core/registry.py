"""Settings schema registry."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import RLock
from typing import Iterable

from .schema import SettingSpec


@dataclass(frozen=True)
class SettingsProvider:
    owner: str
    specs: tuple[SettingSpec, ...] = field(default_factory=tuple)
    migrations: tuple[object, ...] = field(default_factory=tuple)


class SettingsRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, SettingSpec] = {}
        self._descendants: dict[str, list[SettingSpec]] = {}
        self._providers: dict[str, SettingsProvider] = {}
        self._lock = RLock()

    def register(self, spec: SettingSpec) -> SettingSpec:
        self.register_many((spec,))
        return spec

    def register_many(self, specs: Iterable[SettingSpec]) -> None:
        # Materialize a lazy provider before publication: iteration may fail.
        candidates = tuple(specs)
        with self._lock:
            additions = self._validate_additions(candidates)
            self._publish_additions(additions)

    def register_provider(self, provider: SettingsProvider) -> None:
        if not isinstance(provider, SettingsProvider):
            raise TypeError("SettingsRegistry accepts only SettingsProvider objects")
        owner = str(provider.owner or "").strip()
        if not owner:
            raise ValueError("SettingsProvider.owner must not be empty")
        candidates = tuple(provider.specs)
        snapshot = SettingsProvider(owner, candidates, tuple(provider.migrations))
        with self._lock:
            if owner in self._providers:
                raise ValueError(f"Duplicate settings provider {owner!r}")
            additions = self._validate_additions(candidates, owner=owner)
            # Readers share the lock, so neither half can be observed alone.
            self._publish_additions(additions)
            self._providers[owner] = snapshot

    def _publish_additions(self, additions: dict[str, SettingSpec]) -> None:
        """Publish validated keys and their strict dotted ancestors under the lock."""
        self._specs.update(additions)
        for key, spec in additions.items():
            parent = key
            while "." in parent:
                parent = parent.rsplit(".", 1)[0]
                self._descendants.setdefault(parent, []).append(spec)

    def _validate_additions(
        self, specs: tuple[SettingSpec, ...], *, owner: str | None = None,
    ) -> dict[str, SettingSpec]:
        additions = {}
        for spec in specs:
            if not isinstance(spec, SettingSpec):
                raise TypeError("SettingsRegistry accepts only SettingSpec objects")
            if owner is not None and spec.owner and spec.owner != owner:
                raise ValueError(
                    f"Provider {owner!r} cannot register key {spec.key!r} "
                    f"owned by {spec.owner!r}"
                )
            existing = additions.get(spec.key) or self._specs.get(spec.key)
            if existing is not None:
                raise ValueError(
                    f"Duplicate setting key {spec.key!r}: "
                    f"{existing.owner!r} and {spec.owner!r}"
                )
            additions[spec.key] = spec
        return additions

    def get(self, key: str) -> SettingSpec | None:
        with self._lock:
            return self._specs.get(str(key or "").strip())

    def specs(self) -> tuple[SettingSpec, ...]:
        with self._lock:
            return tuple(self._specs.values())

    def descendants(self, key: str) -> tuple[SettingSpec, ...]:
        """Current registered children, without scanning unrelated settings."""
        with self._lock:
            return tuple(self._descendants.get(str(key or "").strip(), ()))

    def providers(self) -> tuple[SettingsProvider, ...]:
        with self._lock:
            return tuple(self._providers.values())
