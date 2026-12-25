from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest
from PySide6.QtCore import QEvent, QObject, QThread, Qt, QTranslator
from PySide6.QtWidgets import QApplication, QMainWindow

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    NewSegmentationInstance,
)
from learning_data.assistant_annotation.plan import freeze_annotation_plan
from learning_data.assistant_annotation.proposals import Region, parse_proposal
from learning_data.assistant_annotation.apply import (
    prepare_annotation_proposals,
    apply_annotation_proposals,
)
from learning_data.assistant_annotation.generation import (
    GeneratedCandidate,
    prepare_generated_import,
    commit_generated_import,
)
from learning_data.source_evidence import parse_source_evidence_link
from llm.core.contracts import LLMInvokeResponse
from llm.core.task_models import TaskModel, TaskModelCatalog
from project_core import ArtifactStore
from visual_authoring import GeometryBounds
from test_chatgpt_account import Settings


def png(color, size=(36, 24)):
    with Image.new("RGB", size, color) as image, BytesIO() as stream:
        image.save(stream, format="PNG")
        return stream.getvalue()


@pytest.fixture(
    params=[ClassificationDraftStore, DetectionDraftStore, SegmentationDraftStore]
)
def dataset(request, tmp_path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    store = request.param.create(
        tmp_path / "draft.sqlite3", draft_id="dataset:one", name="Dataset"
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Кошка", "#ffaa00"),
            ImageClassDefinition("class:dog", "Собака", "#aabbcc"),
        ),
        expected_revision=store.revision,
    )
    for index, color in enumerate(("red", "green", "blue")):
        record = artifacts.write_bytes(
            f"images/{index}.png", png(color), media_type="image/png", file_ext="png"
        )
        store.add_samples(
            (
                ImageSampleImport(
                    f"sample:{index}",
                    record,
                    36,
                    24,
                    f"{index}.png",
                    MediaSourceKind.FILE,
                    f"source:{index}",
                ),
            ),
            expected_revision=store.revision,
        )
    if isinstance(store, ClassificationDraftStore):
        store.set_label(("sample:0",), "class:cat", expected_revision=store.revision)
    elif isinstance(store, DetectionDraftStore):
        store.add_object(
            NewDetectionObject(
                "object:existing",
                "sample:0",
                "class:cat",
                GeometryBounds.from_xywh(1, 1, 8, 9),
            ),
            expected_revision=store.revision,
        )
    else:
        store.add_instance(
            NewSegmentationInstance(
                "instance:existing",
                "sample:0",
                "class:cat",
                Region("class:cat", "rect", (1, 1, 8, 9), ()).mask(36, 24),
            ),
            expected_revision=store.revision,
        )
    yield store, artifacts
    store.close()


def response_for(plan, sample, shape="rect"):
    return json.dumps(
        {
            "sample_id": sample.sample_id,
            "label_id": (
                "class:dog" if plan.task_ref.startswith("classification") else None
            ),
            "objects": (
                []
                if plan.task_ref.startswith("classification")
                else [
                    {
                        "class_id": "class:dog",
                        "shape": shape,
                        "box": [3, 2, 7, 8],
                        "points": (
                            [[3, 2], [10, 2], [6, 10]] if shape == "polygon" else []
                        ),
                    },
                    {
                        "class_id": "class:cat",
                        "shape": shape,
                        "box": [20, 4, 6, 7],
                        "points": (
                            [[20, 4], [26, 4], [23, 11]] if shape == "polygon" else []
                        ),
                    },
                ]
            ),
        }
    )


MODEL = TaskModel("p", "vision", "Vision", True, False, "test")


def test_queue_uses_all_unlabeled_full_images_and_labeled_class_examples(dataset):
    store, artifacts = dataset
    before = store.revision
    plan = freeze_annotation_plan(store, ("class:cat", "class:dog"))
    assert [sample.sample_id for sample in plan.samples] == ["sample:1", "sample:2"]
    assert [example.sample.sample_id for example in plan.examples] == ["sample:0"]
    proposals = tuple(
        parse_proposal(
            response_for(plan, sample), plan=plan, sample=sample, shape="rect"
        )
        for sample in plan.samples
    )
    prepared = prepare_annotation_proposals(
        artifacts, plan, proposals, model=MODEL, shape="rect"
    )
    assert store.revision == before
    changed, receipt = apply_annotation_proposals(store, artifacts, plan, prepared)
    assert changed == ("sample:1", "sample:2") and artifacts.has_artifact(receipt)
    assert store.get_sample("sample:0").state.review_state.value == "unreviewed"
    for identity in changed:
        assert store.get_sample(identity).state.review_state.value == "needs_review"
        if isinstance(store, DetectionDraftStore):
            values = store.list_objects(identity)
            assert len(values) == 2
            assert values[0].bounds == GeometryBounds.from_xywh(3, 2, 7, 8)
            assert (
                parse_source_evidence_link(values[0].source_ref).artifact_ref == receipt
            )
        elif isinstance(store, SegmentationDraftStore):
            assert len(store.list_instances(identity)) == 2
    assert not freeze_annotation_plan(store, ("class:cat", "class:dog")).samples
    with pytest.raises(ValueError, match="changed"):
        apply_annotation_proposals(store, artifacts, plan, prepared)


def test_empty_and_stale_proposals_cannot_change_truth(dataset):
    store, artifacts = dataset
    plan = freeze_annotation_plan(store, ("class:cat", "class:dog"))
    sample = plan.samples[0]
    empty = parse_proposal(
        json.dumps({"sample_id": sample.sample_id, "objects": [], "label_id": None}),
        plan=plan,
        sample=sample,
        shape="rect",
    )
    with pytest.raises(ValueError, match="empty response"):
        prepare_annotation_proposals(
            artifacts, plan, (empty,), model=MODEL, shape="rect"
        )
    proposal = parse_proposal(
        response_for(plan, sample), plan=plan, sample=sample, shape="rect"
    )
    prepared = prepare_annotation_proposals(
        artifacts, plan, (proposal,), model=MODEL, shape="rect"
    )
    with pytest.raises(ValueError, match="different dataset plan"):
        apply_annotation_proposals(
            store, artifacts, replace(plan, job_id="another-job"), prepared
        )
    assert store.revision == plan.revision
    store.add_classes(
        (ImageClassDefinition("class:new", "New", "#ffffff"),),
        expected_revision=store.revision,
    )
    before = store.revision
    with pytest.raises(ValueError, match="changed"):
        apply_annotation_proposals(store, artifacts, plan, prepared)
    assert store.revision == before


def test_synthetic_import_has_provenance_and_no_invented_labels(dataset, tmp_path):
    import hashlib

    store, artifacts = dataset
    raw = png("orange")
    path = tmp_path / "generated.png"
    path.write_bytes(raw)
    candidate = GeneratedCandidate(
        "one",
        str(path),
        36,
        24,
        "sha256:" + hashlib.sha256(raw).hexdigest(),
        "p",
        "image-model",
        "req1",
    )
    before = store.revision
    samples = prepare_generated_import(
        artifacts, (candidate,), job_id="job1", prompt_sha256="sha256:" + "f" * 64
    )
    assert store.revision == before
    ids = commit_generated_import(
        store, samples, draft_id=store.draft_id, revision=before
    )
    sample = store.get_sample(ids[0])
    evidence = parse_source_evidence_link(sample.source_ref)
    assert evidence.split_group_id == "synthetic:job1"
    assert artifacts.load_json(evidence.artifact_ref)["provenance"]["synthetic"] is True
    assert (
        sample.state.label_id is None
        if isinstance(store, ClassificationDraftStore)
        else sample.state.disposition.value == "unannotated"
    )


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
def test_domain_rolls_back_the_whole_annotation_batch_on_owner_mismatch(
    dataset, monkeypatch
):
    store, artifacts = dataset
    plan = freeze_annotation_plan(store, ("class:cat", "class:dog"))
    proposals = tuple(
        parse_proposal(response_for(plan, s), plan=plan, sample=s, shape="rect")
        for s in plan.samples
    )
    prepared = prepare_annotation_proposals(
        artifacts, plan, proposals, model=MODEL, shape="rect"
    )
    original = store.add_object

    def corrupt(definition, **kwargs):
        result = original(definition, **kwargs)
        return (
            replace(result, class_id="class:cat")
            if definition.sample_id == "sample:2"
            else result
        )

    monkeypatch.setattr(store, "add_object", corrupt)
    with pytest.raises(ValueError, match="differs"):
        apply_annotation_proposals(store, artifacts, plan, prepared)
    assert store.revision == plan.revision
    assert not store.list_objects("sample:1") and not store.list_objects("sample:2")


@pytest.fixture
def dataset_ui(dataset, qtbot, monkeypatch):
    from learning_workspace.dataset_assistant import controller as module

    store, artifacts = dataset
    settings = Settings()
    settings.set_setting("ai_agent.enabled", True)
    settings.set_setting("ai_agent.context.allow_images", True)
    settings.set_setting(
        "ai_agent.context.default_payload_mode", "text_with_images"
    )
    settings.set_setting(
        "llm.profiles",
        {
            "p": {
                "label": "Local",
                "kind": "direct",
                "model": "vision",
                "api_base": "http://localhost:1234",
            }
        },
    )
    main = QMainWindow()
    qtbot.addWidget(main)
    workspace = QObject()
    workspace.current_store, workspace._artifacts, workspace.scope_root = (
        store,
        artifacts,
        artifacts.root_dir,
    )
    workspace._settings_manager, workspace._main_window = settings, main
    workspace._training_data_locked = lambda: False
    from training_experiments.training_mode_policy import require_current_profile_action_allowed
    workspace._require_mode_action = lambda action_id, task_ref="": require_current_profile_action_allowed("general", action_id, task_ref=task_ref)
    workspace._require_dataset_mutation = lambda action_id="annotation.manual": workspace._require_mode_action(action_id, task_ref=store.summary().task_ref)
    workspace.training_panel = SimpleNamespace(training_task_ref=store.summary().task_ref)
    opened = []
    workspace._open_sample = opened.append
    workspace._on_dataset_changed = lambda: None
    workspace.dataset_panel = SimpleNamespace(refresh_after_import=lambda: None)
    generation_model = TaskModel("p", "image-generator", "Images", False, True, "test")
    monkeypatch.setattr(
        module,
        "discover_task_models",
        lambda *a, **kw: TaskModelCatalog((MODEL, generation_model)),
    )
    controller = module.DatasetAssistantController(workspace)
    controller.open()
    qtbot.addWidget(controller.dialog)
    qtbot.waitUntil(lambda: len(controller._models) == 2)
    controller.dialog.models["annotation"].setCurrentIndex(1)
    controller.dialog.models["generation"].setCurrentIndex(1)
    yield controller, settings, generation_model, opened
    controller.shutdown()


@pytest.mark.parametrize("task_index", [0, 1])
def test_dataset_assistant_preserves_widget_size_and_can_be_captured(qtbot, task_index):
    from PySide6.QtCore import QSize
    from application_test_lab.guided_tour.window_capture import capture_window
    from learning_workspace.dataset_assistant.dialog import DatasetAssistantDialog

    dialog = DatasetAssistantDialog()
    qtbot.addWidget(dialog)
    dialog.tabs.setCurrentIndex(task_index)
    dialog.show()
    qtbot.waitExposed(dialog)

    size = dialog.size()
    assert isinstance(size, QSize)
    assert size == dialog.rect().size()
    capture = capture_window(dialog)
    assert capture.bounds.size() == size
    assert not capture.image.isNull()
    assert capture.image.width() >= size.width()
    assert capture.image.height() >= size.height()


def test_demonstration_waits_for_owner_review_state_after_last_worker(
    dataset, dataset_ui, qtbot, monkeypatch
):
    from application_test_lab.journeys.agent_annotation import _annotation_task_finished
    from learning_workspace.dataset_assistant import controller as module

    controller, _, _, _ = dataset_ui
    revision = dataset[0].revision
    window = SimpleNamespace(is_chat_busy=lambda: False)
    pending = []
    single_shot = module.QTimer.singleShot

    def defer_next(*args):
        if args[-1] == controller._next:
            pending.append(args[-1])
        else:
            single_shot(*args)

    def invoke(_runtime, request):
        payload = json.loads(request.user_prompt)
        return LLMInvokeResponse(
            response_for(SimpleNamespace(task_ref=payload["task_ref"]),
                         SimpleNamespace(sample_id=payload["sample_id"]), payload["shape"]),
            "p", "vision", image_sent=True,
        )

    monkeypatch.setattr(module.QTimer, "singleShot", defer_next)
    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.invoke", invoke)
    controller.start("annotation")
    for count in (1, 2):
        qtbot.waitUntil(lambda: not controller.jobs.is_running
                       and len(controller._results) == count and bool(pending), timeout=10000)
        assert controller.task_status(controller._job_id)["state"] == "running"
        assert not _annotation_task_finished(controller, window)
        if count == 2:
            assert not controller._queue  # Previous demonstration gate passed here.
        pending.pop(0)()
    assert controller.task_status(controller._job_id)["state"] == "reviewing"
    assert _annotation_task_finished(controller, window)
    assert dataset[0].revision == revision


def test_dialog_runs_annotation_off_gui_thread_reviews_and_applies(
    dataset, dataset_ui, qtbot, monkeypatch
):
    store, artifacts = dataset
    controller, settings, generation_model, opened = dataset_ui
    paths = []

    def invoke(runtime, request):
        assert QThread.currentThread() is not QApplication.instance().thread()
        paths.extend(request.image_paths)
        assert len(request.image_paths) == 2
        assert request.preserve_image_resolution
        payload = json.loads(request.user_prompt)
        with Image.open(request.image_paths[0]) as image:
            assert image.size == (36, 24)
        assert payload["second_image_example_tiles"] == [
            {"tile": 1, "class_id": "class:cat"}
        ]
        return LLMInvokeResponse(
            response_for(
                SimpleNamespace(task_ref=payload["task_ref"]),
                SimpleNamespace(sample_id=payload["sample_id"]),
                payload["shape"],
            ),
            "p",
            "vision",
            image_sent=True,
        )

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.invoke", invoke)
    try:
        dialog = controller.dialog
        before = store.revision
        controller.start("annotation")
        qtbot.waitUntil(
            lambda: not controller.jobs.is_running and len(controller._results) == 2,
            timeout=10000,
        )
        qtbot.waitUntil(lambda: not dialog._busy)
        assert store.revision == before
        assert not settings.get_setting("llm.roles.agent.model_id")
        assert dialog.models["generation"].currentData() == generation_model
        dialog.results.setCurrentRow(0)
        qtbot.waitUntil(lambda: bool(dialog.preview.scene().items()))
        if isinstance(store, DetectionDraftStore):
            output = (
                Path(__file__).resolve().parents[1]
                / ".tmp-py/assistant-queue/dataset-assistant-ui.png"
            )
            assert dialog.grab().save(str(output))
        dialog.results.item(0).setCheckState(Qt.CheckState.Checked)
        controller.apply()
        qtbot.waitUntil(
            lambda: not controller.jobs.is_running and bool(opened), timeout=10000
        )
        assert store.revision > before
        assert len(controller._results) == 1
        dialog.results.item(0).setCheckState(Qt.CheckState.Checked)
        controller.apply()
        qtbot.waitUntil(
            lambda: not controller.jobs.is_running and not controller._results,
            timeout=10000,
        )
        assert len(paths) == 4  # two model calls; partial review did not invoke again
        assert paths and all(not Path(path).exists() for path in paths)
    finally:
        controller.shutdown()


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
def test_generation_ui_stages_reviews_and_imports_selected_images(
    dataset, dataset_ui, qtbot, monkeypatch
):
    import base64
    from llm.core.image_generation import normalize_generated_image

    store, artifacts = dataset
    controller, settings, generation_model, opened = dataset_ui
    calls = []

    def generate(runtime, selection, profile, **kwargs):
        assert QThread.currentThread() is not QApplication.instance().thread()
        assert selection == generation_model
        assert kwargs["size"] == "1536x1024"
        calls.append(kwargs["prompt"])
        return normalize_generated_image(
            base64.b64encode(png("purple" if len(calls) == 1 else "yellow")).decode(),
            profile_id=selection.profile_id,
            model_id=selection.model_id,
            request_id=f"request{len(calls)}",
        )

    monkeypatch.setattr(
        "llm.core.image_generation.ImageGenerationRuntime.generate", generate
    )
    dialog = controller.dialog
    dialog.count.setValue(2)
    dialog.generation_size_combo.setCurrentText("1536x1024")
    dialog.generation_prompt.setPlainText("Кошки и собаки на разных фонах")
    before = store.revision
    controller.start("generation")
    qtbot.waitUntil(
        lambda: not controller.jobs.is_running
        and len(controller._results) == 2
        and not dialog._busy,
        timeout=10000,
    )
    assert store.revision == before
    staged_paths = [Path(c.path) for c in controller._results.values()]
    assert all(p.is_file() for p in staged_paths)
    dialog.results.setCurrentRow(0)
    qtbot.waitUntil(lambda: bool(dialog.preview.scene().items()))
    dialog.results.item(0).setCheckState(Qt.CheckState.Checked)
    controller.apply()
    qtbot.waitUntil(
        lambda: not controller.jobs.is_running and bool(opened), timeout=10000
    )
    assert len(controller._results) == 1 and len(calls) == 2
    sample = store.get_sample(opened[0])
    assert sample.state.disposition.value == "unannotated"
    assert parse_source_evidence_link(sample.source_ref).split_group_id.startswith(
        "synthetic:"
    )
    dialog.close()
    qtbot.waitUntil(lambda: not controller.preview_jobs.is_running)
    assert all(not path.exists() for path in staged_paths)


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
def test_dataset_change_cancels_inflight_annotation_without_import(
    dataset, dataset_ui, qtbot, monkeypatch
):
    from threading import Event

    store, _ = dataset
    controller, _, _, _ = dataset_ui
    entered = Event()
    paths = []

    def invoke(runtime, request):
        paths.extend(request.image_paths)
        entered.set()
        while not request.cancel_requested():
            Event().wait(0.01)
        return LLMInvokeResponse("", "p", "vision", image_sent=True)

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.invoke", invoke)
    controller.start("annotation")
    qtbot.waitUntil(entered.is_set)
    store.add_classes(
        (ImageClassDefinition("class:change", "Changed", "#ffffff"),),
        expected_revision=store.revision,
    )
    changed_revision = store.revision
    qtbot.waitUntil(
        lambda: not controller.jobs.is_running and not controller._results,
        timeout=10000,
    )
    assert store.revision == changed_revision and not store.list_objects("sample:1")
    assert paths and all(not Path(path).exists() for path in paths)


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
@pytest.mark.parametrize("change", ["class", "coordinates", "shape", "polygon"])
def test_invalid_model_regions_are_rejected_at_domain_boundary(dataset, change):
    store, _ = dataset
    plan = freeze_annotation_plan(store, ("class:cat", "class:dog"))
    sample = plan.samples[0]
    payload = json.loads(response_for(plan, sample))
    shape = "rect"
    region = payload["objects"][0]
    if change == "class":
        region["class_id"] = "class:unrequested"
    elif change == "coordinates":
        region["box"] = [35, 10, 8, 8]
    elif change == "shape":
        region["shape"] = "ellipse"
    else:
        shape = "polygon"
        region["shape"] = shape
        region["points"] = [[1, 1], [12, 12], [1, 12], [12, 1]]
    with pytest.raises(ValueError):
        parse_proposal(json.dumps(payload), sample=sample, plan=plan, shape=shape)


@pytest.mark.parametrize("dataset", [DetectionDraftStore], indirect=True)
@pytest.mark.parametrize(
    "locale,title",
    [
        ("ru_RU", "Ассистент датасета"),
        ("en_US", "Dataset assistant"),
        ("zh_CN", "数据集助手"),
    ],
)
def test_dataset_dialog_retranslates_without_changing_job_model(
    dataset_ui, locale, title
):
    controller, _, generation_model, _ = dataset_ui
    translator = QTranslator()
    assert translator.load(
        str(Path(__file__).resolve().parents[1] / f"i18n/{locale}_auto.qm")
    )
    QApplication.installTranslator(translator)
    try:
        QApplication.sendEvent(controller.dialog, QEvent(QEvent.Type.LanguageChange))
        assert controller.dialog.windowTitle() == title
        assert controller.dialog.models["generation"].currentData() == generation_model
        assert controller.dialog.minimumSizeHint().width() < 1000
        assert controller.dialog.minimumSizeHint().height() < 800
    finally:
        QApplication.removeTranslator(translator)
