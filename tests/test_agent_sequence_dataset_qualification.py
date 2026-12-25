"""Real LASIESTA pixels through Agent preview, Learning review and portable freeze.

No external model or oracle is called. The transport seam returns explicitly
local pixel-based proposals; it qualifies owner composition, not native inference.
"""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image, ImageDraw
import pytest
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QMainWindow

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.learning_datasets import LearningDatasetAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.permissions import AgentPolicy
from application_test_lab.journeys.agent_sequence_dataset import (
    local_visual_proposals, materialize_dataset_sequence, publish_dataset_evidence,
)
from learning_data import DETECTION_TASK_REF, DetectionDraftStore, detection_to_coco
from learning_data.source_evidence import parse_source_evidence_link
from llm.core.contracts import LLMInvokeResponse
from llm.core.task_models import TaskModel, TaskModelCatalog
from project_core import ArtifactStore
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.capture.domain.external_sources import MediaSourceSpec, SOURCE_KIND_IMAGE_FOLDER
from screen_selector.capture.domain.frame_manager import FrameManager
from test_chatgpt_account import Settings


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / ".tmp-py/agent-comprehensive-20260930/fixture/input/sequence.json"
MODEL = TaskModel("p", "local-visual-proposal-test-seam", "Local pixel proposal test seam", True, False, "test")


@pytest.fixture
def real_dataset_route(qtbot, monkeypatch, tmp_path):
    if not MANIFEST.is_file():
        pytest.skip("Exact <=10-frame real LASIESTA fixture has not been prepared locally")
    from learning_workspace.dataset_assistant import controller as module

    fixture = materialize_dataset_sequence(MANIFEST, tmp_path)
    proposals = local_visual_proposals(
        fixture, seed_box=(134, 181, 218, 107), template_box=(160, 206, 90, 60),
    )
    scope = tmp_path / "learning"
    artifacts = ArtifactStore(scope / "artifacts")
    settings = Settings()
    settings.set_setting("ai_agent.enabled", True)
    settings.set_setting("ai_agent.context.allow_images", True)
    settings.set_setting("ai_agent.context.default_payload_mode", "text_with_images")
    settings.set_setting("llm.profiles", {"p": {
        "label": "Local test transport seam", "kind": "direct",
        "model": MODEL.model_id, "api_base": "http://localhost:1234",
    }})
    main = QMainWindow()
    qtbot.addWidget(main)
    workspace = QObject(main)
    workspace.current_store = None
    workspace._artifacts = artifacts
    workspace.scope_root = workspace._scope_root = scope
    workspace._settings_manager, workspace._main_window = settings, main
    workspace._training_data_locked = lambda: False
    workspace._project_scope_identity = lambda: "project:real-lasiesta"
    workspace._ensure_project_scope = lambda **kwargs: None
    workspace._on_dataset_changed = lambda: None
    workspace.dataset_panel = SimpleNamespace(refresh_after_import=lambda: None)
    opened = []
    workspace._open_sample = opened.append
    def bind(*, preferred_path, open_canvas_sample):
        assert open_canvas_sample is False
        if workspace.current_store:
            workspace.current_store.close()
        workspace.current_store = DetectionDraftStore.open(preferred_path)
    workspace._refresh_dataset_choices = bind
    monkeypatch.setattr(module, "discover_task_models", lambda *a, **kw: TaskModelCatalog((MODEL,)))
    monkeypatch.setattr("learning_workspace.dataset_assistant.submissions.discover_task_models",
                        lambda *a, **kw: TaskModelCatalog((MODEL,)))
    owner = module.DatasetAssistantController(workspace)
    workspace.dataset_assistant = owner
    main.learning_workspace = workspace
    manager = FrameManager()
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER, path=str(fixture.frame_paths[0].parent),
        asset_id="asset:lasiesta-o-cl-01",
        asset_revision_id="asset-revision:" + fixture.input_sha256,
        clip_id="clip:lasiesta-o-cl-01",
        frame_count=len(fixture.frame_paths), width=352, height=288,
        resolved_frame_paths=tuple(str(path) for path in fixture.frame_paths),
    )
    assert manager.set_external_media_sources((spec,), 16, True, 0.8)
    main.screen_capture_widget = SimpleNamespace(
        temporal_source_service=CaptureTemporalSourceService(manager),
        is_recording=lambda: False, has_pending_media_import=lambda: False,
        get_frame_count=manager.get_frame_count,
        get_selected_timeline_frame_ranges=lambda: tuple((i, i) for i in fixture.sample_indices),
    )
    router = AgentActionRouter(registry=build_default_action_registry(),
        adapters={"learning_dataset": LearningDatasetAgentAdapter(main)}, policy=AgentPolicy())
    calls = []
    def invoke(_runtime, request):
        payload = json.loads(request.user_prompt)
        sample = next(row for row in owner._plan.samples if row.sample_id == payload["sample_id"])
        link = parse_source_evidence_link(sample.source_ref)
        manifest = artifacts.load_json(link.artifact_ref)
        frame = next(row for row in manifest["frames"] if row["entry_id"] == link.entry_id)
        index = frame["timeline_placement"]["timeline_frame_index"]
        assert index in fixture.sample_indices
        assert payload["classes"] == [{"class_id": owner._plan.classes[0].class_id,
                                         "name": "Car"}]
        assert "oracle" not in request.user_prompt.lower()
        assert len(request.image_paths) == 1 and request.preserve_image_resolution
        with Image.open(request.image_paths[0]) as delivered, Image.open(fixture.frame_paths[index]) as expected:
            assert delivered.size == fixture.source_size
            assert delivered.convert("RGB").tobytes() == expected.convert("RGB").tobytes()
        calls.append({"sequence_index": index, "source_frame": fixture.original_indices[index],
                      "sample_id": sample.sample_id, "sent_image": request.image_paths[0]})
        return LLMInvokeResponse(json.dumps({
            "sample_id": sample.sample_id, "label_id": None,
            "objects": [{"class_id": payload["classes"][0]["class_id"],
                         "shape": "rect", "box": list(proposals[index]), "points": []}],
        }), MODEL.profile_id, MODEL.model_id, image_sent=True)
    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.invoke", invoke)
    try:
        yield SimpleNamespace(owner=owner, workspace=workspace, router=router, fixture=fixture,
                              proposals=proposals, artifacts=artifacts, calls=calls,
                              settings=settings, manager=manager, opened=opened, tmp=tmp_path)
    finally:
        owner.shutdown()
        if workspace.current_store:
            workspace.current_store.close()
        manager.clear_external_source()


def create_dataset(route):
    router = route.router
    target = router.preview(ActionRequest("learning.describe_dataset_creation_target"))
    assert target.status == ActionStatus.APPLIED
    arguments = {"expected_revision": target.output_payload["revision"], "name": "LASIESTA car draft",
                 "description": "Eight real frames; local proposal transport seam, not model evaluation.",
                 "task_ref": DETECTION_TASK_REF, "class_names": ["Car"]}
    preview = router.preview(ActionRequest("learning.create_dataset", arguments))
    assert preview.status == ActionStatus.PREVIEW and preview.requires_confirmation
    assert not (route.workspace.scope_root / "datasets").exists()
    request = ActionRequest("learning.create_dataset", arguments, preview_token=preview.preview_token)
    assert router.apply(request).status == ActionStatus.BLOCKED
    applied = router.apply(replace(request, confirmed=True))
    assert applied.status == ActionStatus.APPLIED
    assert router.apply(replace(request, confirmed=True)).status == ActionStatus.BLOCKED
    assert route.workspace.current_store.summary().sample_count == 0
    return applied


def annotation_request(route):
    target = route.router.preview(ActionRequest("learning.describe_annotation_target"))
    assert target.status == ActionStatus.APPLIED
    value = target.output_payload
    arguments = {
        "expected_revision": value["revision"], "source": "timeline",
        "source_revision": value["timeline"]["revision"], "class_ids": [value["classes"][0]["class_id"]],
        "shape": "rect", "profile_id": MODEL.profile_id, "model_id": MODEL.model_id,
        "ranges": [[i, i] for i in route.fixture.sample_indices], "stride": 1,
        "instructions": "Mark the moving foreground car; local qualification transport seam.",
    }
    preview = route.router.preview(ActionRequest("learning.annotate_images", arguments))
    assert preview.status == ActionStatus.PREVIEW and preview.requires_confirmation
    assert preview.preview_payload["image_count"] == 8
    assert not route.calls and route.workspace.current_store.summary().sample_count == 0
    return ActionRequest("learning.annotate_images", arguments, preview_token=preview.preview_token)


def test_real_sequence_dataset_preview_review_export_and_frozen_readback(real_dataset_route, qtbot):
    route = real_dataset_route
    create_dataset(route)
    request = annotation_request(route)
    store = route.workspace.current_store
    before = store.revision
    assert route.router.apply(request).status == ActionStatus.BLOCKED
    assert not route.calls
    started = route.router.apply(replace(request, confirmed=True))
    assert started.status == ActionStatus.APPLIED and started.output_payload["state"] != "completed"
    qtbot.addWidget(route.owner.dialog)
    qtbot.waitUntil(lambda: route.owner._job_outcome in {"reviewing", "failed", "invalidated"}, timeout=20000)
    assert route.owner._job_outcome == "reviewing", route.owner.dialog.status.text()
    assert len(route.calls) == 8
    assert store.revision == before and store.summary().sample_count == 0
    assert route.router.apply(replace(request, confirmed=True)).status == ActionStatus.BLOCKED
    status = route.router.preview(ActionRequest("learning.annotation_job_status", {"job_id": started.output_payload["job_id"]}))
    assert status.output_payload["state"] == "reviewing"
    assert route.owner._source_summary == {"selected": 8, "ready": 8, "duplicates": 0,
                                           "errors": 0, "issue_reasons": ()}
    # Two explicit test-human selections: importing proposals does not approve them.
    dialog = route.owner.dialog
    names = {sample.sample_id: sample.original_name
             for sample in route.owner._plan.incoming_samples}
    for index in range(dialog.results.count()):
        row = dialog.results.item(index)
        sample_id = row.data(Qt.ItemDataRole.UserRole)
        assert names[sample_id] in row.text()
        assert names[sample_id] in row.toolTip() and sample_id in row.toolTip()
    dialog.results.setCurrentRow(0)
    qtbot.waitUntil(lambda: bool(dialog.preview.scene().items()), timeout=10000)
    review_screenshot = dialog.grab()
    for index in range(4):
        dialog.results.item(index).setCheckState(Qt.CheckState.Checked)
    route.owner.apply()
    qtbot.waitUntil(lambda: not route.owner.jobs.is_running and store.summary().sample_count == 4, timeout=15000)
    assert len(route.owner._results) == 4 and len(route.calls) == 8
    for index in range(dialog.results.count()):
        dialog.results.item(index).setCheckState(Qt.CheckState.Checked)
    route.owner.apply()
    qtbot.waitUntil(lambda: not route.owner.jobs.is_running and store.summary().sample_count == 8, timeout=15000)
    assert not route.owner._results and len(route.calls) == 8
    assert all(not Path(call["sent_image"]).exists() for call in route.calls)
    assert sorted(call["source_frame"] for call in route.calls) == list(range(170, 178))
    samples = store.list_samples(limit=100)
    assert all(sample.state.review_state.value == "needs_review" for sample in samples)
    assert all(sample.source_kind.value == "timeline" for sample in samples)
    for sample in samples:
        source = parse_source_evidence_link(sample.source_ref)
        manifest = route.artifacts.load_json(source.artifact_ref)
        frame = next(row for row in manifest["frames"] if row["entry_id"] == source.entry_id)
        index = frame["timeline_placement"]["timeline_frame_index"]
        assert frame["source_frame_ref"]["asset_id"] == "asset:lasiesta-o-cl-01"
        assert frame["media_digest"] == sample.content_sha256
        with Image.open(route.artifacts.resolve_ref(sample.artifact_ref)) as imported, Image.open(route.fixture.frame_paths[index]) as input_pixels:
            assert imported.convert("RGBA").tobytes() == input_pixels.convert("RGBA").tobytes()
        objects = store.list_objects(sample.sample_id)
        assert len(objects) == 1
        box = objects[0].bounds.to_bbox_payload()
        assert tuple(box[key] for key in ("x", "y", "w", "h")) == route.proposals[index]
        receipt = parse_source_evidence_link(objects[0].source_ref)
        provenance = route.artifacts.load_json(receipt.artifact_ref)
        assert provenance["model"] == {"profile_id": "p", "model_id": MODEL.model_id}
        assert provenance["provenance"]["review"] == "human_selected; needs_review"
    evidence = ROOT / ".tmp-py/sequence-dataset-qualification" / uuid4().hex
    report = publish_dataset_evidence(store, route.artifacts, evidence, input_fixture=route.fixture)
    assert review_screenshot.save(str(evidence / "learning-review-ui.png"))
    assert report["native_model_executed"] is False and report["human_approval_claimed"] is False
    assert report["sample_count"] == report["object_count"] == 8
    assert json.loads(Path(report["portable_export"]["coco"]).read_bytes()) == detection_to_coco(store)
    exported = json.loads(Path(report["portable_export"]["yolo_manifest"]).read_bytes())
    for row in exported["samples"]:
        sample = store.get_sample(row["sample_id"])
        raw = (evidence / "yolo" / row["image_file"]).read_bytes()
        assert "sha256:" + sha256(raw).hexdigest() == sample.content_sha256
    frozen_artifacts = ArtifactStore(evidence / "frozen-project" / "artifacts")
    frozen_database = next((evidence / "frozen-project" / "artifacts" / "snapshot/datasets").glob("*/draft.sqlite3"))
    with DetectionDraftStore.open(frozen_database) as reopened:
        assert reopened.draft_id == store.draft_id and reopened.revision == store.revision
        assert reopened.list_classes() == store.list_classes()
        assert reopened.list_samples(limit=100) == samples
        for sample in samples:
            assert reopened.list_objects(sample.sample_id) == store.list_objects(sample.sample_id)
            assert frozen_artifacts.read_bytes(sample.artifact_ref) == route.artifacts.read_bytes(sample.artifact_ref)
            for link in (parse_source_evidence_link(sample.source_ref),
                         parse_source_evidence_link(store.list_objects(sample.sample_id)[0].source_ref)):
                assert frozen_artifacts.current_digest(link.artifact_ref) == link.content_sha256
    # Visible evidence is based on the exact imported PNGs and local proposals.
    with Image.new("RGB", (352 * 4, 288 * 2)) as sheet:
        for position, index in enumerate(route.fixture.sample_indices):
            with Image.open(route.fixture.frame_paths[index]) as image:
                draw = ImageDraw.Draw(image)
                x, y, w, h = route.proposals[index]
                draw.rectangle((x, y, x+w-1, y+h-1), outline="orange", width=2)
                draw.text((5, 5), f"LASIESTA {route.fixture.original_indices[index]} / LOCAL PROPOSAL", fill="orange")
                sheet.paste(image, (position % 4 * 352, position // 4 * 288))
        sheet.save(evidence / "local-proposal-review.png")
    (evidence / "action-ledger.json").write_text(json.dumps({
        "creation": "preview -> denied unconfirmed -> applied confirmed -> replay blocked",
        "annotation": "preview -> denied unconfirmed -> started confirmed -> reviewing -> partial apply 4 -> apply 4",
        "calls": [{key: value for key, value in row.items() if key != "sent_image"} for row in route.calls],
        "readback": "exact samples/classes/annotations/media/source and annotation evidence verified",
    }, indent=2), encoding="utf-8")
    print(f"Dataset qualification evidence: {evidence}")


@pytest.mark.parametrize("change", ["source", "images"])
def test_real_sequence_dataset_guards_preview_to_model_dispatch(real_dataset_route, change):
    route = real_dataset_route
    create_dataset(route)
    request = annotation_request(route)
    before = route.workspace.current_store.revision
    if change == "source":
        route.manager.restore_timeline_identity("replaced-source", route.manager.timeline_revision + 1)
    else:
        route.settings.set_setting("ai_agent.context.allow_images", False)
    blocked = route.router.apply(replace(request, confirmed=True))
    assert blocked.status == ActionStatus.BLOCKED
    assert not route.calls and route.workspace.current_store.revision == before
    assert route.workspace.current_store.summary().sample_count == 0
