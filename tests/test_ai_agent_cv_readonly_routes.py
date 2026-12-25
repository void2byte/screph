from __future__ import annotations

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionResult, ActionStatus


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _PreviewOnlyCvReadonlyAdapter:
    key = "cv"
    competence = "cv"

    def preview(self, request: ActionRequest, spec):
        payload: dict[str, object] = {}
        if spec.kind == "cv.explain_method":
            payload = {
                "method_summary": {
                    "method": "Edges",
                    "ui_mode": "pipeline_graph",
                    "mode": "Edges",
                    "params_count": 2,
                }
            }
        elif spec.kind == "cv.explain_pipeline":
            payload = {
                "pipeline_summary": {
                    "runtime_mode": "pipeline_graph",
                    "linear_steps": 2,
                    "enabled_linear_steps": 1,
                    "graph_nodes": 2,
                    "graph_edges": 1,
                }
            }
        elif spec.kind == "cv.validate_pipeline":
            payload = {
                "pipeline_validation": {
                    "status": "invalid",
                    "steps_enabled": 1,
                    "steps_total": 2,
                    "invalid_steps": 1,
                    "warning_steps": 0,
                    "errors": ["step_2 invalid"],
                    "warnings": [],
                }
            }
        elif spec.kind == "cv.explain_graph_validation":
            payload = {
                "graph_validation": {
                    "compatible": False,
                    "finding_counts": {"blocker": 1, "warning": 0, "note": 0},
                    "findings": [{"message": "Disconnected output node"}],
                }
            }
        elif spec.kind == "cv.summarize_runtime_trace":
            payload = {
                "runtime_trace_summary": {
                    "runtime_kind": "linear_pipeline",
                    "trace_len": 2,
                    "warning_steps": 1,
                    "issue_steps": 0,
                    "total_ms": 11.75,
                    "last_steps": [
                        {"title": "Canny", "status": "ok"},
                        {"title": "Contours", "status": "ok"},
                    ],
                }
            }
        elif spec.kind == "cv.explain_node_payload":
            payload = {"payload_text": "Payload details\n- blurred 100x50"}
        elif spec.kind == "cv.explain_edge_payload":
            payload = {"payload_text": "Connection: Source:image -> Blur:image\n- input image"}
        elif spec.kind == "cv.explain_result_artifacts":
            payload = {
                "outputs": {
                    "has_mask": True,
                    "contours_count": 2,
                    "detections_count": 1,
                    "text_length": 0,
                },
                "context_summary": {
                    "metrics_count": 2,
                    "runtime_artifact_count": 1,
                },
                "runtime_artifacts": [
                    {"key": "method_flow_edge_payloads"},
                ],
            }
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
            output_payload={},
        )

    def revert(self, revert_token, *, context=None):
        return ActionResult.not_implemented(
            kind=str(revert_token.get("kind") or "cv.revert"),
            competence=self.competence,
            adapter_key=self.key,
        )


def _runtime_with_cv_adapter() -> AIAgentRuntime:
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["cv"] = _PreviewOnlyCvReadonlyAdapter()
    return runtime


def _cv_context() -> AgentContextSnapshot:
    return AgentContextSnapshot(source="cv", competence="cv")


def test_runtime_routes_cv_explain_method_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "объясни текущий cv метод",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.explain_method"
    assert response.diagnostics["status"] == "preview"
    assert "Текущий CV метод" in response.answer
    assert "Edges" in response.answer


def test_runtime_routes_cv_explain_pipeline_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "объясни текущий cv pipeline",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.explain_pipeline"
    assert response.diagnostics["status"] == "preview"
    assert "Текущий CV pipeline" in response.answer
    assert "pipeline_graph" in response.answer


def test_runtime_routes_cv_validate_pipeline_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "проверь текущий cv pipeline",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.validate_pipeline"
    assert response.diagnostics["status"] == "preview"
    assert "Проверка CV pipeline" in response.answer
    assert "invalid" in response.answer


def test_runtime_routes_cv_explain_graph_validation_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "проверь текущий cv graph",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.explain_graph_validation"
    assert response.diagnostics["status"] == "preview"
    assert "Проверка CV graph" in response.answer
    assert "false" in response.answer


def test_runtime_routes_cv_runtime_trace_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "покажи cv execution trace summary",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.summarize_runtime_trace"
    assert response.diagnostics["status"] == "preview"
    assert "Сводка трассы выполнения CV" in response.answer
    assert "linear_pipeline" in response.answer


def test_runtime_routes_cv_node_payload_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "explain cv runtime node payload node_blur",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.explain_node_payload"
    assert response.diagnostics["status"] == "preview"
    assert "Payload details" in response.answer
    assert "blurred 100x50" in response.answer


def test_runtime_routes_cv_edge_payload_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "explain cv runtime edge payload edge_source_blur",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.explain_edge_payload"
    assert response.diagnostics["status"] == "preview"
    assert "Connection: Source:image -> Blur:image" in response.answer
    assert "input image" in response.answer


def test_runtime_routes_cv_result_artifacts_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "show cv result artifacts",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.explain_result_artifacts"
    assert response.diagnostics["status"] == "preview"
    assert "CV result artifacts:" in response.answer
    assert "method_flow_edge_payloads" in response.answer
