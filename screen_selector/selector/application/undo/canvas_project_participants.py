"""Explicit secondary participants in full Canvas project checkpoints."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass

from .snapshot_values import snapshot_values_equal


class CanvasProjectParticipantError(RuntimeError):
    """A mandatory Canvas checkpoint participant could not transition."""

    def __init__(
        self,
        message: str,
        *,
        participant_id: str = "",
        phase: str = "",
        rollback_errors: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.participant_id = str(participant_id or "")
        self.phase = str(phase or "")
        self.rollback_errors = tuple(str(item) for item in rollback_errors)


@dataclass(frozen=True, slots=True)
class CanvasProjectStateParticipant:
    participant_id: str
    capture: Callable[[], object]
    restore: Callable[[object], None]
    owner: object


class CanvasProjectStateParticipantRegistry:
    """Ordered, mandatory participants for a full Canvas checkpoint.

    Registration is explicit at composition boundaries. Once registered, a
    participant may not disappear from capture or restore: failure aborts the
    aggregate transition instead of silently producing a partial snapshot.
    """

    def __init__(self) -> None:
        self._participants: dict[str, CanvasProjectStateParticipant] = {}

    @property
    def participant_ids(self) -> tuple[str, ...]:
        return tuple(self._participants)

    def register(
        self,
        participant_id: str,
        *,
        capture: Callable[[], object],
        restore: Callable[[object], None],
        owner: object,
    ) -> CanvasProjectStateParticipant:
        normalized = str(participant_id or "").strip()
        if not normalized:
            raise ValueError("Canvas project participant id must be non-empty.")
        if not callable(capture) or not callable(restore):
            raise TypeError(
                "Canvas project participant capture/restore must be callable."
            )
        if owner is None:
            raise ValueError("Canvas project participant owner is required.")
        existing = self._participants.get(normalized)
        if existing is not None:
            if existing.owner is owner:
                return existing
            raise RuntimeError(
                f"Canvas project participant already registered: {normalized}"
            )
        participant = CanvasProjectStateParticipant(
            participant_id=normalized,
            capture=capture,
            restore=restore,
            owner=owner,
        )
        self._participants[normalized] = participant
        return participant

    def unregister(self, participant_id: str, *, owner: object) -> bool:
        normalized = str(participant_id or "").strip()
        existing = self._participants.get(normalized)
        if existing is None:
            return False
        if existing.owner is not owner:
            raise RuntimeError(
                f"Canvas project participant owner mismatch: {normalized}"
            )
        self._participants.pop(normalized)
        return True

    def capture_all(self) -> dict[str, object]:
        captured: dict[str, object] = {}
        for participant_id, participant in self._participants.items():
            try:
                captured[participant_id] = deepcopy(participant.capture())
            except Exception as exc:
                raise CanvasProjectParticipantError(
                    "Canvas project checkpoint capture failed for mandatory "
                    f"participant {participant_id!r}.",
                    participant_id=participant_id,
                    phase="capture",
                ) from exc
        return captured

    def validate_manifest(self, participant_ids: object) -> tuple[str, ...]:
        if not isinstance(participant_ids, (tuple, list)):
            raise CanvasProjectParticipantError(
                "Canvas project checkpoint participant manifest is invalid.",
                phase="validate",
            )
        expected = tuple(str(item or "").strip() for item in participant_ids)
        if not all(expected) or len(set(expected)) != len(expected):
            raise CanvasProjectParticipantError(
                "Canvas project checkpoint participant manifest is invalid.",
                phase="validate",
            )
        current = self.participant_ids
        if expected != current:
            missing = tuple(item for item in expected if item not in current)
            unexpected = tuple(item for item in current if item not in expected)
            raise CanvasProjectParticipantError(
                "Canvas project checkpoint participant manifest mismatch: "
                f"missing={missing!r} unexpected={unexpected!r}.",
                phase="validate",
            )
        return expected

    def restore_all(
        self,
        states: Mapping[str, object],
        *,
        participant_ids: object,
    ) -> None:
        expected = self.validate_manifest(participant_ids)
        normalized_states = dict(states or {})
        if set(normalized_states) != set(expected):
            raise CanvasProjectParticipantError(
                "Canvas project checkpoint participant payload does not match "
                "its manifest.",
                phase="validate",
            )
        rollback_states = self.capture_all()
        applied: list[str] = []
        active_participant_id = ""
        try:
            for participant_id in expected:
                active_participant_id = participant_id
                participant = self._participants[participant_id]
                target_state = deepcopy(normalized_states[participant_id])
                participant.restore(deepcopy(target_state))
                restored_state = deepcopy(participant.capture())
                if not _participant_states_equal(restored_state, target_state):
                    raise RuntimeError(
                        "Canvas project participant restore postcondition failed."
                    )
                applied.append(participant_id)
        except Exception as exc:
            rollback_errors: list[str] = []
            rollback_ids = list(reversed(applied))
            if active_participant_id and active_participant_id not in rollback_ids:
                rollback_ids.insert(0, active_participant_id)
            for participant_id in rollback_ids:
                participant = self._participants[participant_id]
                try:
                    participant.restore(deepcopy(rollback_states[participant_id]))
                    if not _participant_states_equal(
                        participant.capture(), rollback_states[participant_id],
                    ):
                        raise RuntimeError("Participant rollback postcondition failed.")
                except Exception:
                    rollback_errors.append(participant_id)
            raise CanvasProjectParticipantError(
                "Canvas project checkpoint restore failed for mandatory "
                f"participant {active_participant_id!r}.",
                participant_id=active_participant_id,
                phase="restore",
                rollback_errors=tuple(rollback_errors),
            ) from exc


def _participant_states_equal(left: object, right: object) -> bool:
    return snapshot_values_equal(left, right)


def install_canvas_project_participant_registry(
    controller,
) -> CanvasProjectStateParticipantRegistry:
    existing = getattr(controller, "canvas_project_state_participants", None)
    if isinstance(existing, CanvasProjectStateParticipantRegistry):
        return existing
    if existing is not None:
        raise RuntimeError(
            "Canvas controller has an incompatible project participant registry."
        )
    registry = CanvasProjectStateParticipantRegistry()
    controller.canvas_project_state_participants = registry
    return registry


def canvas_project_participant_registry(
    controller,
) -> CanvasProjectStateParticipantRegistry | None:
    registry = getattr(controller, "canvas_project_state_participants", None)
    if registry is None:
        return None
    if not isinstance(registry, CanvasProjectStateParticipantRegistry):
        raise RuntimeError(
            "Canvas controller has an incompatible project participant registry."
        )
    return registry
