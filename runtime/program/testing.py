"""Memory-only program executor for recorded observations. No device discovery or I/O."""

from uuid import uuid4

from .commands import Command, Receipt, Target


class RecordingExecutor:
    """Records the admitted commands of one local, single-reader test run."""

    def __init__(self, *, operations: tuple[str, ...]):
        self._target = Target("fixture.recorder", uuid4().hex, operations)
        self._recorded: dict[str, Command] = {}

    @property
    def commands(self) -> tuple[Command, ...]:
        return tuple(self._recorded.values())

    def describe(self) -> Target:
        return self._target

    def submit(self, command: Command) -> Receipt:
        prior = self._recorded.get(command.command_id)
        if prior is not None:
            if prior != command:
                raise ValueError("fixture.command_id_conflict")
            return self.status(command.command_id)
        if command.target != self._target or command.decision.operation not in self._target.operations:
            return Receipt(command.command_id, self._target, "rejected")
        self._recorded[command.command_id] = command
        return self.status(command.command_id)

    def status(self, command_id: str) -> Receipt:
        return Receipt(command_id, self._target, "completed" if command_id in self._recorded else "unknown")
