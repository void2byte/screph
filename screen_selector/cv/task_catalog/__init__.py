"""Goal-oriented CV task and recipe catalog."""

from .contracts import (
    CatalogReadinessState,
    DataEgress,
    RecipeDefinition,
    RecipeKind,
    RecipeStep,
    RecipeSupport,
    SourceKind,
    TaskDefinition,
    TaskInputSlot,
    TaskMaturity,
)
from .registry import (
    TaskCatalogRegistry,
    TaskCatalogValidationError,
)
from .loader import (
    CATALOG_DOCUMENT_ROLE,
    TaskCatalogManifestError,
    catalog_digest,
    catalog_document,
    load_catalog_document,
    load_catalog_file,
)
from .service import TaskCatalogService
from .user_store import (
    InstalledUserCatalog,
    UserCatalogSnapshot,
    UserTaskCatalogStore,
    UserTaskCatalogStoreError,
)

__all__ = [
    "CatalogReadinessState",
    "CATALOG_DOCUMENT_ROLE",
    "DataEgress",
    "RecipeDefinition",
    "RecipeKind",
    "RecipeStep",
    "RecipeSupport",
    "SourceKind",
    "TaskCatalogRegistry",
    "TaskCatalogManifestError",
    "TaskCatalogService",
    "TaskCatalogValidationError",
    "TaskDefinition",
    "TaskInputSlot",
    "TaskMaturity",
    "InstalledUserCatalog",
    "UserCatalogSnapshot",
    "UserTaskCatalogStore",
    "UserTaskCatalogStoreError",
    "catalog_digest",
    "catalog_document",
    "load_catalog_document",
    "load_catalog_file",
]
