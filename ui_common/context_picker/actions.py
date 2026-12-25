"""Local, lifetime-bound owner actions. None of these callbacks enters a DTO."""

from dataclasses import dataclass
from typing import Callable
from weakref import ref

from .candidates import alive
from .contracts import Observation


@dataclass(frozen=True)
class ObservationActions:
    reveal: Callable[[], None] | None = None
    refresh: Callable[[], Observation] | None = None

    def __post_init__(self):
        if any(value is not None and not callable(value) for value in (self.reveal, self.refresh)):
            raise ValueError("Invalid observation action")


def same_entity(first, second):
    a, b = first.target, second.target
    return ((a.kind, a.owner, a.key, a.project_id, first.surface_id, first.level)
            == (b.kind, b.owner, b.key, b.project_id, second.surface_id, second.level))


class ObservationActionRegistry:
    """A persisted or copied observation never acquires a guessed live route."""

    def __init__(self):
        self._routes = {}

    def bind(self, observation, window, actions):
        if actions is not None:
            if not isinstance(actions, ObservationActions) or not alive(window):
                raise ValueError("Invalid observation owner route")
            self._routes[observation.id] = (observation, ref(window), actions)

    def get(self, observation):
        record = self._routes.get(observation.id)
        if record is None or record[0] != observation or not alive(record[1]()):
            raise ValueError("The original observation owner is unavailable")
        return record

    def capabilities(self, observation):
        try:
            _, _, actions = self.get(observation)
        except ValueError:
            return False, False
        return actions.reveal is not None, actions.refresh is not None

    def refresh(self, observation):
        _, _, actions = self.get(observation)
        if actions.refresh is None:
            raise ValueError("The owner does not support refreshing this observation")
        updated = actions.refresh()
        if (not isinstance(updated, Observation) or updated.id == observation.id
                or updated.status != "ready" or not same_entity(observation, updated)):
            raise ValueError("Refresh returned another entity or reused the frozen observation")
        return updated

    def inherit(self, original, updated):
        _, window_ref, actions = self.get(original)
        self.bind(updated, window_ref(), actions)

    def retain(self, observations):
        ids = {item.id for item in observations}
        self._routes = {key: value for key, value in self._routes.items() if key in ids}

    def clear(self):
        self._routes.clear()
