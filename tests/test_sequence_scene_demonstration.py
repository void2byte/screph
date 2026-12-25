"""Real native scene processing and honest acceptance gates for the P0 lesson."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from application_test_lab.sequence_scene_demo.content import SCENARIO_ID, SCENES
from application_test_lab.sequence_scene_demo.evidence import (
    PROVIDER, SequenceDemoOwnerGap, presentation_evidence, require_reachable_runs, verify_boundary_markers,
    verify_experiment, verify_observations, verify_pair, verify_run, verify_saved_read,
)
from application_test_lab.sequence_scene_demo.fixture import (
    COUNT, copy_fixture, frame_pixels, verify_fixture, write_fixture,
)
from application_test_lab.sequence_scene_demo.gestures import click_plot_frame
from application_test_lab.sequence_scene_demo.source import qimage_rgb_digest
from screen_selector.capture.application.temporal_reader import (
    ImageSequenceTemporalFrameReader, TemporalInputEntry, TemporalInputSnapshot, TemporalReadSpec,
)
from screen_selector.capture.application.temporal_source_service import (
    CaptureSourceFrameResolver, RegisteredTemporalSource,
)
from screen_selector.capture.domain.external_sources import MediaSourceSpec, SOURCE_KIND_IMAGE_FOLDER
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.providers import build_default_temporal_provider_registry
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.sequences.adapters.experiment import SequenceExperimentAdapter
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.contracts import SequenceContext, SequenceScope, SequenceSelection
from screen_selector.cv.sequences.input_focus import resolve_sequence_active_input
from screen_selector.cv.sequences.profile_projection import project_temporal_providers
from screen_selector.cv.sequences.ui.plot_view import SequencePlotView
from screen_selector.cv.temporal.contracts import TemporalProjectBinding, TemporalRunSpec
from screen_selector.cv.temporal.service import TemporalRunService


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    root = tmp_path_factory.mktemp("sequence-scenes")
    manifest, truth, paths = copy_fixture(root / "inputs")
    source = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path=str(paths[0].parent),
                             resolved_frame_paths=tuple(str(path) for path in paths))
    refs = tuple(SourceFrameRef(source.asset_id, source.asset_revision_id, source_frame_ordinal=i)
                 for i in range(COUNT))
    frozen = TemporalInputSnapshot("fixture_frozen_once", tuple(
        TemporalInputEntry(i, ref, TimelinePlacement("scene-timeline", 1, source.clip_id, i, ref))
        for i, ref in enumerate(refs)), "scene-timeline", 1)
    context = SequenceContext(str(root / "project.json"), 1, "scene-timeline", 1, COUNT,
                              SequenceScope(0, COUNT - 1, 9))
    store = TemporalRunStoreService(root / "temporal")
    service = TemporalRunService(store)
    registry = build_default_temporal_provider_registry()
    query = SequenceResultQueryAdapter(store.query_service(), require_output_schema_presentation=True)
    receipts, samples = {}, {}
    for label, gap, expected in (("A", 8, (4,)), ("B", 3, (4, 9))):
        reader = ImageSequenceTemporalFrameReader(CaptureSourceFrameResolver((RegisteredTemporalSource(source),)))
        spec = TemporalRunSpec(label, PROVIDER, frozen, {"threshold": .35, "minimum_gap": gap},
                               project_binding=TemporalProjectBinding(context.project_ref, 1))
        outcome = service.execute(run_spec=spec, reader=reader,
                                  read_spec=TemporalReadSpec(frozen, reader.implementation_id),
                                  processor=registry.create(PROVIDER))
        assert outcome.status.value == "completed"
        detail = query.get_context_run_detail(context, label)
        samples[label] = query.query_context_observation_window(context, label, start_frame=0,
                                                                end_frame=COUNT - 1, output_kind="scene_boundary")
        receipts[label] = verify_run(detail, samples[label], frozen, store.query_service().get_run_config(label),
                                     gap=gap, expected_boundaries=expected)
    descriptor = next(item for item in registry.descriptors() if item.provider_id == PROVIDER)
    card = project_temporal_providers((descriptor,))[0]
    active = resolve_sequence_active_input(context, card.input_policy)
    selection = SequenceSelection(context.digest, 1, "B", 9, input_ref=active.input_ref,
                                  output_kind="scene_boundary")
    presentation = query.query_context_presentation(context, "B", selection=selection)
    experiment = SequenceExperimentAdapter(query)
    baseline = experiment.pin_baseline(context, "A")
    comparison = experiment.compare_runs(context, baseline, "B")
    sample = experiment.compare_selected_input(context, baseline, comparison, selection, presentation)
    return dict(manifest=manifest, truth=truth, frozen=frozen, context=context, receipts=receipts,
                samples=samples, selection=selection, presentation=presentation, experiment=experiment,
                baseline=baseline, comparison=comparison, sample=sample, store=store)


def test_fixture_is_reproducible_and_ground_truth_is_independent(tmp_path):
    manifest, truth, paths = copy_fixture(tmp_path / "source")
    assert truth["boundary_frames"] == [4, 9]
    assert truth["ui_frame_numbers"] == [5, 10]
    assert manifest["third_party_assets"] == []
    assert manifest["generator_sha256"] == sha256(Path("application_test_lab/sequence_scene_demo/fixture.py").read_text("utf-8").encode("utf-8")).hexdigest()
    for index, path in enumerate(paths):
        pixels = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        assert np.array_equal(pixels, frame_pixels(index))
        assert qimage_rgb_digest(QImage(str(path))) == manifest["frames"][index]["rgb_sha256"]
    manifest_path = paths[0].parent / "manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    assert b"\r" not in manifest_bytes
    assert write_fixture(paths[0].parent) == manifest
    assert manifest_path.read_bytes() == manifest_bytes
    paths[9].write_bytes(paths[0].read_bytes())
    with pytest.raises(AssertionError, match="integrity"):
        verify_fixture(paths[0].parent)


def test_real_native_runs_miss_then_recover_only_the_second_cut(runs):
    receipts = runs["receipts"]
    pair = verify_pair(receipts["A"], receipts["B"])
    assert pair["changed_parameter"] == "minimum_gap"
    assert [row["index"] for row in receipts["A"]["observations"] if row["boundary"]] == [4]
    assert [row["index"] for row in receipts["B"]["observations"] if row["boundary"]] == [4, 9]
    assert receipts["A"]["observations"][9]["score"] == receipts["B"]["observations"][9]["score"]
    assert receipts["A"]["observations"][9]["score"] > .35
    assert all(not row["boundary"] for row in receipts["B"]["observations"] if row["index"] not in {4, 9})


def test_assertion_rejects_swapped_source_frame_even_when_scores_look_right(runs):
    samples = list(runs["samples"]["B"])
    observation = replace(samples[9].observations[0], source_frame_ref=runs["frozen"].entries[4].source_frame_ref)
    samples[9] = replace(samples[9], observations=(observation,))
    with pytest.raises(AssertionError, match="SourceFrameRef"):
        verify_observations(samples, runs["frozen"], expected_boundaries=(4, 9))


def test_assertion_rejects_a_second_parameter_change(runs):
    candidate = deepcopy(runs["receipts"]["B"])
    candidate["config"]["params"]["threshold"] = .1
    with pytest.raises(AssertionError, match="more than minimum_gap"):
        verify_pair(runs["receipts"]["A"], candidate)


@pytest.mark.parametrize("fault", ["configuration", "input_identity", "both"])
def test_candidate_failure_records_configuration_and_input_identity_separately(runs, monkeypatch, fault):
    from types import SimpleNamespace
    from application_test_lab.sequence_scene_demo import navigation

    before = dict(params={"threshold": .35, "minimum_gap": 8}, direction="forward", stride=1)
    after = deepcopy(before)
    after["params"]["minimum_gap"] = 3
    if fault in {"configuration", "both"}:
        after["params"]["threshold"] = .4
    original = runs["frozen"]
    current = replace(original, snapshot_id="refrozen-input") if fault != "configuration" else original
    configuration = [before]

    def edit(_ex, _control, value):
        assert value == 3
        configuration[0] = after
        yield from ()

    monkeypatch.setattr(navigation, "enter_number", edit)
    monkeypatch.setattr(navigation, "parameter_space", lambda *_: iter(()))
    ex = SimpleNamespace(final_evidence={}, wait=lambda predicate, *_: predicate,
                         presentation=SimpleNamespace(click=lambda *_: iter(())))
    workspace = SimpleNamespace(pin_baseline_button=object(),
        snapshot=SimpleNamespace(baseline_ref=SimpleNamespace(run_id="A")),
        inline_settings=SimpleNamespace(handoff=SimpleNamespace(
            input_snapshot=current, request=SimpleNamespace(request_revision=3))))
    nav = SimpleNamespace(ex=ex, workspace=workspace, frozen=original,
        runs={"A": {"detail": {"run_id": "A"}}}, result_tab=lambda *_: iter(()),
        host=SimpleNamespace(sequence_configuration=lambda: configuration[0],
                             sequence_parameter_widget=lambda _: object()),
        run=lambda *_: pytest.fail("An invalid candidate must not start run B"))
    flow = navigation.SequenceSceneNavigation.candidate(nav)
    assert next(flow)()
    assert next(flow)()
    expected = (AssertionError, "another execution setting") if fault != "input_identity" else (
        SequenceDemoOwnerGap, "original frozen input")
    with pytest.raises(expected[0], match=expected[1]):
        next(flow)
    check = ex.final_evidence["sequence_candidate_input_check"]
    assert check["before_configuration"] == before and check["after_configuration"] == after
    assert check["configuration_unchanged_except_gap"] is (fault == "input_identity")
    assert check["frozen_snapshot_equal"] is (fault == "configuration")
    assert check["original_snapshot_id"] == original.snapshot_id
    assert check["current_snapshot_id"] == current.snapshot_id
    assert check["exact_entries_equal"] and check["timeline_equal"]
    assert check["original_frame_count"] == check["current_frame_count"] == 13
    assert nav.frozen is original and workspace.inline_settings.handoff.input_snapshot is current


@pytest.mark.parametrize("frame", [0, 4, 9, 12])
def test_real_plot_click_activates_the_expected_frame(qtbot, runs, frame):
    from types import SimpleNamespace
    plot = SequencePlotView()
    qtbot.addWidget(plot)
    plot.resize(640, 220)
    output = runs["presentation"].output_presentation
    plot.set_series(output.series, boolean_lanes=output.boolean_lanes)
    plot.show()
    # Native selection clears/reloads the result while cursor feedback still
    # resolves the clicked target. It must not read the cleared series again.
    plot.frame_activated.connect(lambda _: plot.set_series(()))
    def click(widget, *, position):
        before = position()
        qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=before)
        assert not plot.series
        assert position() == before
        yield from ()
    ex = SimpleNamespace(presentation=SimpleNamespace(click=click))
    with qtbot.waitSignal(plot.frame_activated) as signal:
        list(click_plot_frame(ex, plot, frame))
    assert signal.args == [frame]


def test_real_compare_keeps_boolean_boundary_separate_from_unchanged_score(runs):
    comparison = runs["sample"]
    assert runs["comparison"].status.value == "ready"
    assert runs["comparison"].input_compatible
    assert comparison.status.value == "ready"
    values = {value.column.path: value for value in comparison.values}
    assert values["score"].baseline_value == values["score"].candidate_value
    assert values["boundary"].baseline_value is False
    assert values["boundary"].candidate_value is True
    assert comparison.input_kind == "sample"


def test_native_frame_experiment_preserves_actual_selected_cut(runs):
    manifest = runs["experiment"].build_manifest(runs["context"], runs["baseline"], runs["comparison"],
                                                runs["selection"], runs["sample"])
    verify_experiment(manifest, runs["receipts"]["A"], runs["receipts"]["B"])
    assert manifest.schema_version == "sequence-experiment-manifest.v2"
    assert manifest.baseline.run_id == "A"
    assert manifest.candidate.run_id == "B"
    assert manifest.selected_input.input_kind == "frame"
    assert manifest.selected_input.start_frame == manifest.selected_input.end_frame == 9
    assert manifest.selected_input.anchor_frame == 9


def test_reopened_owner_reads_all_scene_dependencies_across_session_generation(runs):
    from types import SimpleNamespace
    from project_core.storage import ArtifactStore
    from screen_selector.cv.sequences.adapters.experiment_read import read_saved_experiment
    from screen_selector.cv.sequences.experiment_manifest import SequenceExperimentLibrary
    from screen_selector.cv.temporal.project_query import ProjectBoundTemporalRunQueryService
    from screen_selector.selector.persistence.sequence_experiment_artifacts import (
        SelectorSequenceExperimentPersistenceAdapter, write_sequence_experiment_project_artifact,
    )
    manifest = runs["experiment"].build_manifest(runs["context"], runs["baseline"], runs["comparison"],
                                                runs["selection"], runs["sample"])
    library = SequenceExperimentLibrary(project_id="scene-demo-test", experiments=(manifest,))
    project = Path(runs["context"].project_ref)
    ref = write_sequence_experiment_project_artifact(artifact_store=ArtifactStore(project.parent / "artifacts"),
        library_payload=library.to_dict(), project_id=library.project_id)
    state = dict(payload=library.to_dict(), artifact_ref=ref["artifact_ref"], content_hash=ref["content_hash"], error="")
    reopened = replace(runs["context"], project_revision=runs["context"].project_revision + 1)
    manager = SimpleNamespace(current_project_id=library.project_id, current_project_dir=str(project.parent),
        current_artifact_root_rel="artifacts", canvas_controller=SimpleNamespace(_project_generation=reopened.project_revision),
        get_current_sequence_experiment_library_state=lambda: deepcopy(state))
    owner = SelectorSequenceExperimentPersistenceAdapter(manager, current_project_ref=lambda: str(project))
    current_query = ProjectBoundTemporalRunQueryService(runs["store"].query_service(),
        lambda: TemporalProjectBinding(str(project), reopened.project_revision))
    with pytest.raises(SequenceDemoOwnerGap, match="another project revision"):
        require_reachable_runs(manifest, current_query, runs["frozen"], boundary_frames=(4, 9))
    scope = owner.issue_experiment_read(reopened, manifest.experiment_id)
    with current_query.immutable_experiment_reader(scope.authority).operation() as operation:
        receipts = require_reachable_runs(manifest, operation, runs["frozen"], boundary_frames=(4, 9))
    read = read_saved_experiment(scope, SequenceResultQueryAdapter(current_query,
                                                                 require_output_schema_presentation=True))
    assert verify_saved_read(read, manifest, receipts)["minimum_gap"] == (8, 3)
    assert read.status.value == "ready" and not read.navigation_available
    assert read.origin_context.source_frame_count == COUNT
    for label, presentation in (("A", read.baseline_presentation), ("B", read.candidate_presentation)):
        assert len(receipts[label]["observations"]) == COUNT
        assert receipts[label]["config"]["params"] == runs["receipts"][label]["config"]["params"]
        assert [row.timeline_frame_index for row in presentation.output_presentation.rows] == [9]
        verify_boundary_markers(presentation.output_presentation.boolean_lanes, receipts[label]["observations"])

    # Current owner projections freeze nested JSON dictionaries. Reporting must
    # retain those values without deepcopy/pickle or weakening their immutability.
    payload = presentation_evidence(read)
    assert json.loads(json.dumps(payload, allow_nan=False)) == payload
    assert payload["status"] == "ready" and payload["experiment_id"] == manifest.experiment_id
    for key in ("baseline_presentation", "candidate_presentation"):
        values = payload[key]["active_samples"][0]["observations"][0]["typed_values"]
        frozen_values = getattr(read, key).active_observations[0].typed_values
        assert set(values) == set(frozen_values)
        assert [(field["path"], field.get("value")) for field in values["fields"]] == [
            (field["path"], field.get("value")) for field in frozen_values["fields"]]
    original = read.candidate_presentation.active_observations[0].typed_values
    with pytest.raises(TypeError):
        original["report_probe"] = "changed"
    payload["candidate_presentation"]["active_samples"][0]["observations"][0]["typed_values"]["report_probe"] = "changed"
    assert "report_probe" not in original


def test_new_script_and_speech_are_registered_without_audio_generation():
    from application_test_lab.demo_script_catalog import scene_cards
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.demonstration_speech import description_speech
    demo = next(item for item in DEMONSTRATIONS if item.scenario_id == SCENARIO_ID)
    assert demo.narration_enabled and not demo.show_hints
    plan = demo_plan((SCENARIO_ID,), {})
    assert plan.scenario_ids == (SCENARIO_ID,)
    cards = scene_cards(SCENARIO_ID)
    assert {card.key for card in cards} >= {scene.surface for scene in SCENES}
    texts = set(source_texts((SCENARIO_ID,), include_launch_notice=False).values())
    assert {description_speech(scene.speech_text) for scene in SCENES} <= texts
    distribution = json.loads(Path("application_test_lab/distribution.json").read_text("utf-8"))
    assert "application_test_lab/fixtures/sequence_scenes" in distribution["directories"]


def test_overdue_native_worker_keeps_input_and_parameters_until_owner_finishes(monkeypatch, qapp, tmp_path):
    from types import SimpleNamespace
    from application_test_lab.sequence_scene_demo import execution
    calls, scheduled = [], []
    controller = SimpleNamespace(is_running=True, active_run_id="owned-run")
    nav = SimpleNamespace(host=SimpleNamespace(controller=controller),
        workspace=SimpleNamespace(cancel_owned_execution=lambda run: calls.append(("cancel", run))),
        dialogs=SimpleNamespace(close=lambda: calls.append("dialogs")),
        capture_scope=SimpleNamespace(close=lambda: calls.append("input")))
    ex = execution.SequenceSceneExecution(SimpleNamespace(workspace_root=tmp_path, session_tainted=False), parameters={})
    ex.navigation = nav
    now = [100.0]
    monkeypatch.setattr(execution, "monotonic", lambda: now[0])
    monkeypatch.setattr(execution.QTimer, "singleShot", lambda ms, callback: scheduled.append((ms, callback)))
    monkeypatch.setattr(execution.ProgramOverviewExecution, "_finish", lambda *args, **kwargs: calls.append("restore"))
    ex._finish("cancel requested")
    now[0] = 109.0
    scheduled.pop()[1]()
    assert calls == [("cancel", "owned-run")]
    assert ex.context.session_tainted
    assert ex.final_evidence["sequence_cleanup"]["input_retained"]
    assert "input is retained" in ex._sequence_finish[0]
    controller.is_running = False
    scheduled.pop()[1]()
    assert calls == [("cancel", "owned-run"), "dialogs", "input", "restore"]


@pytest.mark.parametrize("refused", [False, True])
def test_scene_cleanup_disconnects_open_observers_before_canvas_restore(monkeypatch, qapp, tmp_path, refused):
    from types import SimpleNamespace
    from application_test_lab.sequence_scene_demo import execution
    from application_test_lab.sequence_scene_demo.source import SceneCaptureScope
    calls, final_errors = [], []
    ex = execution.SequenceSceneExecution(SimpleNamespace(workspace_root=tmp_path, session_tainted=False), parameters={})
    scope = object.__new__(SceneCaptureScope)
    scope.ex, scope.closed = ex, False
    def confirm():
        calls.append("confirm")
        if refused:
            raise AssertionError("foreign source")
    def detach():
        calls.append("disconnect")
        ex.final_evidence["sequence_reopen_ownership"] = {}
    scope.confirm_project_open_capture = confirm
    scope._reopen = SimpleNamespace(candidate="candidate", disconnect_observers=detach, reject=lambda _: None)
    def release(self):
        calls.append("clear-owned-capture")
        self.closed = True
    def finish(_self, error, *_args, **_kwargs):
        calls.append("restore-canvas")
        final_errors.append(error)
    monkeypatch.setattr(execution.ProgramOverviewExecution, "_finish", finish)
    monkeypatch.setattr(SceneCaptureScope.__mro__[1], "close", release)
    ex.navigation = SimpleNamespace(host=SimpleNamespace(controller=SimpleNamespace(is_running=False)),
        dialogs=SimpleNamespace(close=lambda: calls.append("close-dialogs")), capture_scope=scope)
    ex._finish("Sequence readiness timed out")
    assert calls[0:2] == ["close-dialogs", "confirm"]
    assert calls[-2:] == ["disconnect", "restore-canvas"]
    assert ("clear-owned-capture" in calls) is not refused
    assert ex.context.session_tainted is refused
    assert final_errors[0].startswith("Sequence readiness timed out")
    assert ("foreign source" in final_errors[0]) is refused


def test_numeric_gesture_uses_the_native_russian_decimal_separator(qtbot):
    from types import SimpleNamespace
    from PySide6.QtCore import QLocale
    from PySide6.QtWidgets import QLineEdit, QVBoxLayout, QWidget
    from application_test_lab.sequence_scene_demo.gestures import enter_number
    from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
    window = QWidget()
    qtbot.addWidget(window)
    window.setLocale(QLocale(QLocale.Language.Russian))
    layout = QVBoxLayout(window)
    descriptor = next(item for item in build_default_temporal_provider_registry().descriptors()
                      if item.provider_id == PROVIDER)
    param = next(item for item in descriptor.params if item.name == "threshold")
    control = NumericParamControl(param, .8, window)
    layout.addWidget(control)
    layout.addWidget(QLineEdit(window))
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    commits = []
    control.valueCommitted.connect(lambda old, new: commits.append((old, new)))
    def click(widget):
        qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)
        yield from ()
    ex = SimpleNamespace(presentation=SimpleNamespace(click=click), wait=lambda predicate, *_: predicate)
    predicates = list(enter_number(ex, control, .35))
    assert all(predicate() for predicate in predicates)
    assert control.value() == .35
    assert commits == [(.8, .35)]
