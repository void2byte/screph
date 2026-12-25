"""Chat dispatch and reviewed timeline imports use the real Learning/Capture owners."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QColor

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.learning_datasets import LearningDatasetAgentAdapter
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import AgentToolSession
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.permissions import AgentPolicy
from ai_agent.settings_access import AIAgentSettingsAccess
from learning_data import DetectionDraftStore
from learning_data.assistant_annotation.plan import freeze_annotation_plan
from learning_data.assistant_annotation.apply import (
    prepare_annotation_proposals,
    apply_annotation_proposals,
)
from learning_data.assistant_annotation.proposals import parse_proposal
from learning_data.source_evidence import parse_source_evidence_link
from learning_workspace.dataset_assistant.timeline import (
    freeze_timeline_input,
    prepare_timeline_annotation,
    capture_revision,
)
from llm.core.contracts import LLMInvokeResponse
from llm.core.task_models import TaskModelCatalog
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.application.temporal_source_service import (
    CaptureTemporalSourceService,
)
from test_learning_dataset_assistant import dataset, dataset_ui, response_for, MODEL

# Imported pytest fixtures are shared with the existing dataset UI coverage.
__all__ = ("dataset", "dataset_ui")


def timeline_for(workspace):
    manager = FrameManager()
    for color in ("magenta", "magenta", "cyan"):
        image = QPixmap(36, 24)
        image.fill(QColor(color))
        manager.add_frame(image)
    capture = SimpleNamespace(
        temporal_source_service=CaptureTemporalSourceService(manager),
        is_recording=lambda: False,
        has_pending_media_import=lambda: False,
        get_frame_count=manager.get_frame_count,
        get_selected_timeline_frame_ranges=lambda: ((0, 2),),
    )
    workspace._main_window.screen_capture_widget = capture
    return manager, capture


def annotation_arguments(target, *, source="timeline"):
    result = {
        "expected_revision": target["revision"],
        "source": source,
        "profile_id": MODEL.profile_id,
        "model_id": MODEL.model_id,
        "class_ids": ["class:cat", "class:dog"],
        "shape": "rect",
    }
    if source == "timeline":
        result.update(
            ranges=[[0, 2]], stride=1, source_revision=target["timeline"]["revision"]
        )
    return result


def router_for(controller, monkeypatch):
    host = controller.workspace._main_window
    host.learning_workspace = controller.workspace
    controller.workspace.dataset_assistant = controller
    monkeypatch.setattr(
        "learning_workspace.dataset_assistant.submissions.discover_task_models",
        lambda *_: TaskModelCatalog(controller._models),
    )
    adapter = LearningDatasetAgentAdapter(host)
    return AgentActionRouter(
        registry=build_default_action_registry(),
        adapters={"learning_dataset": adapter},
        policy=AgentPolicy(),
    )


def test_chat_action_stages_timeline_and_imports_only_reviewed_results(
    dataset, dataset_ui, qtbot, monkeypatch
):
    store, artifacts = dataset
    controller, _, _, opened = dataset_ui
    _, capture = timeline_for(controller.workspace)
    router = router_for(controller, monkeypatch)
    target = router.preview(
        ActionRequest("learning.describe_annotation_target")
    ).output_payload
    arguments = annotation_arguments(target)
    calls = []

    def invoke(self, request):
        calls.append(request)
        prompt = json.loads(request.user_prompt)
        sample = next(
            row
            for row in controller._plan.samples
            if row.sample_id == prompt["sample_id"]
        )
        return LLMInvokeResponse(
            response_for(controller._plan, sample),
            MODEL.profile_id,
            MODEL.model_id,
            image_sent=True,
        )

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.invoke", invoke)
    before = store.revision
    preview = router.preview(ActionRequest("learning.annotate_images", arguments))
    assert preview.status == ActionStatus.PREVIEW and preview.requires_confirmation
    assert preview.preview_payload["image_count"] == 3
    assert not calls and store.revision == before
    blocked = router.apply(
        ActionRequest(
            "learning.annotate_images", arguments, preview_token=preview.preview_token
        )
    )
    assert blocked.status == ActionStatus.BLOCKED and not calls
    started = router.apply(
        ActionRequest(
            "learning.annotate_images",
            arguments,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    assert started.status == ActionStatus.APPLIED
    job_id = started.output_payload["job_id"]
    assert started.output_payload["state"] == "preparing"
    qtbot.waitUntil(
        lambda: controller._job_outcome
        in {"reviewing", "failed", "cancelled", "invalidated"},
        timeout=15000,
    )
    assert controller._job_outcome == "reviewing", controller.dialog.status.text()
    status = router.preview(
        ActionRequest("learning.annotation_job_status", {"job_id": job_id})
    ).output_payload
    assert status["source"] == {
        "selected": 3,
        "ready": 2,
        "duplicates": 1,
        "errors": 0,
        "issue_reasons": (),
    }
    assert status["accepted"] == 0 and len(calls) == 2
    assert store.revision == before and len(store.list_samples()) == 3
    first, second = tuple(controller._results)
    controller.dialog.results.item(0).setCheckState(Qt.CheckState.Checked)
    controller.apply()
    qtbot.waitUntil(lambda: not controller.jobs.is_running, timeout=10000)
    assert len(store.list_samples()) == 4 and opened[-1] == first
    assert tuple(controller._results) == (second,)
    assert store.get_sample(first).state.review_state.value == "needs_review"
    source = parse_source_evidence_link(store.get_sample(first).source_ref)
    assert (
        artifacts.load_json(source.artifact_ref)["timeline_revision"]
        == capture_revision(capture)[1]
    )
    controller.dialog.results.item(0).setCheckState(Qt.CheckState.Checked)
    controller.apply()
    qtbot.waitUntil(lambda: not controller.jobs.is_running, timeout=10000)
    assert len(store.list_samples()) == 5 and len(calls) == 2
    assert controller.task_status(job_id)["state"] == "completed"
    assert controller.task_status(job_id)["accepted"] == 2
    repeated = router.apply(
        ActionRequest(
            "learning.annotate_images",
            arguments,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    assert repeated.status == ActionStatus.BLOCKED and len(calls) == 2
    controller.close()
    assert controller.task_status(job_id)["state"] == "completed"


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
@pytest.mark.parametrize("replace_source", [False, True])
def test_partial_decode_and_late_source_replacement_are_not_full_success(
    dataset, dataset_ui, qtbot, monkeypatch, replace_source
):
    store, _ = dataset
    controller, _, _, _ = dataset_ui
    manager, _ = timeline_for(controller.workspace)
    read = manager.get_frame_array
    monkeypatch.setattr(
        manager,
        "get_frame_array",
        lambda index, color_space: None if index == 1 else read(index, color_space),
    )
    router = router_for(controller, monkeypatch)
    target = router.preview(
        ActionRequest("learning.describe_annotation_target")
    ).output_payload
    arguments = annotation_arguments(target)

    def invoke(self, request):
        sample_id = json.loads(request.user_prompt)["sample_id"]
        sample = next(
            row for row in controller._plan.samples if row.sample_id == sample_id
        )
        return LLMInvokeResponse(
            response_for(controller._plan, sample),
            MODEL.profile_id,
            MODEL.model_id,
            image_sent=True,
        )

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.invoke", invoke)
    preview = router.preview(ActionRequest("learning.annotate_images", arguments))
    started = router.apply(
        ActionRequest(
            "learning.annotate_images",
            arguments,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    job_id = started.output_payload["job_id"]
    qtbot.waitUntil(
        lambda: controller._job_outcome in {"reviewing", "failed"}, timeout=15000
    )
    assert controller._job_outcome == "reviewing", controller.dialog.status.text()
    status = controller.task_status(job_id)
    assert status["source"]["errors"] == 1 and status["source"]["ready"] == 2
    if replace_source:
        manager.restore_timeline_identity("replacement", manager.timeline_revision)
    for index in range(controller.dialog.results.count()):
        controller.dialog.results.item(index).setCheckState(Qt.CheckState.Checked)
    controller.apply()
    qtbot.waitUntil(lambda: not controller.jobs.is_running, timeout=10000)
    assert controller.task_status(job_id)["state"] == (
        "invalidated" if replace_source else "completed_with_errors"
    )
    assert len(store.list_samples()) == (3 if replace_source else 5)


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
def test_timeline_import_and_annotations_roll_back_as_one_write(
    dataset, qtbot, monkeypatch
):
    store, artifacts = dataset
    workspace = SimpleNamespace(_main_window=SimpleNamespace())
    _, capture = timeline_for(workspace)
    plan = freeze_annotation_plan(
        store, ("class:cat", "class:dog"), include_samples=False
    )
    selected = freeze_timeline_input(capture, ((0, 2),))
    plan, _ = prepare_timeline_annotation(
        capture.temporal_source_service,
        selected,
        database=store.database_path,
        plan=plan,
        artifacts_root=artifacts.root_dir,
        checkpoint=lambda: None,
    )
    proposals = tuple(
        parse_proposal(response_for(plan, row), sample=row, plan=plan, shape="rect")
        for row in plan.samples
    )
    prepared = prepare_annotation_proposals(
        artifacts, plan, proposals, model=MODEL, shape="rect"
    )
    original = store.add_object

    def corrupt(definition, **kwargs):
        result = original(definition, **kwargs)
        return (
            replace(result, class_id="class:cat")
            if definition.sample_id == plan.samples[-1].sample_id
            else result
        )

    monkeypatch.setattr(store, "add_object", corrupt)
    with pytest.raises(ValueError, match="differs"):
        apply_annotation_proposals(store, artifacts, plan, prepared)
    assert store.revision == plan.revision and len(store.list_samples()) == 3


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
def test_stale_timeline_preview_cannot_dispatch_images(
    dataset, dataset_ui, qtbot, monkeypatch
):
    store, _ = dataset
    controller, _, _, _ = dataset_ui
    manager, capture = timeline_for(controller.workspace)
    router = router_for(controller, monkeypatch)
    target = router.preview(
        ActionRequest("learning.describe_annotation_target")
    ).output_payload
    arguments = annotation_arguments(target)
    preview = router.preview(ActionRequest("learning.annotate_images", arguments))
    manager.restore_timeline_identity("replacement", manager.timeline_revision)
    result = router.apply(
        ActionRequest(
            "learning.annotate_images",
            arguments,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    assert result.status == ActionStatus.BLOCKED and not controller.jobs.is_running
    assert len(store.list_samples()) == 3


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
def test_ac1_chat_keeps_no_tools_while_general_chat_can_discover_image_jobs(
    dataset_ui, monkeypatch
):
    controller, _, _, _ = dataset_ui
    router = router_for(controller, monkeypatch)
    runtime = SimpleNamespace(
        action_router=router,
        settings_access=AIAgentSettingsAccess(
            controller.workspace._settings_manager
        ),
    )
    request = AgentChatRequest("r", "session", "Разметить кадры")
    restricted = AgentToolSession(
        runtime,
        request,
        AgentContextSnapshot("learning", competence="model_training"),
    )
    assert restricted.catalog == ()
    general = AgentToolSession(
        runtime, request, AgentContextSnapshot("selector", competence="assistant")
    )
    assert general.catalog[0]["name"] == "agent.use_competence"
    loaded = general.invoke(
        "agent.use_competence", {"competence": "model_training"}
    )
    assert {tool["name"] for tool in loaded.catalog} >= {
        "learning.annotate_images",
        "learning.describe_annotation_target",
    }
