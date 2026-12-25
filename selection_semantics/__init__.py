"""Semantic commands for Screph selector entities."""

from .action_handlers import (
    SemanticActionApplyContext,
    SemanticActionHandlerSpec,
    SemanticActionHandlerRegistry,
    SemanticActionPreview,
    SemanticActionValidationResult,
    build_default_selector_action_registry,
)
from .intents import (
    SemanticAction,
    SemanticContext,
    SemanticDecisionSource,
    SemanticInputKind,
    SemanticIntent,
    SemanticMatchResult,
    SemanticTargetKind,
)
from .matcher import match_best_intent, match_text
from .selection_context import (
    ProjectPayloadSelectionContextAdapter,
    SelectionContextProvider,
)

__all__ = [
    "SemanticAction",
    "SemanticContext",
    "SemanticDecisionSource",
    "SemanticInputKind",
    "SemanticIntent",
    "SemanticMatchResult",
    "SemanticTargetKind",
    "match_best_intent",
    "match_text",
    "ProjectPayloadSelectionContextAdapter",
    "SelectionContextProvider",
    "SemanticActionApplyContext",
    "SemanticActionHandlerSpec",
    "SemanticActionHandlerRegistry",
    "SemanticActionPreview",
    "SemanticActionValidationResult",
    "build_default_selector_action_registry",
]
