import pytest

from screen_selector.cv.timeline.selection import (
    IntervalSelectionController,
    build_timeline_selection_region_backend,
)


def _controller() -> IntervalSelectionController:
    return IntervalSelectionController(
        region_backend=build_timeline_selection_region_backend()
    )


def test_selection_controller_commits_single_frame_interval():
    controller = _controller()

    controller.begin_interval(7, False)
    snapshot = controller.commit_interval(7, 7, False)

    assert snapshot.active is not None
    assert snapshot.active.interval is not None
    assert snapshot.active.interval.normalized_start_frame == 7
    assert snapshot.active.interval.normalized_end_frame == 7
    assert snapshot.active.is_draft is False
    assert controller.state.selecting is False
    assert len(snapshot.selections) == 1


def test_selection_controller_keeps_selection_id_stable_across_rapid_preview_and_commit():
    controller = _controller()

    started = controller.begin_interval(10, False)
    preview_a = controller.preview_interval(10, 12, False)
    preview_b = controller.preview_interval(10, 15, False)
    committed = controller.commit_interval(10, 15, False)

    assert started.active is not None
    assert preview_a.active is not None
    assert preview_b.active is not None
    assert committed.active is not None
    assert started.active.selection_id == preview_a.active.selection_id
    assert preview_a.active.selection_id == preview_b.active.selection_id
    assert preview_b.active.selection_id == committed.active.selection_id
    assert committed.active.interval.normalized_start_frame == 10
    assert committed.active.interval.normalized_end_frame == 15


def test_selection_controller_remove_active_selection_during_edit_clears_draft_state():
    controller = _controller()

    committed = controller.commit_interval(3, 8, False)
    selection_id = committed.active.selection_id
    controller.preview_active_interval(4, 9)

    snapshot = controller.remove(selection_id)

    assert snapshot.active is None
    assert snapshot.selections == ()
    assert controller.state.draft is None
    assert controller.state.selecting is False


def test_selection_controller_duplicates_interval_after_original():
    controller = _controller()
    original = controller.commit_interval(3, 5, False).active

    snapshot = controller.duplicate(original.selection_id)

    assert len(snapshot.selections) == 2
    assert snapshot.active is not None
    assert snapshot.active.interval.normalized_start_frame == 6
    assert snapshot.active.interval.normalized_end_frame == 8
    assert snapshot.active.label == original.label


def test_selection_controller_splits_interval_at_frame_boundary():
    controller = _controller()
    committed = controller.commit_interval(10, 15, False).active

    snapshot = controller.split(committed.selection_id, 13)

    assert len(snapshot.selections) == 2
    left, right = snapshot.selections
    assert left.interval.normalized_start_frame == 10
    assert left.interval.normalized_end_frame == 12
    assert right.interval.normalized_start_frame == 13
    assert right.interval.normalized_end_frame == 15
    assert snapshot.active.selection_id == right.selection_id


def test_selection_controller_merges_adjacent_intervals_around_selection():
    controller = _controller()
    first = controller.commit_interval(1, 3, False).active
    controller.begin_interval(4, True)
    second = controller.commit_interval(4, 6, True).active
    controller.begin_interval(10, True)
    controller.commit_interval(10, 12, True)

    snapshot = controller.merge_with_neighbors(second.selection_id)

    assert len(snapshot.selections) == 2
    merged = snapshot.active
    assert merged is not None
    assert merged.interval.normalized_start_frame == 1
    assert merged.interval.normalized_end_frame == 6
    assert any(
        selection.interval.normalized_start_frame == 10
        and selection.interval.normalized_end_frame == 12
        for selection in snapshot.selections
    )


def test_selection_controller_supports_undo_and_redo_for_committed_changes():
    controller = _controller()
    controller.commit_interval(2, 5, False)
    duplicated = controller.duplicate(controller.snapshot().active.selection_id)

    undone = controller.undo()
    redone = controller.redo()

    assert controller.can_undo is True
    assert len(undone.selections) == 1
    assert len(redone.selections) == 2
    assert redone == duplicated


@pytest.mark.parametrize("target_index", [0, 1, 2])
@pytest.mark.parametrize("ranges", [((0, 4), (5, 9), (10, 14)), ((0, 14), (5, 7), (15, 19))])
def test_merge_includes_connected_chain_regardless_of_target(ranges, target_index):
    controller = _controller()
    selections = []
    for index, (start, end) in enumerate((*ranges, (30, 35))):
        controller.begin_interval(start, bool(index))
        selections.append(controller.commit_interval(start, end, bool(index)).active)
    target = selections[target_index]
    controller.set_active(target.selection_id)
    before = controller.snapshot()

    merged = controller.merge_with_neighbors(target.selection_id)

    assert len(merged.selections) == 2
    assert merged.active.selection_id == target.selection_id
    assert merged.active.interval.normalized_start_frame == 0
    assert merged.active.interval.normalized_end_frame == max(end for _, end in ranges)
    assert selections[-1] in merged.selections
    assert controller.undo() == before
    assert controller.redo() == merged


def test_selection_controller_clears_redo_after_new_change():
    controller = _controller()
    first = controller.commit_interval(1, 3, False)
    controller.update_metadata(first.active.selection_id, "A", (), "")
    controller.undo()

    controller.apply_dataset_split(first.active.selection_id, "train")

    assert controller.can_redo is False
