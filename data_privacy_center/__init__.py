"""Headless local-data inventory and retention-policy services."""

from .contracts import (
    CleanupAction,
    CleanupCapability,
    CleanupPlan,
    CleanupReceipt,
    DataClass,
    DataScope,
    DataSurfaceDescriptor,
    EnforcementSource,
    InventoryRequest,
    InventorySnapshot,
    InventoryStatus,
    RetentionPolicy,
)
from .registry import (
    DataProviderRegistry,
    DataProviderRegistryError,
    DuplicateDataSurfaceError,
    DuplicateDataProviderError,
)
from .policy_store import PolicyStoreSnapshot, RetentionPolicyStore
from .receipt_store import CleanupReceiptStore
from .service import DataPrivacyService, InventorySummary

__all__ = [
    "CleanupAction",
    "CleanupCapability",
    "CleanupPlan",
    "CleanupReceipt",
    "CleanupReceiptStore",
    "DataClass",
    "DataPrivacyService",
    "DataProviderRegistry",
    "DataProviderRegistryError",
    "DataScope",
    "DataSurfaceDescriptor",
    "DuplicateDataProviderError",
    "DuplicateDataSurfaceError",
    "EnforcementSource",
    "InventoryRequest",
    "InventorySnapshot",
    "InventoryStatus",
    "InventorySummary",
    "PolicyStoreSnapshot",
    "RetentionPolicy",
    "RetentionPolicyStore",
]
