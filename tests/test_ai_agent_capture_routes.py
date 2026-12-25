from __future__ import annotations

import pytest

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionResult, ActionStatus


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {
            "ai_agent.enabled": True,
            **dict(values or {}),
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _PreviewOnlyCaptureAdapter:
    key = "capture"
    competence = "capture"

    def preview(self, request: ActionRequest, spec):
        payload = dict(request.input_payload or {})
        payload.setdefault("context_summary", {})
        return ActionResult(
            status=ActionStatus.PREVIEW,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Preview for {spec.kind}",
            preview_payload=payload,
        )

    def apply(self, request: ActionRequest, spec):
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Applied {spec.kind}",
            output_payload=dict(request.input_payload or {}),
        )

    def revert(self, revert_token, *, context=None):
        return ActionResult.not_implemented(
            kind=str(revert_token.get("kind") or "capture.revert"),
            competence=self.competence,
            adapter_key=self.key,
        )


def _runtime_with_capture_adapter() -> AIAgentRuntime:
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["capture"] = _PreviewOnlyCaptureAdapter()
    return runtime


def _capture_context() -> AgentContextSnapshot:
    return AgentContextSnapshot(source="capture", competence="capture")


@pytest.mark.parametrize("text, expected", [
    ("изменить FPS с 30 на 24", 24),
    ("Change FPS from 30 to 24", 24),
    ("change from 30 to 24 FPS", 24),
    ("change 30 FPS to 24 FPS", 24),
    ("FPS 30 -> 24", 24),
    ("камера 2: установи fps 24", 24),
    ("записывай 10 секунд при 24 fps", 24),
    ("set fps to 24", 24),
    ("установи fps=24", 24),
    ("set FPS to 24.", 24),
    ("записывай 24fps", 24),
])
def test_fps_route_uses_requested_target(text, expected):
    runtime = _runtime_with_capture_adapter()
    response = runtime.accept_user_task(text, source="capture", context=_capture_context())
    actions = [action for action in response.proposed_actions if action.kind == "capture.set_fps"]
    assert len(actions) == 1
    assert actions[0].input_payload == {"fps": expected}


@pytest.mark.parametrize("text", [
    "камера 2: установи fps 120", "fps -24", "fps 24.5", "29,97 fps",
    "выбери 24 fps или 30 fps", "fps 24 или 30", "24/30 fps",
    "установи fps с 30 на 120", "изменить FPS с 30 на 24.5",
    "камера 2 без указания fps", "24 плохихfps", "fps 24 и fps 30",
    "fps 24e2", "fps " + "9" * 5000,
])
def test_fps_route_does_not_guess_ambiguous_or_invalid_target(text):
    from ai_agent.intents.capture import _parse_capture_fps_target

    assert _parse_capture_fps_target(text) is None


def test_runtime_routes_capture_read_only_diagnostics():
    runtime = _runtime_with_capture_adapter()
    context = _capture_context()

    state = runtime.accept_user_task(
        "объясни текущее состояние захвата",
        source="capture",
        context=context,
    )
    export = runtime.accept_user_task(
        "объясни export options capture",
        source="capture",
        context=context,
    )
    stats = runtime.accept_user_task(
        "объясни statistics frame capture",
        source="capture",
        context=context,
    )
    automation_context = runtime.accept_user_task(
        "объясни automation context capture",
        source="capture",
        context=context,
    )
    action_cv_artifacts = runtime.accept_user_task(
        "объясни action cv artifacts",
        source="capture",
        context=context,
    )

    assert state.diagnostics["code"] == "agent.capture.explain_state"
    assert state.diagnostics["status"] == "preview"
    assert state.diagnostics["action_kind"] == "capture.explain_state"
    assert export.diagnostics["code"] == "agent.capture.explain_export_options"
    assert export.diagnostics["status"] == "preview"
    assert export.diagnostics["action_kind"] == "capture.explain_export_options"
    assert stats.diagnostics["code"] == "agent.capture.explain_frame_statistics"
    assert stats.diagnostics["status"] == "preview"
    assert stats.diagnostics["action_kind"] == "capture.explain_frame_statistics"
    assert automation_context.diagnostics["code"] == "agent.capture.explain_automation_context"
    assert automation_context.diagnostics["status"] == "preview"
    assert automation_context.diagnostics["action_kind"] == "capture.explain_automation_context"
    assert action_cv_artifacts.diagnostics["code"] == "agent.capture.explain_action_cv_artifacts"
    assert action_cv_artifacts.diagnostics["status"] == "preview"
    assert action_cv_artifacts.diagnostics["action_kind"] == "capture.explain_action_cv_artifacts"


def test_runtime_routes_capture_open_and_bridge_actions():
    runtime = _runtime_with_capture_adapter()
    context = _capture_context()

    preview = runtime.accept_user_task(
        "открой preview capture",
        source="capture",
        context=context,
    )
    source_manager = runtime.accept_user_task(
        "открой source manager capture",
        source="capture",
        context=context,
    )
    export_folder = runtime.accept_user_task(
        "открой папку экспорта capture",
        source="capture",
        context=context,
    )
    settings = runtime.accept_user_task(
        "открой настройки экспорта capture",
        source="capture",
        context=context,
    )
    send_to_cv = runtime.accept_user_task(
        "передай capture frames в cv",
        source="capture",
        context=context,
    )
    repair = runtime.accept_user_task(
        "почини source capture",
        source="capture",
        context=context,
    )

    assert preview.diagnostics["code"] == "agent.capture.open_preview_suggested"
    assert preview.proposed_actions[0].kind == "capture.open_preview"
    assert source_manager.diagnostics["code"] == "agent.capture.open_source_manager_suggested"
    assert source_manager.proposed_actions[0].kind == "capture.open_source_manager"
    assert export_folder.diagnostics["code"] == "agent.capture.open_export_folder_suggested"
    assert export_folder.proposed_actions[0].kind == "capture.open_export_folder"
    assert settings.diagnostics["code"] == "agent.capture.open_capture_settings_suggested"
    assert settings.proposed_actions[0].kind == "capture.open_capture_settings"
    assert settings.proposed_actions[0].input_payload == {"page": "export"}
    assert send_to_cv.diagnostics["code"] == "agent.capture.send_frames_to_cv_suggested"
    assert send_to_cv.proposed_actions[0].kind == "capture.send_frames_to_cv"
    assert repair.diagnostics["code"] == "agent.capture.repair_source_suggested"
    assert repair.proposed_actions[0].kind == "capture.repair_source"


def test_runtime_routes_capture_payload_parsing_actions(tmp_path):
    runtime = _runtime_with_capture_adapter()
    context = _capture_context()
    export_dir = tmp_path / "png_export"

    select_source = runtime.accept_user_task(
        'выбери draft source stream "https://example.test/live.m3u8" capture',
        source="capture",
        context=context,
    )
    export_png = runtime.accept_user_task(
        f'export png capture frames "{export_dir}"',
        source="capture",
        context=context,
    )
    fps = runtime.accept_user_task(
        "установи fps 12",
        source="capture",
        context=context,
    )
    selection = runtime.accept_user_task(
        "выдели интервал 9 10",
        source="capture",
        context=context,
    )

    assert select_source.diagnostics["code"] == "agent.capture.select_source_draft_suggested"
    select_action = select_source.proposed_actions[0]
    assert select_action.kind == "capture.select_source_draft"
    assert select_action.input_payload["source_type"] == "stream"
    assert select_action.input_payload["stream_url"] == "https://example.test/live.m3u8"

    assert export_png.diagnostics["code"] == "agent.capture.export_frames_png_suggested"
    export_action = export_png.proposed_actions[0]
    assert export_action.kind == "capture.export_frames_png"
    assert export_action.input_payload["directory"] == str(export_dir)

    assert fps.diagnostics["code"] == "agent.capture.set_fps_suggested"
    fps_action = fps.proposed_actions[0]
    assert fps_action.kind == "capture.set_fps"
    assert fps_action.input_payload == {"fps": 12}

    assert selection.diagnostics["code"] == "agent.capture.timeline_selection_suggested"
    selection_action = selection.proposed_actions[0]
    assert selection_action.kind == "capture.create_timeline_selection"
    assert selection_action.input_payload["start_frame"] == 9
    assert selection_action.input_payload["end_frame"] == 10


@pytest.mark.parametrize(
    "text",
    (
        "переключи хранение кадров capture на диск",
        "switch capture frame storage to RAM",
    ),
)
def test_runtime_does_not_offer_capture_storage_mode(text):
    runtime = _runtime_with_capture_adapter()
    response = runtime.accept_user_task(
        text,
        source="capture",
        context=_capture_context(),
    )

    assert all(
        action.kind != "capture.switch_capture_mode"
        for action in response.proposed_actions
    )
