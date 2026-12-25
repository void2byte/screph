"""Deterministic closed catalog of explicitly composed runtime targets."""

from __future__ import annotations

from collections.abc import Iterable

from .contracts import (
    DuplicateRuntimeProviderError,
    DuplicateRuntimeTargetError,
    RuntimeCatalogContext,
    RuntimeOpenRequest,
    RuntimeTargetHandle,
    RuntimeTargetAdoption,
    RuntimeTargetProvider,
    RunInspectionTargetDescriptor,
    UnknownRuntimeTargetError,
    WorkbenchContractError,
    WorkbenchTargetUnavailableError,
)


class RuntimeTargetCatalog:
    """Closed first-party provider composition; no discovery or fallback."""

    def __init__(self, providers: Iterable[RuntimeTargetProvider]) -> None:
        providers_by_id: dict[str, RuntimeTargetProvider] = {}
        for provider in providers:
            if not isinstance(provider, RuntimeTargetProvider):
                raise TypeError("provider must implement RuntimeTargetProvider")
            provider_id = str(provider.provider_id or "").strip()
            if not provider_id:
                raise WorkbenchContractError("provider_id must not be empty")
            if provider_id in providers_by_id:
                raise DuplicateRuntimeProviderError(provider_id)
            providers_by_id[provider_id] = provider
        self._providers_by_id = providers_by_id

    @property
    def provider_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers_by_id))

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        if not isinstance(context, RuntimeCatalogContext):
            raise TypeError("context must be a RuntimeCatalogContext")
        targets: dict[str, RunInspectionTargetDescriptor] = {}
        for provider_id in self.provider_ids:
            provider = self._providers_by_id[provider_id]
            for descriptor in tuple(provider.descriptors(context)):
                if not isinstance(descriptor, RunInspectionTargetDescriptor):
                    raise WorkbenchContractError(
                        f"provider {provider_id} returned an invalid descriptor"
                    )
                if descriptor.provider_id != provider_id:
                    raise WorkbenchContractError(
                        f"provider {provider_id} published descriptor owned by "
                        f"{descriptor.provider_id}"
                    )
                if descriptor.target_id in targets:
                    raise DuplicateRuntimeTargetError(descriptor.target_id)
                targets[descriptor.target_id] = descriptor
        return tuple(
            sorted(
                targets.values(),
                key=lambda item: (
                    item.display_order,
                    item.display_name.casefold(),
                    item.target_id,
                ),
            )
        )

    def descriptor(
        self,
        target_id: str,
        context: RuntimeCatalogContext,
    ) -> RunInspectionTargetDescriptor:
        requested = str(target_id or "").strip()
        if not requested:
            raise UnknownRuntimeTargetError("target_id is empty")
        for descriptor in self.descriptors(context):
            if descriptor.target_id == requested:
                return descriptor
        raise UnknownRuntimeTargetError(requested)

    def open_target(
        self,
        request: RuntimeOpenRequest,
        context: RuntimeCatalogContext,
        *,
        attachment: RuntimeTargetAdoption,
    ) -> RuntimeTargetHandle:
        if not isinstance(attachment, RuntimeTargetAdoption):
            raise TypeError("attachment must implement RuntimeTargetAdoption")
        if not isinstance(request, RuntimeOpenRequest):
            raise TypeError("request must be a RuntimeOpenRequest")
        descriptor = self.descriptor(request.target_id, context)
        if descriptor.provider_id != request.provider_id:
            raise WorkbenchContractError(
                "open request provider does not match the catalog descriptor"
            )
        if descriptor.target_version != request.target_version:
            raise WorkbenchContractError(
                "open request target version does not match the catalog descriptor"
            )
        if not descriptor.available or not descriptor.ready:
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "target is unavailable"
            )
        provider = self._providers_by_id[descriptor.provider_id]
        attachment.require_open_admission()
        handle = provider.open_target(request, context)
        attachment.adopt_handle(handle)
        if not isinstance(handle, RuntimeTargetHandle):
            raise WorkbenchContractError(
                f"provider {descriptor.provider_id} returned an invalid target handle"
            )
        opened = handle.descriptor
        if (
            opened.target_id != descriptor.target_id
            or opened.provider_id != descriptor.provider_id
            or opened.target_version != descriptor.target_version
        ):
            raise WorkbenchContractError(
                "opened target identity does not match the requested descriptor"
            )
        return handle


__all__ = ["RuntimeTargetCatalog"]
