"""Typed view-model for semantic command settings."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from settings_core.stores import get_nested

from .settings_schema import (
    DECISION_MODES,
    SELECTION_SEMANTICS_DEFAULTS,
    VOICE_ANNOTATION_SEMANTIC_POLICIES,
    VISUAL_CONTEXT_INPUT_MODES,
)

logger = logging.getLogger(__name__)


def _default(key: str) -> Any:
    return get_nested(SELECTION_SEMANTICS_DEFAULTS, key)


def _choice(value: str, allowed: tuple[str, ...], key: str) -> str:
    normalized = str(value or "").strip()
    if normalized in allowed:
        return normalized
    fallback = str(_default(key))
    logger.error(
        "selection_semantics.settings_invalid: %s=%r is not one of %s; using %r",
        key,
        value,
        allowed,
        fallback,
    )
    return fallback


def _float_between(value: object, key: str, minimum: float = 0.0, maximum: float = 1.0) -> float:
    try:
        numeric = float(value)
    except Exception:
        numeric = float(_default(key))
    if minimum <= numeric <= maximum:
        return numeric
    fallback = float(_default(key))
    logger.error(
        "selection_semantics.settings_invalid: %s=%r is outside [%s, %s]; using %r",
        key,
        value,
        minimum,
        maximum,
        fallback,
    )
    return fallback


def _int_between(value: object, key: str, minimum: int, maximum: int) -> int:
    try:
        numeric = int(value)
    except Exception:
        numeric = int(_default(key))
    if minimum <= numeric <= maximum:
        return numeric
    fallback = int(_default(key))
    logger.error(
        "selection_semantics.settings_invalid: %s=%r is outside [%s, %s]; using %r",
        key,
        value,
        minimum,
        maximum,
        fallback,
    )
    return fallback


@dataclass(frozen=True)
class SelectionSemanticsSettingsViewModel:
    enabled: bool = _default("selection_semantics.enabled")
    process_voice_annotations: bool = _default(
        "selection_semantics.process_voice_annotations"
    )
    voice_annotation_semantic_policy: str = _default(
        "selection_semantics.voice_annotation_semantic_policy"
    )
    process_manual_text: bool = _default("selection_semantics.process_manual_text")
    decision_mode: str = _default("selection_semantics.decision_mode")
    auto_apply_high_confidence: bool = _default(
        "selection_semantics.auto_apply_high_confidence"
    )
    min_rule_confidence_to_apply: float = _default(
        "selection_semantics.min_rule_confidence_to_apply"
    )
    min_llm_confidence_to_apply: float = _default(
        "selection_semantics.min_llm_confidence_to_apply"
    )
    require_confirmation_for_llm: bool = _default(
        "selection_semantics.require_confirmation_for_llm"
    )
    require_confirmation_on_conflict: bool = _default(
        "selection_semantics.require_confirmation_on_conflict"
    )
    show_diagnostics: bool = _default("selection_semantics.show_diagnostics")
    visual_context_input_mode: str = _default(
        "selection_semantics.visual_context_input_mode"
    )
    rules_catalog_path: str = _default("selection_semantics.rules.catalog_path")
    context_include_full_map: bool = _default(
        "selection_semantics.context.include_full_map"
    )
    context_recent_element_limit: int = _default(
        "selection_semantics.context.recent_element_limit"
    )
    store_last_decision: bool = _default(
        "selection_semantics.debug.store_last_decision"
    )

    @classmethod
    def load(cls, settings_manager) -> "SelectionSemanticsSettingsViewModel":
        return cls(
            enabled=settings_manager.get_setting(
                "selection_semantics.enabled",
                _default("selection_semantics.enabled"),
                expected_type=bool,
            ),
            process_voice_annotations=settings_manager.get_setting(
                "selection_semantics.process_voice_annotations",
                _default("selection_semantics.process_voice_annotations"),
                expected_type=bool,
            ),
            voice_annotation_semantic_policy=_choice(
                settings_manager.get_setting(
                    "selection_semantics.voice_annotation_semantic_policy",
                    _default("selection_semantics.voice_annotation_semantic_policy"),
                    expected_type=str,
                ),
                VOICE_ANNOTATION_SEMANTIC_POLICIES,
                "selection_semantics.voice_annotation_semantic_policy",
            ),
            process_manual_text=settings_manager.get_setting(
                "selection_semantics.process_manual_text",
                _default("selection_semantics.process_manual_text"),
                expected_type=bool,
            ),
            decision_mode=_choice(
                settings_manager.get_setting(
                    "selection_semantics.decision_mode",
                    _default("selection_semantics.decision_mode"),
                    expected_type=str,
                ),
                DECISION_MODES,
                "selection_semantics.decision_mode",
            ),
            auto_apply_high_confidence=settings_manager.get_setting(
                "selection_semantics.auto_apply_high_confidence",
                _default("selection_semantics.auto_apply_high_confidence"),
                expected_type=bool,
            ),
            min_rule_confidence_to_apply=_float_between(
                settings_manager.get_setting(
                    "selection_semantics.min_rule_confidence_to_apply",
                    _default("selection_semantics.min_rule_confidence_to_apply"),
                    expected_type=float,
                ),
                "selection_semantics.min_rule_confidence_to_apply",
            ),
            min_llm_confidence_to_apply=_float_between(
                settings_manager.get_setting(
                    "selection_semantics.min_llm_confidence_to_apply",
                    _default("selection_semantics.min_llm_confidence_to_apply"),
                    expected_type=float,
                ),
                "selection_semantics.min_llm_confidence_to_apply",
            ),
            require_confirmation_for_llm=settings_manager.get_setting(
                "selection_semantics.require_confirmation_for_llm",
                _default("selection_semantics.require_confirmation_for_llm"),
                expected_type=bool,
            ),
            require_confirmation_on_conflict=settings_manager.get_setting(
                "selection_semantics.require_confirmation_on_conflict",
                _default("selection_semantics.require_confirmation_on_conflict"),
                expected_type=bool,
            ),
            show_diagnostics=settings_manager.get_setting(
                "selection_semantics.show_diagnostics",
                _default("selection_semantics.show_diagnostics"),
                expected_type=bool,
            ),
            visual_context_input_mode=_choice(
                settings_manager.get_setting(
                    "selection_semantics.visual_context_input_mode",
                    _default("selection_semantics.visual_context_input_mode"),
                    expected_type=str,
                ),
                VISUAL_CONTEXT_INPUT_MODES,
                "selection_semantics.visual_context_input_mode",
            ),
            rules_catalog_path=str(
                settings_manager.get_setting(
                    "selection_semantics.rules.catalog_path",
                    _default("selection_semantics.rules.catalog_path"),
                    expected_type=str,
                )
                or ""
            ).strip(),
            context_include_full_map=settings_manager.get_setting(
                "selection_semantics.context.include_full_map",
                _default("selection_semantics.context.include_full_map"),
                expected_type=bool,
            ),
            context_recent_element_limit=_int_between(
                settings_manager.get_setting(
                    "selection_semantics.context.recent_element_limit",
                    _default("selection_semantics.context.recent_element_limit"),
                    expected_type=int,
                ),
                "selection_semantics.context.recent_element_limit",
                1,
                50,
            ),
            store_last_decision=settings_manager.get_setting(
                "selection_semantics.debug.store_last_decision",
                _default("selection_semantics.debug.store_last_decision"),
                expected_type=bool,
            ),
        )

    def to_settings_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "selection_semantics": {
                "enabled": self.enabled,
                "process_voice_annotations": self.process_voice_annotations,
                "voice_annotation_semantic_policy": (
                    self.voice_annotation_semantic_policy
                ),
                "process_manual_text": self.process_manual_text,
                "decision_mode": self.decision_mode,
                "auto_apply_high_confidence": self.auto_apply_high_confidence,
                "min_rule_confidence_to_apply": self.min_rule_confidence_to_apply,
                "min_llm_confidence_to_apply": self.min_llm_confidence_to_apply,
                "require_confirmation_for_llm": self.require_confirmation_for_llm,
                "require_confirmation_on_conflict": self.require_confirmation_on_conflict,
                "show_diagnostics": self.show_diagnostics,
                "visual_context_input_mode": self.visual_context_input_mode,
                "rules": {
                    "catalog_path": self.rules_catalog_path,
                },
                "context": {
                    "include_full_map": self.context_include_full_map,
                    "recent_element_limit": self.context_recent_element_limit,
                },
                "debug": {
                    "store_last_decision": self.store_last_decision,
                },
            }
        }
