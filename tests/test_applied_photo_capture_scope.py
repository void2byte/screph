"""Owned photo import restoration, without opening the application."""
from copy import deepcopy
from dataclasses import asdict, replace
from types import SimpleNamespace
import json

import pytest

from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.state_audit import StateAudit
from screen_selector.capture.domain.capture_settings import SourceSettings
from screen_selector.capture.domain.external_sources import media_source_spec_from_path, serialize_media_source_specs
from screen_selector.cv.timeline.selection.models import TimelineSelectionSnapshot, TimelineIntervalSelection, TimelineInterval


def environment(tmp_path):
    # Only owner-boundary doubles: the scope itself uses the public APIs below.
    path = tmp_path / "owned.png"
    path.write_bytes(b"photo fixture; no decoding needed by source-spec parsing")
    settings = SimpleNamespace(source_settings=SourceSettings(), save_ok=True)
    events = []

    def update_source_settings(**values):
        events.append("settings")
        settings.source_settings = SourceSettings(**deepcopy(values))
        return settings.save_ok

    settings.update_source_settings = update_source_settings
    frames = SimpleNamespace(timeline_id="timeline", external_source_generation=0, specs=[], count=0)
    frames.get_timeline_media_source_specs = lambda: tuple(frames.specs)
    widget = SimpleNamespace(pending=False, selection=TimelineSelectionSnapshot())
    widget.get_frame_count = lambda: frames.count
    widget.has_pending_media_import = lambda: widget.pending
    widget.get_timeline_selection_snapshot = lambda: deepcopy(widget.selection)
    source = SimpleNamespace(is_stream_active=False, is_media_update_pending=False, active_import=False)
    source.has_active_media_import = lambda: source.active_import

    def replace_media_sources(paths):
        events.append("import")
        frames.specs = [media_source_spec_from_path(paths[0])]
        frames.external_source_generation += 1
        frames.count = 1
        update_source_settings(source_type="media_files", source_path=paths[0],
                               source_paths=serialize_media_source_specs(frames.specs))
        widget.selection = TimelineSelectionSnapshot(active=TimelineIntervalSelection(interval=TimelineInterval(0,0)))
        return True

    source.replace_media_sources = replace_media_sources
    capture = SimpleNamespace(recording=False, paused=False, source_controller=source,
        playback_controller=SimpleNamespace(is_playing=False),
        model=SimpleNamespace(frame_manager=frames, capture_settings=settings))
    capture.is_recording = lambda: capture.recording
    capture.is_paused = lambda: capture.paused

    def clear_project_timeline():
        events.append("clear")
        frames.count = 0
        frames.specs = []
        frames.external_source_generation += 1
        update_source_settings(source_type="screen")

    capture.clear_project_timeline = clear_project_timeline

    def apply_timeline_selection_snapshot(selection):
        events.append("selection")
        widget.selection = deepcopy(selection)

    capture.apply_timeline_selection_snapshot = apply_timeline_selection_snapshot
    widget.controller = capture
    ex = SimpleNamespace(output=tmp_path, selector=SimpleNamespace(screen_capture_widget=widget),
        audit=StateAudit(), context=SimpleNamespace(session_tainted=False), deferred=[])
    ex.defer = lambda callback: ex.deferred.append(callback)
    return SimpleNamespace(ex=ex, path=path, settings=settings, frames=frames,
                           widget=widget, source=source, capture=capture, events=events)


def test_owned_photo_restores_settings_selection_and_audit(tmp_path):
    env = environment(tmp_path)
    original = asdict(env.settings.source_settings)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.replace_photo(env.path)
    assert env.frames.count == 1
    assert not all(row["passed"] for row in env.ex.audit.verify())
    scope.close()
    scope.close()
    assert env.events.count("import") == env.events.count("clear") == 1
    assert asdict(env.settings.source_settings) == original
    assert all(row["passed"] for row in env.ex.audit.verify())
    assert not env.ex.context.session_tainted


def test_typed_selection_audit_is_json_serializable_with_intervals(tmp_path):
    env = environment(tmp_path)
    selection = TimelineIntervalSelection(interval=TimelineInterval(0,0), selection_id="owned-selection",
                                         tags=("sample",))
    env.widget.selection = TimelineSelectionSnapshot(selections=(selection,), active=selection)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.replace_photo(env.path)
    scope.close()
    encoded = json.dumps({"restoration": env.ex.audit.verify()}, ensure_ascii=False)
    rows = json.loads(encoded)["restoration"]
    assert all(row["passed"] for row in rows)
    typed = next(row for row in rows if row["name"].endswith(".selection"))
    assert typed["actual"]["active"]["interval"] == {"start_frame":0,"end_frame":0}
    assert typed["actual"]["selections"][0]["tags"] == ["sample"]


def test_inactive_prior_media_settings_are_restored_without_import(tmp_path):
    env = environment(tmp_path)
    env.settings.source_settings = SourceSettings(source_type="media_files", source_path="prior.png",
                                                 source_last_directory="prior-directory")
    original = asdict(env.settings.source_settings)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.replace_photo(env.path)
    scope.close()
    assert asdict(env.settings.source_settings) == original
    assert env.events.count("import") == 1
    assert env.frames.count == 0


@pytest.mark.parametrize("change", ["generation", "timeline", "clip", "settings"])
def test_foreign_source_replacement_is_never_cleared(tmp_path, change):
    env = environment(tmp_path)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.replace_photo(env.path)
    if change == "generation":
        env.frames.external_source_generation += 1
    elif change == "timeline":
        env.frames.timeline_id = "foreign"
    elif change == "clip":
        env.frames.specs = [replace(env.frames.specs[0], clip_id="foreign")]
    else:
        env.settings.source_settings.source_path = "foreign.png"
    with pytest.raises(RuntimeError, match="чуж"):
        scope.close()
    assert env.frames.count == 1
    assert "clear" not in env.events
    assert env.ex.context.session_tainted


def test_fingerprint_enrichment_does_not_change_owned_clip(tmp_path):
    env = environment(tmp_path)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.replace_photo(env.path)
    env.frames.specs = [replace(env.frames.specs[0], fingerprint_digest="owner-fingerprint")]
    env.settings.source_settings.source_paths = serialize_media_source_specs(env.frames.specs)
    scope.close()
    assert env.frames.count == 0


@pytest.mark.parametrize("busy", ["frames", "recording", "paused", "playback", "stream", "pending", "import", "camera"])
def test_busy_or_foreign_capture_cannot_be_acquired(tmp_path, busy):
    env = environment(tmp_path)
    if busy == "frames":
        env.frames.count = 1
    elif busy in {"recording", "paused"}:
        setattr(env.capture, busy, True)
    elif busy == "playback":
        env.capture.playback_controller.is_playing = True
    elif busy == "stream":
        env.source.is_stream_active = True
    elif busy == "pending":
        env.widget.pending = True
    elif busy == "import":
        env.source.active_import = True
    else:
        env.settings.source_settings.source_type = "camera"
    with pytest.raises(PrerequisiteUnavailable):
        OwnedPhotoCaptureScope(env.ex)
    assert not env.ex.deferred
    assert not env.events


def test_unused_scope_has_no_mutation_and_rejects_foreign_state(tmp_path):
    env = environment(tmp_path)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.close()
    assert not env.events
    scope = OwnedPhotoCaptureScope(env.ex, audit_name="second")
    env.settings.source_settings.source_path = "other.png"
    with pytest.raises(RuntimeError, match="не владеет"):
        scope.close()
    assert not env.events


def test_video_and_outside_output_are_rejected_before_source_operation(tmp_path):
    env = environment(tmp_path)
    scope = OwnedPhotoCaptureScope(env.ex)
    video = tmp_path / "slides.mp4"
    video.touch()
    with pytest.raises(ValueError, match="видео"):
        scope.replace_photo(video)
    outside = tmp_path.parent / "outside.png"
    outside.touch()
    with pytest.raises(ValueError, match="собственном каталоге"):
        scope.replace_photo(outside)
    assert not env.events
    scope.close()


@pytest.mark.parametrize("failed", [False, True])
def test_live_journey_releases_exact_photo_before_restoring_canvas(qtbot, tmp_path, failed):
    from application_test_lab.journeys.base import LiveJourneyExecution

    env = environment(tmp_path)
    context = SimpleNamespace(workspace_root=tmp_path, session_tainted=False)
    ex = LiveJourneyExecution(context, scenario_id="demo.cv-ai-method",
                              parameters={"screenshots": False}, journey=None)
    ex.output.mkdir(parents=True)
    ex.selector = env.ex.selector
    ex.screenshot = lambda _name: ""
    path = ex.output / "owned.png"
    path.write_bytes(env.path.read_bytes())
    scope = ex.fixture_capture_scope = OwnedPhotoCaptureScope(ex)
    scope.replace_photo(path)
    restored = []

    def restore_canvas():
        # Source release can change the Canvas. Restore it only after that
        # signal boundary, so the next demonstration receives an empty Capture.
        assert env.frames.count == 0 and not env.frames.specs
        assert scope.closed
        restored.append(True)

    ex.scene = SimpleNamespace(close=restore_canvas)
    outcomes = []
    ex.completed.connect(lambda _evidence: outcomes.append("passed"))
    ex.failed.connect(lambda _error, _details: outcomes.append("failed"))
    ex._finish("model output invalid" if failed else "")
    assert restored == [True]
    assert outcomes == ["failed" if failed else "passed"]
    assert env.events.count("clear") == 1
    assert all(row["passed"] for row in ex.final_evidence["restoration"])
    assert not context.session_tainted
    ex.deleteLater()


def test_live_journey_cannot_restore_over_foreign_replacement(qtbot, tmp_path):
    from application_test_lab.journeys.base import LiveJourneyExecution

    env = environment(tmp_path)
    context = SimpleNamespace(workspace_root=tmp_path, session_tainted=False)
    ex = LiveJourneyExecution(context, scenario_id="demo.cv-ai-method",
                              parameters={"screenshots": False}, journey=None)
    ex.output.mkdir(parents=True)
    ex.selector = env.ex.selector
    path = ex.output / "owned.png"
    path.write_bytes(env.path.read_bytes())
    ex.fixture_capture_scope = OwnedPhotoCaptureScope(ex)
    ex.fixture_capture_scope.replace_photo(path)
    env.frames.timeline_id = "foreign-timeline"
    restored = []
    ex.scene = SimpleNamespace(close=lambda: restored.append(True))
    failures = []
    ex.failed.connect(lambda error, _details: failures.append(error))
    ex._finish()
    assert failures and "чуж" in failures[0]
    assert context.session_tainted
    assert env.frames.count == 1 and "clear" not in env.events
    assert not restored
    ex.deleteLater()


def test_settings_save_failure_is_reported_and_taints(tmp_path):
    env = environment(tmp_path)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.replace_photo(env.path)
    env.settings.save_ok = False
    with pytest.raises(RuntimeError, match="не сохранил"):
        scope.close()
    assert env.ex.context.session_tainted


def test_framing_callback_detaches_before_owned_source_release(tmp_path):
    env = environment(tmp_path)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.replace_photo(env.path)
    scope.set_framing(SimpleNamespace(close=lambda:env.events.append("framing-close")))
    scope.close()
    assert env.events.index("framing-close") < env.events.index("clear")


def test_photo_cleanup_drains_common_cv_worker_before_clearing_and_preserves_error(tmp_path, monkeypatch):
    from application_test_lab.applied_cv_demo.capture_scope import photo_capture_cleanup_result
    from PySide6.QtCore import QTimer
    import time
    env = environment(tmp_path)
    scope = OwnedPhotoCaptureScope(env.ex)
    scope.replace_photo(env.path)
    scope.set_framing(SimpleNamespace(close=lambda:env.events.append("framing-close")))
    ex = env.ex
    ex.navigation = SimpleNamespace(capture_scope=scope)
    ex.timer = SimpleNamespace(stop=lambda:env.events.append("timer-stop"))
    ex._finish = lambda *args, **kwargs:None
    jobs = SimpleNamespace(is_running=True,cancel=lambda _:env.events.append("cancel"))
    ex.panel = SimpleNamespace(context_ports=SimpleNamespace(jobs=jobs))
    monkeypatch.setattr(time,"monotonic",lambda:100)
    monkeypatch.setattr(QTimer,"singleShot",lambda *args:env.events.append("wait"))
    assert photo_capture_cleanup_result(ex,"original","details",blocked=True) is None
    assert "clear" not in env.events
    assert "framing-close" not in env.events
    assert env.events.count("cancel") == 1
    assert photo_capture_cleanup_result(ex,"later","other") is None
    assert env.events.count("cancel") == 1
    ex._photo_capture_deadline = 50
    timeout = photo_capture_cleanup_result(ex,"later","other")
    assert timeout[0].endswith("CV worker did not stop before photo Capture release")
    assert timeout[1:] == ("details",False)
    assert "clear" not in env.events
    assert not scope.closed
    assert "framing-close" in env.events
    with pytest.raises(RuntimeError, match="CV-задача ещё выполняется"):
        scope.close()
    assert "clear" not in env.events
    jobs.is_running = False
    assert photo_capture_cleanup_result(ex,"later","other") == ("original","details",True)
    assert env.events.index("cancel") < env.events.index("framing-close") < env.events.index("clear")
    assert scope.closed


@pytest.mark.parametrize("owner", ["cv", "code", "workspace"])
def test_execution_releases_photo_before_canvas_restoration(owner, monkeypatch):
    from PySide6.QtCore import QObject
    from application_test_lab.applied_cv_demo import capture_scope
    from application_test_lab.applied_cv_demo.execution import AppliedCVExecution
    from application_test_lab.applied_code_demo.execution import AppliedCodeExecution
    from application_test_lab.applied_workspace_demo.execution import AppliedWorkspaceExecution
    from application_test_lab.program_overview.execution import ProgramOverviewExecution
    events = []
    cls = {"cv":AppliedCVExecution,"code":AppliedCodeExecution,"workspace":AppliedWorkspaceExecution}[owner]
    ex = cls.__new__(cls)
    QObject.__init__(ex)
    ex.done = False
    ex.timer = SimpleNamespace(stop=lambda:None)
    ex.selector = object()
    ex.set_host = lambda _:None
    ex._personal_finish = None
    ex._code_finish = None
    def poll():
        events.append("window-drained")
        return True
    ex.navigation = SimpleNamespace(comparison=None, window_cleanup=SimpleNamespace(poll=poll))
    def release(_ex,error,details,*,blocked):
        events.append("capture-released")
        return error,details,blocked
    monkeypatch.setattr(capture_scope,"photo_capture_cleanup_result",release)
    monkeypatch.setattr(ProgramOverviewExecution,"_finish",lambda *args,**kwargs:events.append("canvas-restored"))
    ex._finish("original","details")
    assert events[-2:] == ["capture-released","canvas-restored"]
    if owner == "code":
        assert events[0] == "window-drained"
