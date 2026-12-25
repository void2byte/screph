from screen_selector.cv.timeline.state import (
    TimelineBackendSnapshot,
    TimelineRuntimeState,
    merge_runtime_state,
)


def test_frame_count_shrink_clamps_existing_cursor_and_timestamp():
    state = TimelineRuntimeState(
        frame_count=10, current_frame=8, frame_rate=10, current_timestamp_ms=800,
    )
    merged = merge_runtime_state(state, TimelineBackendSnapshot(frame_count=5))
    assert merged.current_frame == 4
    assert merged.current_timestamp_ms == 400
    assert state.current_frame == 8


def test_rate_change_recalculates_existing_cursor_time_without_frame_event():
    state = TimelineRuntimeState(
        frame_count=10, current_frame=5, frame_rate=10, current_timestamp_ms=500,
    )
    merged = merge_runtime_state(state, TimelineBackendSnapshot(frame_rate=25))
    assert merged.current_frame == 5
    assert merged.current_timestamp_ms == 200


def test_clamped_frame_does_not_keep_timestamp_of_out_of_range_backend_frame():
    state = TimelineRuntimeState(frame_count=10, frame_rate=10)
    merged = merge_runtime_state(
        state, TimelineBackendSnapshot(current_frame=20, current_timestamp_ms=2000),
    )
    assert merged.current_frame == 9
    assert merged.current_timestamp_ms == 900


def test_valid_explicit_backend_timestamp_is_preserved():
    state = TimelineRuntimeState(frame_count=10, frame_rate=10)
    merged = merge_runtime_state(
        state, TimelineBackendSnapshot(current_frame=5, current_timestamp_ms=530),
    )
    assert merged.current_frame == 5
    assert merged.current_timestamp_ms == 530
