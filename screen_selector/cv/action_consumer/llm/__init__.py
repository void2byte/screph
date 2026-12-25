"""LLM delegation scaffolding for action CV labeling."""

from .catalog import (
    ACTION_CV_METHOD_CATALOG_PROFILE_ALL_PIPELINE,
    ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL,
    ActionCvMethodCatalog,
    ActionCvMethodCatalogEntry,
    build_action_cv_method_catalog,
)
from .request_builder import (
    ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN,
    ACTION_LLM_RESPONSE_CONTRACT_HYBRID,
    ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR,
    IMAGE_PRIVACY_MODE_ALLOW_UNREDACTED,
    IMAGE_PRIVACY_MODE_BLOCK_UNREDACTED,
    IMAGE_PRIVACY_MODE_ROI_ONLY,
    ActionLlmImageRef,
    ActionLlmLabelingRequest,
    ActionLlmRequestBuilder,
)
from .response_parser import (
    ActionLlmPlanParseResult,
    ActionLlmPlanResponseParser,
)
from .planning_queue import (
    ActionLlmClient,
    ActionLlmClientResponse,
    ActionLlmPlanningItemResult,
    ActionLlmPlanningQueue,
    ActionLlmPlanningQueueResult,
    ActionLlmResponseArtifact,
    ActionLlmResponseCache,
)
from .litellm_client import (
    ActionCvLiteLlmClient,
    ActionLlmVisualAttachment,
    build_visual_attachment,
    create_action_cv_litellm_client,
)

__all__ = [
    "ActionCvMethodCatalog",
    "ActionCvMethodCatalogEntry",
    "ACTION_CV_METHOD_CATALOG_PROFILE_ALL_PIPELINE",
    "ACTION_CV_METHOD_CATALOG_PROFILE_SAFE_LOCAL",
    "ActionLlmImageRef",
    "ActionLlmLabelingRequest",
    "ACTION_LLM_RESPONSE_CONTRACT_CV_PLAN",
    "ACTION_LLM_RESPONSE_CONTRACT_HYBRID",
    "ACTION_LLM_RESPONSE_CONTRACT_OBJECT_DESCRIPTOR",
    "IMAGE_PRIVACY_MODE_ALLOW_UNREDACTED",
    "IMAGE_PRIVACY_MODE_BLOCK_UNREDACTED",
    "IMAGE_PRIVACY_MODE_ROI_ONLY",
    "ActionLlmClient",
    "ActionLlmClientResponse",
    "ActionLlmPlanningItemResult",
    "ActionLlmPlanningQueue",
    "ActionLlmPlanningQueueResult",
    "ActionLlmPlanParseResult",
    "ActionLlmPlanResponseParser",
    "ActionLlmRequestBuilder",
    "ActionLlmResponseArtifact",
    "ActionLlmResponseCache",
    "ActionCvLiteLlmClient",
    "ActionLlmVisualAttachment",
    "build_visual_attachment",
    "build_action_cv_method_catalog",
    "create_action_cv_litellm_client",
]
