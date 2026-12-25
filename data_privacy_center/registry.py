"""Registry of explicit data-surface owners and inventory providers."""

from __future__ import annotations

from threading import RLock

from .contracts import (
    DataCleanupProvider,
    DataInventoryProvider,
    DataSurfaceDescriptor,
)


class DataProviderRegistryError(RuntimeError):
    pass


class DuplicateDataProviderError(DataProviderRegistryError):
    pass


class DuplicateDataSurfaceError(DataProviderRegistryError):
    pass


class DataProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, DataInventoryProvider] = {}
        self._descriptors: dict[str, DataSurfaceDescriptor] = {}
        self._provider_area_ids: dict[str, tuple[str, ...]] = {}
        self._coverage_keys: set[str] = set()
        self._lock = RLock()

    def register(self, provider: DataInventoryProvider) -> None:
        provider_id = str(getattr(provider, "provider_id", "") or "").strip()
        if not provider_id:
            raise DataProviderRegistryError("Data provider_id must not be empty.")
        descriptors = tuple(provider.descriptors())
        if not descriptors:
            raise DataProviderRegistryError(
                f"Data provider {provider_id!r} has no descriptors."
            )
        area_ids = tuple(item.area_id for item in descriptors)
        coverage_keys = tuple(item.coverage_key for item in descriptors)
        if len(area_ids) != len(set(area_ids)):
            raise DuplicateDataSurfaceError(
                f"Data provider {provider_id!r} contains duplicate area IDs."
            )
        if len(coverage_keys) != len(set(coverage_keys)):
            raise DuplicateDataSurfaceError(
                f"Data provider {provider_id!r} contains overlapping coverage keys."
            )
        wrong_owners = [
            item.area_id
            for item in descriptors
            if item.owner_id != provider_id
        ]
        if wrong_owners:
            raise DataProviderRegistryError(
                f"Provider {provider_id!r} descriptors use another owner: "
                + ", ".join(wrong_owners)
            )
        with self._lock:
            if provider_id in self._providers:
                raise DuplicateDataProviderError(
                    f"Data provider already registered: {provider_id}."
                )
            conflicts = sorted(set(area_ids).intersection(self._descriptors))
            if conflicts:
                raise DuplicateDataSurfaceError(
                    "Data area IDs already registered: " + ", ".join(conflicts)
                )
            coverage_conflicts = sorted(
                set(coverage_keys).intersection(self._coverage_keys)
            )
            if coverage_conflicts:
                raise DuplicateDataSurfaceError(
                    "Data coverage keys already registered: "
                    + ", ".join(coverage_conflicts)
                )
            self._providers[provider_id] = provider
            self._provider_area_ids[provider_id] = area_ids
            self._descriptors.update(
                {item.area_id: item for item in descriptors}
            )
            self._coverage_keys.update(coverage_keys)

    def validate(self) -> None:
        with self._lock:
            descriptors = tuple(self._descriptors.values())
            area_ids = set(self._descriptors)
        missing_parents = sorted(
            item.parent_area_id
            for item in descriptors
            if item.parent_area_id and item.parent_area_id not in area_ids
        )
        if missing_parents:
            raise DataProviderRegistryError(
                "Unknown parent data areas: " + ", ".join(missing_parents)
            )

    def providers(self) -> tuple[DataInventoryProvider, ...]:
        with self._lock:
            return tuple(
                self._providers[key]
                for key in sorted(self._providers)
            )

    def descriptors(self) -> tuple[DataSurfaceDescriptor, ...]:
        with self._lock:
            return tuple(
                self._descriptors[key]
                for key in sorted(self._descriptors)
            )

    def descriptor(self, area_id: str) -> DataSurfaceDescriptor | None:
        with self._lock:
            return self._descriptors.get(str(area_id or "").strip())

    def area_ids_for_provider(self, provider_id: str) -> tuple[str, ...]:
        with self._lock:
            return self._provider_area_ids.get(provider_id, ())

    def cleanup_provider(
        self,
        area_id: str,
    ) -> DataCleanupProvider | None:
        normalized = str(area_id or "").strip()
        with self._lock:
            descriptor = self._descriptors.get(normalized)
            if descriptor is None:
                return None
            provider = self._providers.get(descriptor.owner_id)
        if isinstance(provider, DataCleanupProvider):
            return provider
        return None
