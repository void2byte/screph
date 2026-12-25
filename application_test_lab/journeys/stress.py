"""Measured frame selection and repeated window lifecycle with bounded inputs."""

import random
import cProfile
import pstats
import io
from statistics import median
from time import perf_counter
from math import ceil

from PySide6.QtCore import Qt
from ..canvas.selection import active_menu

from ..state_audit import resource_snapshot
from .canvas_paint_observer import CanvasPaintObserver


def stress(ex):
    scene = ex.scene
    rng = random.Random(ex.parameters["seed"])
    count = ex.parameters["frames"]
    frames = []
    # Fixture publication is batched; the measured path uses actual pointer events.
    for index in range(count):
        x = (index % 25)*22+5
        y = ((index // 25) % 10)*25+5
        frames.append(scene.add(("ordinary", "dataset", "feature")[index % 3], (x, y, x+18, y+18), publish=False))
        if index % 100 == 0:
            yield None
    scene.publish()
    yield ex.settle(0.3)
    fixture_kinds = {
        (frame.kind.value, frame.id): ("ordinary", "dataset", "feature")[index % 3]
        for index, frame in enumerate(frames)
    }
    samples = []
    paint_samples = []
    paint_failures = []
    selection_samples = []
    profile = cProfile.Profile()
    paint_profile = cProfile.Profile()
    active_observer = [None]
    ex.defer(lambda: active_observer[0].close() if active_observer[0] is not None else None)
    for index in range(ex.parameters["gestures"]):
        frame_index = rng.randrange(len(frames))
        frame = frames[frame_index]
        x1,y1,x2,y2 = scene.bounds(frame)
        observer = CanvasPaintObserver(scene.view)
        active_observer[0] = observer  # Cancellation also removes its event filters.
        try:
            started = observer.arm()
            if index == 0:
                profile.enable()
            scene.move((x1+x2)/2, (y1+y2)/2)
            # Native leave events while yielding to Qt can legitimately clear hover.
            # Compare selection with the highlight at this exact pointer event.
            hovered = ex.canvas.hover_feature_id or ex.canvas.hover_element_id
            scene.click((x1+x2)/2, (y1+y2)/2)
            elapsed = (perf_counter()-started)*1000
            selected = ex.canvas.selection_subject
            selected_id = selected.id
            if index == 0:
                profile.disable()
            observer.dispatch_finished()
            if index == 0:
                paint_profile.enable()
            yield ex.wait(lambda: observer.done, "Canvas Paint observation resolved", seconds=3)
            if index == 0:
                paint_profile.disable()
                profile.dump_stats(str(ex.output / "selection.prof"))
                stream = io.StringIO()
                pstats.Stats(profile, stream=stream).sort_stats("cumulative").print_stats(40)
                (ex.output / "selection-profile.txt").write_text(stream.getvalue(), encoding="utf-8")
                paint_profile.dump_stats(str(ex.output / "selection-paint.prof"))
                stream = io.StringIO()
                pstats.Stats(paint_profile, stream=stream).sort_stats("cumulative").print_stats(40)
                (ex.output / "selection-paint-profile.txt").write_text(stream.getvalue(), encoding="utf-8")
            else:
                samples.append(elapsed)  # Profiling overhead is excluded from the latency gate.
                ex.performance.observe("canvas.selection", elapsed, budget=ex.parameters["latency_budget_ms"])
            ex.final_evidence["latency_samples_ms"] = samples
            if observer.elapsed_ms is None:
                paint_failures.append({"gesture": index, "profiled": index == 0,
                                       "reason": observer.failure})
            if index:
                if observer.elapsed_ms is not None:
                    paint_samples.append(observer.elapsed_ms)
                    ex.performance.observe("canvas.selection_to_paint", observer.elapsed_ms)
            ex.final_evidence["paint_latency_samples_ms"] = paint_samples
            ex.final_evidence["paint_failures"] = paint_failures
            selection_samples.append({
                "gesture": index, "profiled": index == 0,
                "canvas_point": [(x1+x2)/2, (y1+y2)/2],
                "requested_fixture_kind": ("ordinary", "dataset", "feature")[frame_index % 3],
                "selected_fixture_kind": fixture_kinds.get((selected.kind.value, selected_id)),
                "selected_subject": {"kind": selected.kind.value, "id": selected_id},
                "dispatch_ms": elapsed, "paint_ms": observer.elapsed_ms,
                "paint_failure": observer.failure,
            })
            ex.final_evidence["selection_samples"] = selection_samples
            ex.check("Large-scene click agrees with hover", str(hovered), selected_id,
                     matches=bool(hovered) and selected_id == hovered)
            ex.check("Canvas and interaction overlay finish Paint after selection",
                     "both visible surfaces painted", observer.failure or observer.elapsed_ms,
                     matches=observer.elapsed_ms is not None)
        finally:
            if index == 0:
                paint_profile.disable()
            observer.close()
            active_observer[0] = None
        yield None
    manager = ex.canvas.data_manager
    with ex.performance.measure("project.autosave_drain"):
        yield ex.wait(lambda: not manager.autosave_in_progress and
                      (manager._focus_autosave_schedule is None or not manager._focus_autosave_schedule.timer.isActive()),
                      "Remembered ROI autosave finished after the gestures", seconds=180)
    # Warmup precedes the lifecycle baseline to exclude Qt's first-use caches.
    scene.click(12, 12, button=Qt.MouseButton.RightButton)
    yield ex.settle(0.02)
    active_menu(scene).close()
    yield ex.settle(0.2)
    before = resource_snapshot()
    for _ in range(ex.parameters["window_cycles"]):
        scene.click(12, 12, button=Qt.MouseButton.RightButton)
        yield ex.settle(0.02)
        active_menu(scene).close()
        yield ex.settle(0.02)
    after = resource_snapshot()
    growth = (after["rss_bytes"]-before["rss_bytes"])/(1024*1024)
    p95 = sorted(samples)[ceil(len(samples)*.95)-1]
    ex.final_evidence["performance"] = {"frame_count": count, "median_ms": median(samples),
                                        "p95_ms": p95, "max_ms": max(samples), "growth_mb": growth,
                                        "paint_p95_ms": (sorted(paint_samples)[ceil(len(paint_samples)*.95)-1]
                                                         if len(paint_samples) == len(samples) else None),
                                        "paint_missing_count": len(paint_failures),
                                        "before": before, "after": after}
    ex.performance.observe("canvas.menu_rss_growth", growth, unit="MiB", budget=ex.parameters["memory_growth_mb"])
    ex.check("Selection latency stays within the configured budget", ex.parameters["latency_budget_ms"],
             round(p95, 2), matches=p95 <= ex.parameters["latency_budget_ms"])
    ex.check("Repeated dialogs release their windows", before["windows"], after["windows"],
             matches=after["windows"] <= before["windows"])
    ex.check("Memory growth stays within the configured budget", ex.parameters["memory_growth_mb"],
             round(growth, 2), matches=growth <= ex.parameters["memory_growth_mb"])
