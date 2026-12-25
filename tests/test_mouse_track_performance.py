import json

from mouse_track_collector.performance import PerformanceMetrics, _LogWriter


def test_performance_snapshot_aggregates_input_delay_without_coordinates(tmp_path):
    now = [1.0]
    metrics = PerformanceMetrics(tmp_path / "performance.jsonl", clock=lambda: now[0])
    metrics.mouse_event(10)
    now[0] += 0.1
    metrics.mouse_event(18)
    metrics.measure("paint_ms", 55)
    metrics.count("recorded_points", 2)
    snapshot = metrics.snapshot("test", {"mode": "hamster"})
    assert snapshot["timings"]["extra_delivery_delay_ms"]["max_ms"] == 92
    assert snapshot["timings"]["paint_ms"]["over_33ms"] == 1
    assert snapshot["counts"]["recorded_points"] == 2
    assert not metrics.timings and not metrics.counts
    metrics.reset_mouse_clock()
    now[0] += 10
    metrics.mouse_event(28)
    assert "mouse_delivery_gap_ms" not in metrics.timings


def test_diagnostic_writer_rotates_and_finishes_its_single_worker(tmp_path):
    path = tmp_path / "performance.jsonl"
    path.write_text("old diagnostic data", encoding="utf-8")
    writer = _LogWriter()
    writer.MAX_BYTES = 10
    writer.submit(path, {"reason": "test", "counts": {"recorded_points": 10}})
    writer.close()
    assert not writer.thread.is_alive()
    assert (
        json.loads(path.read_text(encoding="utf-8"))["counts"]["recorded_points"] == 10
    )
    assert (
        path.with_suffix(".previous.jsonl").read_text(encoding="utf-8")
        == "old diagnostic data"
    )
