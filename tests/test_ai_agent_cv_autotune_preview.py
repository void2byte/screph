from __future__ import annotations

from types import SimpleNamespace

import pytest

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.permissions import AgentPolicy
from ai_agent.runtime import AIAgentRuntime
from screen_selector.cv.auto_tune.preview import (
    AutoTunePreviewError,
    AutoTunePreviewRequest,
    preview_auto_tune,
)


class _Editor:
    def __init__(self) -> None:
        self.applied = []

    def get_params(self):
        return {"threshold1": 10, "threshold2": 30}

    def get_mode(self):
        return "Edges"

    def apply_external_params(self, params):
        self.applied.append(dict(params))

    def set_mode(self, mode):
        raise AssertionError("AutoTune preview must not change the editor mode")

    def reset_to_defaults(self):
        raise AssertionError("AutoTune preview must not reset editor parameters")


class _Tuner:
    def __init__(self) -> None:
        self.calls = []

    def is_supported(self, mode):
        return mode == "Edges"

    def suggest_params(
        self,
        image,
        algorithm,
        current_params=None,
        request_image=None,
        user_goal=None,
    ):
        self.calls.append(
            {
                "image": image,
                "algorithm": algorithm,
                "current_params": dict(current_params or {}),
                "request_image": request_image,
                "user_goal": user_goal,
            }
        )
        return SimpleNamespace(
            params={"threshold2": 90},
            confidence=0.73,
            explanation="raise upper threshold",
            warnings=["heuristic"],
        )

    def suggest_algorithm_with_params(
        self,
        image,
        user_goal=None,
        request_image=None,
    ):
        self.calls.append(
            {
                "image": image,
                "algorithm": "<delegate>",
                "request_image": request_image,
                "user_goal": user_goal,
            }
        )
        return (
            SimpleNamespace(
                algorithm="TextOCR",
                confidence=0.82,
                reasoning="text-like region",
                alternatives=[{"algorithm": "Edges", "confidence": 0.31}],
                warnings=["delegate warning"],
            ),
            SimpleNamespace(
                params={"threshold": 127},
                confidence=0.78,
                explanation="use OCR threshold",
                warnings=["params warning"],
            ),
        )


class _Panel:
    def __init__(self) -> None:
        self.method_params_editor = _Editor()
        self.auto_tuner = _Tuner()
        self.apply_calls = 0

    def apply(self):
        self.apply_calls += 1


from tests.settings_test_double import MutableSettingsTestDouble

class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None) -> None:
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


@pytest.fixture
def auto_tune_preview_deps(monkeypatch):
    image = SimpleNamespace(shape=(4, 5, 3))

    def fake_prepare(panel):
        return image, image, None

    def fake_get_tuner(panel):
        return panel.auto_tuner

    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.preview._prepare_tuning_images",
        fake_prepare,
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.preview._get_auto_tuner",
        fake_get_tuner,
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.preview._resolve_mode",
        lambda _panel, requested: requested or "Edges",
    )
    return image


def test_cv_owned_auto_tune_preview_is_read_only(auto_tune_preview_deps):
    panel = _Panel()

    result = preview_auto_tune(panel, AutoTunePreviewRequest(mode="Edges"))

    assert result.mode == "Edges"
    assert result.params == {"threshold2": 90}
    assert result.before_params == {"threshold1": 10, "threshold2": 30}
    assert result.after_params == {"threshold1": 10, "threshold2": 90}
    assert result.changed_keys == ("threshold2",)
    assert result.confidence == 0.73
    assert panel.method_params_editor.applied == []


def test_cv_owned_auto_tune_delegate_preview_is_read_only(auto_tune_preview_deps):
    panel = _Panel()

    result = preview_auto_tune(
        panel,
        AutoTunePreviewRequest(
            mode="Edges",
            user_goal="read text",
            delegate_algorithm=True,
        ),
    )

    assert result.mode == "Edges"
    assert result.suggested_mode == "TextOCR"
    assert result.params == {"threshold": 127}
    assert result.before_params == {"threshold1": 10, "threshold2": 30}
    assert result.after_params == {"threshold": 127}
    assert result.changed_keys == ("threshold",)
    assert result.confidence == 0.82
    assert "delegate warning" in result.warnings
    assert "params warning" in result.warnings
    assert result.image_context["delegate_algorithm"] is True
    assert panel.method_params_editor.applied == []
    assert panel.apply_calls == 0
    assert panel.auto_tuner.calls[0]["algorithm"] == "<delegate>"
    assert panel.auto_tuner.calls[0]["user_goal"] == "read text"


def test_cv_owned_auto_tune_preview_blocks_missing_image(monkeypatch):
    panel = _Panel()
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.preview._prepare_tuning_images",
        lambda _panel: (None, None, None),
    )
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.preview._resolve_mode",
        lambda _panel, requested: requested or "Edges",
    )

    with pytest.raises(AutoTunePreviewError) as exc:
        preview_auto_tune(panel, AutoTunePreviewRequest(mode="Edges"))

    assert exc.value.code == "agent.cv.auto_tune_no_image"


def test_ai_agent_cv_preview_auto_tune_action(auto_tune_preview_deps):
    panel = _Panel()
    router = AgentActionRouter(
        registry=build_default_action_registry(),
        adapters={"cv": CVAgentAdapter(panel)},
        policy=AgentPolicy(),
    )

    result = router.preview(ActionRequest(kind="cv.preview_auto_tune"))

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is False
    assert result.preview_payload["mode"] == "Edges"
    assert result.preview_payload["params"] == {"threshold2": 90}
    assert result.preview_payload["context_summary"]["changed_keys"] == ["threshold2"]


def test_runtime_routes_cv_preview_auto_tune_without_llm(auto_tune_preview_deps):
    panel = _Panel()
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", panel)

    response = runtime.accept_user_task(
        'preview cv autotune goal="make edges cleaner"',
        source="cv",
    )

    assert response.diagnostics["code"] == "agent.cv.preview_auto_tune"
    assert response.diagnostics["status"] == "preview"
    assert "CV AutoTune preview" in response.answer
    assert "threshold2" in response.answer
    assert panel.method_params_editor.applied == []
    assert panel.apply_calls == 0


def test_voice_delegated_cv_tune_method_routes_to_auto_tune_preview(
    auto_tune_preview_deps,
):
    panel = _Panel()
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", panel)
    context = AgentContextSnapshot(
        source="voice",
        competence="voice",
        metadata={
            "target_competence": "cv",
            "target_source": "cv",
        },
    )

    response = runtime.accept_user_task(
        "подбери параметры CV",
        source="voice",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.preview_auto_tune"
    assert response.diagnostics["source"] == "cv"
    assert response.diagnostics["status"] == "preview"
    semantic = response.diagnostics["semantic_intent"]
    assert semantic["raw_text"] == "подбери параметры CV"
    assert semantic["target_feature"] == "cv"
    assert semantic["candidate_action_kind"] == "cv.preview_auto_tune"
    assert semantic["requires_confirmation"] is False
    assert "CV AutoTune preview" in response.answer
    assert panel.method_params_editor.applied == []
    assert panel.apply_calls == 0


def test_runtime_routes_cv_apply_auto_tune_to_confirmed_param_patch(
    auto_tune_preview_deps,
):
    panel = _Panel()
    panel.settings_manager = _SettingsManager({"ai_agent.enabled": True})
    runtime = AIAgentRuntime(settings_manager=panel.settings_manager)
    runtime.attach("cv", panel)

    response = runtime.accept_user_task(
        'apply cv autotune goal="make edges cleaner"',
        source="cv",
    )

    assert response.diagnostics["code"] == "agent.cv.auto_tune_apply_suggested"
    assert response.diagnostics["status"] == "preview"
    assert response.diagnostics["action_kind"] == "cv.apply_param_patch"
    assert response.diagnostics["auto_tune_preview"]["changed_keys"] == ["threshold2"]
    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    assert action.kind == "cv.apply_param_patch"
    assert action.input_payload["patch"] == {"threshold2": 90}
    assert action.input_payload["mode"] == "Edges"
    assert action.permission_required is True
    assert panel.method_params_editor.applied == []
    assert panel.apply_calls == 0


def test_runtime_routes_cv_delegate_auto_tune_preview_without_llm(
    auto_tune_preview_deps,
):
    panel = _Panel()
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", panel)

    response = runtime.accept_user_task(
        'preview cv autotune delegate goal="read text"',
        source="cv",
    )

    assert response.diagnostics["code"] == "agent.cv.preview_auto_tune"
    assert response.diagnostics["status"] == "preview"
    assert "TextOCR" in response.answer
    assert panel.method_params_editor.applied == []
    assert panel.apply_calls == 0
