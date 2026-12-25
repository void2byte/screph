"""Functional check of the lesson: the same route without narration, pointer or pauses."""
from __future__ import annotations

from time import monotonic

from ..guided_tour.clock import ActiveClock
from ..journeys.base import LiveJourneyExecution
from .route import FlowerNavigation

FUNCTIONAL_ID = "canvas.map-lesson-workflow"


def functional_route(ex):
    ex.clock, ex.host = ActiveClock(), ex.selector
    ex.navigation = navigation = FlowerNavigation(ex)
    yield from run_steps(ex, navigation)


def run_steps(ex, navigation):
    ex.final_evidence.update(shared_steps=list(navigation.STEPS), functional_steps=[],
                             presentation={"narration": False, "pointer_animation": False, "video": False})
    broken = []
    for key in navigation.STEPS:
        started = monotonic()
        row = {"step": key, "status": "running"}
        ex.final_evidence["functional_steps"].append(row)
        try:
            yield from navigation.prepare(key)
            row["evidence"] = yield from navigation.present(key)
        except Exception as error:
            # One run names every broken scene; only a missing project stops it.
            row.update(status="failed", error=str(error), screenshot=ex.screenshot(f"{key}-failed"))
            broken.append(f"{key}: {error}")
            if key == navigation.STEPS[0]:
                raise
            yield from navigation.recover()
            continue
        row.update(status="passed", duration_seconds=round(monotonic() - started, 3))
        if ex.parameters.get("screenshots", True):
            row["screenshot"] = ex.screenshot(key)
    if broken:
        raise AssertionError("; ".join(broken))


class MapLessonExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None, scenario_id=FUNCTIONAL_ID, journey=functional_route):
        super().__init__(context, scenario_id=scenario_id, parameters=parameters, journey=journey, parent=parent)
        self.timer.setInterval(15)

    def set_host(self, host):
        self.host = host

    def screenshot(self, name):
        from ..guided_tour.window_capture import capture_window
        path = self.output / f"{name}.png"
        if not capture_window(self.selector).image.save(str(path)):
            raise RuntimeError("Could not save the map lesson screenshot")
        return str(path)

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        from ..program_overview.capture_scope import project_capture_cleanup_result
        result = project_capture_cleanup_result(self, error, details, blocked=blocked)
        if result is not None:
            error, details, blocked = result
            super()._finish(error, details, blocked=blocked)
