"""Project loading must release its Capture before the next demonstration."""
from copy import deepcopy
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from application_test_lab.program_overview.capture_scope import ProjectCaptureScope, project_capture_cleanup_result
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.state_audit import StateAudit
from screen_selector.capture.domain.capture_settings import SourceSettings
from screen_selector.capture.domain.external_sources import media_source_spec_from_path, serialize_media_source_specs
from screen_selector.cv.timeline.selection.models import TimelineSelectionSnapshot


def test_overview_cleanup_does_not_adopt_another_demonstrations_capture_owner():
    def unexpected_close():
        raise AssertionError("Foreign capture owner must use its own cleanup")
    scope = SimpleNamespace(close=unexpected_close)
    ex = SimpleNamespace(navigation=SimpleNamespace(capture_scope=scope),
                         context=SimpleNamespace(session_tainted=False))
    assert project_capture_cleanup_result(ex, "original error", "details", blocked=True) == (
        "original error", "details", True)
    assert ex.context.session_tainted is False


@pytest.fixture
def capture_environment(tmp_path, monkeypatch):
    import application_test_lab.program_overview.capture_scope as module

    descriptor = tmp_path / "project.json"
    descriptor.write_text("{}", encoding="utf-8")
    photo = tmp_path / "image.png"
    photo.write_bytes(b"image source; no decoding at this owner boundary")
    events = []
    frames = SimpleNamespace(timeline_id="original", timeline_revision=7,
                             external_source_generation=0, count=0, specs=[])
    frames.get_timeline_media_source_specs = lambda: tuple(frames.specs)
    settings = SimpleNamespace(source_settings=SourceSettings(source_last_directory="prior"))

    def update(**values):
        settings.source_settings = replace(settings.source_settings, **deepcopy(values))
        events.append("settings")
        return True

    settings.update_source_settings = update
    widget = SimpleNamespace(selection=TimelineSelectionSnapshot(), pending=False)
    widget.get_frame_count = lambda: frames.count
    widget.has_pending_media_import = lambda: widget.pending
    widget.get_timeline_selection_snapshot = lambda: deepcopy(widget.selection)

    def timeline_state():
        return {"kind": "media" if frames.specs else "empty", "sources": tuple(frames.specs),
                "clips": [], "frame_count": frames.count, "current_frame": 0,
                "timeline_id": frames.timeline_id, "timeline_revision": frames.timeline_revision}

    widget.get_project_timeline_state = timeline_state

    def restore(state):
        events.append("restore-empty")
        assert state["kind"] == "empty"
        frames.specs = []
        frames.count = 0
        frames.timeline_id, frames.timeline_revision = state["timeline_id"], state["timeline_revision"]
        frames.external_source_generation += 1
        return True

    widget.restore_project_timeline_state = restore
    source = SimpleNamespace(is_stream_active=False, is_media_update_pending=False,
                             has_active_media_import=lambda: False)
    capture = SimpleNamespace(source_controller=source, model=SimpleNamespace(
        frame_manager=frames, capture_settings=settings), playback_controller=SimpleNamespace(is_playing=False),
        is_recording=lambda: False, is_paused=lambda: False)
    capture.apply_timeline_selection_snapshot = lambda value: setattr(widget, "selection", deepcopy(value))
    widget.controller = capture

    def load(path):
        assert path == str(descriptor)
        frames.timeline_id = "demo-project"
        frames.timeline_revision = 3
        frames.external_source_generation += 1
        frames.specs = [media_source_spec_from_path(photo)]
        frames.count = 3
        update(source_type="media_files", source_path=str(photo),
               source_paths=serialize_media_source_specs(frames.specs))
        events.append("load")
        return True

    ex = SimpleNamespace(output=tmp_path, selector=SimpleNamespace(screen_capture_widget=widget),
        canvas=SimpleNamespace(load_project=load), audit=StateAudit(), context=SimpleNamespace(session_tainted=False),
        deferred=[], final_evidence={})
    ex.defer = ex.deferred.append
    monkeypatch.setattr(module, "resolve_project_location", lambda path: SimpleNamespace(canonical_path=path))
    monkeypatch.setattr(module, "read_project_timeline_state", lambda _path: None)
    return SimpleNamespace(ex=ex, widget=widget, settings=settings, frames=frames,
                           descriptor=descriptor, events=events)


def test_loaded_project_restores_empty_timeline_identity_and_settings(capture_environment):
    env = capture_environment
    original = asdict(env.settings.source_settings)
    scope = ProjectCaptureScope(env.ex)
    assert scope.load_project(env.descriptor)
    assert env.frames.count == 3
    assert not all(row["passed"] for row in env.ex.audit.verify())
    scope.close()
    scope.close()
    assert (env.frames.timeline_id, env.frames.timeline_revision, env.frames.count) == ("original", 7, 0)
    assert env.frames.specs == []
    assert asdict(env.settings.source_settings) == original
    assert env.events.count("restore-empty") == 1
    assert all(row["passed"] for row in env.ex.audit.verify())


@pytest.mark.parametrize("change", ["timeline", "generation", "clip", "settings"])
def test_foreign_replacement_is_not_released(capture_environment, change):
    env = capture_environment
    scope = ProjectCaptureScope(env.ex)
    scope.load_project(env.descriptor)
    if change == "timeline":
        env.frames.timeline_id = "foreign"
    elif change == "generation":
        env.frames.external_source_generation += 1
    elif change == "clip":
        env.frames.specs = [replace(env.frames.specs[0], clip_id="foreign")]
    else:
        env.settings.source_settings.source_path = "foreign.png"
    with pytest.raises(RuntimeError, match="чужое"):
        scope.close()
    assert "restore-empty" not in env.events
    assert env.frames.count == 3 and env.ex.context.session_tainted


def test_prior_frames_block_project_loading(capture_environment):
    env = capture_environment
    env.frames.count = 1
    with pytest.raises(PrerequisiteUnavailable, match="пустую"):
        ProjectCaptureScope(env.ex)
    assert not env.ex.deferred and not env.events


def test_failed_load_still_releases_owned_capture(capture_environment):
    env = capture_environment
    load = env.ex.canvas.load_project

    def fail(path):
        load(path)
        raise RuntimeError("Canvas publication failed")

    env.ex.canvas.load_project = fail
    scope = ProjectCaptureScope(env.ex)
    with pytest.raises(RuntimeError, match="publication"):
        scope.load_project(env.descriptor)
    scope.close()
    assert env.frames.count == 0 and all(row["passed"] for row in env.ex.audit.verify())


def test_cleanup_releases_capture_before_canvas_callback(capture_environment):
    env = capture_environment
    scope = ProjectCaptureScope(env.ex)
    scope.load_project(env.descriptor)
    env.ex.navigation = SimpleNamespace(capture_scope=scope,
        restore_capture_source=lambda: env.events.append("restore-source"))
    assert project_capture_cleanup_result(env.ex, "cancelled", "", blocked=False) == ("cancelled", "", False)
    env.events.append("restore-canvas")
    assert env.events.index("restore-source") < env.events.index("restore-empty") < env.events.index("restore-canvas")
    assert env.frames.count == 0
