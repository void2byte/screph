"""One immutable-in-use projection for the map. No Qt, project lookup or command channel."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Callable

from runtime.program.history import HistoryError, HistoryView


@dataclass(frozen=True)
class ProjectLink:
    # Called on a worker with the two recorded identities. Never use a path from the history.
    catalog: Callable[[str, str], list[dict]]
    # Called on the GUI thread. The live owner verifies the project and subject again.
    reveal: Callable[[str, str], str] | None = None


@dataclass(frozen=True)
class Activity:
    view: HistoryView
    page: dict
    context: dict
    binding: dict
    observations: list[dict]
    intent: dict
    receipt: dict
    result: dict
    used: frozenset[str]

    @property
    def scope(self):
        return self.context.get("project_id"), self.page["versions"].get("markup")

    @property
    def step_id(self):
        events = self.page["events"]
        return events[0]["step_id"] if events else None


def read_activity(source: HistoryView | Path, **selection) -> Activity | None:
    view = source if isinstance(source, HistoryView) else HistoryView.open(source)
    page = view.activity(**selection)
    if page is None:
        return None
    events = page["events"]
    if events and events[0]["phase"] != "begin":
        raise HistoryError("history.invalid_step")
    start = events[0]["data"] if events else {}
    context = start.get("context", {})
    observations, intent, receipt = [], {}, {}
    used = set()
    for event in events:
        phase, data = event["phase"], event["data"]
        if phase == "observation":
            observations.append(data)
            request = data.get("request", {})
            used.update(request.get("element_ids", []))
            for rect in request.get("regions", {}).values():
                if (not isinstance(rect, list) or len(rect) != 4 or
                        any(type(v) not in (int, float) or not math.isfinite(v) for v in rect)):
                    raise HistoryError("history.invalid_region")
        elif phase == "intent":
            intent = data
        elif phase in {"receipt", "reconcile"}:
            receipt = data
    result = events[-1]["data"] if events else {}
    return Activity(view, page, context, start.get("binding", {}), observations, intent, receipt,
                    result, frozenset(used))
