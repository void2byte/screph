"""Voice-owned inventory of local usage metadata."""

from __future__ import annotations

from data_privacy_center.contracts import (
    CleanupCapability,
    DataClass,
    DataScope,
    DataSurfaceDescriptor,
    EnforcementSource,
)
from data_privacy_center.filesystem_inventory import (
    FilesystemInventoryProvider,
    FilesystemSurface,
)
from voice_control.runtime_paths import get_voice_runtime_file


def build_voice_usage_data_provider() -> FilesystemInventoryProvider:
    provider_id = "voice_usage_data"
    descriptor = DataSurfaceDescriptor(
        area_id="voice.usage.global",
        title="Voice provider usage counters",
        owner_id=provider_id,
        data_class=DataClass.USAGE_METADATA,
        scope=DataScope.GLOBAL,
        cleanup_capability=CleanupCapability.INVENTORY_ONLY,
        enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key="voice.usage.global",
        sensitivity="internal",
        rebuildable=True,
    )
    return FilesystemInventoryProvider(
        provider_id,
        (
            FilesystemSurface(
                descriptor=descriptor,
                root_resolvers=(
                    lambda: get_voice_runtime_file("voice_provider_usage.json"),
                    lambda: get_voice_runtime_file("litellm_transcription_usage.jsonl"),
                ),
            ),
        ),
    )
