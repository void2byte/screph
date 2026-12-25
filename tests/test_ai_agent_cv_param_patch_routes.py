from __future__ import annotations

from types import SimpleNamespace
from dataclasses import replace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus


from tests.settings_test_double import MutableSettingsTestDouble

class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None) -> None:
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _MethodParamsEditor:
    def __init__(self, mode: str = "Edges", params=None) -> None:
        self._mode = mode
        self._params = dict(params or {})
        self.applied_patches = []
        self.set_mode_calls = []
        self.reset_calls = 0

    def get_mode(self):
        return self._mode

    def get_params(self):
        return dict(self._params)

    def set_mode(self, mode):
        self.set_mode_calls.append(str(mode or ""))
        self._mode = str(mode or "")

    def reset_to_defaults(self):
        self.reset_calls += 1
        self._params = {}

    def apply_external_params(self, params):
        normalized = dict(params or {})
        self.applied_patches.append(normalized)
        self._params.update(normalized)


def _cv_panel():
    return SimpleNamespace(
        settings_manager=_SettingsManager(),
        method_params_editor=_MethodParamsEditor(
            "Edges",
            {"threshold1": 10, "threshold2": 120},
        )
    )


def _runtime_with_cv_panel() -> tuple[AIAgentRuntime, object]:
    panel = _cv_panel()
    runtime = AIAgentRuntime(settings_manager=_SettingsManager({"ai_agent.enabled": True}))
    runtime.attach("cv", panel)
    return runtime, panel


def _cv_context() -> AgentContextSnapshot:
    return AgentContextSnapshot(source="cv", competence="cv")


def test_cv_adapter_previews_param_patch_for_current_mode():
    runtime, _panel = _runtime_with_cv_panel()

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.apply_param_patch",
            input_payload={"patch": {"threshold1": 40}},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    assert result.preview_payload["adapter_key"] == "cv"
    assert result.preview_payload["before_params"]["threshold1"] == 10
    assert result.preview_payload["after_params"]["threshold1"] == 40
    assert result.preview_payload["changed_keys"] == ["threshold1"]


def test_cv_adapter_applies_param_patch_and_reverts():
    runtime, panel = _runtime_with_cv_panel()

    request = ActionRequest(
            kind="cv.apply_param_patch",
            input_payload={"patch": {"threshold1": 40}},
    )
    preview = runtime.preview_action(request)
    result = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))

    assert result.status is ActionStatus.APPLIED
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    token = dict(result.output_payload["revert_token"])
    reverted = runtime.revert_action(token)
    assert reverted.status is ActionStatus.APPLIED
    assert panel.method_params_editor.get_params()["threshold1"] == 10
    assert panel.method_params_editor.reset_calls == 1


def test_cv_adapter_blocks_cross_mode_for_current_method_action():
    runtime, _panel = _runtime_with_cv_panel()

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.apply_param_patch",
            input_payload={"mode": "Contours", "patch": {"threshold1": 40}},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.cross_mode_patch_not_supported"


def test_cv_adapter_applies_cross_mode_param_patch_and_reverts():
    runtime, panel = _runtime_with_cv_panel()

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.apply_cross_mode_param_patch",
            input_payload={"mode": "Contours", "patch": {"threshold1": 127}},
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["mode_before"] == "Edges"
    assert preview.preview_payload["mode_after"] == "Contours"
    assert preview.preview_payload["after_params"]["threshold1"] == 127
    assert panel.method_params_editor.get_mode() == "Edges"

    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.apply_cross_mode_param_patch",
            input_payload={"mode": "Contours", "patch": {"threshold1": 127}},
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert applied.status is ActionStatus.APPLIED
    assert panel.method_params_editor.get_mode() == "Contours"
    assert panel.method_params_editor.get_params()["threshold1"] == 127
    assert panel.method_params_editor.set_mode_calls[-1] == "Contours"
    token = dict(applied.output_payload["revert_token"])
    assert token["kind"] == "cv.apply_cross_mode_param_patch"

    reverted = runtime.revert_action(token)

    assert reverted.status is ActionStatus.APPLIED
    assert panel.method_params_editor.get_mode() == "Edges"
    assert panel.method_params_editor.get_params()["threshold1"] == 10
    assert panel.method_params_editor.reset_calls == 2


def test_runtime_routes_cv_apply_param_patch_returns_proposed_action():
    runtime, _panel = _runtime_with_cv_panel()
    context = _cv_context()

    response = runtime.accept_user_task(
        "apply cv param patch threshold1=40 threshold2=90",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.apply_param_patch_suggested"
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    assert action.kind == "cv.apply_param_patch"
    assert action.input_payload["patch"]["threshold1"] == 40
    assert action.input_payload["patch"]["threshold2"] == 90


def test_runtime_routes_cv_cross_mode_param_patch_returns_proposed_action():
    runtime, panel = _runtime_with_cv_panel()
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv params mode=Contours threshold1=127",
        source="cv",
        context=context,
    )

    assert (
        response.diagnostics["code"]
        == "agent.cv.apply_cross_mode_param_patch_suggested"
    )
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    assert action.kind == "cv.apply_cross_mode_param_patch"
    assert action.input_payload == {
        "mode": "Contours",
        "patch": {"threshold1": 127},
    }
    assert panel.method_params_editor.get_mode() == "Edges"


def test_runtime_returns_explicit_error_when_cv_patch_is_not_parseable():
    runtime, _panel = _runtime_with_cv_panel()
    context = _cv_context()

    response = runtime.accept_user_task(
        "apply cv param patch",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.apply_param_patch_parse_failed"
    assert response.diagnostics["status"] == "failed"
