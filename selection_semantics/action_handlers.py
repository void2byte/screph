"""Selector semantic action handlers."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any, Callable

from .diagnostics import diagnostic
from .intents import SemanticAction, SemanticIntent


@dataclass(frozen=True)
class SemanticActionApplyContext:
    main_window: object
    info_panel: object
    target_id_or_current: Callable[[SemanticIntent, str], str]
    previous_element_id: Callable[[str], str]
    request_tool_mode: Callable[[SemanticIntent], bool]
    show_diagnostic: Callable[[dict], None]
    selection_area_subjects: tuple[tuple[str, ...], tuple[str, ...]] | None = None


@dataclass(frozen=True)
class SemanticActionHandlerSpec:
    action: str
    handler: Callable[[SemanticIntent, SemanticActionApplyContext], bool]
    target_kind: str = ""
    required_slots: tuple[str, ...] = ()
    required_context: tuple[str, ...] = ()
    description: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "action": self.action,
            "target_kind": self.target_kind,
            "required_slots": list(self.required_slots),
            "required_context": list(self.required_context),
            "description": self.description,
        }


@dataclass(frozen=True)
class BoundSemanticAction:
    """Resolved invocation kept private to the preview/apply boundary."""

    intent: SemanticIntent
    spec: SemanticActionHandlerSpec | None
    parent_element_id: str = ""
    selection_area_subjects: tuple[tuple[str, ...], tuple[str, ...]] | None = None

    def apply_context(self, context: SemanticActionApplyContext) -> SemanticActionApplyContext:
        return replace(
            context,
            target_id_or_current=lambda _intent, kind: (
                self.intent.target_id if kind == self.intent.target_kind else ""
            ),
            previous_element_id=lambda _child: self.parent_element_id,
            selection_area_subjects=self.selection_area_subjects,
        )


@dataclass(frozen=True)
class SemanticActionPreview:
    action: str
    target_kind: str = ""
    target_id: str = ""
    slots: dict[str, Any] | None = None
    required_context: tuple[str, ...] = ()
    description: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "action": self.action,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "slots": dict(self.slots or {}),
            "required_context": list(self.required_context),
            "description": self.description,
        }


@dataclass(frozen=True)
class SemanticActionValidationResult:
    can_apply: bool
    preview: SemanticActionPreview | None = None
    diagnostics: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "can_apply": bool(self.can_apply),
            "preview": self.preview.to_dict() if self.preview is not None else None,
            "diagnostics": [dict(item) for item in self.diagnostics],
        }


class SemanticActionHandlerRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, SemanticActionHandlerSpec] = {}

    def register(
        self,
        action: str | SemanticAction,
        handler: Callable[[SemanticIntent, SemanticActionApplyContext], bool],
        *,
        target_kind: str = "",
        required_slots: tuple[str, ...] = (),
        required_context: tuple[str, ...] = (),
        description: str = "",
    ) -> None:
        action_value = str(getattr(action, "value", action) or "")
        if not action_value:
            raise ValueError("Semantic action handler action must not be empty.")
        if not callable(handler):
            raise TypeError("Semantic action handler must be callable.")
        self._handlers[action_value] = SemanticActionHandlerSpec(
            action=action_value,
            handler=handler,
            target_kind=str(target_kind or ""),
            required_slots=tuple(str(item) for item in required_slots),
            required_context=tuple(str(item) for item in required_context),
            description=str(description or ""),
        )

    def apply(self, intent: SemanticIntent, context: SemanticActionApplyContext) -> bool:
        return self.apply_bound(self.bind(intent, context), context)

    def bind(self, intent: SemanticIntent, context: SemanticActionApplyContext) -> BoundSemanticAction:
        spec = self.spec_for(intent.action)
        target_kind = str((spec.target_kind if spec else "") or intent.target_kind or "")
        # Preserve a mismatched explicit kind for validation instead of coercing it.
        intent_kind = str(intent.target_kind or target_kind)
        normalized = replace(
            SemanticIntent.from_mapping(deepcopy(intent.to_dict())),
            target_kind=intent_kind,
            target_id=_resolved_target_id(intent, context, target_kind),
        )
        parent_id = ""
        subjects = None
        if normalized.action == SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value:
            parent_id = str(context.previous_element_id(normalized.target_id) or "")
        if normalized.action == SemanticAction.REQUEST_SELECTION_AREA_FROM_SUBJECTS.value:
            resolver = getattr(context.info_panel, "semantic_selection_area_subjects", None)
            if callable(resolver):
                element_ids, feature_ids = resolver()
                subjects = (tuple(element_ids), tuple(feature_ids))
        return BoundSemanticAction(normalized, spec, parent_id, subjects)

    def apply_bound(self, bound: BoundSemanticAction, context: SemanticActionApplyContext) -> bool:
        intent = bound.intent
        action = str(intent.action or "")
        spec = self._handlers.get(action)
        if spec is None:
            context.show_diagnostic(
                diagnostic(
                    "selection_semantics.unsupported_action",
                    f"Unsupported semantic action: {action}",
                    severity="warning",
                )
            )
            return False
        validation = self.validate_bound(bound, context)
        for item in validation.diagnostics:
            context.show_diagnostic(dict(item))
        if not validation.can_apply:
            return False
        return bool(spec.handler(intent, bound.apply_context(context)))

    def validate(
        self,
        intent: SemanticIntent,
        context: SemanticActionApplyContext,
    ) -> SemanticActionValidationResult:
        return self.validate_bound(self.bind(intent, context), context)

    def validate_bound(
        self, bound: BoundSemanticAction, context: SemanticActionApplyContext,
    ) -> SemanticActionValidationResult:
        intent = bound.intent
        context = bound.apply_context(context)
        action = str(intent.action or "")
        spec = self._handlers.get(action)
        if spec is None:
            return SemanticActionValidationResult(
                can_apply=False,
                diagnostics=(
                    diagnostic(
                        "selection_semantics.unsupported_action",
                        f"Unsupported semantic action: {action}",
                        severity="warning",
                    ),
                ),
            )

        target_kind = str(spec.target_kind or intent.target_kind or "")
        target_id = _resolved_target_id(intent, context, target_kind)
        slots = _intent_slots(intent, spec)
        if action == SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value:
            slots["parent_element_id"] = bound.parent_element_id
        if bound.selection_area_subjects is not None:
            slots["element_ids"] = list(bound.selection_area_subjects[0])
            slots["feature_ids"] = list(bound.selection_area_subjects[1])
        preview = SemanticActionPreview(
            action=spec.action,
            target_kind=target_kind,
            target_id=target_id,
            slots=slots,
            required_context=spec.required_context,
            description=spec.description,
        )
        diagnostics: list[dict[str, Any]] = []
        if spec is not bound.spec:
            diagnostics.append(diagnostic(
                "selection_semantics.handler_changed",
                "The semantic action handler changed; create a new preview.",
            ))
        if action == SemanticAction.REQUEST_SELECTION_AREA_FROM_SUBJECTS.value:
            if not bound.selection_area_subjects or not any(bound.selection_area_subjects):
                diagnostics.append(diagnostic(
                    "selection_semantics.target_missing",
                    "A selection area requires an explicit nonempty subject set.",
                ))
        intent_target_kind = str(intent.target_kind or "").strip().lower()
        if (
            spec.target_kind in {"element", "feature", "edge"}
            and intent_target_kind
            and intent_target_kind != spec.target_kind
        ):
            diagnostics.append(
                diagnostic(
                    "selection_semantics.target_kind_mismatch",
                    (
                        f"Semantic action '{spec.action}' requires target kind "
                        f"'{spec.target_kind}', got '{intent_target_kind}'."
                    ),
                    severity="warning",
                    action=spec.action,
                    expected_target_kind=spec.target_kind,
                    actual_target_kind=intent_target_kind,
                    target_id=str(intent.target_id or ""),
                )
            )
        for slot_name in spec.required_slots:
            if not _slot_value(intent, slot_name):
                diagnostics.append(
                    diagnostic(
                        "selection_semantics.intent_slot_missing",
                        f"Semantic action requires slot '{slot_name}'.",
                        severity="warning",
                        action=spec.action,
                        slot=slot_name,
                    )
                )
        if target_kind in {"element", "feature", "edge"} and not target_id:
            diagnostics.append(
                diagnostic(
                    "selection_semantics.target_missing",
                    "Semantic action requires a target object.",
                    severity="warning",
                    action=spec.action,
                    target_kind=target_kind,
                )
            )
        if spec.action == SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS.value:
            parent_id = context.previous_element_id(target_id)
            if not parent_id:
                diagnostics.append(
                    diagnostic(
                        "selection_semantics.previous_element_missing",
                        "Semantic hierarchy action requires a previous element.",
                        severity="warning",
                        action=spec.action,
                        child_element_id=target_id,
                    )
                )
            elif parent_id == target_id:
                diagnostics.append(
                    diagnostic(
                        "selection_semantics.hierarchy_self_link",
                        "Semantic hierarchy action cannot link an element to itself.",
                        severity="warning",
                        action=spec.action,
                        child_element_id=target_id,
                    )
                )
        if spec.action == SemanticAction.REQUEST_TOOL_MODE.value:
            tools_panel = getattr(context.main_window, "tools_panel", None)
            if tools_panel is None:
                diagnostics.append(
                    diagnostic(
                        "selection_semantics.tool_panel_missing",
                        "Semantic tool-mode action requires ToolsPanel.",
                        severity="warning",
                        action=spec.action,
                    )
                )
        if (
            spec.action == SemanticAction.SET_FEATURE_KIND.value
            and str(intent.feature_kind or "").strip().lower() == "static_diff"
        ):
            diagnostics.append(
                diagnostic(
                    "selection_semantics.static_diff_requires_base_compare",
                    "Static diff feature commands require base and compare features.",
                    severity="warning",
                    action=spec.action,
                    feature_kind="static_diff",
                    target_feature_id=target_id,
                )
            )
        if spec.action == SemanticAction.SET_FEATURE_KIND.value:
            geometry_diagnostic = _feature_kind_geometry_diagnostic(
                intent,
                context,
                target_id,
            )
            if geometry_diagnostic is not None:
                diagnostics.append(geometry_diagnostic)
        return SemanticActionValidationResult(
            can_apply=not diagnostics,
            preview=preview,
            diagnostics=tuple(diagnostics),
        )

    def spec_for(self, action: str | SemanticAction) -> SemanticActionHandlerSpec | None:
        return self._handlers.get(str(getattr(action, "value", action) or ""))

    def specs(self) -> tuple[SemanticActionHandlerSpec, ...]:
        return tuple(self._handlers.values())


def build_default_selector_action_registry() -> SemanticActionHandlerRegistry:
    registry = SemanticActionHandlerRegistry()
    registry.register(
        SemanticAction.SET_ELEMENT_TYPE,
        _apply_set_element_type,
        target_kind="element",
        required_slots=("target_state",),
        description="Apply an element state/type to the current or targeted element.",
    )
    registry.register(
        SemanticAction.SET_FEATURE_KIND,
        _apply_set_feature_kind,
        target_kind="feature",
        required_slots=("feature_kind",),
        description="Apply a feature kind to the current or targeted feature.",
    )
    registry.register(
        SemanticAction.SET_EDGE_TYPE,
        _apply_set_edge_type,
        target_kind="edge",
        required_slots=("edge_type",),
        description="Apply an edge type to the current or targeted relation.",
    )
    registry.register(
        SemanticAction.CREATE_HIERARCHY_TO_PREVIOUS,
        _apply_create_hierarchy_to_previous,
        target_kind="element",
        required_slots=("edge_type",),
        required_context=("selector_context.previous_element_id",),
        description="Create a hierarchy edge from the previous element to the current element.",
    )
    registry.register(
        SemanticAction.REQUEST_TOOL_MODE,
        _apply_request_tool_mode,
        target_kind="canvas",
        required_slots=("tool_purpose",),
        required_context=("mode_catalog",),
        description="Switch selector canvas tool mode by semantic purpose/shape.",
    )
    registry.register(
        SemanticAction.REQUEST_SELECTION_AREA_FROM_SUBJECTS,
        _apply_request_selection_area_from_subjects,
        target_kind="canvas",
        required_context=("selection_subject",),
        description="Create a selection area around selected/basket subjects.",
    )
    return registry


def _apply_set_element_type(
    intent: SemanticIntent,
    context: SemanticActionApplyContext,
) -> bool:
    target_id = context.target_id_or_current(intent, "element")
    applier = getattr(context.info_panel, "apply_element_type_from_semantic_command", None)
    if not callable(applier):
        raise RuntimeError("InfoPanelController has no semantic element applier")
    type_catalog_id = _intent_slot_text(
        intent,
        "type_catalog_id",
        "markup_type_catalog_id",
    )
    type_id = _intent_slot_text(
        intent,
        "type_id",
        "markup_type_id",
    )
    return bool(
        applier(
            target_id,
            intent.target_state,
            type_catalog_id=type_catalog_id,
            type_id=type_id,
            source_text=intent.source_text,
            reason="semantic_command",
        )
    )


def _apply_set_feature_kind(
    intent: SemanticIntent,
    context: SemanticActionApplyContext,
) -> bool:
    target_id = context.target_id_or_current(intent, "feature")
    applier = getattr(context.info_panel, "apply_feature_kind_from_semantic_command", None)
    if not callable(applier):
        raise RuntimeError("InfoPanelController has no semantic feature applier")
    return bool(
        applier(
            target_id,
            intent.feature_kind,
            source_text=intent.source_text,
            reason="semantic_command",
        )
    )


def _apply_set_edge_type(
    intent: SemanticIntent,
    context: SemanticActionApplyContext,
) -> bool:
    target_id = context.target_id_or_current(intent, "edge")
    applier = getattr(context.info_panel, "apply_edge_type_from_semantic_command", None)
    if not callable(applier):
        raise RuntimeError("InfoPanelController has no semantic edge applier")
    return bool(
        applier(
            target_id,
            intent.edge_type,
            source_text=intent.source_text,
            reason="semantic_command",
        )
    )


def _apply_create_hierarchy_to_previous(
    intent: SemanticIntent,
    context: SemanticActionApplyContext,
) -> bool:
    child_id = context.target_id_or_current(intent, "element")
    parent_id = context.previous_element_id(child_id)
    applier = getattr(
        context.info_panel,
        "apply_hierarchy_to_previous_from_semantic_command",
        None,
    )
    if not callable(applier):
        raise RuntimeError("InfoPanelController has no semantic hierarchy applier")
    return bool(
        applier(
            child_id,
            parent_id,
            source_text=intent.source_text,
            reason="semantic_command",
        )
    )


def _apply_request_tool_mode(
    intent: SemanticIntent,
    context: SemanticActionApplyContext,
) -> bool:
    return bool(context.request_tool_mode(intent))


def _apply_request_selection_area_from_subjects(
    intent: SemanticIntent,
    context: SemanticActionApplyContext,
) -> bool:
    creator = getattr(
        context.info_panel,
        "create_selection_area_from_semantic_subjects",
        None,
    )
    if not callable(creator):
        raise RuntimeError("InfoPanelController has no semantic selection-area creator")
    if context.selection_area_subjects is None:
        raise RuntimeError("Semantic selection-area subjects have not been bound")
    element_ids, feature_ids = context.selection_area_subjects
    return bool(creator(
        element_ids=element_ids, feature_ids=feature_ids,
        reason="semantic_command", source_text=intent.source_text,
    ))


def _resolved_target_id(
    intent: SemanticIntent,
    context: SemanticActionApplyContext,
    target_kind: str,
) -> str:
    if target_kind in {"element", "feature", "edge"}:
        return str(context.target_id_or_current(intent, target_kind) or "")
    return str(intent.target_id or "")


def _slot_value(intent: SemanticIntent, slot_name: str) -> object:
    if hasattr(intent, slot_name):
        return getattr(intent, slot_name)
    return (intent.slots or {}).get(slot_name)


def _intent_slot_text(intent: SemanticIntent, *slot_names: str) -> str:
    for slot_name in slot_names:
        value = _slot_value(intent, slot_name)
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _intent_slots(
    intent: SemanticIntent,
    spec: SemanticActionHandlerSpec,
) -> dict[str, Any]:
    result: dict[str, Any] = deepcopy(intent.slots or {})
    for slot_name in spec.required_slots:
        value = _slot_value(intent, slot_name)
        if value not in (None, "", {}, []):
            result[slot_name] = value
    for key in (
        "target_state",
        "tool_purpose",
        "tool_shape",
        "feature_kind",
        "edge_type",
    ):
        value = getattr(intent, key, "")
        if value not in (None, "", {}, []):
            result[key] = value
    return result


def _feature_kind_geometry_diagnostic(
    intent: SemanticIntent,
    context: SemanticActionApplyContext,
    target_id: str,
) -> dict[str, Any] | None:
    feature_kind = str(intent.feature_kind or "").strip().lower()
    if not feature_kind or not target_id or feature_kind == "static_diff":
        return None
    feature = _feature_from_info_panel(context.info_panel, target_id)
    if feature is None:
        return None
    reason = _feature_kind_geometry_incompatibility(feature, feature_kind)
    if not reason:
        return None
    return diagnostic(
        "selection_semantics.feature_geometry_incompatible",
        f"Feature kind '{feature_kind}' is incompatible with current feature geometry: {reason}.",
        severity="warning",
        action=SemanticAction.SET_FEATURE_KIND.value,
        feature_kind=feature_kind,
        target_feature_id=target_id,
        reason=reason,
    )


def _feature_from_info_panel(info_panel: object, feature_id: str) -> object | None:
    getter = getattr(info_panel, "_features_map", None)
    if not callable(getter):
        return None
    try:
        features = getter()
    except Exception:
        return None
    if not isinstance(features, dict):
        return None
    return features.get(feature_id)


def _feature_kind_geometry_incompatibility(
    feature: object,
    feature_kind: str,
) -> str:
    point = getattr(feature, "point", None)
    geometry = getattr(feature, "geometry", None)
    if feature_kind == "pixel":
        if point is None:
            return "pixel requires point geometry"
        return ""
    if feature_kind not in {"region", "pattern", "region_grid"}:
        return ""
    if geometry is None:
        return f"{feature_kind} requires region geometry"
    width = int(getattr(geometry, "w", 0) or 0)
    height = int(getattr(geometry, "h", 0) or 0)
    if width <= 0 or height <= 0:
        return f"{feature_kind} requires positive region geometry"
    geometry_type = str(getattr(geometry, "type", "") or "").strip().lower()
    if feature_kind in {"pattern", "region_grid"} and geometry_type != "rect":
        return f"{feature_kind} requires rect geometry"
    if geometry_type == "static_diff_pair":
        return f"{feature_kind} cannot reuse static_diff_pair geometry"
    return ""
