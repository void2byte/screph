"""Result-readiness and visible freshness contracts of the native ROS film."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage

from application_test_lab.ros_film.consumer_view import ConsumerView
from application_test_lab.ros_film.story import SURFACES, present_story


@pytest.mark.parametrize("bad_restore", [False, True])
def test_gallery_restoration_republishes_exact_final_contours_for_save(monkeypatch, bad_restore):
    from application_test_lab.ros_film.navigation import RosFilmNavigation
    from screen_selector.cv.panel import constants
    params = {"threshold1": 20, "contour_area_min": 40000.0, "contour_area_max": 90000.0}
    current = dict(params)
    panel = SimpleNamespace(method_params_editor=SimpleNamespace(get_params=lambda: dict(current)))
    monkeypatch.setattr(constants, "get_current_algo_mode_key", lambda value: "Contours")
    monkeypatch.setattr(constants, "get_current_algo_ui_mode", lambda value: "single_method")
    refinement = {"after": {"method": "Contours", "parameters": dict(params)}, "verified_run_id": "old-manual"}
    nav = RosFilmNavigation.__new__(RosFilmNavigation)
    nav.actions, nav.presenting = object(), True
    nav.ex = SimpleNamespace(panel=panel, final_evidence={"manual_cv_refinement": deepcopy(refinement)})
    runs = {"plate_contours": {"run_id": "old-manual"}}
    events = []

    def restore():
        events.append("gallery_restored")
        if bad_restore:
            current["contour_area_min"] = 3000.0
        yield "native-gallery-close"
        return [{"single_contours_restored": True}]

    def apply(phase, count, *, actions, present):
        assert actions is nav.actions and present
        assert events == ["gallery_restored"]
        assert (phase, count) == ("plate_contours", 2)
        events.append("native-final-apply")
        yield "native-apply-click"
        runs[phase] = {"run_id": "new-final-contours", "accepted_publication": True,
                       "parameters": dict(current), "recipe_sha256": "exact-new-recipe"}
        return [runs[phase]]

    nav.pipeline = SimpleNamespace(inspect_restore=restore)
    nav.parts = SimpleNamespace(runs=runs, apply=apply)
    if bad_restore:
        with pytest.raises(AssertionError, match="unchanged refined Contours"):
            list(nav.inspect_pipeline())
        assert events == ["gallery_restored"] and runs["plate_contours"]["run_id"] == "old-manual"
        assert "final_cv_export_run" not in nav.ex.final_evidence
    else:
        assert list(nav.inspect_pipeline()) == ["native-gallery-close", "native-apply-click"]
        assert events == ["gallery_restored", "native-final-apply"]
        assert nav.ex.final_evidence["final_cv_export_run"]["saved_run_id"] == runs["plate_contours"]["run_id"]
        assert nav.ex.final_evidence["final_cv_export_run"]["parameters"] == params
        assert nav.ex.final_evidence["manual_cv_refinement"] == refinement


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "source.png"
    image = QImage(240, 140, QImage.Format.Format_RGB888)
    image.fill(0xA0A0A0)
    assert image.save(str(path))
    return path


def receipt():
    geometry = dict(coordinate_space="source_image", units="px", boundary_px=[[20,20],[100,20],[100,60],[20,60]],
        rotated_rectangle_px=[[20,20],[100,20],[100,60],[20,60]], center_px=[60,40],
        area_px2=3200, orientation_deg=0, length_px=80, width_px=40)
    return dict(transport="DDS", status="ok", geometries=[geometry], executor_pid=101, consumer_pid=202,
        entrypoint="pipeline:process", export_manifest_sha256="a"*64,
        header={"frame_id": "actual-frame-2", "sec": 42, "nanosec": 7}, frame_sha256="b"*64)


def test_consumer_clears_geometry_when_source_changes(qapp, photo):
    view = ConsumerView()
    try:
        view.received_external(receipt(), photo)
        assert view.measurements.rowCount() == 1
        assert view.measurements.item(0, 2).text() == "3200.0"
        assert view.receipt["header"]["frame_id"] == "actual-frame-2"
        view.waiting(photo)
        assert view.receipt is None
        assert view.measurements.isHidden()
        assert view.detail.text() == ""
        view.received_external(receipt(), photo)
        assert not view.measurements.isHidden()
        view.stopped()
        assert "остановлен" in view.result.text()
    finally:
        view.close()


@pytest.mark.parametrize("change", [dict(transport="local"), dict(status="failed"),
    dict(geometries=[]), dict(executor_pid=202), dict(export_manifest_sha256="")])
def test_consumer_rejects_unverified_or_same_process_geometry(qapp, photo, change):
    value = deepcopy(receipt())
    value.update(change)
    view = ConsumerView()
    try:
        with pytest.raises(ValueError, match="verified DDS"):
            view.received_external(value, photo)
        assert not view.result.text()
    finally:
        view.close()


def test_failed_readiness_never_starts_success_narration(monkeypatch):
    import application_test_lab.ros_film.story as story
    import application_test_lab.demo_script_runtime as runtime
    events = []
    document = {"version": "test", "scenes": [dict(id="01", title="Opening", screenText="Visible", speech="Success")]}
    monkeypatch.setattr(story, "screenplay", lambda: (document, "digest"))
    def narrate(*args, **kwargs):
        events.append("narration")
        yield None
    monkeypatch.setattr(runtime, "run_scene", narrate)
    def blocked():
        raise RuntimeError("DDS result unavailable")
        yield
    ex = SimpleNamespace(final_evidence={}, recording=SimpleNamespace(
        check=lambda: None, start_step=lambda *args, **kwargs: events.append("record"),
        end_step=lambda: events.append("end")))
    navigation = SimpleNamespace(handlers=lambda: {key: lambda: None for key in SURFACES},
                                 preparations=lambda: {SURFACES[0]: blocked})
    with pytest.raises(RuntimeError, match="DDS result unavailable"):
        list(present_story(ex, navigation))
    assert events == ["record", "end"]
    assert ex.final_evidence["overview_scenes"][0]["status"] == "failed"


def test_failed_recording_never_marks_completed_scene_passed(monkeypatch):
    import application_test_lab.ros_film.story as story
    import application_test_lab.demo_script_runtime as runtime
    document = {"scenes": [dict(id="01", title="Opening", screenText="Visible", speech="Speech")]}
    monkeypatch.setattr(story, "screenplay", lambda: (document, "digest"))
    errors, ended = [], []
    def check():
        if errors:
            raise RuntimeError(errors[0])
    def scene(*args, **kwargs):
        errors.append("Recording host hidden")
        yield None
        return []
    monkeypatch.setattr(runtime, "run_scene", scene)
    ex = SimpleNamespace(final_evidence={}, recording=SimpleNamespace(
        check=check, start_step=lambda *args, **kwargs: None, end_step=lambda: ended.append(True)))
    navigation = SimpleNamespace(handlers=lambda: {key: lambda: None for key in SURFACES},
                                 preparations=lambda: {})
    with pytest.raises(RuntimeError, match="Recording host hidden"):
        list(present_story(ex, navigation))
    assert ended == [True]
    assert ex.final_evidence["overview_scenes"][0]["status"] == "failed"


def test_actual_screenplay_and_handlers_are_finite():
    from application_test_lab.ros_film.story import screenplay
    from application_test_lab.ros_film import definition
    from application_test_lab.ros_film.navigation import RosFilmNavigation
    document, digest = screenplay()
    assert tuple("ros-film-" + scene["id"] for scene in document["scenes"]) == SURFACES
    navigation = RosFilmNavigation.__new__(RosFilmNavigation)
    assert tuple(navigation.handlers()) == SURFACES
    assert set(navigation.preparations()).issubset(SURFACES)
    assert SURFACES.index("ros-film-05d") < SURFACES.index("ros-film-05e") < SURFACES.index("ros-film-04c")
    assert len(digest) == 64
    parameters = definition().parameters
    assert len({parameter.name for parameter in parameters}) == len(parameters)


def test_opt_in_narration_catalog_contains_only_exact_film_speech(monkeypatch):
    from application_test_lab.narration import text_key
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.ros_film import SCENARIO_ID
    from application_test_lab.ros_film.story import screenplay, speech_entries
    monkeypatch.setenv("SCREPH_ROS_FILM_EXPERIMENTS", "1")
    expected = {text_key(scene["text"]): scene["text"] for scene in speech_entries(screenplay()[0])}
    actual = source_texts((SCENARIO_ID,), include_launch_notice=False, jokes_enabled=False)
    assert len(actual) == len(SURFACES) + 4 + 6
    assert actual == expected
    monkeypatch.delenv("SCREPH_ROS_FILM_EXPERIMENTS")
    with pytest.raises(ValueError, match="Unknown narration scenarios"):
        source_texts((SCENARIO_ID,), include_launch_notice=False, jokes_enabled=False)


@pytest.mark.parametrize("scene_index", [0, -2, -1])
def test_shared_runtime_executes_opt_in_film_scene_without_public_demo_registration(monkeypatch, scene_index):
    from application_test_lab.demo_script_catalog import scene_cards
    from application_test_lab.demo_script_runtime import run_scene
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.ros_film import SCENARIO_ID
    monkeypatch.setenv("SCREPH_ROS_FILM_EXPERIMENTS", "1")
    cards = scene_cards(SCENARIO_ID)
    assert tuple(card.key for card in cards) == SURFACES
    ex = SimpleNamespace(scenario_id=SCENARIO_ID, parameters=dict(narration_enabled=False,
        character_enabled=False, jokes_enabled=False), final_evidence={}, cancel_requested=False,
        clock=ActiveClock())
    actions = []
    def action():
        actions.append("executed")
        yield from ()
        return "actual-action-result"
    flow = run_scene(ex, cards[scene_index].key, action)
    with pytest.raises(StopIteration) as result:
        next(flow)
    assert result.value.value == "actual-action-result"
    assert actions == ["executed"]
    assert ex.final_evidence["demo_script_scenes"][0]["status"] == "completed"
    kinds = [row["kind"] for row in ex.final_evidence["demo_script_scenes"][0]["commands"]]
    assert kinds == (["narration", "action"] if scene_index == 0 else ["action", "narration"])
    monkeypatch.delenv("SCREPH_ROS_FILM_EXPERIMENTS")
    with pytest.raises(ValueError, match="Неизвестная демонстрация"):
        scene_cards(SCENARIO_ID)


@pytest.fixture
def saved_replay(tmp_path):
    """Use the real DDS qualification recipe and the external-frame CV adapter."""
    from ros_integration.adapters.cv import evaluate_frame, saved_project_sha256
    from ros_integration.frames import RosFrame
    from ros_integration.qualification.fixture import create_saved_project, expected_pixels, SUBJECT_ID
    project = create_saved_project(tmp_path / "saved")
    pixels = expected_pixels("bgr8")
    wire = tmp_path / "frame.bgr"
    wire.write_bytes(pixels.tobytes())
    digest = sha256(wire.read_bytes()).hexdigest()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"frames": [dict(wire_path=str(wire), frame_sha256=digest,
        height=pixels.shape[0], width=pixels.shape[1])]}), encoding="utf-8")
    saved = dict(saved_project_path=str(project), subject_id=SUBJECT_ID,
                 project_sha256=saved_project_sha256(project))
    header = dict(sec=42, nanosec=7, frame_id="qualification-external-frame")
    actual = evaluate_frame(project, SUBJECT_ID, RosFrame(pixels, header, {}),
                            expected_sha256=saved["project_sha256"])
    received = dict(frame_index=0, frame_sha256=digest, header=header,
                    project=actual["project"], observation=actual["observation"])
    return SimpleNamespace(project=project, wire=wire, manifest=manifest, saved=saved,
                           received=received, actual=actual, output=tmp_path / "baseline.json")


def test_saved_baseline_replays_real_external_frame_without_mutating_project(saved_replay):
    from application_test_lab.ros_film.evidence import compare_saved_baseline
    case = saved_replay
    original = case.project.read_bytes()
    checkpoints = []
    result = compare_saved_baseline(case.received, case.saved, case.manifest, case.output,
                                    checkpoint=lambda: checkpoints.append(True))
    assert result["exact_baseline_equal"] is True
    assert result["baseline_sha256"] == sha256(case.output.read_bytes()).hexdigest()
    assert json.loads(case.output.read_text(encoding="utf-8")) == case.actual
    assert checkpoints
    assert case.project.read_bytes() == original


def test_saved_baseline_rejects_corrupt_pixels_before_cv(saved_replay, monkeypatch):
    from application_test_lab.ros_film.evidence import compare_saved_baseline
    import ros_integration.adapters.cv as adapter
    case = saved_replay
    damaged = bytearray(case.wire.read_bytes())
    damaged[0] ^= 1
    case.wire.write_bytes(damaged)
    monkeypatch.setattr(adapter, "evaluate_frame", lambda *a, **k: pytest.fail("Corrupt pixels reached CV"))
    with pytest.raises(AssertionError, match="reference pixels changed"):
        compare_saved_baseline(case.received, case.saved, case.manifest, case.output, checkpoint=lambda: None)
    assert not case.output.exists()


@pytest.mark.parametrize("section", ["observation", "project"])
def test_saved_baseline_rejects_mismatched_full_projection(saved_replay, section):
    from application_test_lab.ros_film.evidence import compare_saved_baseline
    case = saved_replay
    changed = deepcopy(case.received)
    changed[section]["subject_id"] = "different-subject-with-unchanged-pixels"
    with pytest.raises(AssertionError, match="differs from independent saved-CV replay"):
        compare_saved_baseline(changed, case.saved, case.manifest, case.output, checkpoint=lambda: None)
    assert not case.output.exists()
