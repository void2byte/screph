import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from llm.core.contracts import LLMInvokeResponse, LLMRoleSelection
from screen_selector.selector.domain.features import FeatureKind, FeaturePoint, ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.ui.shell.main_window_setup import (
    _bind_semantic_review_controls,
)
from selection_semantics.action_handlers import (
    SemanticActionApplyContext,
    build_default_selector_action_registry,
)
from selection_semantics.intents import SemanticIntent
from selection_semantics.llm_analyzer import SemanticLlmAnalyzer
from selection_semantics.qt_bridge import SemanticSelectionCommandBridge
from selection_semantics.screen_selector_router import (
    ScreenSelectorSemanticCommandRouter,
)


_APP = QApplication.instance() or QApplication([])


class _FakeBridge(QObject):
    intent_detected = Signal(object)
    intent_review_requested = Signal(object)
    no_intent_detected = Signal(object)
    diagnostic = Signal(object)


class _ReviewCanvas:
    def __init__(self):
        self.elements_map = {
            identity: ScreenElement(0, 0, 20, 20, id=identity)
            for identity in ("11", "12", "13")
        }
        self.features_map = {}
        self.edges_map = {}
        self.selection_subject = SelectionSubject.element("12")
        self.mode = "select"
        self.source_revision = 0
        self.source_token = "source:test"

    def geometry_source_revision_token(self):
        return self.source_token


def _review_window(**attributes):
    return SimpleNamespace(
        canvas_controller=_ReviewCanvas(),
        project_undo_service=ProjectUndoService(),
        active_markup_catalog_id="gui_automation",
        **attributes,
    )


class _CapturingVisualBridge(_FakeBridge):
    def __init__(self):
        super().__init__()
        self.visual_context_calls = []

    def accept_visual_context_ref(self, visual_ref, context, summary):
        self.visual_context_calls.append(
            {
                "visual_ref": visual_ref,
                "context": dict(context or {}),
                "summary": dict(summary or {}),
            }
        )


class _VisualContextEnabledBridge(_CapturingVisualBridge):
    def visual_context_input_enabled(self):
        return True


class _CapturingTextBridge(_FakeBridge):
    def __init__(self):
        super().__init__()
        self.text_calls = []

    def accept_text(self, text, context):
        self.text_calls.append(
            {
                "text": str(text or ""),
                "context": dict(context or {}),
            }
        )

    def visual_context_input_enabled(self):
        return False


class _SemanticProfileService:
    def get_role_selection(self, role):
        assert role == "semantic_selection"
        return LLMRoleSelection(
            role="semantic_selection",
            profile_id="semantic-profile",
            model_id="openai/gpt-5-mini",
        )


class _SemanticRuntime:
    def __init__(self, text):
        self.text = text
        self.requests = []

    def invoke(self, request):
        self.requests.append(request)
        return LLMInvokeResponse(
            text=self.text,
            profile_id=request.profile_id,
            model=request.model_id,
            request_id="req_router_conflict",
        )


def _llm_response(**decision_overrides):
    decision = {
        "action": "set_element_type",
        "target_kind": "element",
        "target_state": "container",
        "tool_purpose": "",
        "tool_shape": "",
        "feature_kind": "",
        "edge_type": "",
        "confidence": 0.96,
        "rationale": "The word area may describe a container.",
        "matched_phrases": ["область"],
        "requires_review": False,
    }
    decision.update(decision_overrides)
    return json.dumps(
        {
            "json_role": "selection_semantics.intent_decision",
            "schema_version": 1,
            "decision": decision,
            "diagnostics": [],
        },
        ensure_ascii=False,
    )


def test_router_applies_element_type_intent_to_info_panel():
    bridge = _FakeBridge()
    calls = []
    statuses = []
    info_panel = SimpleNamespace(
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        )
    )
    main_window = SimpleNamespace(
        info_panel_controller=info_panel,
        update_status_bar=statuses.append,
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )

    try:
        assert router.apply_intent(
            {
                "action": "set_element_type",
                "target_kind": "element",
                "target_id": "12",
                "target_state": "selection_area",
                "confidence": 0.95,
            }
        )

        assert calls
        assert calls[0][0][:2] == ("12", "selection_area")
        assert statuses
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_passes_markup_type_slots_to_info_panel():
    bridge = _FakeBridge()
    calls = []
    info_panel = SimpleNamespace(
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        )
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=SimpleNamespace(
            info_panel_controller=info_panel,
            update_status_bar=lambda _message: None,
        ),
        bridge=bridge,
    )

    try:
        assert router.apply_intent(
            {
                "action": "set_element_type",
                "target_kind": "element",
                "target_id": "12",
                "target_state": "OBJECT",
                "slots": {
                    "type_catalog_id": "general_image",
                    "type_id": "OBJECT",
                },
                "confidence": 0.95,
            }
        )

        assert calls
        assert calls[0][0][:2] == ("12", "OBJECT")
        assert calls[0][1]["type_catalog_id"] == "general_image"
        assert calls[0][1]["type_id"] == "OBJECT"
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_publishes_semantic_diagnostics_to_info_panel():
    bridge = _FakeBridge()
    statuses = []
    diagnostics = []
    info_panel = SimpleNamespace(
        update_project_diagnostics=lambda text, **kwargs: diagnostics.append(
            (text, kwargs)
        )
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=SimpleNamespace(
            info_panel_controller=info_panel,
            update_status_bar=statuses.append,
        ),
        bridge=bridge,
    )

    try:
        router.show_diagnostic(
            {
                "code": "selection_semantics.ambiguous_rules",
                "severity": "warning",
                "message": "Several semantic rules match the command.",
                "source_text": "это область",
            }
        )

        assert diagnostics
        text, kwargs = diagnostics[-1]
        assert "selection_semantics.ambiguous_rules" in text
        assert '"source_text": "это область"' in text
        assert kwargs == {"status": "partial", "issue_count": 1, "show": True}
        assert statuses[-1].startswith("selection_semantics.ambiguous_rules")
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_delegates_intent_to_action_registry():
    bridge = _FakeBridge()
    calls = []

    class _Registry:
        def apply(self, intent, context):
            calls.append((intent, context))
            return True

    router = ScreenSelectorSemanticCommandRouter(
        main_window=SimpleNamespace(
            info_panel_controller=SimpleNamespace(),
            update_status_bar=lambda _message: None,
        ),
        bridge=bridge,
        action_registry=_Registry(),
    )

    try:
        assert router.apply_intent(
            {
                "action": "set_element_type",
                "target_kind": "element",
                "target_id": "12",
                "target_state": "selection_area",
                "confidence": 0.95,
            }
        )

        assert calls
        assert calls[0][0].action == "set_element_type"
        assert calls[0][1].info_panel is not None
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_bridge_router_conflict_policy_queues_review_without_apply():
    calls = []
    statuses = []
    queued = []
    resolved = []
    runtime = _SemanticRuntime(_llm_response(target_state="container"))
    analyzer = SemanticLlmAnalyzer(
        runtime=runtime,
        profile_service=_SemanticProfileService(),
    )
    bridge = SemanticSelectionCommandBridge(llm_analyzer=analyzer)
    bridge.apply_settings(
        {
            "decision_mode": "llm_required",
            "require_confirmation_for_llm": False,
            "require_confirmation_on_conflict": True,
        }
    )
    info_panel = SimpleNamespace(
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        )
    )
    main_window = _review_window(
        info_panel_controller=info_panel,
        update_status_bar=statuses.append,
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )
    router.intent_review_queued.connect(queued.append)
    router.intent_review_resolved.connect(resolved.append)

    try:
        bridge.accept_text(
            "Это область выделения элементов",
            {"target_kind": "element", "target_id": "12"},
        )
        _APP.processEvents()

        assert runtime.requests
        assert calls == []
        assert router.pending_review_count() == 1
        assert queued
        assert queued[0]["intent"]["target_state"] == "container"
        assert queued[0]["intent"]["requires_review"] is True
        assert queued[0]["validation"]["can_apply"] is True
        assert any(
            item["code"] == "selection_semantics.llm_rule_conflict"
            for item in queued[0]["intent"]["diagnostics"]
        )
        assert statuses[-1].startswith("selection_semantics.preview.ready")

        assert router.reject_review(queued[0]["review_id"], reason="test_conflict")
        assert calls == []
        assert resolved[-1]["status"] == "rejected"
        assert resolved[-1]["applied"] is False
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_builds_preview_for_review_required_intent():
    bridge = _FakeBridge()
    statuses = []
    previews = []
    queued = []
    router = ScreenSelectorSemanticCommandRouter(
        main_window=_review_window(
            info_panel_controller=SimpleNamespace(),
            update_status_bar=statuses.append,
        ),
        bridge=bridge,
    )
    router.intent_preview_ready.connect(previews.append)
    router.intent_review_queued.connect(queued.append)

    try:
        bridge.intent_review_requested.emit(
            {
                "intent": {
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_id": "12",
                    "target_state": "selection_area",
                    "confidence": 0.91,
                    "requires_review": True,
                }
            }
        )
        _APP.processEvents()

        assert previews
        assert router.last_preview == previews[0]
        assert queued == previews
        assert router.pending_review_count() == 1
        assert previews[0]["review_id"].startswith("semantic_review_")
        assert previews[0]["review_status"] == "pending"
        assert previews[0]["validation"]["can_apply"] is True
        assert previews[0]["validation"]["preview"]["target_id"] == "12"
        assert statuses[-1].startswith("selection_semantics.preview.ready")
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_queues_review_required_diagnostic_without_intent_flag():
    bridge = _FakeBridge()
    previews = []
    router = ScreenSelectorSemanticCommandRouter(
        main_window=_review_window(
            info_panel_controller=SimpleNamespace(),
            update_status_bar=lambda _message: None,
        ),
        bridge=bridge,
    )
    router.intent_preview_ready.connect(previews.append)

    try:
        preview = router.preview_intent(
            {
                "intent": {
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_id": "12",
                    "target_state": "selection_area",
                    "confidence": 0.91,
                },
                "diagnostic": {
                    "code": "selection_semantics.review_required",
                    "severity": "warning",
                },
            }
        )

        assert preview["review_status"] == "pending"
        assert router.pending_review_count() == 1
        assert previews[0]["review_id"] == preview["review_id"]
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_confirms_pending_review_intent():
    bridge = _FakeBridge()
    calls = []
    statuses = []
    resolved = []
    info_panel = SimpleNamespace(
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        )
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=_review_window(
            info_panel_controller=info_panel,
            update_status_bar=statuses.append,
        ),
        bridge=bridge,
    )
    router.intent_review_resolved.connect(resolved.append)

    try:
        preview = router.preview_intent(
            {
                "intent": {
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_id": "12",
                    "target_state": "selection_area",
                    "confidence": 0.91,
                    "requires_review": True,
                }
            }
        )

        assert router.confirm_review(preview["review_id"]) is True

        assert calls
        assert calls[0][0][:2] == ("12", "selection_area")
        assert router.pending_review_count() == 0
        assert resolved[-1]["review_id"] == preview["review_id"]
        assert resolved[-1]["status"] == "confirmed"
        assert resolved[-1]["applied"] is True
        assert statuses[-1] == "selection_semantics.review.confirmed: set_element_type"
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_confirms_pending_review_via_semantic_meta_action():
    bridge = _FakeBridge()
    calls = []
    statuses = []
    info_panel = SimpleNamespace(
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        )
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=_review_window(
            info_panel_controller=info_panel,
            update_status_bar=statuses.append,
        ),
        bridge=bridge,
    )

    try:
        preview = router.preview_intent(
            {
                "intent": {
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_id": "12",
                    "target_state": "selection_area",
                    "confidence": 0.91,
                    "requires_review": True,
                }
            }
        )

        assert router.apply_intent(
            {
                "action": "confirm_pending_review",
                "target_kind": "canvas",
                "slots": {"review_id": preview["review_id"]},
                "source_text": "Подтверди",
                "confidence": 0.96,
            }
        )

        assert calls
        assert calls[0][0][:2] == ("12", "selection_area")
        assert router.pending_review_count() == 0
        assert statuses[-1] == "selection_semantics.review.confirmed: set_element_type"
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_rejects_pending_review_intent_without_applying():
    bridge = _FakeBridge()
    calls = []
    statuses = []
    resolved = []
    info_panel = SimpleNamespace(
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        )
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=_review_window(
            info_panel_controller=info_panel,
            update_status_bar=statuses.append,
        ),
        bridge=bridge,
    )
    router.intent_review_resolved.connect(resolved.append)

    try:
        preview = router.preview_intent(
            {
                "intent": {
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_id": "12",
                    "target_state": "selection_area",
                    "confidence": 0.91,
                    "requires_review": True,
                }
            }
        )

        assert (
            router.reject_review(preview["review_id"], reason="user_cancelled")
            is True
        )

        assert calls == []
        assert router.pending_review_count() == 0
        assert resolved[-1]["review_id"] == preview["review_id"]
        assert resolved[-1]["status"] == "rejected"
        assert resolved[-1]["applied"] is False
        assert resolved[-1]["reason"] == "user_cancelled"
        assert statuses[-1] == "selection_semantics.review.rejected: set_element_type"
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_rejects_pending_review_via_semantic_meta_action():
    bridge = _FakeBridge()
    calls = []
    statuses = []
    info_panel = SimpleNamespace(
        apply_element_type_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        )
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=_review_window(
            info_panel_controller=info_panel,
            update_status_bar=statuses.append,
        ),
        bridge=bridge,
    )

    try:
        preview = router.preview_intent(
            {
                "intent": {
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_id": "12",
                    "target_state": "selection_area",
                    "confidence": 0.91,
                    "requires_review": True,
                }
            }
        )

        assert router.apply_intent(
            {
                "action": "reject_pending_review",
                "target_kind": "canvas",
                "slots": {"review_id": preview["review_id"]},
                "source_text": "Отмени команду",
                "confidence": 0.96,
            }
        )

        assert calls == []
        assert router.pending_review_count() == 0
        assert statuses[-1] == "selection_semantics.review.rejected: set_element_type"
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_main_window_setup_binds_semantic_review_controls_to_router_queue():
    bridge = _FakeBridge()
    calls = []

    def set_pending(pending, preview=None):
        calls.append((bool(pending), dict(preview or {})))

    info_panel = SimpleNamespace(
        apply_element_type_from_semantic_command=lambda *args, **kwargs: True
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=_review_window(
            info_panel_controller=info_panel,
            update_status_bar=lambda _message: None,
        ),
        bridge=bridge,
    )
    owner = SimpleNamespace(
        semantic_command_router=router,
        tools_panel=SimpleNamespace(set_semantic_review_pending=set_pending),
    )

    try:
        _bind_semantic_review_controls(owner)

        assert calls[-1] == (False, {})

        preview = router.preview_intent(
            {
                "intent": {
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_id": "12",
                    "target_state": "selection_area",
                    "confidence": 0.91,
                    "requires_review": True,
                }
            }
        )
        _APP.processEvents()

        assert calls[-1][0] is True
        assert calls[-1][1]["review_id"] == preview["review_id"]

        assert router.reject_review(preview["review_id"], reason="test")
        _APP.processEvents()

        assert calls[-1] == (False, {})
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_does_not_queue_blocked_review_preview():
    bridge = _FakeBridge()
    previews = []
    router = ScreenSelectorSemanticCommandRouter(
        main_window=SimpleNamespace(
            info_panel_controller=SimpleNamespace(),
            update_status_bar=lambda _message: None,
        ),
        bridge=bridge,
    )
    router.intent_preview_ready.connect(previews.append)

    try:
        preview = router.preview_intent(
            {
                "intent": {
                    "action": "set_element_type",
                    "target_kind": "element",
                    "target_state": "selection_area",
                    "confidence": 0.91,
                    "requires_review": True,
                }
            }
        )

        assert "review_id" not in preview
        assert router.pending_review_count() == 0
        assert previews[0]["validation"]["can_apply"] is False
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_default_action_registry_exposes_handler_specs():
    registry = build_default_selector_action_registry()

    hierarchy_spec = registry.spec_for("create_hierarchy_to_previous")
    tool_spec = registry.spec_for("request_tool_mode")

    assert hierarchy_spec is not None
    assert hierarchy_spec.target_kind == "element"
    assert "selector_context.previous_element_id" in hierarchy_spec.required_context
    assert tool_spec is not None
    assert tool_spec.target_kind == "canvas"
    assert "mode_catalog" in tool_spec.required_context


def test_action_registry_validation_previews_target_and_slots():
    registry = build_default_selector_action_registry()
    intent = SemanticIntent(
        action="set_element_type",
        target_kind="element",
        target_id="12",
        target_state="selection_area",
    )
    context = SemanticActionApplyContext(
        main_window=SimpleNamespace(),
        info_panel=SimpleNamespace(),
        target_id_or_current=lambda _intent, _kind: "12",
        previous_element_id=lambda _child_id: "11",
        request_tool_mode=lambda _intent: True,
        show_diagnostic=lambda _payload: None,
    )

    result = registry.validate(intent, context)

    assert result.can_apply is True
    assert result.preview is not None
    assert result.preview.target_kind == "element"
    assert result.preview.target_id == "12"
    assert result.preview.slots["target_state"] == "selection_area"


def test_action_registry_validation_blocks_missing_target_and_slot():
    registry = build_default_selector_action_registry()
    intent = SemanticIntent(action="set_element_type", target_kind="element")
    context = SemanticActionApplyContext(
        main_window=SimpleNamespace(),
        info_panel=SimpleNamespace(),
        target_id_or_current=lambda _intent, _kind: "",
        previous_element_id=lambda _child_id: "",
        request_tool_mode=lambda _intent: True,
        show_diagnostic=lambda _payload: None,
    )

    result = registry.validate(intent, context)

    assert result.can_apply is False
    codes = {item["code"] for item in result.diagnostics}
    assert "selection_semantics.target_missing" in codes
    assert "selection_semantics.intent_slot_missing" in codes


def test_action_registry_validation_blocks_target_kind_mismatch():
    registry = build_default_selector_action_registry()
    intent = SemanticIntent(
        action="set_edge_type",
        target_kind="element",
        target_id="12",
        edge_type="flow",
    )
    applied = []
    context = SemanticActionApplyContext(
        main_window=SimpleNamespace(),
        info_panel=SimpleNamespace(
            apply_edge_type_from_semantic_command=lambda *args, **kwargs: (
                applied.append((args, kwargs)) or True
            )
        ),
        target_id_or_current=lambda _intent, _kind: "12",
        previous_element_id=lambda _child_id: "",
        request_tool_mode=lambda _intent: True,
        show_diagnostic=lambda _payload: None,
    )

    result = registry.validate(intent, context)
    applied_result = registry.apply(intent, context)

    assert result.can_apply is False
    assert applied_result is False
    assert applied == []
    codes = {item["code"] for item in result.diagnostics}
    assert "selection_semantics.target_kind_mismatch" in codes


def test_action_registry_validation_blocks_static_diff_without_pair_context():
    registry = build_default_selector_action_registry()
    intent = SemanticIntent(
        action="set_feature_kind",
        target_kind="feature",
        target_id="f1",
        feature_kind="static_diff",
        source_text="Это статическая разница",
    )
    diagnostics = []
    applied = []
    context = SemanticActionApplyContext(
        main_window=SimpleNamespace(),
        info_panel=SimpleNamespace(
            apply_feature_kind_from_semantic_command=lambda *args, **kwargs: (
                applied.append((args, kwargs)) or True
            )
        ),
        target_id_or_current=lambda _intent, _kind: "f1",
        previous_element_id=lambda _child_id: "",
        request_tool_mode=lambda _intent: True,
        show_diagnostic=diagnostics.append,
    )

    result = registry.validate(intent, context)
    applied_result = registry.apply(intent, context)

    assert result.can_apply is False
    assert applied_result is False
    assert applied == []
    codes = {item["code"] for item in result.diagnostics}
    assert "selection_semantics.static_diff_requires_base_compare" in codes
    assert diagnostics[-1]["code"] == "selection_semantics.static_diff_requires_base_compare"


def test_action_registry_validation_blocks_feature_kind_with_incompatible_geometry():
    registry = build_default_selector_action_registry()
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.PIXEL,
        id="f1",
        point=FeaturePoint(1, 2),
    )
    intent = SemanticIntent(
        action="set_feature_kind",
        target_kind="feature",
        target_id="f1",
        feature_kind="pattern",
        source_text="Это шаблон",
    )
    context = SemanticActionApplyContext(
        main_window=SimpleNamespace(),
        info_panel=SimpleNamespace(_features_map=lambda: {"f1": feature}),
        target_id_or_current=lambda _intent, _kind: "f1",
        previous_element_id=lambda _child_id: "",
        request_tool_mode=lambda _intent: True,
        show_diagnostic=lambda _payload: None,
    )

    result = registry.validate(intent, context)

    assert result.can_apply is False
    codes = {item["code"] for item in result.diagnostics}
    assert "selection_semantics.feature_geometry_incompatible" in codes


def test_router_applies_selection_area_from_subjects_intent_to_info_panel():
    bridge = _FakeBridge()
    calls = []
    info_panel = SimpleNamespace(
        semantic_selection_area_subjects=lambda: (("11", "12"), ("f1",)),
        create_selection_area_from_semantic_subjects=lambda **kwargs: (
            calls.append(kwargs) or True
        )
    )
    main_window = SimpleNamespace(
        info_panel_controller=info_panel,
        update_status_bar=lambda _message: None,
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )

    try:
        assert router.apply_intent(
            {
                "action": "request_selection_area_from_subjects",
                "target_kind": "canvas",
                "target_id": "",
                "tool_purpose": "selection_area",
                "tool_shape": "rect",
                "source_text": "Создай область из выбранных объектов",
                "confidence": 0.94,
            }
        )

        assert calls == [
            {
                "element_ids": ("11", "12"),
                "feature_ids": ("f1",),
                "reason": "semantic_command",
                "source_text": "Создай область из выбранных объектов",
            }
        ]
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_does_not_fallback_to_set_mode_when_semantic_tool_mode_missing():
    bridge = _FakeBridge()
    statuses = []
    direct_calls = []
    fallback_calls = []
    set_mode_calls = []
    router = ScreenSelectorSemanticCommandRouter(
        main_window=SimpleNamespace(
            info_panel_controller=SimpleNamespace(),
            tools_panel=SimpleNamespace(
                set_mode_by_semantics=lambda **kwargs: (
                    direct_calls.append(kwargs) or False
                ),
                find_mode_by_semantics=lambda **kwargs: (
                    fallback_calls.append(kwargs)
                    or SimpleNamespace(mode="create_selection_area")
                ),
            ),
            set_mode=lambda mode: set_mode_calls.append(mode),
            update_status_bar=statuses.append,
        ),
        bridge=bridge,
    )

    try:
        assert (
            router.apply_intent(
                {
                    "action": "request_tool_mode",
                    "target_kind": "canvas",
                    "target_id": "",
                    "tool_purpose": "selection_area",
                    "tool_shape": "ellipse",
                    "confidence": 0.91,
                }
            )
            is False
        )

        assert direct_calls == [
            {
                "purpose": "selection_area",
                "shape": "ellipse",
                "feature_kind": "",
            }
        ]
        assert fallback_calls == []
        assert set_mode_calls == []
        assert any(
            status.startswith("selection_semantics.tool_mode_not_found")
            for status in statuses
        )
        assert statuses[-1].startswith("selection_semantics.apply_failed")
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_builds_selector_context_with_previous_element():
    bridge = _FakeBridge()
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(
            elements_map={
                "1": ScreenElement(0, 0, 10, 10, id="1"),
                "2": ScreenElement(20, 0, 30, 10, id="2"),
            },
            features_map={},
            edges_map={},
            selection_subject=SelectionSubject.element("2"),
            mode="select",
        ),
        tools_panel=SimpleNamespace(mode_catalog=lambda: ()),
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )

    try:
        context = router.build_context("", source="voice_command")
        selector_context = context.metadata["selector_context"]

        assert selector_context["element_order"] == ["1", "2"]
        assert selector_context["current_element_id"] == "2"
        assert selector_context["previous_element_id"] == "1"
        assert selector_context["elements"][1]["bbox"]["x1"] == 20
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_builds_ref_only_visual_context_from_selector_map():
    bridge = _FakeBridge()
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(
            data_manager=SimpleNamespace(
                current_semantic_project_payload={
                    "gui_elements": [
                        {
                            "id": "1",
                            "element_type": "container",
                            "description_human": "форма",
                            "bounding_box": {
                                "x1": 0,
                                "y1": 0,
                                "width": 100,
                                "height": 80,
                            },
                        },
                        {
                            "id": "2",
                            "element_type": "button",
                            "description_human": "кнопка войти",
                            "bounding_box": {
                                "x1": 10,
                                "y1": 20,
                                "width": 40,
                                "height": 12,
                            },
                        },
                    ],
                    "image_features": [
                        {
                            "id": "feat_2",
                            "kind": "region",
                            "owner_element_id": "2",
                            "geometry": {
                                "bbox": {"x": 12, "y": 22, "w": 20, "h": 8}
                            },
                        }
                    ],
                    "edges": [],
                }
            ),
            selection_subject=SelectionSubject.element("2"),
            mode="select",
        ),
        tools_panel=SimpleNamespace(mode_catalog=lambda: ()),
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )

    try:
        context = router.build_context("", source="voice_command")
        visual_context = context.metadata["selection_vision_context"]
        visual_summary = visual_context["visual_summary"]

        assert visual_context["visual_context_ref"] == "selector-context://element/2"
        assert visual_context["artifact_ref"] == ""
        assert "image_path" not in visual_context
        assert visual_summary["target"] == {"kind": "element", "id": "2"}
        assert visual_summary["elements"][-1]["element_type"] == "button"
        assert visual_summary["features"][0]["id"] == "feat_2"
        assert "кнопка войти" in visual_summary["text"]
        assert visual_summary["detected_labels"] == ["container", "button", "region"]
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_exposes_current_visual_context_payload_and_preview():
    bridge = _FakeBridge()
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(
            data_manager=SimpleNamespace(
                current_semantic_project_payload={
                    "gui_elements": [
                        {
                            "id": "1",
                            "element_type": "container",
                            "description_human": "форма",
                            "bounding_box": {
                                "x1": 0,
                                "y1": 0,
                                "width": 100,
                                "height": 80,
                            },
                        },
                        {
                            "id": "2",
                            "element_type": "button",
                            "description_human": "кнопка войти",
                            "bounding_box": {
                                "x1": 10,
                                "y1": 20,
                                "width": 40,
                                "height": 12,
                            },
                        },
                    ],
                    "image_features": [
                        {
                            "id": "feat_2",
                            "kind": "region",
                            "owner_element_id": "2",
                            "geometry": {
                                "bbox": {"x": 12, "y": 22, "w": 20, "h": 8}
                            },
                        }
                    ],
                    "edges": [
                        {
                            "id": "edge_1_2",
                            "source": {"kind": "element", "id": "1"},
                            "target": {"kind": "element", "id": "2"},
                            "edge_type": "hierarchy",
                            "description": "кнопка внутри формы",
                        }
                    ],
                }
            ),
            selection_subject=SelectionSubject.element("2"),
            mode="select",
        ),
        tools_panel=SimpleNamespace(mode_catalog=lambda: ()),
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )

    try:
        payload = router.current_visual_context_payload()
        preview = router.current_visual_context_preview()

        assert payload["visual_context_ref"] == "selector-context://element/2"
        assert payload["visual_summary"]["current_element_id"] == "2"
        assert payload["visual_summary"]["previous_element_id"] == "1"
        assert preview["visual_context_ref"] == "selector-context://element/2"
        assert preview["target"] == {"kind": "element", "id": "2"}
        assert preview["current_element_id"] == "2"
        assert preview["previous_element_id"] == "1"
        assert preview["element_count"] == 2
        assert preview["feature_count"] == 1
        assert preview["edge_count"] == 1
        assert preview["bbox_count"] == 3
        assert preview["detected_labels"] == [
            "container",
            "button",
            "region",
            "hierarchy",
        ]
        assert "кнопка войти" in preview["text_preview"]
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_accepts_current_visual_context_command_via_bridge():
    bridge = _CapturingVisualBridge()
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(
            data_manager=SimpleNamespace(
                current_semantic_project_payload={
                    "gui_elements": [
                        {
                            "id": "1",
                            "element_type": "container",
                            "description_human": "форма",
                            "bounding_box": {
                                "x1": 0,
                                "y1": 0,
                                "width": 100,
                                "height": 80,
                            },
                        },
                        {
                            "id": "2",
                            "element_type": "button",
                            "description_human": "кнопка войти",
                            "bounding_box": {
                                "x1": 10,
                                "y1": 20,
                                "width": 40,
                                "height": 12,
                            },
                        },
                    ],
                    "image_features": [],
                    "edges": [],
                }
            ),
            selection_subject=SelectionSubject.element("2"),
            mode="select",
        ),
        tools_panel=SimpleNamespace(mode_catalog=lambda: ()),
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )

    try:
        assert router.accept_current_visual_context_command("Это кнопка")

        assert bridge.visual_context_calls
        call = bridge.visual_context_calls[0]
        assert call["visual_ref"] == "selector-context://element/2"
        assert call["context"]["source"] == "visual_context_command"
        assert call["context"]["target_kind"] == "element"
        assert call["context"]["target_id"] == "2"
        assert call["summary"]["text"] == "Это кнопка"
        assert call["summary"]["selector_context_text"] == "форма; кнопка войти"
        assert call["summary"]["target"] == {"kind": "element", "id": "2"}
        assert call["summary"]["elements"][-1]["element_type"] == "button"
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_voice_text_command_uses_visual_context_when_enabled():
    bridge = _VisualContextEnabledBridge()
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(
            data_manager=SimpleNamespace(
                current_semantic_project_payload={
                    "gui_elements": [
                        {
                            "id": "2",
                            "element_type": "button",
                            "description_human": "кнопка войти",
                            "bounding_box": {
                                "x1": 10,
                                "y1": 20,
                                "width": 40,
                                "height": 12,
                            },
                        },
                    ],
                    "image_features": [],
                    "edges": [],
                }
            ),
            selection_subject=SelectionSubject.element("2"),
            mode="select",
        ),
        tools_panel=SimpleNamespace(mode_catalog=lambda: ()),
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )

    try:
        assert router.accept_voice_text_command("Это кнопка")

        assert bridge.visual_context_calls
        call = bridge.visual_context_calls[0]
        assert call["context"]["source"] == "voice_command"
        assert call["visual_ref"] == "selector-context://element/2"
        assert call["summary"]["text"] == "Это кнопка"
        assert call["summary"]["selector_context_text"] == "кнопка войти"
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_voice_text_command_uses_text_path_when_visual_context_disabled():
    bridge = _CapturingTextBridge()
    router = ScreenSelectorSemanticCommandRouter(
        main_window=SimpleNamespace(
            canvas_controller=SimpleNamespace(
                selection_subject=SelectionSubject.none(),
                mode="select",
            ),
            tools_panel=SimpleNamespace(mode_catalog=lambda: ()),
        ),
        bridge=bridge,
    )

    try:
        assert router.accept_voice_text_command("Сделай дочерним предыдущему")

        assert bridge.text_calls
        assert bridge.text_calls[0]["text"] == "Сделай дочерним предыдущему"
        assert bridge.text_calls[0]["context"]["source"] == "voice_command"
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


def test_router_applies_current_child_of_previous_intent():
    bridge = _FakeBridge()
    calls = []
    info_panel = SimpleNamespace(
        apply_hierarchy_to_previous_from_semantic_command=lambda *args, **kwargs: (
            calls.append((args, kwargs)) or True
        )
    )
    main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(
            elements_map={
                "1": ScreenElement(0, 0, 10, 10, id="1"),
                "2": ScreenElement(20, 0, 30, 10, id="2"),
            },
            features_map={},
            edges_map={},
            selection_subject=SelectionSubject.element("2"),
        ),
        info_panel_controller=info_panel,
        update_status_bar=lambda _message: None,
    )
    router = ScreenSelectorSemanticCommandRouter(
        main_window=main_window,
        bridge=bridge,
    )

    try:
        assert router.apply_intent(
            {
                "action": "create_hierarchy_to_previous",
                "target_kind": "element",
                "target_id": "2",
                "edge_type": "hierarchy",
                "source_text": "Сделай текущий выбранный элемент дочерним предыдущему",
                "confidence": 0.94,
            }
        )

        assert calls
        assert calls[0][0][:2] == ("2", "1")
    finally:
        router.deleteLater()
        bridge.deleteLater()
        _APP.processEvents()


@pytest.fixture
def reviewed_selector():
    calls = []
    window = _review_window(
        info_panel_controller=SimpleNamespace(
            apply_element_type_from_semantic_command=lambda *args, **kwargs: (
                calls.append((args, kwargs)) or True
            ),
        ),
        update_status_bar=lambda _message: None,
    )
    bridge = _FakeBridge()
    router = ScreenSelectorSemanticCommandRouter(main_window=window, bridge=bridge)
    yield window, router, calls
    router.deleteLater()
    bridge.deleteLater()
    window.project_undo_service.deleteLater()
    _APP.processEvents()


def _review_intent(**overrides):
    return {
        "action": "set_element_type", "target_kind": "element",
        "target_id": "12", "target_state": "container",
        "requires_review": True, **overrides,
    }


def test_review_freezes_target_and_isolates_all_public_payloads(reviewed_selector):
    window, router, calls = reviewed_selector
    payload = _review_intent(target_id="", slots={"type_id": "BUTTON", "extra": ["original"]})
    queued = []
    router.intent_review_queued.connect(queued.append)
    preview = router.preview_intent(payload)
    identity = preview["review_id"]
    assert preview["intent"]["target_id"] == "12"
    assert preview["validation"]["preview"]["slots"]["type_id"] == "BUTTON"

    for exposed in (payload, preview["intent"], queued[0]["intent"],
                    router.last_preview["intent"], router.pending_review_previews()[0]["intent"]):
        exposed["target_id"] = "13"
        exposed["slots"]["type_id"] = "ICON"
        exposed["slots"]["extra"].append("mutated")
    window.canvas_controller.selection_subject = SelectionSubject.element("13")

    assert router.confirm_review(identity)
    assert calls[0][0][:2] == ("12", "container")
    assert calls[0][1]["type_id"] == "BUTTON"
    receipt = router.review_history()[0]
    assert receipt["intent"]["slots"]["extra"] == ["original"]
    receipt["intent"]["slots"]["extra"].clear()
    assert router.review_history()[0]["intent"]["slots"]["extra"] == ["original"]


@pytest.mark.parametrize("change", [
    "project", "source_revision", "source_token", "deleted", "replaced", "geometry", "catalog",
])
def test_review_rejects_stale_live_preconditions(reviewed_selector, change):
    window, router, calls = reviewed_selector
    canvas = window.canvas_controller
    preview = router.preview_intent(_review_intent())
    if change == "project":
        window.project_undo_service.reset_for_document(1, initially_clean=True)
    elif change == "source_revision":
        canvas.source_revision += 1
    elif change == "source_token":
        canvas.source_token = "different-image"
    elif change == "deleted":
        del canvas.elements_map["12"]
    elif change == "replaced":
        from copy import deepcopy
        canvas.elements_map["12"] = deepcopy(canvas.elements_map["12"])
    elif change == "geometry":
        canvas.elements_map["12"].x2 += 10
    elif change == "catalog":
        window.active_markup_catalog_id = "invalid_catalog"

    assert not router.confirm_review(preview["review_id"])
    assert not calls
    receipt = router.review_history()[0]
    assert receipt["status"] == "stale"
    assert receipt["execution_attempted"] is False
    assert receipt["requires_new_preview"] is True
    assert receipt["preconditions"] == preview["preconditions"]
    assert not router.confirm_review(preview["review_id"])
    assert len(router.review_history()) == 1


def test_hierarchy_review_freezes_parent_and_rejects_changed_order(reviewed_selector):
    window, router, calls = reviewed_selector
    for identity, order in (("11", 10), ("12", 30), ("13", 50)):
        window.canvas_controller.elements_map[identity].properties["created_sequence"] = order
    window.info_panel_controller.apply_hierarchy_to_previous_from_semantic_command = (
        lambda *args, **kwargs: calls.append((args, kwargs)) or True
    )
    intent = _review_intent(action="create_hierarchy_to_previous", edge_type="hierarchy")
    first = router.preview_intent(intent)
    assert first["validation"]["preview"]["slots"]["parent_element_id"] == "11"
    assert router.confirm_review(first["review_id"])
    assert calls[0][0][:2] == ("12", "11")

    second = router.preview_intent(intent)
    # Change a third object so that the old child and parent themselves stay identical.
    window.canvas_controller.elements_map["13"].properties["created_sequence"] = 20
    assert not router.confirm_review(second["review_id"])
    assert len(calls) == 1


def test_area_review_captures_full_subject_set_and_never_rebinds_basket(reviewed_selector):
    window, router, calls = reviewed_selector
    canvas = window.canvas_controller
    canvas.features_map["f1"] = ImagePrimitiveFeature(kind=FeatureKind.PIXEL, id="f1", point=FeaturePoint(2, 3))
    subjects = [["11", "12"], ["f1"]]
    panel = window.info_panel_controller
    panel.semantic_selection_area_subjects = lambda: (tuple(subjects[0]), tuple(subjects[1]))
    panel.create_selection_area_from_semantic_subjects = lambda **kwargs: calls.append(kwargs) or True
    intent = _review_intent(action="request_selection_area_from_subjects", target_kind="canvas", target_id="")
    preview = router.preview_intent(intent)
    slots = preview["validation"]["preview"]["slots"]
    assert slots["element_ids"] == ["11", "12"]
    assert slots["feature_ids"] == ["f1"]
    subjects[0][:] = ["13"]
    assert not router.confirm_review(preview["review_id"])
    assert not calls

    current = router.preview_intent(intent)
    assert router.confirm_review(current["review_id"])
    assert calls[0]["element_ids"] == ("13",)
    assert calls[0]["feature_ids"] == ("f1",)


@pytest.mark.parametrize("raises", [False, True])
def test_failed_review_retains_receipt_and_prevents_recursive_or_repeated_apply(reviewed_selector, raises):
    window, router, calls = reviewed_selector
    first = router.preview_intent(_review_intent())
    second = router.preview_intent(_review_intent(target_id="13"))

    def failing_owner(*args, **kwargs):
        calls.append(args)
        window.canvas_controller.elements_map["12"].name = "partial owner mutation"
        assert not router.confirm_review(first["review_id"])
        assert not router.confirm_review(second["review_id"])
        if raises:
            raise RuntimeError("owner failed after mutation")
        return False

    window.info_panel_controller.apply_element_type_from_semantic_command = failing_owner
    assert not router.confirm_review(first["review_id"])
    assert len(calls) == 1
    receipt = router.review_history()[0]
    assert receipt["status"] == "failed"
    assert receipt["execution_attempted"] is True
    assert receipt["applied"] is False
    assert receipt["requires_new_preview"] is True
    assert receipt["intent"] == first["intent"]
    assert receipt["error"]
    assert router.pending_review_previews()[0]["review_id"] == second["review_id"]
    assert not router.confirm_review(first["review_id"])
    assert len(calls) == 1


def test_review_handler_replacement_requires_new_preview(reviewed_selector):
    _window, router, calls = reviewed_selector
    preview = router.preview_intent(_review_intent())
    router.action_registry.register("set_element_type", lambda *_: calls.append("replacement") or True, target_kind="element")
    assert not router.confirm_review(preview["review_id"])
    assert not calls
    assert router.review_history()[0]["status"] == "stale"


def test_confirmation_stays_bound_to_review_at_input_when_another_is_queued(reviewed_selector):
    from selection_semantics.intents import SemanticDecisionContext

    _window, router, calls = reviewed_selector
    first = router.preview_intent(_review_intent())
    captured = SemanticDecisionContext.from_context(router.build_context(source="voice_command"))
    second = router.preview_intent(_review_intent(target_id="13"))
    bridge = SemanticSelectionCommandBridge(llm_analyzer=SimpleNamespace())
    bridge.intent_detected.connect(router.apply_intent)
    try:
        # A late analyzer answer cannot select the newer review through its payload.
        bridge._emit_intent(SemanticIntent(
            action="confirm_pending_review", target_kind="canvas", target_id=second["review_id"],
            slots={"review_id": second["review_id"]},
        ), captured)
        assert calls[0][0][0] == "12"
        assert router.review_history()[0]["review_id"] == first["review_id"]
        assert router.pending_review_previews()[0]["review_id"] == second["review_id"]
        assert not router.apply_intent({"action": "confirm_pending_review"})
        assert len(calls) == 1
    finally:
        bridge.deleteLater()


def test_reviews_are_bounded_and_direct_apply_cannot_bypass_review(reviewed_selector):
    from selection_semantics.screen_selector_router import (
        SEMANTIC_PENDING_REVIEW_LIMIT, SEMANTIC_REVIEW_HISTORY_LIMIT,
    )

    _window, router, calls = reviewed_selector
    assert not router.apply_intent(_review_intent())
    assert router.pending_review_count() == 1
    assert not calls
    ids = {router.pending_review_previews()[0]["review_id"]}
    for _ in range(SEMANTIC_PENDING_REVIEW_LIMIT - 1):
        ids.add(router.preview_intent(_review_intent())["review_id"])
    blocked = router.preview_intent(_review_intent())
    assert blocked["validation"]["can_apply"] is False
    assert "review_id" not in blocked
    assert len(ids) == SEMANTIC_PENDING_REVIEW_LIMIT
    router.clear_pending_reviews()
    assert not router.pending_review_count()
    last = router.preview_intent(_review_intent())
    assert router.reject_review(last["review_id"])
    assert len(router.review_history()) == SEMANTIC_REVIEW_HISTORY_LIMIT
    assert router.review_history()[-1]["review_id"] == last["review_id"]


def test_worker_review_signal_is_delivered_on_router_gui_thread(reviewed_selector, qtbot):
    import threading
    from PySide6.QtCore import QThread

    _window, router, _calls = reviewed_selector
    capture = router.context_provider.capture_review_state
    threads = []

    def observe(bound):
        threads.append(QThread.currentThread())
        return capture(bound)

    router.context_provider.capture_review_state = observe
    worker = threading.Thread(target=lambda: router.bridge.intent_review_requested.emit(_review_intent()))
    with qtbot.waitSignal(router.intent_review_queued, timeout=2000):
        worker.start()
        worker.join(timeout=1)
    assert threads == [router.thread()]
