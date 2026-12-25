"""Film scope restoration precedes Capture/Canvas, including cancellation."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject

from application_test_lab.intro_film.agent_recordings import playback, story_playback


def drain(flow):
    try:
        while True:
            next(flow)
    except StopIteration as finished:
        return finished.value


@pytest.fixture
def finish_context(monkeypatch):
    events, callbacks = [], []
    clock = [10.0]
    story = SimpleNamespace(closed=False, mouse_receipt=None)
    story.request_stop = lambda: events.append("stop")
    story.busy = lambda: False
    def close():
        events.append("learning-close")
        story.closed = True
    story.close = close
    monkeypatch.setattr(playback.FilmRecordingReplayExecution, "__init__", lambda self: QObject.__init__(self))
    ex = playback.FilmRecordingReplayExecution()
    state = dict(done=False, cancel_requested=False, final_evidence={},
        demo_narration=SimpleNamespace(stop=lambda: events.append("voice-stop")),
        recording=SimpleNamespace(close=lambda: events.append("recording-close")),
        timer=SimpleNamespace(stop=lambda: events.append("timer-stop")),
        cursor=SimpleNamespace(stop=lambda: events.append("input-stop")),
        context=SimpleNamespace(session_tainted=False), learning_story=story,
        _story_finish=None, _story_finish_deadline=None, flow=None, advancing=False,
        journal=SimpleNamespace(steps=[], save=lambda: "unit-journal"),
        failed=SimpleNamespace(emit=lambda *args: events.append(("failed", args))))
    for name, value in state.items():
        setattr(ex, name, value)
    monkeypatch.setattr(playback, "monotonic", lambda: clock[0])
    monkeypatch.setattr(playback, "QTimer", SimpleNamespace(singleShot=lambda _ms, call: callbacks.append(call)))
    from application_test_lab.applied_cv_demo import capture_scope
    def capture_cleanup(_ex, error, details, *, blocked):
        assert story.closed
        events.append("capture-close")
        return error, details, blocked
    monkeypatch.setattr(capture_scope, "photo_capture_cleanup_result", capture_cleanup)
    def base_finish(_ex, error="", details="", *, blocked=False):
        events.append(("canvas-restore", error, blocked))
        _ex.done = True
    monkeypatch.setattr(playback.ProgramOverviewExecution, "_finish", base_finish)
    return ex, events, callbacks, clock


@pytest.mark.parametrize("cancelled", [False, True])
def test_learning_closes_before_capture_and_canvas_after_native_return(finish_context, cancelled):
    ex, events, callbacks, _clock = finish_context
    ex.cancel_requested = cancelled
    busy = [True]
    ex.learning_story.busy = lambda: busy[0]
    ex._finish("cancelled" if cancelled else "", "unit-details")
    assert not ex.done and len(callbacks) == 1
    assert "capture-close" not in events and "learning-close" not in events
    busy[0] = False
    callbacks.pop()()
    assert ex.done and events.count("stop") == 1
    assert events.index("learning-close") < events.index("capture-close")
    assert events.index("capture-close") < next(i for i, row in enumerate(events) if isinstance(row, tuple) and row[0] == "canvas-restore")
    if cancelled:
        assert ex.final_evidence["qualification"] == "cancelled"


def test_busy_deadline_taints_without_restoring_state_under_native_owner(finish_context):
    ex, events, callbacks, clock = finish_context
    ex.learning_story.calls = [SimpleNamespace(close=lambda: events.append("owner-timer-stop"))]
    ex.learning_story.busy = lambda: True
    def close():
        raise RuntimeError("native owner still busy")
    ex.learning_story.close = close
    ex._finish()
    clock[0] += 46
    callbacks.pop()()
    assert ex.done and ex.context.session_tainted
    assert ex.final_evidence["restoration_deferred"]
    assert "capture-close" not in events
    assert not any(isinstance(row, tuple) and row[0] == "canvas-restore" for row in events)
    assert any(isinstance(row, tuple) and row[0] == "failed" for row in events)
    assert "input-stop" in events
    assert "owner-timer-stop" in events
    previous = list(events)
    ex._finish("second cancel")
    assert events == previous


def test_learning_restore_reentrancy_cannot_restore_canvas_twice(finish_context):
    ex, events, callbacks, _clock = finish_context
    close = ex.learning_story.close
    def reentrant_close():
        ex._finish("cancel during native restore")
        close()
    ex.learning_story.close = reentrant_close
    ex._finish()
    assert ex.done and not callbacks
    assert events.count("learning-close") == events.count("capture-close") == 1


def test_learning_close_failure_cannot_fall_through_to_canvas(finish_context):
    ex, events, callbacks, _clock = finish_context
    def close():
        raise ValueError("scope restore refused")
    ex.learning_story.close = close
    ex._finish()
    assert ex.done and ex.context.session_tainted and not callbacks
    assert "capture-close" not in events
    assert ex.final_evidence["learning_cleanup_failed"]


def test_annotation_scene_shows_verified_reply_before_reopening_owned_copy(tmp_path, monkeypatch):
    events = []
    reply, document = object(), {"unit": "published document"}
    monkeypatch.setattr(story_playback, "load_annotation", lambda root: (reply, document))
    def show(ex, actual, **kwargs):
        assert actual is reply and kwargs == dict(narrate=False, show_origin=False)
        events.append("reply")
        yield None
        return {"status": "shown"}
    def reopen(ex, root, actual):
        assert root == tmp_path and actual is document
        events.append("copy")
        yield None
        return {"geometry_readback": True}
    def learning(ex, actual):
        assert actual is document
        events.append("learning")
        return SimpleNamespace()
    monkeypatch.setattr(story_playback, "show_verified_reply", show)
    monkeypatch.setattr(story_playback, "reopen_annotation", reopen)
    monkeypatch.setattr(story_playback, "LearningStory", learning)
    ex = SimpleNamespace(parameters={"recording_directory": str(tmp_path)}, final_evidence={})
    native = story_playback.AnnotationStoryPlayback(ex)
    native.prepare_annotation()
    drain(native.annotation())
    assert events == ["reply", "copy", "learning"]
    assert ex.final_evidence["annotation_reopen"]["geometry_readback"]


def test_missing_annotation_fails_prerequisite_before_learning_mutation():
    ex = SimpleNamespace(parameters={"recording_directory": " "})
    with pytest.raises(story_playback.PrerequisiteUnavailable):
        story_playback.AnnotationStoryPlayback(ex).prepare_annotation()
    assert not hasattr(ex, "learning_story")


def test_documentation_snapshots_after_learning_scope_restore(monkeypatch):
    events = []
    story = SimpleNamespace(closed=False, request_stop=lambda: events.append("stop"), busy=lambda: False,
                            close=lambda: events.append("learning-close"))
    docs = SimpleNamespace(nav_tree=object())
    def navigation(ex):
        events.append("documentation-snapshot")
        def show(surface):
            assert surface == "help"
            yield None
        return SimpleNamespace(show=show, main_window=SimpleNamespace(_page_widget_for_attr=lambda _: docs))
    monkeypatch.setattr(story_playback, "_DocumentationNavigation", navigation)
    def point(target):
        assert target is docs.nav_tree
        yield None
    def wait(predicate, _label, _seconds):
        assert predicate()
        return None
    capture_owner = object()
    ex = SimpleNamespace(learning_story=story, navigation=capture_owner, wait=wait,
        settle=lambda _: None, presentation=SimpleNamespace(point=point, timing=SimpleNamespace(result_hold=1),
            panel_focus=SimpleNamespace(close=lambda: events.append("canvas-presentation-close"))))
    result = drain(story_playback.AnnotationStoryPlayback(ex).documentation())
    assert events == ["canvas-presentation-close", "stop", "learning-close", "documentation-snapshot"]
    assert ex.navigation is capture_owner and result["native_documentation"]


def test_documentation_navigation_deferred_close_is_inert(monkeypatch):
    restored = []
    monkeypatch.setattr(story_playback.OverviewNavigation, "close", lambda _: restored.append(True))
    navigation = object.__new__(story_playback._DocumentationNavigation)
    navigation._closed = False
    navigation._main_nav_row = 1
    navigation.main_window = SimpleNamespace(nav_list=SimpleNamespace(
        count=lambda: 3, setCurrentRow=lambda row: restored.append(("page", row))))
    navigation.close()
    navigation.close()
    assert restored == [("page", 1), True]


def test_already_restored_story_does_not_cancel_original_scope(finish_context):
    ex, events, callbacks, _clock = finish_context
    ex.learning_story.closed = True
    ex.learning_story.close = lambda: None
    ex.learning_story.busy = lambda: True  # Refresh now belongs to restored scope.
    ex._finish()
    assert ex.done and "stop" not in events and not callbacks


def test_scene_cleanup_error_survives_closed_marker(finish_context):
    ex, events, callbacks, _clock = finish_context
    ex.learning_story.closed = True
    ex.learning_story_cleanup_error = "partial Learning restoration"
    ex._finish()
    assert ex.done and ex.context.session_tainted and not callbacks
    assert "capture-close" not in events
    assert ex.final_evidence["learning_cleanup_failed"]


def test_replay_uses_exact_finite_story_handlers(monkeypatch):
    calls = []
    def present(ex, handlers, **kwargs):
        calls.append((handlers, kwargs))
        yield None
    monkeypatch.setattr(story_playback, "present_story", present)
    ex = SimpleNamespace(final_evidence={})
    drain(story_playback.playback_story(ex))
    handlers, options = calls[0]
    assert list(handlers) == ["film-story-16a", "film-story-16b", "film-story-17a", "film-story-17b",
                              "film-story-18", "film-story-19", "film-story-20"]
    assert set(options["prerequisites"]) == set(handlers) - {"film-story-20"}
    assert callable(options["recover"])
    assert ex.final_evidence["model_requests"] == ex.final_evidence["model_downloads"] == 0
    assert ex.final_evidence["training_started"] is False
