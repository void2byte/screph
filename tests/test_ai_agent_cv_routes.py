from __future__ import annotations

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionResult, ActionStatus


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _PreviewOnlyCvAdapter:
    key = "cv"
    competence = "cv"

    def preview(self, request: ActionRequest, spec):
        payload = dict(request.input_payload or {})
        if spec.kind == "cv.list_snippets":
            payload.update(
                {
                    "context_summary": {"matched_count": 1, "total_count": 3},
                    "snippets": [
                        {
                            "snippet_id": "ocr_text_pipeline",
                            "title": "OCR Text Pipeline",
                            "category": "ocr",
                            "output_kind": "text",
                        }
                    ],
                }
            )
        elif spec.kind == "cv.suggest_method":
            payload.update(
                {
                    "context_summary": {"returned_count": 1, "candidate_count": 4},
                    "suggestions": [
                        {
                            "step_type": "text_ocr",
                            "display_name": "Text OCR",
                            "score": 91,
                            "output_kinds": ["text"],
                        }
                    ],
                }
            )
        elif spec.kind == "cv.compare_methods":
            payload.update(
                {
                    "context_summary": {
                        "resolved_count": 2,
                        "shared_output_kinds": ["mask"],
                    },
                    "methods": [
                        {
                            "step_type": "canny",
                            "family": "image_to_mask",
                            "input_kinds": ["image"],
                            "output_kinds": ["mask"],
                        },
                        {
                            "step_type": "adaptive_threshold",
                            "family": "image_to_mask",
                            "input_kinds": ["image"],
                            "output_kinds": ["mask"],
                        },
                    ],
                }
            )
        else:
            payload.setdefault("context_summary", {})
        return ActionResult(
            status=ActionStatus.PREVIEW,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Preview for {spec.kind}",
            preview_payload=payload,
            requires_confirmation=spec.kind
            in {
                "cv.export_repro_bundle",
                "cv.create_pipeline_draft",
                "cv.patch_pipeline_spec",
                "cv.repair_graph",
                "cv.create_graph_draft",
                "cv.patch_graph_spec",
                "cv.insert_snippet",
            },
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
            kind=str(revert_token.get("kind") or "cv.revert"),
            competence=self.competence,
            adapter_key=self.key,
        )


def _runtime_with_cv_adapter() -> AIAgentRuntime:
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["cv"] = _PreviewOnlyCvAdapter()
    return runtime


def _cv_context() -> AgentContextSnapshot:
    return AgentContextSnapshot(source="cv", competence="cv")


def test_runtime_routes_cv_export_repro_bundle_to_proposed_action(tmp_path):
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        f'export cv repro bundle "{tmp_path}"',
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.export_repro_bundle_suggested"
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    assert action.kind == "cv.export_repro_bundle"
    assert action.input_payload == {"export_root": str(tmp_path)}


def test_runtime_routes_cv_create_pipeline_and_patch_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    draft = runtime.accept_user_task(
        "create cv pipeline draft canny -> contours",
        source="cv",
        context=context,
    )
    patch = runtime.accept_user_task(
        "patch cv pipeline append text_ocr",
        source="cv",
        context=context,
    )

    assert draft.diagnostics["code"] == "agent.cv.create_pipeline_draft_suggested"
    assert draft.proposed_actions[0].kind == "cv.create_pipeline_draft"
    assert draft.proposed_actions[0].input_payload["steps"] == ["canny", "contours"]
    assert patch.diagnostics["code"] == "agent.cv.patch_pipeline_spec_suggested"
    assert patch.proposed_actions[0].kind == "cv.patch_pipeline_spec"
    assert patch.proposed_actions[0].input_payload["operations"][0]["op"] == "append"
    assert patch.proposed_actions[0].input_payload["operations"][0]["steps"] == ["text_ocr"]


def test_runtime_routes_cv_graph_draft_and_patch_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    draft = runtime.accept_user_task(
        "create cv graph draft source_image -> canny -> result_output",
        source="cv",
        context=context,
    )
    patch = runtime.accept_user_task(
        "patch cv graph add canny",
        source="cv",
        context=context,
    )
    repair = runtime.accept_user_task(
        "repair cv graph",
        source="cv",
        context=context,
    )

    assert draft.diagnostics["code"] == "agent.cv.create_graph_draft_suggested"
    assert draft.proposed_actions[0].kind == "cv.create_graph_draft"
    assert draft.proposed_actions[0].input_payload["nodes"] == [
        "source_image",
        "canny",
        "result_output",
    ]
    assert patch.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert patch.proposed_actions[0].kind == "cv.patch_graph_spec"
    assert patch.proposed_actions[0].input_payload["operations"][0]["op"] == "add_node"
    assert patch.proposed_actions[0].input_payload["operations"][0]["node_type"] == "canny"
    assert repair.diagnostics["code"] == "agent.cv.repair_graph_suggested"
    assert repair.proposed_actions[0].kind == "cv.repair_graph"


def test_runtime_routes_cv_insert_snippet_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "insert cv snippet preprocess_stable_contours",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.insert_snippet_suggested"
    assert response.proposed_actions[0].kind == "cv.insert_snippet"
    assert response.proposed_actions[0].input_payload == {
        "snippet_id": "preprocess_stable_contours"
    }


def test_runtime_routes_cv_list_snippets_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "show cv snippets query=ocr",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.list_snippets"
    assert response.diagnostics["status"] == "preview"
    assert "Processing graph snippets:" in response.answer
    assert "ocr" in response.answer.lower()


def test_runtime_routes_cv_suggest_method_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "suggest cv method for text",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.suggest_method"
    assert response.diagnostics["status"] == "preview"
    assert "CV method suggestions:" in response.answer
    assert "text_ocr" in response.answer.lower()


def test_runtime_routes_cv_compare_methods_without_llm():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "compare cv methods canny vs adaptive_threshold",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.compare_methods"
    assert response.diagnostics["status"] == "preview"
    assert "CV method comparison:" in response.answer
    assert "canny" in response.answer.lower()
    assert "adaptive_threshold" in response.answer.lower()


def test_runtime_routes_cv_compare_methods_parse_failure():
    runtime = _runtime_with_cv_adapter()
    context = _cv_context()

    response = runtime.accept_user_task(
        "compare cv methods",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.compare_methods_parse_failed"
    assert response.diagnostics["status"] == "failed"


def test_runtime_preview_and_apply_cv_export_repro_bundle(tmp_path):
    runtime = _runtime_with_cv_adapter()
    request = ActionRequest(
        kind="cv.export_repro_bundle",
        input_payload={"export_root": str(tmp_path)},
    )

    preview = runtime.preview_action(request)
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.export_repro_bundle",
            input_payload={"export_root": str(tmp_path)},
            confirmed=True,
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["export_root"] == str(tmp_path)
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["export_root"] == str(tmp_path)
