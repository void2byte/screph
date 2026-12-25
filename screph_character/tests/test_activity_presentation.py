"""Scopes surround original cooperative actions without altering their protocol."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QTransform

from screph_character.demos.activity_presentation import ActivityPresentation


@pytest.mark.parametrize("overrides", [{}, {"pointer_move": .25}])
def test_real_scene_timing_restores_through_adapter(overrides):
    from application_test_lab.demo_script_runtime import scene_timing
    from ui_common.demo_timing import DemoTiming
    original = OriginalPresentation()
    original.timing = baseline = DemoTiming.from_parameters({})
    adapter = ActivityPresentation(original, FollowerRecorder())
    execution = SimpleNamespace(presentation=adapter, parameters={})
    with scene_timing(execution, "example", overrides):
        assert adapter.timing is original.timing
        if overrides:
            assert adapter.timing.pointer_move == .25
    assert original.timing is baseline and adapter.timing is baseline


class FollowerRecorder:
    def __init__(self):
        self.events = []

    def begin(self, widget, *, kind="click", region=None):
        token = object()
        self.events.append(("begin", token, widget, kind, region))
        return token

    def end(self, token):
        self.events.append(("end", token))


class OriginalPresentation:
    def __init__(self):
        self.barriers = [object(), object()]
        self.result = object()
        self.calls = []
        self.sent = []
        self.finalized = []
        self.timing = object()
        self.cursor = SimpleNamespace(point=lambda *args: self.calls.append(("idle-cursor", args)))
        self.overlay = object()
        self.host = object()
        self.ex = object()
        self.panel_focus = object()
        self.parameters = {"speed_percent": 100}
        self.failure = None
        self.creation_failure = None

    def _flow(self, kind, *args, **kwargs):
        if self.creation_failure is not None:
            raise self.creation_failure
        return self._run(kind, args, kwargs)

    def _run(self, kind, args, kwargs):
        self.calls.append((kind, args, kwargs))
        try:
            self.sent.append((yield self.barriers[0]))
            if self.failure is not None:
                raise self.failure
            self.sent.append((yield self.barriers[1]))
            return self.result
        finally:
            self.finalized.append(kind)

    def point(self, *args, **kwargs):
        return self._flow("point", *args, **kwargs)

    def click(self, *args, **kwargs):
        return self._flow("click", *args, **kwargs)

    def key(self, *args, **kwargs):
        return self._flow("key", *args, **kwargs)

    def choose(self, *args, **kwargs):
        return self._flow("choose", *args, **kwargs)

    def processing_method(self, *args, **kwargs):
        return self._flow("processing_method", *args, **kwargs)

    def processing_view(self, *args, **kwargs):
        return self._flow("processing_view", *args, **kwargs)

    def reveal(self, *args, **kwargs):
        return self._flow("reveal", *args, **kwargs)

    def set_host(self, host):
        self.host = host
        return self.result

    def present(self, *args):
        self.calls.append(("present", args))
        return self.result

    def avoid(self, *args):
        self.calls.append(("avoid", args))
        return self.result

    def close(self):
        self.calls.append(("close",))
        return self.result

    def _settle(self, seconds):
        self.calls.append(("settle", seconds))
        return self.barriers[0]

    def _click_widget(self, *args, **kwargs):
        return self._flow("_click_widget", *args, **kwargs)


class LocalWidget:
    def rect(self):
        return QRect(0, 0, 100, 80)


@pytest.mark.parametrize("method,widget_name", [
    ("processing_method", "single_method_box"),
    ("processing_view", "processing_view_tabs"),
])
def test_current_processing_controls_keep_one_activity_scope(adapter, method, widget_name):
    original, follower, presentation = adapter
    control = LocalWidget()
    panel = SimpleNamespace(**{widget_name: control})
    flow = getattr(presentation, method)(panel, "selection")
    assert follower.events == []
    assert next(flow) is original.barriers[0]
    assert follower.events[0][2:4] == (control, "choose")
    assert next(flow) is original.barriers[1]
    with pytest.raises(StopIteration) as completed:
        next(flow)
    assert completed.value.value is original.result
    assert original.calls == [(method, (panel, "selection"), {})]
    assert follower.events[1] == ("end", follower.events[0][1])


class Review:
    def __init__(self):
        self._viewport = LocalWidget()
        self.transform = QTransform().translate(10, 7).scale(2, 2)
        self.regions = [SimpleNamespace(bounds=SimpleNamespace(left=5, top=6, width=20, height=10))]

    def viewport(self):
        return self._viewport

    def viewportTransform(self):
        return QTransform(self.transform)


@pytest.fixture
def adapter():
    original = OriginalPresentation()
    follower = FollowerRecorder()
    return original, follower, ActivityPresentation(original, follower)


@pytest.mark.parametrize("kind,args,kwargs", [
    ("point", (LocalWidget(),), {"allow_disabled": True}),
    ("click", (LocalWidget(),), {"modifiers": Qt.KeyboardModifier.ControlModifier}),
    ("key", (LocalWidget(), Qt.Key.Key_F4), {"modifiers": Qt.KeyboardModifier.AltModifier}),
    ("choose", (LocalWidget(), "source"), {"role": Qt.ItemDataRole.DisplayRole, "index": 2}),
    ("reveal", (Review(), 0, "label"), {}),
])
def test_action_starts_on_first_next_and_preserves_barriers_send_and_return(adapter, kind, args, kwargs):
    original, follower, presentation = adapter
    flow = getattr(presentation, kind)(*args, **kwargs)
    assert follower.events == []
    assert original.calls == []
    assert next(flow) is original.barriers[0]
    event = follower.events[0]
    assert event[0] == "begin" and event[3] == kind
    assert len(follower.events) == 1
    assert flow.send("first-resume") is original.barriers[1]
    assert len(follower.events) == 1
    with pytest.raises(StopIteration) as completed:
        flow.send("second-resume")
    assert completed.value.value is original.result
    assert original.sent == ["first-resume", "second-resume"]
    assert original.finalized == [kind]
    assert follower.events[1] == ("end", event[1])
    actual_kind, actual_args, actual_kwargs = original.calls[0]
    assert actual_kind == kind
    assert actual_args == args
    assert all(actual_kwargs[name] == value for name, value in kwargs.items())


@pytest.mark.parametrize("exit_kind", ["exception", "close", "throw", "creation-error"])
def test_exception_and_generator_close_end_scope_after_delegate_cleanup(adapter, exit_kind):
    original, follower, presentation = adapter
    flow = presentation.click(LocalWidget())
    error = RuntimeError("original action failed")
    if exit_kind == "creation-error":
        original.creation_failure = error
        with pytest.raises(RuntimeError) as caught:
            next(flow)
        assert caught.value is error
    else:
        assert next(flow) is original.barriers[0]
        if exit_kind == "exception":
            original.failure = error
            with pytest.raises(RuntimeError) as caught:
                next(flow)
            assert caught.value is error
        elif exit_kind == "throw":
            with pytest.raises(RuntimeError) as caught:
                flow.throw(error)
            assert caught.value is error
        else:
            flow.close()
        assert original.finalized == ["click"]
    assert len(follower.events) == 2
    assert follower.events[1] == ("end", follower.events[0][1])
    flow.close()
    assert len(follower.events) == 2


def test_unstarted_action_close_and_idle_cursor_cannot_open_activity(adapter):
    original, follower, presentation = adapter
    flow = presentation.point(LocalWidget())
    flow.close()
    presentation.cursor.point("idle target", 500)
    presentation.present("title", "narration")
    presentation.avoid(LocalWidget())
    assert follower.events == []
    assert original.finalized == []


def test_nested_original_point_stays_inside_one_click_scope(adapter):
    original, follower, presentation = adapter

    class NestedOriginal(OriginalPresentation):
        def click(self, widget, **kwargs):
            result = yield from self.point(widget)
            yield self.barriers[0]
            return result

    original = NestedOriginal()
    presentation = ActivityPresentation(original, follower)
    flow = presentation.click(LocalWidget())
    assert next(flow) is original.barriers[0]
    assert next(flow) is original.barriers[1]
    assert next(flow) is original.barriers[0]
    assert len(follower.events) == 1
    assert follower.events[0][3] == "click"
    with pytest.raises(StopIteration) as completed:
        next(flow)
    assert completed.value.value is original.result
    assert len(follower.events) == 2


def test_point_position_is_lazy_and_marks_actual_small_local_region(adapter):
    original, follower, presentation = adapter
    widget = LocalWidget()
    current = [QPoint(25, 30)]
    reads = []

    def position():
        reads.append(True)
        return QPoint(current[0])

    flow = presentation.point(widget, position=position)
    assert next(flow) is original.barriers[0]
    assert reads == []
    resolver = follower.events[0][4]
    assert resolver() == QRectF(20, 25, 11, 11)
    current[0] = QPoint(0, 0)
    assert resolver() == QRectF(0, 0, 6, 6)
    assert original.calls[0][2]["position"] is position
    flow.close()


def test_reveal_targets_real_viewport_and_transformed_scene_region(adapter):
    original, follower, presentation = adapter
    review = Review()
    flow = presentation.reveal(review, 0, "object")
    assert next(flow) is original.barriers[0]
    event = follower.events[0]
    assert event[2] is review.viewport()
    region = event[4]
    assert region() == QRectF(20, 19, 40, 20)
    review.transform = QTransform().translate(-15, 0)
    assert region() == QRectF(0, 6, 10, 10)
    assert region() != QRectF(review.viewport().rect())
    assert original.calls[0][1] == (review, 0, "object")
    flow.close()


def test_non_action_properties_and_methods_explicitly_share_original_lifecycle(adapter):
    original, follower, presentation = adapter
    for name in ("timing", "cursor", "overlay", "host", "ex", "panel_focus", "parameters"):
        assert getattr(presentation, name) is getattr(original, name)
    new_host = object()
    assert presentation.set_host(new_host) is original.result
    assert presentation.host is new_host
    assert presentation.present("title", "text") is original.result
    assert presentation.avoid(LocalWidget()) is original.result
    assert presentation._settle(.4) is original.barriers[0]
    flow = presentation._click_widget(LocalWidget())
    assert next(flow) is original.barriers[0]
    flow.close()
    assert presentation.close() is original.result
    assert follower.events == []
