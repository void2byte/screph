"""Action-driven CV consumer contracts and ingestion helpers."""

from .domain.manifests import ActionCvArtifactLayout, ActionCvSessionManifest
from .domain.models import (
    ActionBundle,
    ActionCvDiagnostic,
    ActionCvPlan,
    ActionCvRun,
    ActionEvent,
    ActionImageRef,
    ActionLabelingJob,
    ActionTargetCandidate,
    ReviewDecision,
)
from .deterministic import (
    ActionDeterministicCandidateRunner,
    ActionDeterministicConfig,
    ActionDeterministicRunResult,
)
from .exports import (
    ActionCvAcceptedCandidateExportResult,
    ActionCvAcceptedCandidateExporter,
)
from .ingestion.action_bundle_reader import ActionBundleReader, ActionBundleReadResult
from .ingestion.input_builder import ActionCvInputBuilder, ActionCvInputBuildResult
from .ingestion.materializer import FrameMaterializer
from .llm import (
    ActionCvMethodCatalog,
    ActionCvMethodCatalogEntry,
    ActionLlmClientResponse,
    ActionLlmLabelingRequest,
    ActionLlmPlanResponseParser,
    ActionLlmPlanningQueue,
    ActionLlmPlanningQueueResult,
    ActionLlmRequestBuilder,
    ActionCvLiteLlmClient,
    create_action_cv_litellm_client,
    build_action_cv_method_catalog,
)
from .runtime import ActionCvPlanRunner, ActionCvPlanRunnerConfig, ActionCvPlanRunResult
from .review import ActionCvReviewStore
from .ui.status_model import (
    ActionCvActionUiStatus,
    ActionCvSessionUiStatus,
    ActionCvStatusDefinition,
    build_action_cv_status,
    status_definition,
)
from .service import (
    ActionCvConsumerRunConfig,
    ActionCvConsumerRunResult,
    run_action_cv_consumer_session,
)

__all__ = [
    "ActionBundle",
    "ActionBundleReader",
    "ActionBundleReadResult",
    "ActionCvInputBuilder",
    "ActionCvInputBuildResult",
    "ActionCvMethodCatalog",
    "ActionCvMethodCatalogEntry",
    "ActionCvArtifactLayout",
    "ActionCvDiagnostic",
    "ActionCvPlan",
    "ActionCvPlanRunner",
    "ActionCvPlanRunnerConfig",
    "ActionCvPlanRunResult",
    "ActionCvReviewStore",
    "ActionCvAcceptedCandidateExportResult",
    "ActionCvAcceptedCandidateExporter",
    "ActionCvConsumerRunConfig",
    "ActionCvConsumerRunResult",
    "ActionCvActionUiStatus",
    "ActionCvSessionUiStatus",
    "ActionCvStatusDefinition",
    "ActionCvRun",
    "ActionCvSessionManifest",
    "ActionDeterministicCandidateRunner",
    "ActionDeterministicConfig",
    "ActionDeterministicRunResult",
    "ActionEvent",
    "ActionImageRef",
    "ActionLabelingJob",
    "ActionLlmClientResponse",
    "ActionLlmLabelingRequest",
    "ActionLlmPlanResponseParser",
    "ActionLlmPlanningQueue",
    "ActionLlmPlanningQueueResult",
    "ActionLlmRequestBuilder",
    "ActionCvLiteLlmClient",
    "ActionTargetCandidate",
    "FrameMaterializer",
    "ReviewDecision",
    "build_action_cv_method_catalog",
    "build_action_cv_status",
    "create_action_cv_litellm_client",
    "run_action_cv_consumer_session",
    "status_definition",
]
