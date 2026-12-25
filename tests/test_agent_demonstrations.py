from types import SimpleNamespace

from ai_agent.adapters.demonstrations import (
    DEMONSTRATIONS_DESCRIBE_ACTION,
    DEMONSTRATIONS_LAUNCH_ACTION,
    DEMONSTRATIONS_LIST_ACTION,
    DemonstrationsAgentAdapter,
    demonstration_specs,
    launch_demonstration,
)
from ai_agent.contracts import ActionRequest, ActionRiskLevel, ActionStatus


class Playback:
    def __init__(self, *, busy=False, message=""):
        self.busy = busy
        self.message = message
        self.calls = []

    def start(self, ids, settings_manager):
        self.calls.append((tuple(ids), settings_manager))
        self.busy = True
        self.message = "Starting"


def _spec(kind):
    return next(item for item in demonstration_specs() if item.kind == kind)


def test_demonstration_specs_are_narrow_and_direct_launch_is_low_risk():
    specs = {item.kind: item for item in demonstration_specs()}
    assert set(specs) == {
        DEMONSTRATIONS_LIST_ACTION,
        DEMONSTRATIONS_DESCRIBE_ACTION,
        DEMONSTRATIONS_LAUNCH_ACTION,
    }
    assert specs[DEMONSTRATIONS_LIST_ACTION].risk_level is ActionRiskLevel.READ_ONLY
    assert specs[DEMONSTRATIONS_DESCRIBE_ACTION].risk_level is ActionRiskLevel.READ_ONLY
    launch = specs[DEMONSTRATIONS_LAUNCH_ACTION]
    assert launch.risk_level is ActionRiskLevel.LOW
    assert launch.can_apply_directly and not launch.permission_required
    assert launch.input_schema["additionalProperties"] is False


def test_list_and_describe_project_only_canonical_demo_metadata():
    adapter = DemonstrationsAgentAdapter(settings_manager=object())
    listed = adapter.apply(ActionRequest(kind=DEMONSTRATIONS_LIST_ACTION), _spec(DEMONSTRATIONS_LIST_ACTION))
    assert listed.status is ActionStatus.APPLIED
    first = listed.output_payload["demonstrations"][0]
    assert first["scenario_id"] == "demo.program-overview"
    assert set(first) == {"scenario_id", "title", "summary", "chapter"}
    described = adapter.apply(
        ActionRequest(kind=DEMONSTRATIONS_DESCRIBE_ACTION, input_payload={"scenario_id": first["scenario_id"]}),
        _spec(DEMONSTRATIONS_DESCRIBE_ACTION),
    )
    assert described.status is ActionStatus.APPLIED
    assert described.output_payload["link"] == "screph-demo:demo.program-overview"
    assert described.output_payload["description"] == first["summary"]


def test_describe_rejects_unknown_scenario_without_playback():
    adapter = DemonstrationsAgentAdapter(settings_manager=object())
    result = adapter.apply(
        ActionRequest(kind=DEMONSTRATIONS_DESCRIBE_ACTION, input_payload={"scenario_id": "demo.unknown"}),
        _spec(DEMONSTRATIONS_DESCRIBE_ACTION),
    )
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.demonstrations.unknown_scenario"


def test_launch_helper_starts_one_known_demo_and_does_not_expose_runtime_details(monkeypatch):
    monkeypatch.setattr("ai_agent.adapters.demonstrations._require_gui_thread", lambda: True)
    player = Playback()
    settings = object()
    receipt = launch_demonstration("demo.cv-methods", settings, playback_factory=lambda: player)
    assert player.calls == [(("demo.cv-methods",), settings)]
    assert receipt == {
        "scenario_id": "demo.cv-methods",
        "title": "Canny: чувствительность и актуальность маски",
        "link": "screph-demo:demo.cv-methods",
        "status": "started",
    }


def test_launch_rejects_unknown_or_busy_player_without_starting_process(monkeypatch):
    monkeypatch.setattr("ai_agent.adapters.demonstrations._require_gui_thread", lambda: True)
    busy = Playback(busy=True)
    try:
        launch_demonstration("demo.cv-methods", object(), playback_factory=lambda: busy)
    except RuntimeError as exc:
        assert "busy" in str(exc)
    else:
        raise AssertionError("busy playback must be rejected")
    assert busy.calls == []
    try:
        launch_demonstration("demo.unknown", object(), playback_factory=lambda: Playback())
    except ValueError as exc:
        assert "Unknown" in str(exc)
    else:
        raise AssertionError("unknown demonstration must be rejected")


def test_adapter_launch_previews_then_starts_and_reports_failure(monkeypatch):
    monkeypatch.setattr("ai_agent.adapters.demonstrations._require_gui_thread", lambda: True)
    player = Playback()
    adapter = DemonstrationsAgentAdapter(settings_manager="settings", playback_factory=lambda: player)
    request = ActionRequest(kind=DEMONSTRATIONS_LAUNCH_ACTION, input_payload={"scenario_id": "demo.cv-methods"})
    preview = adapter.preview(request, _spec(DEMONSTRATIONS_LAUNCH_ACTION))
    assert preview.status is ActionStatus.PREVIEW
    assert player.calls == []
    applied = adapter.apply(request, _spec(DEMONSTRATIONS_LAUNCH_ACTION))
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["status"] == "started"

    failed_player = SimpleNamespace(busy=False, message="assets unavailable", start=lambda *_: None)
    failed = DemonstrationsAgentAdapter(settings_manager=object(), playback_factory=lambda: failed_player).apply(
        request, _spec(DEMONSTRATIONS_LAUNCH_ACTION)
    )
    assert failed.status is ActionStatus.FAILED
    assert failed.error_code == "agent.demonstrations.launch_failed"
    assert "assets unavailable" in failed.message


def test_launch_requires_the_gui_thread(monkeypatch):
    monkeypatch.setattr("ai_agent.adapters.demonstrations._require_gui_thread", lambda: False)
    try:
        launch_demonstration("demo.cv-methods", object(), playback_factory=Playback)
    except RuntimeError as exc:
        assert str(exc)
    else:
        raise AssertionError("launch outside the GUI thread must be rejected")
