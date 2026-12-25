from __future__ import annotations

from ai_agent.action_registry import build_default_action_registry
from ai_agent.event_normalizer import normalize_event
from ai_agent.hints import build_event_hint_response, build_hint_candidate
from ai_agent.permissions import AgentPolicy


def _build_response(kind: str):
    event = normalize_event(
        kind,
        "cv",
        {"status": "ok"},
        subject="cv_panel:main",
        event_id=f"evt_{kind.rsplit('.', 1)[-1]}",
    )
    response = build_event_hint_response(
        event,
        registry=build_default_action_registry(),
        policy=AgentPolicy(),
        proactive_enabled=True,
    )
    return event, response


def test_cv_run_events_propose_result_artifact_explanation():
    for kind, priority in (
        ("agent.cv.run_failed", 85),
        ("agent.cv.run_finished", 45),
    ):
        _event, response = _build_response(kind)

        assert response.diagnostics["code"] == "agent.hint_ready"
        assert response.diagnostics["category"] == "cv"
        assert response.diagnostics["priority"] == priority
        assert len(response.proposed_actions) == 1
        assert response.proposed_actions[0].kind == "cv.explain_result_artifacts"
        assert response.proposed_actions[0].permission_required is False


def test_ground_robotics_run_events_report_deferred_mode_without_action():
    registry = build_default_action_registry()
    policy = AgentPolicy()
    for kind, priority in (
        ("agent.cv.run_failed", 90),
        ("agent.cv.run_finished", 55),
    ):
        event = normalize_event(
            kind,
            "cv",
            {
                "cv_mode": "ground_robotics",
                "summary": {"runtime_state": "needs_review"},
            },
            subject="cv_panel:main",
            event_id=f"evt_ground_{kind.rsplit('.', 1)[-1]}",
        )

        response = build_event_hint_response(
            event,
            registry=registry,
            policy=policy,
            proactive_enabled=True,
        )

        assert response.diagnostics["code"] == "agent.hint_mode_deferred"
        assert response.diagnostics["cv_mode"] == "ground_robotics"
        assert response.diagnostics["priority"] == priority
        assert response.diagnostics["mode_profile"]["workflow_ready"] is False
        assert response.diagnostics["mode_profile"]["blocked_reason"] == (
            "ground_robotics_mode_deferred"
        )
        assert response.proposed_actions == ()
        assert "mode is deferred" in response.answer


def test_cv_change_events_propose_existing_read_only_actions():
    expected = {
        "agent.cv.method_params_changed": ("cv.explain_current_state", 40),
        "agent.cv.linear_pipeline_changed": ("cv.validate_pipeline", 55),
        "agent.cv.method_flow_changed": ("cv.explain_graph_validation", 60),
    }

    for kind, (action_kind, priority) in expected.items():
        _event, response = _build_response(kind)

        assert response.diagnostics["code"] == "agent.hint_ready"
        assert response.diagnostics["category"] == "cv"
        assert response.diagnostics["priority"] == priority
        assert len(response.proposed_actions) == 1
        assert response.proposed_actions[0].kind == action_kind
        assert response.proposed_actions[0].competence == "cv"
        assert response.proposed_actions[0].permission_required is False


def test_cv_mode_changed_proposes_mode_specific_context_action():
    expected = {
        "general": "cv.general.explain_context",
        "gui_automation": "cv.gui_automation.explain_context",
        "uav": "cv.uav.explain_context",
        "industrial": "cv.industrial.explain_context",
    }
    registry = build_default_action_registry()
    policy = AgentPolicy()

    for cv_mode, action_kind in expected.items():
        event = normalize_event(
            "agent.cv.mode_changed",
            "cv",
            {"cv_mode": cv_mode},
            subject="cv_panel:main",
            event_id=f"evt_mode_{cv_mode}",
        )

        response = build_event_hint_response(
            event,
            registry=registry,
            policy=policy,
            proactive_enabled=True,
        )

        assert response.diagnostics["code"] == "agent.hint_ready"
        assert response.diagnostics["cv_mode"] == cv_mode
        assert response.diagnostics["category"] == "cv"
        assert len(response.proposed_actions) == 1
        assert response.proposed_actions[0].kind == action_kind
        assert response.proposed_actions[0].permission_required is False
        assert response.diagnostics["mode_profile"]["mode"] == cv_mode
        if cv_mode == "industrial":
            assert response.diagnostics["mode_profile"]["maturity"] == "foundation"
            assert response.diagnostics["mode_profile"]["workflow_ready"] is False
            assert response.diagnostics["mode_profile"]["blocked_reason"] == (
                "industrial_core_workflow_not_ready"
            )
            assert "full_workflow=false" in response.answer


def test_cv_mode_changed_ground_robotics_reports_deferred_mode_without_action():
    event = normalize_event(
        "agent.cv.mode_changed",
        "cv",
        {"cv_mode": "ground_robotics"},
        subject="cv_panel:main",
        event_id="evt_mode_ground_robotics",
    )

    response = build_event_hint_response(
        event,
        registry=build_default_action_registry(),
        policy=AgentPolicy(),
        proactive_enabled=True,
    )

    assert response.diagnostics["code"] == "agent.hint_no_mode_action"
    assert response.diagnostics["cv_mode"] == "ground_robotics"
    assert response.proposed_actions == ()
    assert response.diagnostics["mode_profile"]["workflow_ready"] is False
    assert response.diagnostics["mode_profile"]["blocked_reason"] == (
        "ground_robotics_mode_deferred"
    )
    assert "full_workflow=false" in response.answer


def test_cv_mode_changed_unknown_mode_does_not_fallback_to_generic_action():
    event = normalize_event(
        "agent.cv.mode_changed",
        "cv",
        {"cv_mode": "unknown_mode"},
        subject="cv_panel:main",
        event_id="evt_mode_unknown",
    )

    response = build_event_hint_response(
        event,
        registry=build_default_action_registry(),
        policy=AgentPolicy(),
        proactive_enabled=True,
    )

    assert response.diagnostics["code"] == "agent.hint_no_mode_action"
    assert response.diagnostics["cv_mode"] == "unknown_mode"
    assert response.proposed_actions == ()


def test_cv_hint_candidate_uses_stable_group_key_for_same_cv_event_shape():
    first_event = normalize_event(
        "agent.cv.linear_pipeline_changed",
        "cv",
        {"step_count": 2},
        subject="cv_panel:main",
        event_id="evt_linear_first",
    )
    second_event = normalize_event(
        "agent.cv.linear_pipeline_changed",
        "cv",
        {"step_count": 3},
        subject="cv_panel:main",
        event_id="evt_linear_second",
    )
    registry = build_default_action_registry()
    policy = AgentPolicy()
    first_response = build_event_hint_response(
        first_event,
        registry=registry,
        policy=policy,
        proactive_enabled=True,
    )
    second_response = build_event_hint_response(
        second_event,
        registry=registry,
        policy=policy,
        proactive_enabled=True,
    )

    first_hint = build_hint_candidate(first_event, first_response)
    second_hint = build_hint_candidate(second_event, second_response)

    assert first_hint is not None
    assert second_hint is not None
    assert first_hint.category == "cv"
    assert first_hint.priority == 55
    assert first_hint.group_key == second_hint.group_key
