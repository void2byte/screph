"""Manual final CV publications reuse owner guards and the consented image path."""
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest
from jsonschema import Draft202012Validator
from PySide6.QtWidgets import QWidget

from ai_agent.adapters.cv_current_publication import cv_current_publication_specs
from ai_agent.adapters.cv_workflow import cv_workflow_specs
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.cv.async_ops.processing import CVApplyRequest, CVApplyWorkerResult
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from screen_selector.cv.panel.context_ports import CallbackResultPort, CVPanelInputSnapshot, LocalCVPanelSettingsPort
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.result_observation import remember_accepted_result
from screen_selector.cv.pipeline.result_identity import publish_apply_identity
from tests.test_ai_agent_canvas_frames import commands, frame_owner, _request
from tests.test_ai_agent_cv_workflow import _Signal


def _spec(kind):
    return next(row for row in (*cv_current_publication_specs(), *cv_workflow_specs()) if row.kind == kind)


def _call(adapter, kind, **args):
    return adapter.apply(ActionRequest(kind, args), _spec(kind))


@pytest.fixture
def manual_result(qtbot, commands, frame_owner):
    canvas = commands.canvas
    source = canvas.image_source
    canvas.data_manager.current_project_id = "manual-cv-project"
    canvas._project_generation = 3
    token = {"source_revision": canvas.source_revision, "material_revision": 0,
             "context_revision": 5, "presentation_kind": "source", "mapping_ref": "identity",
             "canonical_source_sha256": source.context.source_image_sha256}
    image = np.full((5, 7, 3), (40, 30, 120), np.uint8)
    image.setflags(write=False)
    snapshot = CVPanelInputSnapshot(image=image, rect=(0, 0, 7, 5),
        canonical_source_ref=source.source_ref, source_revision=canvas.source_revision,
        context_revision=5, roi_input_token=dict(token),
        canonical_source_sha256="sha256:" + source.context.source_image_sha256.removeprefix("sha256:"))
    params = {}
    recipe = DefaultCVPanelRecipePort().capture(
        panel=NS(settings_manager=LocalCVPanelSettingsPort(
            initial_parameters={"cv": {"app_mode": "general"}}).parameter_store),
        input_snapshot=snapshot, mode="Edges", ui_mode="single_method", params=params,
        pipeline_json="", method_flow_json="", settings_snapshot={},
        recipe_id="manual-publication", presentation=False)
    request = CVApplyRequest(image=image, mode="Edges", ui_mode="single_method", pipeline_runtime="",
        params_json="{}", settings_json="{}", owner_id="main-roi",
        execution_recipe_json=json.dumps(recipe.to_dict(), sort_keys=True),
        execution_recipe_hash=recipe.recipe_hash, context_revision="context-manual",
        input_token_json=json.dumps(token), roi_rect=(0, 0, 7, 5),
        automatic_revision=2, force_save=False)
    frame = CVFrame.from_roi_image(np.full((5, 7, 3), (11, 22, 33), np.uint8),
        source_identity={"canonical_source_ref": source.source_ref, "source_revision": canvas.source_revision})
    frame.mask = np.arange(35, dtype=np.uint8).reshape(5, 7)
    frame.detections = [{"bbox": [1, 1, 4, 3], "label": "button", "score": 0.9}] * 20
    frame.text = "manual result " * 100
    frame.contours = None  # Valid typed text/detection result, unlike the contour-only plugin projection.
    panel = QWidget()
    qtbot.addWidget(panel)
    jobs = NS(is_running=False, completed=_Signal(), active_request=None, cancelled=[])
    jobs.cancel = lambda reason: jobs.cancelled.append(reason) or True
    panel.mw = NS(canvas_controller=canvas)
    panel.execution_context = NS(owner_id="main-roi", method_catalog_mode="general",
                                 method_catalog_submode="default", role=None)
    panel.context_ports = NS(jobs=jobs, result=CallbackResultPort(), input=NS(
        capture_selected_roi=lambda _: snapshot, capture_full_image=lambda _: snapshot))
    panel.current_selection_context_token = lambda: NS(stable_key="context-manual")
    panel.roi_source_router = NS(descriptor=NS(available=True, token=NS(to_dict=lambda: dict(token))))
    panel.automatic_compute = NS(revision=2)
    panel._runtime_algo_mode_override = "Edges"
    panel.method_params_editor = NS(get_params=lambda: params)
    panel.apply = lambda **_: pytest.fail("Reading/adoption must not execute CV")

    def publish(worker=None, job_id="manual-runtime-job"):
        worker = worker or CVApplyWorkerResult(request, frame)
        panel._last_execution_recipe_hash = worker.request.execution_recipe_hash
        panel._last_result_frame = worker.frame
        panel.last_mask = worker.frame.mask
        panel.last_roi = worker.request.image
        publish_apply_identity(panel, worker.request, job_id, worker.frame)
        panel._result_publication_mask = panel.last_mask
        panel._result_publication_roi = panel.last_roi
        panel.context_ports.result.publish(worker)
        remember_accepted_result(panel, worker.request, NS(value=worker, request=NS(job_id=job_id)))
        return worker

    worker = publish()
    commands.runtime.attach("cv", panel)
    return NS(panel=panel, adapter=commands.runtime.action_router.adapters["cv"],
              jobs=jobs, token=token, params=params, frame=frame, worker=worker,
              publish=publish, canvas=canvas, commands=commands, input_snapshot=snapshot)


def _adopt(p):
    inspected = _call(p.adapter, "cv.inspect_current_publication")
    assert inspected.status is ActionStatus.APPLIED, inspected
    adopted = _call(p.adapter, "cv.adopt_current_publication",
                    publication_id=inspected.output_payload["publication_id"])
    assert adopted.status is ActionStatus.APPLIED, adopted
    return inspected, adopted.output_payload["job_id"]


def test_manual_ui_publication_is_typed_bounded_and_reuses_existing_read_handles(manual_result):
    p = manual_result
    assert not p.adapter.workflow._runs
    inspected, job_id = _adopt(p)
    payload = inspected.output_payload
    assert payload["runtime_job_id"] == "manual-runtime-job"
    assert payload["project_id"] == "manual-cv-project" and payload["project_generation"] == 3
    assert payload["recipe_hash"] == p.worker.request.execution_recipe_hash
    assert payload["pixels_included"] is False and payload["human_review"] == "not_inferred"
    assert len(payload["result"]["detections"]) == 16 and len(payload["result"]["text"]) == 500
    assert "test-source" not in json.dumps(payload)
    result = _call(p.adapter, "cv.read_run_result", job_id=job_id)
    assert result.status is ActionStatus.APPLIED and result.output_payload["text"].startswith("manual result")
    second = _call(p.adapter, "cv.adopt_current_publication", publication_id=payload["publication_id"])
    assert second.output_payload["job_id"] == job_id
    assert len(p.adapter.workflow._runs) == 1
    assert not p.adapter.cancel_owned_run(job_id) and not p.jobs.cancelled
    # Even an identical request reused by a later UI job is not adopted
    # cancellation authority. Host Stop must leave that UI worker alone.
    p.jobs.active_request = p.worker.request
    p.jobs.is_running = True
    assert not p.adapter.cancel_owned_run(job_id) and not p.jobs.cancelled
    p.jobs.is_running = False
    assert p.panel.context_ports.result.last_result is p.worker
    assert not p.jobs.completed.handlers


@pytest.mark.parametrize("change", ["source", "material", "roi", "params", "generation", "project",
    "context", "editing", "owner", "canvas", "busy", "shutdown", "display", "superseded"])
def test_adoption_and_all_subsequent_reads_reject_changed_owner_state(manual_result, change):
    p = manual_result
    inspected, job_id = _adopt(p)
    if change in {"source", "material", "roi"}:
        p.token[{"source": "source_revision", "material": "material_revision", "roi": "context_revision"}[change]] += 1
    elif change == "params":
        p.params["threshold"] = 99
    elif change == "generation":
        p.canvas._project_generation += 1
    elif change == "project":
        p.canvas.data_manager.current_project_id = "other-project"
    elif change == "context":
        p.panel.execution_context.method_catalog_submode = "other"
    elif change == "editing":
        p.panel._selection_context_status = "editing"
    elif change == "owner":
        p.panel.execution_context.owner_id = "other-owner"
    elif change == "canvas":
        p.panel.mw.canvas_controller = NS(data_manager=p.canvas.data_manager)
    elif change == "busy":
        p.jobs.is_running = True
    elif change == "shutdown":
        p.panel._cv_shutdown = True
    elif change == "display":
        p.panel.last_mask = np.zeros_like(p.frame.mask)
    elif change == "superseded":
        # Same request, pixels, recipe, source and even runtime run_id cannot
        # lend the old token to a different final worker/publication.
        p.publish(replace(p.worker))
    assert _call(p.adapter, "cv.adopt_current_publication", publication_id=inspected.output_payload[
        "publication_id"]).status is ActionStatus.BLOCKED
    assert _call(p.adapter, "cv.read_run_result", job_id=job_id).status is ActionStatus.BLOCKED
    assert _call(p.adapter, "cv.run_status", job_id=job_id).output_payload["state"] == "stale"


def test_worker_without_final_acceptance_is_never_adoptable(manual_result):
    p = manual_result
    p.panel._published_result_observation = None
    assert _call(p.adapter, "cv.inspect_current_publication").status is ActionStatus.BLOCKED


def test_successful_empty_result_is_not_absent(manual_result):
    p = manual_result
    p.frame.status = CVResultStatus.OK_EMPTY
    p.frame.detections, p.frame.text = [], ""
    p.publish()
    _, job_id = _adopt(p)
    assert _call(p.adapter, "cv.read_run_result", job_id=job_id).output_payload["status"] == "ok_empty"


def test_adopted_manual_pixels_use_original_consent_and_existing_tool_image_delivery(manual_result):
    p, commands = manual_result, manual_result.commands
    _, job_id = _adopt(p)
    denied = commands.runtime.create_tool_session(commands.request, commands.context)
    denied.invoke("agent.use_competence", {"competence": "cv"})
    assert "cv.inspect_run_image" not in {row["name"] for row in denied.catalog}
    parent = commands.runtime.capture_canvas_frame()
    session = commands.runtime.create_tool_session(_request(commands, parent), commands.context)
    session.invoke("agent.use_competence", {"competence": "cv"})
    inspected = session.invoke("cv.inspect_run_image", {"job_id": job_id, "image_kind": "result"})
    assert inspected.payload["status"] == "applied", inspected
    image, = inspected.images
    assert image.rgba[:4] == bytes((33, 22, 11, 255))
    assert image.source["parent_image_id"] == parent.image_id
    p.publish(replace(p.worker))
    assert not session.invoke("cv.inspect_run_image", {"job_id": job_id, "image_kind": "mask"}).images
    commands.settings.values["ai_agent.context.allow_images"] = False
    with pytest.raises(AgentImageError):
        session.invoke("cv.inspect_run_image", {"job_id": job_id, "image_kind": "mask"})


def test_schemas_are_closed_and_do_not_accept_images_or_approval_tokens():
    for spec in cv_current_publication_specs():
        Draft202012Validator.check_schema(spec.input_schema)
        assert spec.input_schema["additionalProperties"] is False
        assert spec.permission_required is False
        assert "confirmed" not in spec.input_schema["properties"]


def test_graph_editor_change_without_auto_revision_rejects_final_publication(manual_result):
    from PySide6.QtWidgets import QComboBox
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        GraphOutputBinding, GraphSpec, new_graph_edge, serialize_graph_spec,
    )
    p = manual_result
    graph = GraphSpec(nodes=[build_graph_node(kind, node_id=key) for key, kind in (
        ("source", "source_image"), ("gamma", "preprocess_gamma"), ("result", "result_output"))],
        edges=[new_graph_edge("source", "image", "gamma", "image"),
               new_graph_edge("gamma", "image", "result", "image")],
        output_binding=GraphOutputBinding(result_node_id="result"))
    frozen = json.dumps(serialize_graph_spec(graph), sort_keys=True)
    recipe = DefaultCVPanelRecipePort().capture(
        panel=NS(settings_manager=LocalCVPanelSettingsPort(
            initial_parameters={"cv": {"app_mode": "general"}}).parameter_store),
        input_snapshot=p.input_snapshot, mode="Pipeline", ui_mode="pipeline_graph", params={},
        pipeline_json="", method_flow_json=frozen, settings_snapshot={},
        recipe_id="manual-graph", presentation=False)
    request = replace(p.worker.request, mode="Pipeline", ui_mode="pipeline_graph",
        method_flow_json=frozen, execution_recipe_json=json.dumps(recipe.to_dict(), sort_keys=True),
        execution_recipe_hash=recipe.recipe_hash)
    p.panel.mode_box = QComboBox(p.panel)
    p.panel.mode_box.addItem("graph")
    p.panel.mode_box.setItemData(0, "pipeline_graph", MODE_KEY_ROLE)
    p.panel._runtime_algo_mode_override = "Pipeline"
    p.panel.pipeline_editor = NS(get_graph_spec=lambda: graph, get_runtime_mode_key=lambda: "pipeline_graph")
    p.publish(replace(p.worker, request=request))
    inspected, job_id = _adopt(p)
    graph.nodes[1].params["gamma"] = 2.0
    assert _call(p.adapter, "cv.adopt_current_publication", publication_id=inspected.output_payload[
        "publication_id"]).status is ActionStatus.BLOCKED
    assert _call(p.adapter, "cv.read_run_result", job_id=job_id).status is ActionStatus.BLOCKED


@pytest.mark.parametrize("nonvisual", ["base_only", "declared_text"])
def test_adopted_nonvisual_publication_never_delivers_source_as_result_image(manual_result, nonvisual):
    p = manual_result
    p.frame.base_image = p.worker.request.image
    if nonvisual == "base_only":
        p.frame.image = None
    else:
        p.frame.data["declared_result_kinds"] = ["text"]
    p.publish()
    _, job_id = _adopt(p)
    assert _call(p.adapter, "cv.read_run_result", job_id=job_id).status is ActionStatus.APPLIED
    parent = p.commands.runtime.capture_canvas_frame()
    session = p.commands.runtime.create_tool_session(_request(p.commands, parent), p.commands.context)
    session.invoke("agent.use_competence", {"competence": "cv"})
    result = session.invoke("cv.inspect_run_image", {"job_id": job_id, "image_kind": "result"})
    assert result.payload["error_code"] == "agent.cv.run_image_unavailable" and not result.images


def test_adopted_candidates_keep_review_publication_guard_and_canvas_undo(manual_result):
    p = manual_result
    _, job_id = _adopt(p)
    spec = _spec("cv.apply_result_regions")
    before = set(p.canvas.elements_cache)
    args = {"job_id": job_id,
            "expected_canvas_revision": p.commands.service.capture_turn_revision().digest,
            "regions": [{"candidate_kind": "detection", "candidate_index": 0, "name": "Manual detection"}]}
    preview = p.adapter.preview(ActionRequest(spec.kind, args), spec)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token, preview
    assert set(p.canvas.elements_cache) == before
    p.publish(replace(p.worker))
    stale = p.adapter.apply(ActionRequest(spec.kind, args, confirmed=True, preview_token=preview.preview_token), spec)
    assert stale.status is ActionStatus.BLOCKED and set(p.canvas.elements_cache) == before
    _, args["job_id"] = _adopt(p)
    preview = p.adapter.preview(ActionRequest(spec.kind, args), spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    applied = p.adapter.apply(ActionRequest(spec.kind, args, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED, applied
    assert applied.output_payload["count"] == 1 and p.commands.history.stack.count() == 1
    assert p.commands.history.undo().ok and set(p.canvas.elements_cache) == before


def test_external_http_manual_publication_requires_this_turn_read_and_rejects_late_source(qtbot, tmp_path, manual_result):
    from ai_agent.chat.contracts import AgentChatRequest
    from ai_agent.external.client import ScrephClient
    from ai_agent.external.connection import write_connection
    from ai_agent.external.session import ExternalAgentSession, external_catalog
    from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
    from tests.test_agent_capture_export_operations import _rpc

    p = manual_result
    context = replace(p.commands.context, competence="cv")
    request = AgentChatRequest("manual-publication-turn", context.session_id,
        "Read the existing CV result", invocation_context={"competence": "cv"})
    external = ExternalAgentSession(p.commands.runtime, status_provider=lambda: {})
    external.begin_turn(request, context)
    server = AuthenticatedLoopbackMcpServer(server_name="cv-publication-fixture",
        catalog=external_catalog, call_tool=external.call)
    try:
        with server:
            connection = tmp_path / "private" / "connection.json"
            write_connection(connection, server.config)
            client = ScrephClient(connection)
            def call(kind, **args):
                return _rpc(qtbot, client, "screph_call", {"name": kind, "arguments": args})
            old_id = _call(p.adapter, "cv.inspect_current_publication").output_payload["publication_id"]
            assert call("cv.adopt_current_publication", publication_id=old_id)["error_code"] == "cv.publication_read_required"
            inspected = call("cv.inspect_current_publication")
            assert inspected["status"] == "applied", inspected
            adopted = call("cv.adopt_current_publication", publication_id=inspected["output"]["publication_id"])
            assert adopted["status"] == "applied" and adopted["output"]["execution_started"] is False
            job_id = adopted["output"]["job_id"]
            assert call("cv.read_run_result", job_id=job_id)["output"]["status"] == "ok"
            external.begin_turn(replace(request, request_id="new-turn"), context)
            assert call("cv.adopt_current_publication", publication_id=old_id)["error_code"] == "cv.publication_read_required"
            p.token["source_revision"] += 1
            assert call("cv.read_run_result", job_id=job_id)["status"] == "blocked"
            assert p.panel.context_ports.result.last_result is p.worker
            assert not p.jobs.cancelled and not p.jobs.completed.handlers
    finally:
        external.cancel()
        qtbot.waitUntil(lambda: not external._cleanup_thread.is_alive())
