"""The map's snapshot of the project survives a change made under it.

The index copies the project in short steps between events. A change normally
arrives with a signal that discards the unfinished copy. A CV run started from
a callout adds its frame first and reports it when it ends: the copy then walked
a dictionary that had grown and ended the whole index with "dictionary changed
size during iteration", and the map stayed unbuilt.
"""

from types import SimpleNamespace

from screen_selector.selector.application.canvas.project_map.model import Ref
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.project_map.indexing import RETAKE_MS, IndexJobs, capture_rows


def _element(key):
    return ScreenElement(0, 0, 10, 10, id=key, properties={"geometry_source_frame_ref": f"a@r:{key}"})


def _project(count):
    elements = {str(i): _element(str(i)) for i in range(count)}
    canvas = SimpleNamespace(current_project_file_path="", elements_cache=elements,
                             features_cache={}, edges_map={}, markup_groups_cache={})
    frames = SimpleNamespace(timeline_id="t", timeline_revision=1, get_frame_count=lambda: 10,
                             iter_placement_clips=lambda: iter(()), iter_clip_groups=lambda: iter(()))
    return canvas, frames


def _finish(rows):
    pauses = []
    while True:
        try:
            pause = next(rows)
        except StopIteration as finished:
            return finished.value, pauses
        if pause:
            pauses.append(pause)


def test_an_element_added_between_two_steps_is_in_the_snapshot_that_is_published():
    canvas, frames = _project(6)
    rows = capture_rows(canvas, frames, None)
    for _ in range(3):
        assert next(rows) is None
    canvas.elements_cache["late"] = _element("late")  # no signal yet: the CV run is still going

    snapshot, pauses = _finish(rows)

    assert pauses == [RETAKE_MS]  # the half old, half new copy was not published
    assert [row[0] for row in snapshot.elements] == ["0", "1", "2", "3", "4", "5", "late"]


def test_a_removed_element_and_a_moved_timeline_are_taken_again_too():
    canvas, frames = _project(4)
    rows = capture_rows(canvas, frames, None)
    next(rows)
    del canvas.elements_cache["0"], canvas.elements_cache["1"], canvas.elements_cache["2"]
    snapshot, pauses = _finish(rows)
    assert pauses == [RETAKE_MS] and [row[0] for row in snapshot.elements] == ["3"]

    canvas, frames = _project(4)
    rows = capture_rows(canvas, frames, None)
    next(rows)
    frames.timeline_revision = 2
    snapshot, pauses = _finish(rows)
    assert pauses == [RETAKE_MS] and snapshot.timeline_revision == 2


def test_a_container_handed_out_anew_each_time_does_not_restart_the_snapshot_for_ever():
    canvas, frames = _project(3)

    class Canvas:
        current_project_file_path = ""
        elements_cache, features_cache, markup_groups_cache = canvas.elements_cache, {}, {}

        @property
        def edges_map(self):
            return {}  # what the Canvas returns while it has no graph

    snapshot, pauses = _finish(capture_rows(Canvas(), frames, None))
    assert not pauses and len(snapshot.elements) == 3


def test_the_index_waits_out_the_pause_and_publishes_the_settled_project(qtbot):
    canvas, frames = _project(40)
    jobs = IndexJobs(None)
    failures = []
    jobs.failed.connect(lambda epoch, error: failures.append(error))
    rows = capture_rows(canvas, frames, None)
    next(rows)
    canvas.elements_cache["late"] = _element("late")
    try:
        with qtbot.waitSignal(jobs.ready, timeout=30_000) as published:
            jobs.request(rows, {})
    finally:
        jobs.invalidate()

    _, result = published.args
    assert not failures
    elements = {ref.id for ref in result.graph.nodes if ref.kind == "element"}
    assert elements == {*(str(i) for i in range(40)), "late"}
